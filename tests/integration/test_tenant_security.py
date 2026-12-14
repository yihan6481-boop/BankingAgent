"""Exercise live policies using the same restricted role as the API."""

from hashlib import sha256
from uuid import uuid4

import psycopg
from psycopg import sql
import pytest

from conftest import checked, login
from storage.postgres import assert_runtime_role, connect
from tools.seed_demo import TENANTS, seed_demo

ALICE, BOB, CHARLIE = TENANTS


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


def test_all_86_rls_tables_isolate_tenants(pg, api, owner_connection):
    for tenant in (ALICE, BOB):
        _, headers = login(api, tenant)
        checked(api.post("/api/me/dialogues", headers=headers))

    bob_owner = BOB.key("owner")
    with owner_connection(BOB) as bob, owner_connection(ALICE) as alice:
        assert_runtime_role(alice)
        tables = rls_tables(alice)
        assert len(tables) == 86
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
