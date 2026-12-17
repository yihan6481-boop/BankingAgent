"""Install the local Compose demo with python -m tools.seed_demo."""

from dataclasses import dataclass
from datetime import datetime, timedelta
from hashlib import sha256
import json
import os
from pathlib import Path
import secrets
import sys
from uuid import NAMESPACE_URL, uuid5
from zoneinfo import ZoneInfo

from cryptography.fernet import Fernet
from psycopg import sql
from psycopg.conninfo import conninfo_to_dict
from psycopg.types.json import Jsonb

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "backend"))

from rag.service import sync_to_postgres
from security.identity import hash_password
from security.payment_auth import verifier
from storage.config import PostgresConfig
from storage.migrations import migrate
from storage.postgres import assert_runtime_role, connect


DATASET = "compose-demo-v1"
SEED_LOCK = 1346842674
PASSWORD = "Demo#2026"
PRODUCT_ID = 901


@dataclass(frozen=True)
class Tenant:
    number: int
    name: str
    balance: int
    contact: str
    totp_secret: str
    payment_pin: str
    gesture: str

    @property
    def username(self):
        return "demo_" + self.name.lower()

    def key(self, kind):
        return uuid5(NAMESPACE_URL, f"banking-agent/{DATASET}/{self.username}/{kind}")

    @property
    def phone(self):
        return f"19900000{self.number:03d}"


TENANTS = (
    Tenant(901, "Alice", 860_000, "Lin", "JBSWY3DPEHPK3PXPJBSWY3DPEHPK3PXP", "661901", "1258"),
    Tenant(902, "Bob", 510_000, "Chen", "KRSXG5DSNFXGO2LUKRSXG5DSNFXGO2LU", "661902", "1478"),
    Tenant(903, "Charlie", 1_270_000, "Wang", "MZXW6YTBOJRGC43FMZXW6YTBOJRGC43F", "661903", "1236"),
)


def provision_database(admin, migration, runtime):
    """Grant access to a dedicated demo database and create absent roles."""
    with connect(admin) as db, db.transaction():
        db.execute("SELECT pg_advisory_xact_lock(%s)", (SEED_LOCK,))
        for role, config in (("banking_migrator", migration), ("banking_runtime", runtime)):
            if not db.execute("SELECT 1 FROM pg_roles WHERE rolname=%s", (role,)).fetchone():
                password = conninfo_to_dict(config.dsn).get("password")
                db.execute(
                    sql.SQL("CREATE ROLE {} LOGIN NOINHERIT PASSWORD {}").format(
                        sql.Identifier(role), sql.Literal(password)
                    )
                )
        database = sql.Identifier(db.info.dbname)
        db.execute(sql.SQL("REVOKE ALL ON DATABASE {} FROM PUBLIC").format(database))
        db.execute(
            sql.SQL("GRANT CONNECT, CREATE ON DATABASE {} TO banking_migrator").format(database)
        )
        db.execute(sql.SQL("GRANT CONNECT ON DATABASE {} TO banking_runtime").format(database))
        db.execute("REVOKE ALL ON SCHEMA public FROM PUBLIC")


def initialize_demo_keys():
    """Preserve encryption keys over restarts and keep the SMS spool external."""
    spool = Path(os.environ["BA_DEMO_SMS_DIR"])
    for path, value in (
        (Path(os.environ["BA091_TOTP_MASTER_KEY_FILE"]), Fernet.generate_key()),
        (Path(os.environ["BA_PAYMENT_AUTH_KEY_FILE"]), secrets.token_hex(32).encode()),
        (spool / "spool.key", Fernet.generate_key()),
    ):
        path.parent.mkdir(parents=True, exist_ok=True)
        if not path.exists():
            temp = path.with_name(f".{path.name}.{secrets.token_hex(8)}")
            try:
                with os.fdopen(
                    os.open(temp, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600), "wb"
                ) as f:
                    f.write(value)
                try:
                    os.link(temp, path)
                except FileExistsError:
                    pass
            finally:
                temp.unlink(missing_ok=True)
    return Fernet(Path(os.environ["BA091_TOTP_MASTER_KEY_FILE"]).read_bytes().strip())


def _seed_tenant(db, tenant, stamp, cipher):
    n = tenant.number
    owner = tenant.key("owner")
    principal = str(tenant.key("principal"))
    salt, hashed, algorithm, rounds = hash_password(PASSWORD, 210_000)
    db.execute(
        "INSERT INTO core.users(id,public_id,display_name) VALUES (%s,%s,%s)",
        (owner, n, tenant.name),
    )
    db.execute(
        """INSERT INTO pg02.principals
           (principal_id,user_id,kind,display_name,status,created_at,owner_uuid)
           VALUES (%s,%s,'simulated_user',%s,'active',%s,%s)""",
        (principal, n, tenant.name, stamp, owner),
    )
    db.execute(
        """INSERT INTO pg02.credentials
           (credential_id,principal_id,username,password_salt,password_hash,hash_algorithm,
            hash_iterations,created_at,owner_uuid) VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s)""",
        (
            str(tenant.key("credential")),
            principal,
            tenant.username,
            salt,
            hashed,
            algorithm,
            rounds,
            stamp,
            owner,
        ),
    )
    account = tenant.key("account")
    db.execute(
        "INSERT INTO core.accounts(id,public_id,owner_id,posted_minor) VALUES (%s,%s,%s,%s)",
        (account, n, owner, tenant.balance),
    )
    db.execute(
        """INSERT INTO core.cards
           (id,public_id,owner_id,account_id,masked_number,daily_limit_minor,per_tx_limit_minor,bank_name)
           VALUES (%s,%s,%s,%s,%s,1500000,1000000,'Demo Bank')""",
        (tenant.key("card"), n, owner, account, f"**** {n:04d}"),
    )
    db.execute(
        """INSERT INTO pg02.recipients
           (recipient_id,name,bank_name,account_number,status,trusted,created_at,owner_uuid,owner_id,id)
           VALUES (%s,%s,'Demo Bank',%s,'active',1,%s,%s,%s,%s)""",
        (n, tenant.contact, f"990000000000{n:04d}", stamp, owner, n, tenant.key("recipient")),
    )
    db.execute(
        """INSERT INTO pg02.subscriptions
           (subscription_id,owner_id,name,amount_cents,cycle,next_charge_date,card_id,status,
            source_key,source_version,owner_uuid)
           VALUES (%s,%s,%s,%s,'monthly',%s,%s,'active','mobile-plan',%s,%s)""",
        (
            n,
            n,
            f"{tenant.name}'s mobile plan",
            n + 1000,
            (stamp.date() + timedelta(days=15)).isoformat(),
            n,
            DATASET,
            owner,
        ),
    )
    db.execute(
        "INSERT INTO pg02.user_risk_profiles(user_id,risk_level,updated_at,owner_uuid) VALUES (%s,'R2',%s,%s)",
        (n, stamp, owner),
    )
    db.execute(
        """INSERT INTO pg02.wealth_holdings
           (user_id,product_id,card_id,principal_cents,status,purchased_at,updated_at,owner_uuid)
           VALUES (%s,%s,%s,%s,'active',%s,%s,%s)""",
        (n, PRODUCT_ID, n, n * 100, stamp, stamp, owner),
    )
    db.execute(
        """INSERT INTO pg02.memory_messages
           (id,owner_id,conversation_id,sequence,role,content,created_at,updated_at,status,owner_uuid)
           VALUES (%s,%s,%s,1,'user',%s,%s,%s,'active',%s)""",
        (
            str(tenant.key("message")),
            n,
            str(tenant.key("conversation")),
            f"{tenant.name}'s demo budget",
            stamp,
            stamp,
            owner,
        ),
    )
    secret = cipher.encrypt(
        json.dumps(dict(user_id=n, principal_id=principal, secret=tenant.totp_secret)).encode()
    ).decode()
    db.execute(
        """INSERT INTO pg02.authenticator_factors
           (user_id,principal_id,encrypted_secret,confirmed,last_used_step,enrollment_session,
            enrollment_expires_at,created_at,owner_uuid)
           VALUES (%s,%s,%s,1,-1,'demo-seed',%s,%s,%s)""",
        (n, principal, secret, stamp, stamp, owner),
    )


def _seed_history(db, tenant, stamp):
    n, owner = tenant.number, tenant.key("owner")
    events = (
        ("income", "income", "Salary", "Payroll", n * 150),
        ("purchase", "expense", "Groceries", f"{tenant.name}'s market", n * 3),
        ("purchase", "expense", "Transport", "Metro", n),
    )
    for i, (kind, direction, category, merchant, amount) in enumerate(events):
        event_at = stamp - timedelta(days=8 - i)
        day = event_at.date().isoformat()
        key = f"{DATASET}:{tenant.username}:{i}"
        db.execute(
            """INSERT INTO pg02.demo_events
               (event_key,dataset_key,owner_uuid,card_id,event_kind,amount_cents,business_date,
                source_version,detail) VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s)""",
            (key, DATASET, owner, n, kind, amount, day, DATASET, Jsonb({"merchant": merchant})),
        )
        row = db.execute(
            """INSERT INTO pg02.transactions
               (card_id,date,merchant,category,amount_cents,direction,owner_uuid,owner_id,
                transaction_type,classification_source,external_source_id)
               VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s,'demo_seed_v1',%s) RETURNING transaction_id""",
            (n, day, merchant, category, amount, direction, owner, n, kind, key),
        ).fetchone()
        tx_id = row["transaction_id"]
        db.execute("UPDATE pg02.demo_events SET transaction_id=%s WHERE event_key=%s", (tx_id, key))
        db.execute(
            """INSERT INTO pg02.transaction_times(owner_uuid,transaction_id,event_at,time_source)
               VALUES (%s,%s,%s,'demo_rule_v2')""",
            (owner, tx_id, event_at),
        )


def _seed_mobile(db, tenant):
    owner = tenant.key("owner")
    db.execute("SELECT set_config('banking.owner_id', %s, true)", (str(owner),))
    db.execute(
        """INSERT INTO payments.contacts(contact_id,recipient_id,display_name,phone,phone_bound_at)
           VALUES (%s,%s,%s,%s,now()) ON CONFLICT (owner_uuid,recipient_id) DO NOTHING""",
        (
            "ct_" + tenant.key("contact").hex,
            tenant.number,
            tenant.contact,
            f"+8619800000{tenant.number}",
        ),
    )
    if db.execute(
        "SELECT 1 FROM mobile_security.credentials WHERE owner_uuid=%s", (owner,)
    ).fetchone():
        return
    pin_salt, gesture_salt = secrets.token_hex(16), secrets.token_hex(16)
    db.execute(
        """INSERT INTO mobile_security.credentials
           (phone,phone_verified,payment_salt,payment_hash,gesture_salt,gesture_hash)
           VALUES (%s,true,%s,%s,%s,%s) ON CONFLICT (owner_uuid) DO NOTHING""",
        (
            tenant.phone,
            pin_salt,
            verifier(tenant.payment_pin, pin_salt, "payment"),
            gesture_salt,
            verifier(tenant.gesture, gesture_salt, "gesture"),
        ),
    )


def seed_demo(migration, runtime):
    """Apply migrations and seed each phase once without resetting user activity."""
    migrate(migration, apply=True)
    with connect(migration) as db:
        db.execute("SELECT pg_advisory_lock(%s)", (SEED_LOCK,))
        cipher = initialize_demo_keys()
        stamp = datetime.now(ZoneInfo("Asia/Shanghai")).replace(microsecond=0)
        with db.transaction():
            marker = db.execute(
                """INSERT INTO ops.demo_datasets(dataset_key,content_hash,generator_version,manifest)
                   VALUES (%s,%s,%s,%s) ON CONFLICT DO NOTHING RETURNING dataset_key""",
                (
                    DATASET,
                    sha256(DATASET.encode()).hexdigest(),
                    DATASET,
                    Jsonb({"tenants": [t.username for t in TENANTS]}),
                ),
            ).fetchone()
            if marker:
                db.execute(
                    """INSERT INTO pg02.wealth_products
                       (product_id,name,risk_level,min_purchase_cents,status,reference_annual_rate_bps,duration_days)
                       VALUES (%s,'Demo Savings Portfolio','R1',100,'active',180,30)""",
                    (PRODUCT_ID,),
                )
                for tenant in TENANTS:
                    _seed_tenant(db, tenant, stamp, cipher)
                    _seed_history(db, tenant, stamp)
            sync_to_postgres(db)
        # These tables FORCE RLS even for their owner. Use the actual scoped role.
        with connect(runtime) as mobile, mobile.transaction():
            assert_runtime_role(mobile)
            for tenant in TENANTS:
                _seed_mobile(mobile, tenant)


def main():
    migration = PostgresConfig.from_env(migration=True)
    runtime = PostgresConfig.from_env()
    if admin := os.getenv("BA_DEMO_ADMIN_DSN"):
        provision_database(PostgresConfig(admin), migration, runtime)
    seed_demo(migration, runtime)
    print("Demo accounts ready: " + ", ".join(tenant.username for tenant in TENANTS))


if __name__ == "__main__":
    main()
