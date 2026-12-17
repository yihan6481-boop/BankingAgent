import os
from datetime import datetime, timezone
from hashlib import sha256
from pathlib import Path
import subprocess
import sys
from types import SimpleNamespace
from unittest.mock import Mock
from uuid import uuid4

import pytest
from fastapi.testclient import TestClient


def test_import_without_database():
    env = {
        key: value
        for key, value in os.environ.items()
        if not key.startswith(("BA_", "BA091_", "PG", "DATABASE"))
    }
    result = subprocess.run(
        [
            sys.executable,
            "-c",
            "import sys; sys.path.insert(0, 'backend'); import api.app; print(len(api.app.app.routes))",
        ],
        capture_output=True,
        text=True,
        env=env,
        cwd=Path(__file__).resolve().parents[2],
        encoding="utf-8",
    )
    assert result.returncode == 0, result.stderr
    assert int(result.stdout.strip()) > 0


@pytest.mark.parametrize("path", ["/internal/build-info", "/internal/storage-status"])
@pytest.mark.parametrize(
    ("mode", "configured", "provided", "status"),
    [
        ("prod", None, None, 401),
        ("prod", None, "anything", 403),
        ("prod", "test-token", None, 401),
        ("prod", "test-token", "wrong", 403),
        ("prod", "test-token", "test-token", 200),
        ("dev", None, None, 200),
        ("dev", None, "wrong", 403),
        ("dev", "test-token", "wrong", 403),
        ("dev", "test-token", "test-token", 200),
    ],
)
def test_internal_token(path, mode, configured, provided, status, monkeypatch):
    from api.app import app
    from storage import pg02

    readiness = Mock(return_value={"application_ready": True})
    monkeypatch.setattr(pg02, "readiness", readiness)
    monkeypatch.setenv("BA_STORAGE_BACKEND", "postgres")
    monkeypatch.setenv("BA_ENV", mode)
    if configured is None:
        monkeypatch.delenv("BA_INTERNAL_TOKEN", raising=False)
    else:
        monkeypatch.setenv("BA_INTERNAL_TOKEN", configured)
    headers = {"X-Internal-Token": provided} if provided else {}
    response = TestClient(app).get(path, headers=headers)
    assert response.status_code == status
    assert response.headers["Cache-Control"] == "no-store"
    assert readiness.call_count == int(status == 200 and path.endswith("storage-status"))


def test_pg02_is_native_and_migration_is_discovered():
    from storage import pg02
    from storage.migrations import load_migrations

    source = Path(pg02.__file__).read_text(encoding="utf-8")
    assert "sqlite3" not in source
    assert not hasattr(pg02, "translate")
    migrations = load_migrations()
    by_name = {m.name: m for m in migrations}
    assert "0031_opaque_session_tokens.sql" in by_name
    assert "WHERE s.token_hash=$1" in by_name["0031_opaque_session_tokens.sql"].sql
    assert migrations[-1].name == "0033_kb_v2_parent_child_and_user_rls.sql"


def test_me_and_logout_use_only_opaque_token(monkeypatch):
    from api import auth, dialogue
    from api.app import app
    from execution import sessions
    from security import login_limit
    from security.config import SecurityConfig
    from storage import pg02, pg02_identity

    now = datetime(2026, 12, 8, tzinfo=timezone.utc)
    identity = pg02_identity.PgIdentityService(
        SecurityConfig(authentication_mode="secure"), lambda: now
    )
    monkeypatch.setattr(
        auth,
        "get_security_services",
        lambda: SimpleNamespace(
            config=identity.config, identity=identity, now_provider=lambda: now
        ),
    )
    lookup_login = dict(
        owner_uuid=str(uuid4()),
        principal_id="principal",
        principal_user_id=1,
        credential_id="credential",
        principal_display_name="Test User",
        principal_kind="simulated_user",
        password_salt="",
        password_hash="",
        hash_iterations=1,
    )
    monkeypatch.setattr(pg02_identity, "verify_password", lambda *_: True)
    monkeypatch.setattr(pg02_identity, "lookup", lambda name, _: lookup_login)
    monkeypatch.setattr(login_limit, "reserve", lambda *_, **__: 0)

    db = Mock()
    db.execute.return_value.fetchone.return_value = lookup_login
    monkeypatch.setattr(pg02_identity, "get_connection", lambda: db)
    client = TestClient(app)
    login = client.post("/api/auth/login", json={"username": "demo", "password": "example"})
    assert login.status_code == 200
    assert login.headers["Cache-Control"] == "no-store"
    data = login.json()
    sid, token = data["session_id"], data["access_token"]
    token_hash = sha256(token.encode()).hexdigest()
    assert len(token) >= 43 and sid != token != token_hash
    sql, saved = db.execute.call_args.args
    assert "token_hash" in sql and "?" not in sql
    assert saved[0] == sid and saved[-1] == token_hash and token not in saved
    assert token_hash != sid
    db.lock_owner.assert_called_once()
    db.commit.assert_called_once()

    stored = dict(
        session_id=sid,
        owner_uuid=lookup_login["owner_uuid"],
        principal_id="principal",
        user_id=1,
        credential_id="credential",
        display_name="Test User",
        kind="simulated_user",
        protocol="v2",
        created_at=now.isoformat(),
        credential_expires_at=data["credential_expires_at"],
        revoked=0,
        credential_revoked=0,
        principal_status="active",
        user_status="active",
    )
    lookup = Mock(side_effect=lambda name, digest: stored if digest == token_hash else None)
    monkeypatch.setattr(pg02, "lookup", lookup)
    monkeypatch.setattr(
        dialogue.DialogueStore,
        "create",
        lambda _, p, session: {
            "owner": p.user_id,
            "context": pg02.current_context().session_id,
            "session": session,
        },
    )

    # Simulate a request landing on a worker that did not serve the login.
    sessions.sessions.pop(sid)
    auth_headers = {"Authorization": f"Bearer {token}"}
    post = lambda **kwargs: client.post("/api/me/dialogues", **kwargs)
    assert post(params={"session_id": sid, "access_token": token}).status_code == 401
    assert post(headers={"Authorization": f"Bearer {sid}"}).status_code == 401
    assert post(headers={"Authorization": token}).status_code == 401
    response = post(headers=auth_headers, params={"session_id": "another-user"})
    assert response.status_code == 200
    assert response.json()["id"] == {"owner": 1, "context": sid, "session": sid}
    lookup.assert_called_with("lookup_session", token_hash)
    assert sessions.sessions[sid].principal_id == "principal"
    paths = app.openapi()["paths"]
    for path in (
        "/api/me/dialogues",
        "/api/me/tasks",
        "/api/me/state",
        "/api/me/message-quota",
        "/api/auth/logout",
    ):
        assert all(
            p["name"] != "session_id"
            for entry in paths[path].values()
            for p in entry.get("parameters", [])
        )

    def revoke(session_id):
        assert session_id == sid == pg02.current_context().session_id
        stored["revoked"] = 1

    monkeypatch.setattr(identity, "revoke_session", revoke)
    assert client.post("/api/auth/logout", headers=auth_headers).json()["revoked"]
    assert sid not in sessions.sessions
    assert post(headers=auth_headers).status_code == 401


def test_risk_clues_without_seat_credentials(monkeypatch):
    from assistance import risk
    from dialogue.tools import descriptions
    from security.support import recent_risk_context

    monkeypatch.delenv("BA_SUPPORT_CREDENTIAL_FILE", raising=False)
    monkeypatch.delenv("BA_ENABLE_ASSISTANCE", raising=False)
    recent = Mock(return_value=[{"source_turn": "turn", "clues": []}])
    monkeypatch.setattr(risk, "recent_context", recent)
    assert "report_risk_clues" in descriptions()
    assert recent_risk_context("session") == [{"source_turn": "turn", "clues": []}]
    recent.assert_called_once_with("session")


@pytest.mark.parametrize(("configured", "expected"), [(None, 1), ("3", 3)])
def test_uvicorn_worker_configuration(configured, expected, monkeypatch, tmp_path):
    import uvicorn
    from tools import server_entry

    if configured is None:
        monkeypatch.delenv("UVICORN_WORKERS", raising=False)
    else:
        monkeypatch.setenv("UVICORN_WORKERS", configured)
    monkeypatch.delenv("_BA_SERVER_COMPONENT", raising=False)
    monkeypatch.delenv("_BA_SERVER_CONFIG", raising=False)
    run = Mock()
    build = Mock(return_value=object())
    config = {"sms_origin": "https://example.invalid"}
    config_path = tmp_path / "sms.json"
    load = Mock(return_value=config)
    monkeypatch.setattr(uvicorn, "run", run)
    monkeypatch.setattr(server_entry, "component_app", build)
    monkeypatch.setattr(server_entry, "load_service", load)

    server_entry.start(config, "sms", config_path=config_path)
    (target,) = run.call_args.args
    assert run.call_args.kwargs["workers"] == expected
    assert run.call_args.kwargs["factory"] == (expected > 1)
    if expected > 1:
        assert target == "tools.server_entry:create_worker_app"
        build.assert_not_called()
        assert server_entry.create_worker_app() is build.return_value
        load.assert_called_once_with(str(config_path), "sms")
    else:
        assert target is build.return_value
        load.assert_not_called()
    build.assert_called_once_with(config, "sms")


def test_database_lifespan_opens_and_closes_pool(monkeypatch):
    from api import app as module

    monkeypatch.setenv("BA_ENV", "prod")
    initialize = Mock()
    close = Mock()
    monkeypatch.setattr(module, "initialize_database", initialize)
    monkeypatch.setattr(module, "close_store", close)
    initialize.assert_not_called()
    with TestClient(module.app) as client:
        initialize.assert_called_once_with()
        close.assert_not_called()
        assert client.get("/api/health").status_code == 200
    close.assert_called_once_with()
