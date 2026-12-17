"""Provision and seed the isolated PostgreSQL 17 database `banking_agent_full`.

Idempotent setup:
1. Creates `banking_agent_full` (if missing) with `TEMPLATE template0` and grants
   strictly scoped privileges to `banking_migrator` and `banking_runtime`.
2. Applies migrations `0001`..`0033` via `storage.migrations.migrate`.
3. Seeds 5 Shenzhen demo users (`demo1`..`demo5`), 999 transactions, and 5 Chinese
   wealth products (`1`..`5`) via `final_pg_demo.seed`.
4. Seeds `demo_alice`, `demo_bob`, `demo_charlie` and wealth product `901` via
   `tools.seed_demo.seed_demo` using external app-data key paths.
5. Supplements `mobile_security.credentials` and `payments.contacts` for `demo1`..`demo5`
   under `banking_runtime` with `core.require_owner()` RLS context.

Never modifies or touches `banking_demo`.
"""

from __future__ import annotations

import argparse
import os
from pathlib import Path
import secrets
import sys
from uuid import NAMESPACE_URL, uuid5

from psycopg import sql

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "backend"))
sys.path.insert(0, str(ROOT / "tools"))

from final_pg import local_config  # noqa: E402
import final_pg_demo  # noqa: E402
from security.payment_auth import verifier  # noqa: E402
from storage.config import PostgresConfig  # noqa: E402
from storage.migrations import migrate  # noqa: E402
from storage.postgres import assert_runtime_role, connect  # noqa: E402
import seed_demo as compose_seed  # noqa: E402

TARGET_DB = "banking_agent_full"
DEMO_PASSWORD = "Demo#2026"
PROVISION_LOCK = 1346842679


def _ensure_external_demo_env() -> None:
    base = Path(os.environ.get("LOCALAPPDATA") or (Path.home() / ".banking-agent"))
    sec_dir = (base / "BankingAgent" / "local-security").resolve()
    if sec_dir.is_relative_to(ROOT):
        sec_dir = (Path.home() / ".banking-agent" / "local-security").resolve()
    sec_dir.mkdir(parents=True, exist_ok=True)
    sms_dir = sec_dir / "sms"
    sms_dir.mkdir(parents=True, exist_ok=True)

    os.environ.setdefault("BA_ENV", "dev")
    os.environ.setdefault("BA_DEPLOYMENT_MODE", "demo")
    os.environ.setdefault("BA_SMS_PROVIDER", "mock")
    os.environ.setdefault("BA_PAYMENT_AUTH_ENABLED", "1")
    os.environ.setdefault("BA091_TOTP_MASTER_KEY_FILE", str(sec_dir / "totp-master.key"))
    os.environ.setdefault("BA_PAYMENT_AUTH_KEY_FILE", str(sec_dir / "payment.key"))
    os.environ.setdefault("BA_MOBILE_STATE_DIR", str(sec_dir))
    os.environ.setdefault("BA_DEMO_SMS_DIR", str(sms_dir))


def ensure_database(database: str = TARGET_DB) -> None:
    if database == "banking_demo":
        raise ValueError("Refusing to touch banking_demo")
    ident = sql.Identifier(database)
    with connect(local_config("postgres", "admin")) as admin:
        exists = admin.execute(
            "SELECT 1 FROM pg_database WHERE datname = %s", (database,)
        ).fetchone()
        if not exists:
            admin.execute(sql.SQL("CREATE DATABASE {} TEMPLATE template0").format(ident))
        admin.execute(sql.SQL("REVOKE ALL ON DATABASE {} FROM PUBLIC").format(ident))
        admin.execute(
            sql.SQL("GRANT CONNECT, CREATE ON DATABASE {} TO banking_migrator").format(ident)
        )
        admin.execute(sql.SQL("GRANT CONNECT ON DATABASE {} TO banking_runtime").format(ident))
    with connect(local_config(database, "admin")) as db_admin:
        db_admin.execute("REVOKE ALL ON SCHEMA public FROM PUBLIC")


def supplement_sz_mobile_and_contacts(
    migration_cfg: PostgresConfig,
    runtime_cfg: PostgresConfig,
) -> dict[str, int]:
    with connect(migration_cfg) as db:
        sz_users = db.execute(
            """
            SELECT u.id AS owner_uuid, u.public_id, c.username
              FROM core.users u
              JOIN pg02.credentials c ON c.owner_uuid = u.id
             WHERE c.username = ANY(%s)
             ORDER BY u.public_id
            """,
            (["demo1", "demo2", "demo3", "demo4", "demo5"],),
        ).fetchall()

    creds_inserted = 0
    contacts_inserted = 0
    with connect(runtime_cfg) as mobile, mobile.transaction():
        assert_runtime_role(mobile)
        for user in sz_users:
            owner_uuid = str(user["owner_uuid"])
            public_id = int(user["public_id"])
            mobile.execute("SELECT set_config('banking.owner_id', %s, true)", (owner_uuid,))

            has_cred = mobile.execute(
                "SELECT 1 FROM mobile_security.credentials WHERE owner_uuid = %s",
                (owner_uuid,),
            ).fetchone()
            if not has_cred:
                phone = f"19900000{public_id:03d}"
                payment_pin = f"66100{public_id}"
                gesture = "1258"
                pin_salt = secrets.token_hex(16)
                gesture_salt = secrets.token_hex(16)
                row = mobile.execute(
                    """
                    INSERT INTO mobile_security.credentials
                        (phone, phone_verified, payment_salt, payment_hash, gesture_salt, gesture_hash)
                    VALUES (%s, true, %s, %s, %s, %s)
                    ON CONFLICT (owner_uuid) DO NOTHING
                    RETURNING owner_uuid
                    """,
                    (
                        phone,
                        pin_salt,
                        verifier(payment_pin, pin_salt, "payment"),
                        gesture_salt,
                        verifier(gesture, gesture_salt, "gesture"),
                    ),
                ).fetchone()
                if row:
                    creds_inserted += 1

            recipients = mobile.execute(
                """
                SELECT recipient_id, name
                  FROM pg02.recipients
                 WHERE owner_uuid = %s
                 ORDER BY recipient_id
                """,
                (owner_uuid,),
            ).fetchall()
            for rec in recipients:
                recipient_id = int(rec["recipient_id"])
                contact_id = (
                    "ct_"
                    + uuid5(
                        NAMESPACE_URL,
                        f"banking-agent/sz-contact/{owner_uuid}/{recipient_id}",
                    ).hex
                )
                rec_phone = f"+861980000{recipient_id:04d}"
                row = mobile.execute(
                    """
                    INSERT INTO payments.contacts
                        (contact_id, recipient_id, display_name, phone, phone_bound_at)
                    VALUES (%s, %s, %s, %s, now())
                    ON CONFLICT (owner_uuid, recipient_id) DO NOTHING
                    RETURNING contact_id
                    """,
                    (contact_id, recipient_id, rec["name"], rec_phone),
                ).fetchone()
                if row:
                    contacts_inserted += 1

    return {
        "sz_users": len(sz_users),
        "credentials_inserted": creds_inserted,
        "contacts_inserted": contacts_inserted,
    }


def collect_verification(
    migration_cfg: PostgresConfig,
    runtime_cfg: PostgresConfig,
) -> dict[str, object]:
    with connect(migration_cfg) as db:
        latest_migration = db.execute(
            "SELECT version, name FROM ops.schema_migrations ORDER BY version DESC LIMIT 1"
        ).fetchone()
        user_rows = db.execute(
            """
            SELECT u.id AS owner_uuid, u.public_id, c.username
              FROM core.users u
              JOIN pg02.credentials c ON c.owner_uuid = u.id
             ORDER BY u.public_id
            """
        ).fetchall()
        usernames = [r["username"] for r in user_rows]
        tx_count = db.execute("SELECT count(*) AS n FROM pg02.transactions").fetchone()["n"]
        products = db.execute(
            "SELECT product_id, name, risk_level FROM pg02.wealth_products ORDER BY product_id"
        ).fetchall()
        rls_tables = db.execute(
            """
            SELECT count(*) AS n
              FROM pg_class c
              JOIN pg_namespace n ON n.oid = c.relnamespace
             WHERE c.relkind = 'r' AND c.relrowsecurity
            """
        ).fetchone()["n"]

    cred_count = 0
    contact_count = 0
    with connect(runtime_cfg) as mobile, mobile.transaction():
        assert_runtime_role(mobile)
        for u in user_rows:
            owner_uuid = str(u["owner_uuid"])
            mobile.execute("SELECT set_config('banking.owner_id', %s, true)", (owner_uuid,))
            cred_count += mobile.execute(
                "SELECT count(*) AS n FROM mobile_security.credentials WHERE owner_uuid = %s",
                (owner_uuid,),
            ).fetchone()["n"]
            contact_count += mobile.execute(
                "SELECT count(*) AS n FROM payments.contacts WHERE owner_uuid = %s",
                (owner_uuid,),
            ).fetchone()["n"]

    return {
        "latest_migration": dict(latest_migration) if latest_migration else None,
        "usernames": usernames,
        "transactions_count": int(tx_count),
        "wealth_products": [dict(p) for p in products],
        "mobile_credentials_count": int(cred_count),
        "payments_contacts_count": int(contact_count),
        "rls_tables": int(rls_tables),
    }


def provision_full_db(database: str = TARGET_DB) -> dict[str, object]:
    _ensure_external_demo_env()
    ensure_database(database)
    migration_cfg = local_config(database, "migration")
    runtime_cfg = local_config(database, "runtime")

    statuses = migrate(migration_cfg, apply=True)
    sz_result = final_pg_demo.seed(
        config=migration_cfg,
        password_for=lambda _: DEMO_PASSWORD,
    )
    compose_seed.seed_demo(migration_cfg, runtime_cfg)
    supplement_stats = supplement_sz_mobile_and_contacts(migration_cfg, runtime_cfg)
    summary = collect_verification(migration_cfg, runtime_cfg)
    return {
        "database": database,
        "migrations_applied": len([s for s in statuses if s.applied]),
        "sz_seed": sz_result,
        "supplement": supplement_stats,
        "verification": summary,
    }


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--database", default=TARGET_DB)
    args = parser.parse_args()
    result = provision_full_db(args.database)
    v = result["verification"]
    print(f"Database ready: {result['database']}")
    print(f"Latest migration: {v['latest_migration']}")
    print(f"Users ({len(v['usernames'])}): {', '.join(v['usernames'])}")
    print(f"Transactions: {v['transactions_count']}")
    print(f"Wealth products: {len(v['wealth_products'])}")
    print(f"Mobile credentials: {v['mobile_credentials_count']}")
    print(f"Payments contacts: {v['payments_contacts_count']}")
    print(f"RLS tables: {v['rls_tables']}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
