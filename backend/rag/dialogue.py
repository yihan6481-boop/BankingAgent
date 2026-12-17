"""Dialogue tool adapter for the Demo Bank Knowledge Base V2."""

from typing import Literal

from pydantic import Field

from contracts import StrictModel
from dialogue.projection import bounded_result
from foundation.contracts import feedback
from storage.config import pg02_enabled

from . import service

Category = Literal[
    "transfer",
    "wealth",
    "card",
    "subscription",
    "bills",
    "payment",
    "security",
    "anti_fraud",
    "faq",
]
Scope = Literal["all", "public", "private"]

MAX_DIALOGUE_PARENT_SNIPPET = 450


class KBSearchArgs(StrictModel):
    query: str = Field(
        min_length=1,
        max_length=200,
        description="自然语言检索问题（连续短句，勿空格拆词，如：招钱宝赎回几天到账）。",
    )
    category: Category | None = Field(
        None,
        description="可选分类：transfer/wealth/card/subscription/bills/payment/security/anti_fraud/faq。",
    )
    top_k: int = Field(4, ge=1, le=6, strict=True, description="返回条款数量（1-6）。")
    scope: Scope = Field(
        "all",
        description="检索范围：all（公开+私有）、public（公开）或 private（本人私有文档）。",
    )


DESCRIPTIONS = {
    "kb_search": (
        KBSearchArgs,
        "只读检索演示银行公开知识库与本人私有参考文档（转账限额与认证、理财产品说明书、账户分类、跨行/跨境、退款预授权、防骗、业务边界及私有合同备忘）。不查实时账本、不授予交易权限。",
    )
}


def _recent_dialogue_history() -> list[dict] | None:
    if not pg02_enabled():
        return None
    try:
        from dialogue.links import binding
        from dialogue.store import transaction

        scope = binding.get()
        if not scope:
            return None
        cid, tid, _ = scope
        with transaction() as conn:
            rows = conn.execute(
                """
                SELECT id, user_text, answer, status
                  FROM pg02.dialogue_turns
                 WHERE dialogue_id = %s AND id <> %s AND status = 'completed'
                 ORDER BY number DESC
                 LIMIT 3
                """,
                (cid, tid),
            ).fetchall()
        return list(reversed([dict(r) for r in rows])) if rows else None
    except Exception:
        return None


def execute(values: dict) -> dict:
    parsed = KBSearchArgs.model_validate(values)
    history = _recent_dialogue_history()
    data = service.search(
        parsed.query,
        category=parsed.category,
        top_k=parsed.top_k,
        scope=parsed.scope,
        history=history,
    )
    for hit in data.get("hits") or ():
        parent_snip = hit.get("parent_snippet")
        if isinstance(parent_snip, str) and len(parent_snip) > MAX_DIALOGUE_PARENT_SNIPPET:
            hit["parent_snippet"] = parent_snip[:MAX_DIALOGUE_PARENT_SNIPPET]
    return bounded_result(feedback(data=data))
