"""Apply pending migrations, sync the 21-doc KB, and optionally seed demo private contracts."""

import argparse
import os
from pathlib import Path
import sys

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "backend"))
sys.path.insert(0, str(ROOT / "tools"))

from rag.private_kb import ingest_user_document, list_user_documents
from rag.service import sync_to_postgres
from storage.config import PostgresConfig
from storage.migrations import migrate
from storage.pg02 import close_store
from storage.postgres import connect

SEED_KB_LOCK = 1346842675

_SAFE_ENV_KEYS = frozenset(
    {
        "BA_ENABLE_RAG",
        "BA_STORAGE_BACKEND",
        "EMBEDDING_PROVIDER",
        "EMBEDDING_BASE_URL",
        "EMBEDDING_MODEL",
        "EMBEDDING_MODEL_DIR",
        "RAG_RERANKER",
        "RAG_RERANK_MODEL",
        "RAG_RERANK_BASE_URL",
        "RAG_REWRITE_PROVIDER",
        "RAG_REWRITE_MODEL",
        "RAG_MIN_VECTOR_COSINE",
    }
)

PRIVATE_DEMO_CONTRACTS: dict[str, dict[str, str]] = {
    "demo1": {
        "title": "深圳宝安西乡房屋租赁补充协议",
        "filename": "shenzhen_baoxiang_lease_agreement.md",
        "category": "bills",
        "version": "1.0",
        "body": """## 租约主体与房屋信息
- 承租方：林悦（Demo Tenant 1）
- 出租方（房东）：赵丽
- 租赁房屋地址：深圳市宝安区西乡街道合租房

## 租金、押金与支付日期约定
- 月租金标准：人民币 2,400.00 元/月，承租方须于每月 5 日前通过本人借记卡向房东赵丽指定收款账户转账支付当月房租。
- 租赁押金：人民币 2,400.00 元（已于 2026 年 7 月支付给房东赵丽，退租验收无损坏后原路退回）。
- 费用边界：水电燃气与物业分摊费用按实际月度账单另行结算，房租转账仍须在独立安全界面由本人确认。
""",
    },
    "demo3": {
        "title": "家庭房贷车贷备忘及家庭账户专用合同",
        "filename": "family_mortgage_car_loan_memo.md",
        "category": "transfer",
        "version": "1.0",
        "body": """## 家庭专用还款账户约定
- 账户持有人：周浩（Demo Tenant 3）
- 专用还款卡保留余额规则：招商银行借记卡（尾号 4820）与建设银行借记卡（尾号 6158）作为家庭房贷车贷专项还款账户，每月还款窗口前每张核心还款卡至少保留人民币 15,000.00 元安全备付余额，不得随意全额转出或挪作高风险投资。

## 固定还款日与月度金额备忘
- 住房按揭贷款（房贷）：每月 15 日为固定扣款日，月供金额人民币 9,800.00 元。
- 家用车分期贷款（车贷）：每月 20 日为固定扣款日，月供金额人民币 2,600.00 元。
- 核对要求：每月初核对建行 6158 与招行 4820 可用余额，确保覆盖当月房贷及车贷总额 12,400.00 元以上。
""",
    },
    "demo_alice": {
        "title": "Demo Alice 专属私人财富顾问补充协议",
        "filename": "demo_alice_private_wealth_addendum.md",
        "category": "wealth",
        "version": "1.0",
        "body": """## 专属协议编号与签约主体
- 专属协议编码：ALICE-PRIV-2026-01
- 签约客户：Demo Alice

## 高净值流动备用金约定条款
- 流动备用金底线：客户名下活期及高流动性现金管理仓位须持续保留不低于人民币 100,000.00 元的高净值流动备用金，以保障突发家庭支出与短期调拨需求。
- 资产配置约束：超出备用金底线的闲置资金，方可分批配置 R1–R2 稳健型理财产品，并严格履行风险适当性校验与红灯强认证确认。
""",
    },
    "demo_bob": {
        "title": "Demo Bob 个人分期付款与隐私备忘协议",
        "filename": "demo_bob_installment_privacy_memo.md",
        "category": "payment",
        "version": "1.0",
        "body": """## 专属协议编号与签约主体
- 专属协议编码：BOB-PRIV-2026-02
- 签约客户：Demo Bob

## 约定分期还款日与特定商户对账条款
- 分期还款日：个人消费分期每月 18 日为固定对账与还款日，须提前 3 个工作日核对账单分期明细。
- 特定商户对账条款：向特定合作商户支付货款或服务尾款前，必须核对原始单据编号、商户收款全称及防篡改复核摘要，严禁通过未登记收款人渠道免确认划款。
""",
    },
}


def load_non_secret_env(env_path: Path | None = None) -> None:
    target = env_path or (ROOT / ".env")
    if not target.is_file():
        return
    for raw_line in target.read_text(encoding="utf-8-sig").splitlines():
        line = raw_line.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        key, value = line.split("=", 1)
        key = key.strip()
        if key not in _SAFE_ENV_KEYS:
            continue
        cleaned = value.strip().strip('"').strip("'")
        os.environ.setdefault(key, cleaned)


def seed_kb(migration: PostgresConfig) -> dict:
    migrate(migration, apply=True)
    with connect(migration) as db:
        db.execute("SELECT pg_advisory_lock(%s)", (SEED_KB_LOCK,))
        with db.transaction():
            return sync_to_postgres(db)


def seed_private_demo_contracts(database: str) -> dict[str, int]:
    from final_pg import local_config

    runtime_cfg = local_config(database=database, role="runtime")
    os.environ["BA_PG_DSN"] = runtime_cfg.dsn
    os.environ["BA_STORAGE_BACKEND"] = "postgres"
    close_store()

    usernames = list(PRIVATE_DEMO_CONTRACTS.keys())
    with connect(local_config(database=database, role="migration")) as db:
        rows = db.execute(
            "SELECT username, owner_uuid FROM pg02.credentials WHERE username = ANY(%s)",
            (usernames,),
        ).fetchall()
    owners = {r["username"]: r["owner_uuid"] for r in rows}

    inserted = 0
    skipped = 0
    missing: list[str] = []
    for username, spec in PRIVATE_DEMO_CONTRACTS.items():
        owner_uuid = owners.get(username)
        if owner_uuid is None:
            missing.append(username)
            continue
        existing = list_user_documents(owner_uuid)
        if any(doc["title"] == spec["title"] for doc in existing):
            skipped += 1
            continue
        ingest_user_document(
            owner_uuid,
            filename=spec["filename"],
            data=spec["body"].encode("utf-8"),
            title=spec["title"],
            category=spec["category"],
            version=spec["version"],
        )
        inserted += 1

    close_store()
    return {"inserted": inserted, "skipped": skipped, "missing": len(missing)}


def _migration_config(database: str) -> PostgresConfig:
    if os.getenv("BA_PG_MIGRATION_DSN"):
        return PostgresConfig.from_env(migration=True)
    from final_pg import local_config

    return local_config(database=database, role="migration")


def main() -> None:
    load_non_secret_env()
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--database", default="banking_agent_demo")
    parser.add_argument(
        "--seed-private-demo",
        action="store_true",
        help="Idempotently seed private mock contracts for demo1, demo3, demo_alice, and demo_bob.",
    )
    args = parser.parse_args()
    migration = _migration_config(args.database)
    stats = seed_kb(migration)
    print(
        f"Knowledge base synced: documents={stats['documents']} "
        f"chunks={stats['chunks']} embedded={stats['embedded_chunks']} "
        f"model={stats.get('embedding_model')}"
    )
    if args.seed_private_demo:
        priv = seed_private_demo_contracts(args.database)
        print(
            f"Private demo contracts seeded: inserted={priv['inserted']} "
            f"skipped={priv['skipped']} missing_users={priv['missing']}"
        )


if __name__ == "__main__":
    main()
