"""Recognize a linked transfer preview using the original owned preparation."""

import re

from lifecycle.store import TaskError
from .answer_contract import money
from .projection import project, safe_text


# A narrow fast path. compound clauses and continuation requests use the
# ordinary answer and intent review flow.
_SINGLE_TRANSFER = re.compile(
    r"(?:请|帮我)?(?:用(?:尾号\d{4}的卡|(?:卡号|付款卡)\s*\d+)\s*)?"
    r"给\s*[A-Za-z0-9\u3400-\u9fff_-]{1,20}\s*转(?:账)?\s*\d{1,10}(?:\.\d{1,2})?\s*(?:块钱|元)"
    r"(?:[，, ]*(?:先)?(?:帮我)?(?:生成|准备)(?:转账)?预览)?[。！!？?]?"
)


def completed_call(call):
    return (
        call.get("status") == "completed"
        and call.get("protocol_status") == "paired"
        and call.get("outcome") == "succeeded"
        and (call.get("result") or {}).get("status") == "completed"
    )


def prepared_call(text, calls):
    if (
        not _SINGLE_TRANSFER.fullmatch(text.strip())
        or not calls
        or not all(completed_call(call) for call in calls)
    ):
        return None
    names = [call["name"] for call in calls]
    if (
        names[-1] != "task_prepare"
        or names.count("task_prepare") != 1
        or names.count("transfer_create") > 1
        or set(names)
        - {
            "task_prepare",
            "transfer_create",
            "draft_read",
            "draft_validate",
            "context_snapshot",
            "cards_balance",
            "recipient_candidates",
        }
    ):
        return None
    target = calls[-1]["arguments"].get("reference")
    for call in calls[:-1]:
        if call["name"] in {"transfer_create", "draft_read", "draft_validate"}:
            draft = (call["result"].get("data") or {}).get("draft") or {}
            if draft.get("reference") != target:
                return None
    return calls[-1]


def _transfer_labels(calls, arguments):
    card_label = "已选付款卡"
    recipient_label = "已选收款人"
    for call in calls:
        data = call["result"].get("data") or {}
        if call["name"] == "cards_balance":
            for card in data.get("cards", []):
                if card.get("card_id") == arguments["from_card_id"]:
                    tail = (card.get("masked_card_number") or "").replace(" ", "")[-4:]
                    if len(tail) == 4 and tail.isdecimal():
                        card_label = f"尾号{tail}的付款卡"
        elif call["name"] in {"transfer_create", "draft_read", "draft_validate"}:
            recipient = data.get("resolved_recipient") or {}
            if recipient.get("recipient_id") == arguments["recipient_id"] and (
                name := recipient.get("name")
            ):
                recipient_label = f"“{name}”"
    return card_label, recipient_label


def verified_preview_answer(store, principal, sid, dialogue_id, call, now, *, supporting_calls):
    from execution.sessions import assert_owner, session_for, session_lock
    from foundation.drafts import GoalStore, public as public_draft
    from lifecycle.service import matches_preview, public as public_task
    from lifecycle.store import TaskStore, digest

    result = call["result"]
    data = result.get("data") or {}
    saved = data.get("draft") or {}
    prepared = data.get("prepared") or {}
    preview = prepared.get("preview") or {}
    reference = call["arguments"].get("reference")
    source_revision = call["arguments"].get("revision")
    task_id = (saved.get("fields") or {}).get("task_id")
    if (
        result.get("code") != "ok"
        or "task_prepared" not in result.get("effects", [])
        or result.get("context_association_status") == "unavailable"
        or not task_id
        or not preview
        or saved.get("reference") != reference
        or type(source_revision) is not int
        or saved.get("revision") != source_revision + 2
    ):
        return None

    try:
        with session_lock(sid):
            session = session_for(sid)
            assert_owner(session, principal)
            pending = session.pending_action
            binding = pending.lifecycle_binding if pending else None
            if (
                not binding
                or binding != session.lifecycle_binding
                or binding.task_id != task_id
                or session.lifecycle_id != task_id
                or pending.expires_at <= now
                or pending.tool_name != "transfer_money"
                or pending.tool_name != binding.action
                or pending.action_digest != binding.execution_digest
                or pending.execution_arguments.get("idempotency_key") != binding.business_key
                or preview.get("preview_id") != digest(binding.model_dump(mode="json"))
                or preview.get("step_id") != binding.step_id
                or preview.get("expires_at") != pending.model_dump(mode="json")["expires_at"]
            ):
                return None
            goal = GoalStore().load(principal, reference)
            original = goal["fields"].get("_preparation") or {}
            if (
                goal["kind"] != "transfer"
                or goal["status"] != "linked"
                or original != dict(task_id=task_id, source_revision=source_revision)
                or saved != project(public_draft(goal))
            ):
                return None
            record = TaskStore().load(task_id, principal)
            if (
                record.status not in {"active", "waiting"}
                or len(record.task.steps) != 1
                or record.task.steps[0].status != "waiting_confirmation"
                or record.operations[record.task.steps[0].step_id].state != "ready"
                or not matches_preview(record, binding)
                or prepared.get("task") != project(public_task(record))
            ):
                return None
            if not {reference, task_id} <= {
                link["reference"] for link in store.links(principal, dialogue_id)
            }:
                return None
            arguments = record.task.steps[0].arguments
            card, recipient = _transfer_labels(supporting_calls, arguments)
            amount = money(arguments["amount"])
            return safe_text(
                f"已生成转账预览。从{card}向{recipient}转账{amount}元，尚未扣款。"
                "请在安全页面核对信息，然后确认并完成必要验证。"
            )
    except TaskError:
        return None
