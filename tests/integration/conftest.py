"""PG17 fixtures. The configured DSN is used to create disposable databases."""

from contextlib import contextmanager
import os
import secrets
from types import SimpleNamespace
from uuid import uuid4

import psycopg
from psycopg import sql
from psycopg.conninfo import conninfo_to_dict, make_conninfo
import pytest
from fastapi.testclient import TestClient

from storage.config import PostgresConfig
from storage.postgres import connect
from tools.seed_demo import PASSWORD, provision_database, seed_demo


@pytest.fixture(scope="session")
def server_dsn():
    selected = next(
        (
            os.environ[key]
            for key in ("TEST_DATABASE_URL", "DATABASE_URL", "BA_PG_DSN")
            if os.getenv(key)
        ),
        None,
    )
    if selected is None:
        pytest.skip("Set TEST_DATABASE_URL, DATABASE_URL or BA_PG_DSN for live PG17 tests")
    return os.getenv("BA_TEST_ADMIN_DSN") or selected


def _role_config(admin, database, role, configured, passwords):
    if configured:
        return PostgresConfig(make_conninfo(configured, dbname=database))
    return PostgresConfig(
        make_conninfo(admin, dbname=database, user=role, password=passwords[role])
    )


@pytest.fixture(scope="session")
def role_passwords(server_dsn):
    with psycopg.connect(server_dsn, connect_timeout=5) as admin:
        assert admin.info.server_version // 10000 == 17, "Integration tests require PostgreSQL 17"
        roles = admin.execute(
            "SELECT rolname FROM pg_roles WHERE rolname IN ('banking_migrator','banking_runtime')"
        ).fetchall()
        existing = {row[0] for row in roles}
    return {
        role: "" if role in existing else secrets.token_urlsafe(24)
        for role in ("banking_migrator", "banking_runtime")
    }


@pytest.fixture
def pg(server_dsn, role_passwords, monkeypatch, tmp_path):
    from security.service import reset_security_services
    from storage.pg02 import close_store

    name = "banking_it_" + uuid4().hex
    ident = sql.Identifier(name)
    migration = _role_config(
        server_dsn, name, "banking_migrator", os.getenv("BA_PG_MIGRATION_DSN"), role_passwords
    )
    runtime_dsn = os.getenv("BA_PG_DSN")
    if runtime_dsn is None:
        selected = os.getenv("TEST_DATABASE_URL") or os.getenv("DATABASE_URL")
        if selected and conninfo_to_dict(selected).get("user") == "banking_runtime":
            runtime_dsn = selected
    runtime = _role_config(server_dsn, name, "banking_runtime", runtime_dsn, role_passwords)
    admin = PostgresConfig(make_conninfo(server_dsn, dbname=name))
    env = dict(
        BA_ENV="dev",
        BA_STORAGE_BACKEND="postgres",
        BA_PG_DSN=runtime.dsn,
        BA091_AUTH_MODE="secure",
        BA091_TOTP_MASTER_KEY_FILE=str(tmp_path / "totp.key"),
        BA_PAYMENT_AUTH_ENABLED="1",
        BA_PAYMENT_AUTH_KEY_FILE=str(tmp_path / "payment.key"),
        BA_SMS_PROVIDER="mock",
        BA_DEPLOYMENT_MODE="demo",
        BA_MOBILE_STATE_DIR=str(tmp_path),
        BA_DEMO_SMS_DIR=str(tmp_path / "sms"),
        LLM_PROVIDER="mock",
    )
    for key, value in env.items():
        monkeypatch.setenv(key, value)
    for key in (
        "BA_LLM_DISABLED",
        "BA091_LLM_ACCESS",
        "BA_ENABLE_RECALL",
        "BA_SUPPORT_CREDENTIAL_FILE",
    ):
        monkeypatch.delenv(key, raising=False)

    with psycopg.connect(server_dsn, autocommit=True, connect_timeout=5) as control:
        control.execute(sql.SQL("CREATE DATABASE {} TEMPLATE template0").format(ident))
        try:
            close_store()
            reset_security_services()
            provision_database(admin, migration, runtime)
            seed_demo(migration, runtime)
            yield SimpleNamespace(admin=admin, migration=migration, runtime=runtime)
        finally:
            close_store()
            reset_security_services()
            control.execute(sql.SQL("DROP DATABASE {} WITH (FORCE)").format(ident))


@pytest.fixture
def owner_connection(pg):
    @contextmanager
    def scoped(tenant):
        with connect(pg.runtime) as db, db.transaction():
            db.execute(
                "SELECT set_config('banking.owner_id', %s, true)", (str(tenant.key("owner")),)
            )
            yield db

    return scoped


@pytest.fixture
def api(pg):
    from api.app import app

    with TestClient(app) as client:
        yield client


def checked(response, status=200):
    assert response.status_code == status, response.text
    return response.json()


def login(client, tenant):
    logged_in = checked(
        client.post("/api/auth/login", json={"username": tenant.username, "password": PASSWORD})
    )
    return logged_in, {"Authorization": "Bearer " + logged_in["access_token"]}


def verify_payment(client, headers, task, tenant):
    challenge = task["challenge"]
    assert challenge["method"] == "payment"
    path = f"/api/me/mobile/challenges/{challenge['challenge_id']}"
    binding = dict(
        task_id=task["task"]["task"]["task_id"],
        revision=task["task"]["revision"],
        preview_id=task["preview"]["preview_id"],
    )
    state = checked(client.post(f"{path}/state", headers=headers, json=binding))
    assert not state["sms_required"], "These seeded operations only use PIN and gesture proofs"
    proof = checked(
        client.post(
            f"{path}/proof",
            headers=headers,
            json=dict(binding, stage="payment", value=tenant.payment_pin),
        )
    )
    if state["gesture_required"]:
        assert not proof["verified"]
        proof = checked(
            client.post(
                f"{path}/proof",
                headers=headers,
                json=dict(binding, stage="gesture", value=tenant.gesture),
            )
        )
    assert proof["verified"]
