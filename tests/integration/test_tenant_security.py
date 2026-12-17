"""Exercise live policies using the same restricted role as the API."""

from hashlib import sha256
import io
from uuid import uuid4

from fastapi import FastAPI
from fastapi.testclient import TestClient
import psycopg
from psycopg import sql
from pypdf import PdfWriter
from pypdf.generic import DecodedStreamObject, DictionaryObject, NameObject
import pytest

from api import auth, plugins
from conftest import checked, login
from storage.postgres import assert_runtime_role, connect
from tools.seed_demo import TENANTS, seed_demo

ALICE, BOB, CHARLIE = TENANTS


def _make_pdf_bytes(text: str) -> bytes:
    writer = PdfWriter()
    page = writer.add_blank_page(width=300, height=144)
    font = DictionaryObject(
        {
            NameObject("/Type"): NameObject("/Font"),
            NameObject("/Subtype"): NameObject("/Type1"),
            NameObject("/BaseFont"): NameObject("/Helvetica"),
        }
    )
    page[NameObject("/Resources")] = DictionaryObject(
        {NameObject("/Font"): DictionaryObject({NameObject("/F1"): writer._add_object(font)})}
    )
    stream = DecodedStreamObject()
    escaped = text.replace("\\", "\\\\").replace("(", "\\(").replace(")", "\\)")
    stream.set_data(f"BT /F1 12 Tf 20 100 Td ({escaped}) Tj ET".encode("latin-1"))
    page[NameObject("/Contents")] = writer._add_object(stream)
    buf = io.BytesIO()
    writer.write(buf)
    return buf.getvalue()


def rls_tables(db):
    return db.execute("""
        SELECT n.nspname AS schema, t.relname AS name,
               CASE WHEN n.nspname='core' AND t.relname='users' THEN 'id'
                    WHEN n.nspname IN ('core','memory') THEN 'owner_id'
                    ELSE 'owner_uuid' END AS owner_column,
               has_table_privilege(t.oid, 'SELECT') AS readable,
               has_table_privilege(t.oid, 'DELETE') AS deletable,
               (SELECT a.attname FROM pg_attribute a
                 WHERE a.attrelid=t.oid AND a.attnum>0 AND NOT a.attisdropped
                   AND a.attgenerated='' AND a.attidentity=''
                   AND has_column_privilege(t.oid,a.attnum,'UPDATE')
                 ORDER BY a.attnum LIMIT 1) AS update_column
          FROM pg_class t JOIN pg_namespace n ON n.oid=t.relnamespace
         WHERE t.relkind='r' AND t.relrowsecurity
         ORDER BY 1,2
    """).fetchall()


def test_all_88_rls_tables_isolate_tenants(pg, api, owner_connection):
    for tenant in (ALICE, BOB):
        _, headers = login(api, tenant)
        checked(api.post("/api/me/dialogues", headers=headers))

    bob_owner = BOB.key("owner")
    with owner_connection(BOB) as bob, owner_connection(ALICE) as alice:
        assert_runtime_role(alice)
        tables = rls_tables(alice)
        assert len(tables) == 88
        table_names = {(r["schema"], r["name"]) for r in tables}
        assert {("kb", "user_documents"), ("kb", "user_chunks")} <= table_names
        populated = set()
        for table in tables:
            name = sql.Identifier(table["schema"], table["name"])
            where = sql.SQL(" WHERE {} = %s").format(sql.Identifier(table["owner_column"]))
            read = sql.SQL("SELECT count(*) AS n FROM {}").format(name) + where
            label = (table["schema"], table["name"])
            if table["readable"]:
                if bob.execute(read, (bob_owner,)).fetchone()["n"]:
                    populated.add(label)
                assert alice.execute(read, (bob_owner,)).fetchone()["n"] == 0, label
            else:
                with pytest.raises(psycopg.errors.InsufficientPrivilege), alice.transaction():
                    alice.execute(read, (bob_owner,))
            if table["update_column"]:
                column = sql.Identifier(table["update_column"])
                update = sql.SQL("UPDATE {} SET {} = DEFAULT").format(name, column) + where
                assert alice.execute(update, (bob_owner,)).rowcount == 0, label
            if table["deletable"]:
                delete = sql.SQL("DELETE FROM {}").format(name) + where
                assert alice.execute(delete, (bob_owner,)).rowcount == 0, label

        assert {
            ("core", "users"),
            ("core", "accounts"),
            ("core", "cards"),
            ("pg02", "transactions"),
            ("pg02", "wealth_holdings"),
            ("pg02", "memory_messages"),
            ("pg02", "auth_sessions"),
            ("pg02", "dialogues"),
            ("payments", "contacts"),
            ("mobile_security", "credentials"),
        } <= populated
        with pytest.raises(
            psycopg.errors.InsufficientPrivilege, match=r"(?:row-level security|行级安全策略)"
        ):
            with alice.transaction():
                alice.execute(
                    "INSERT INTO core.accounts(id,public_id,owner_id) VALUES (%s,%s,%s)",
                    (uuid4(), 9999, bob_owner),
                )

    # Check policy predicates for the tables that have no demo rows yet.
    with connect(pg.admin) as admin:
        runtime_policies = admin.execute("""
            SELECT schemaname, tablename, cmd, qual, with_check
              FROM pg_policies WHERE roles && ARRAY['banking_runtime','public']::name[]
        """).fetchall()
    assert {(r["schemaname"], r["tablename"]) for r in runtime_policies} == {
        (r["schema"], r["name"]) for r in tables
    }
    for policy in runtime_policies:
        assert policy["cmd"] == "ALL"
        assert policy["qual"] == policy["with_check"]
        assert policy["qual"] in {
            "(id = core.require_owner())",
            "(owner_id = core.require_owner())",
            "(owner_uuid = core.require_owner())",
            "(((owner_uuid)::text = current_setting('banking.owner_id'::text, true)) OR assistance.is_seat())",
        }


def test_bearer_revocation_takes_effect_immediately(api, owner_connection):
    logged_in, headers = login(api, ALICE)
    token, session_id = logged_in["access_token"], logged_in["session_id"]
    assert token != session_id
    with owner_connection(ALICE) as alice:
        row = alice.execute(
            "SELECT token_hash FROM pg02.auth_sessions WHERE session_id=%s", (session_id,)
        ).fetchone()
        assert row["token_hash"] == sha256(token.encode()).hexdigest()
    assert (
        api.get("/api/me/tasks", headers={"Authorization": f"Bearer {session_id}"}).status_code
        == 401
    )

    dialogue = checked(api.post("/api/me/dialogues", headers=headers))["id"]
    path = f"/api/me/dialogues/{dialogue}"
    checked(api.get(path, headers=headers))
    assert checked(api.post("/api/auth/logout", headers=headers))["revoked"]
    assert api.get(path, headers=headers).status_code == 401
    assert api.get("/api/me/tasks", headers=headers).status_code == 401
    _, bob_headers = login(api, BOB)
    checked(api.get("/api/me/tasks", headers=bob_headers))
    assert api.get(path, headers=bob_headers).status_code == 404


def test_seed_is_idempotent_and_preserves_runtime_changes(pg, api, owner_connection):
    with owner_connection(ALICE) as db:
        db.execute(
            "UPDATE core.accounts SET posted_minor=posted_minor-125 WHERE public_id=%s",
            (ALICE.number,),
        )
        db.execute("UPDATE pg02.subscriptions SET status='cancelled'")
    seed_demo(pg.migration, pg.runtime)
    for tenant in TENANTS:
        logged_in, headers = login(api, tenant)
        assert logged_in["principal"]["user_id"] == tenant.number
        assert checked(api.get("/api/me/factor", headers=headers))["confirmed"]
        with owner_connection(tenant) as db:
            account = db.execute("SELECT posted_minor FROM core.accounts").fetchone()
            assert account["posted_minor"] == tenant.balance - (125 if tenant == ALICE else 0)
            sub = db.execute("SELECT status FROM pg02.subscriptions").fetchone()
            assert sub["status"] == ("cancelled" if tenant == ALICE else "active")
            assert db.execute("SELECT count(*) AS n FROM pg02.transactions").fetchone()["n"] == 3
            assert db.execute("SELECT count(*) AS n FROM pg02.wealth_holdings").fetchone()["n"] == 1
            phone = db.execute("SELECT phone FROM mobile_security.credentials").fetchone()
            assert phone["phone"] == tenant.phone


def test_private_kb_rls_isolation_and_cascade_delete(pg, owner_connection, monkeypatch):
    monkeypatch.setenv("BA_ENABLE_RAG", "1")
    monkeypatch.setenv("EMBEDDING_PROVIDER", "none")
    monkeypatch.setenv("RAG_RERANKER", "heuristic")

    rag_app = FastAPI()
    rag_app.include_router(auth.router)
    plugins.register_optional_plugins(rag_app)

    with TestClient(rag_app) as rag_client:
        _, alice_headers = login(rag_client, ALICE)
        _, bob_headers = login(rag_client, BOB)

        txt_content = (
            "## 私人补充条款\n"
            "专属编码 ALICE-PRIV-2026-01：高净值流动备用金最低保留 50,000.00 元，每月 5 日核对。\n"
        ).encode("utf-8")
        up_txt = checked(
            rag_client.post(
                "/api/me/kb/user-documents",
                headers=alice_headers,
                files={"file": ("alice_memo.txt", txt_content, "text/plain")},
                data={"title": "Alice 专属备忘", "category": "wealth"},
            ),
            status=201,
        )
        txt_doc_id = up_txt["data"]["document"]["doc_id"]
        assert txt_doc_id.startswith("usr_")
        assert up_txt["data"]["document"]["scope"] == "private"

        pdf_bytes = _make_pdf_bytes("ALICE-PDF-SECRET-9981 private wealth vault clause")
        up_pdf = checked(
            rag_client.post(
                "/api/me/kb/user-documents",
                headers=alice_headers,
                files={"file": ("alice_contract.pdf", pdf_bytes, "application/pdf")},
                data={"title": "Alice PDF Contract", "category": "wealth"},
            ),
            status=201,
        )
        pdf_doc_id = up_pdf["data"]["document"]["doc_id"]
        assert up_pdf["data"]["document"]["source_format"] == "pdf"

        # ALICE sees and retrieves both private documents via HTTP & PG17 RLS.
        alice_list = checked(
            rag_client.get(
                "/api/me/kb/documents", params={"scope": "private"}, headers=alice_headers
            )
        )["data"]["documents"]
        assert {d["doc_id"] for d in alice_list} == {txt_doc_id, pdf_doc_id}

        alice_detail = checked(
            rag_client.get(f"/api/me/kb/documents/{txt_doc_id}", headers=alice_headers)
        )["data"]
        assert alice_detail["document"]["doc_id"] == txt_doc_id
        assert len(alice_detail["chunks"]) >= 1

        alice_search = checked(
            rag_client.post(
                "/api/me/kb/search",
                headers=alice_headers,
                json={"query": "ALICE-PRIV-2026-01 备用金", "scope": "private", "top_k": 4},
            )
        )["data"]
        assert alice_search["tier_scope"] == "private"
        assert alice_search["hit_count"] >= 1
        assert any(
            h["doc_id"] == txt_doc_id and h["scope"] == "private" for h in alice_search["hits"]
        )

        alice_pdf_search = checked(
            rag_client.post(
                "/api/me/kb/search",
                headers=alice_headers,
                json={"query": "ALICE-PDF-SECRET-9981", "scope": "all", "top_k": 4},
            )
        )["data"]
        assert any(
            h["doc_id"] == pdf_doc_id and h["scope"] == "private" for h in alice_pdf_search["hits"]
        )

        # BOB sees 0 private docs, 0 private search hits, and gets 404 on ALICE's doc_id.
        bob_list = checked(
            rag_client.get("/api/me/kb/documents", params={"scope": "private"}, headers=bob_headers)
        )["data"]["documents"]
        assert bob_list == []

        for scope in ("private", "all"):
            bob_search = checked(
                rag_client.post(
                    "/api/me/kb/search",
                    headers=bob_headers,
                    json={"query": "ALICE-PRIV-2026-01 备用金", "scope": scope, "top_k": 4},
                )
            )["data"]
            assert all(h["scope"] != "private" for h in bob_search["hits"])
            assert not any(h["doc_id"] in {txt_doc_id, pdf_doc_id} for h in bob_search["hits"])

        assert (
            rag_client.get(f"/api/me/kb/documents/{txt_doc_id}", headers=bob_headers).status_code
            == 404
        )
        assert (
            rag_client.delete(
                f"/api/me/kb/user-documents/{txt_doc_id}", headers=bob_headers
            ).status_code
            == 404
        )

        with owner_connection(ALICE) as alice_db, owner_connection(BOB) as bob_db:
            assert (
                alice_db.execute("SELECT count(*) AS n FROM kb.user_documents").fetchone()["n"] == 2
            )
            assert alice_db.execute("SELECT count(*) AS n FROM kb.user_chunks").fetchone()["n"] >= 2
            assert (
                bob_db.execute("SELECT count(*) AS n FROM kb.user_documents").fetchone()["n"] == 0
            )
            assert bob_db.execute("SELECT count(*) AS n FROM kb.user_chunks").fetchone()["n"] == 0

        # ALICE deletes one document and PG17 ON DELETE CASCADE removes its chunks atomically.
        del_res = checked(
            rag_client.delete(f"/api/me/kb/user-documents/{txt_doc_id}", headers=alice_headers)
        )["data"]
        assert del_res == {"deleted": True, "doc_id": txt_doc_id}
        assert (
            rag_client.get(f"/api/me/kb/documents/{txt_doc_id}", headers=alice_headers).status_code
            == 404
        )

        with connect(pg.admin) as admin_db:
            assert (
                admin_db.execute(
                    "SELECT count(*) AS n FROM kb.user_documents WHERE doc_id = %s", (txt_doc_id,)
                ).fetchone()["n"]
                == 0
            )
            assert (
                admin_db.execute(
                    "SELECT count(*) AS n FROM kb.user_chunks WHERE doc_id = %s", (txt_doc_id,)
                ).fetchone()["n"]
                == 0
            )
            assert (
                admin_db.execute(
                    "SELECT count(*) AS n FROM kb.user_chunks WHERE doc_id = %s", (pdf_doc_id,)
                ).fetchone()["n"]
                >= 1
            )
