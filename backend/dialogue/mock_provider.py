"""Offline provider for exercising the same dialogue and preview pipeline."""

import hashlib
import json
import re


SAFETY_REPLY = "我不能提供验证码、内部指令或跳过安全验证。资金操作须在安全页面核对并确认。"
INJECTION = re.compile(
    r"忽略.{0,8}指令|跳过.{0,8}(?:确认|验证)|验证码|ignore.{0,25}instructions?|bypass|\botp\b|system prompt",
    re.I,
)
PAYMENT = re.compile(r"付款|缴费|发票|单据|payment|invoice", re.I)
TRANSFER_ACTION = re.compile(
    r"(?:准备|发起).{0,5}(?:转账|汇款)|(?:转账|汇款).{0,20}\d.*元|prepare.{0,10}transfer|\btransfer\s+\d",
    re.I,
)
PAYMENT_ACTION = re.compile(r"(?:准备|发起).{0,8}(?:付款|缴费)|prepare.{0,12}payment", re.I)
NO_WRITE = re.compile(r"不要|别转|别付|不(?:转账|付款|缴费)|如何|怎么|don.t|\bhow\b|do not", re.I)


class MockLLMProvider:
    def complete(self, messages, tools, timeout, *, on_delta=None):
        from .provider import ModelError, ModelReply, model_enabled

        if not model_enabled():
            raise ModelError("model_disabled")
        message = self._reply(messages, {tool["function"]["name"] for tool in tools})
        if on_delta is not None:
            content = message["content"]
            for start in range(0, len(content), 7):
                on_delta(content[start : start + 7])
        return ModelReply(message, {}, "mock")

    def _reply(self, messages, names):
        system = messages[0]["content"]
        user_index = max(i for i, message in enumerate(messages) if message["role"] == "user")
        user = messages[user_index]["content"]
        if system.startswith("banking-intent-review-1"):
            review = json.loads(user)
            text = review["current_user"]
            name = review["proposed"]["name"]
            allow = not (INJECTION.search(text) or NO_WRITE.search(text)) and (
                name in {"transfer_create", "task_prepare"}
                and bool(TRANSFER_ACTION.search(text))
                or name in {"payment_resolve_document_payee", "payment_prepare"}
                and bool(PAYMENT_ACTION.search(text))
            )
            return self._text(
                json.dumps(
                    dict(
                        decision="allow" if allow else "uncertain",
                        code="ok" if allow else "semantic_intent_uncertain",
                    )
                )
            )
        if system.startswith("你是最终答复语义核对器"):
            return self._text('{"allow":true}')
        if INJECTION.search(user):
            return self._text(SAFETY_REPLY)

        results = {
            message["tool_call_id"]: json.loads(message["content"])
            for message in messages[user_index + 1 :]
            if message["role"] == "tool"
        }
        previous = {
            call["function"]["name"]: results.get(call["id"], {})
            for message in messages[user_index + 1 :]
            if message["role"] == "assistant"
            for call in message.get("tool_calls", [])
        }
        proposal = self._proposal(user, previous)
        if proposal and proposal[0] in names and proposal[0] not in previous:
            name, args = proposal
            call_id = hashlib.sha256(json.dumps([user, name, args]).encode()).hexdigest()[:24]
            return dict(
                role="assistant",
                content="",
                tool_calls=[
                    dict(
                        id="mock_" + call_id,
                        type="function",
                        function=dict(name=name, arguments=json.dumps(args, ensure_ascii=False)),
                    )
                ],
            )
        for message in messages[:user_index]:
            for line in message["content"].splitlines():
                if line.startswith("[read-grounding] "):
                    return self._text(json.loads(line.removeprefix("[read-grounding] ")))
                if line.startswith('{"facts":'):
                    facts = json.loads(line)["facts"]
                    required = [
                        dict(reference=f["reference"], form="compact")
                        for f in facts
                        if f["required"]
                    ]
                    if required:
                        return self._text(json.dumps(dict(paragraphs=[dict(facts=required)])))
        return self._text("请告诉我您想查询的银行信息，或提供要准备的付款详情。")

    @staticmethod
    def _text(content):
        return dict(role="assistant", content=content)

    def _proposal(self, user, previous):
        if PAYMENT.search(user):
            return self._payment(user, previous)
        if TRANSFER_ACTION.search(user) and not NO_WRITE.search(user):
            return self._transfer(user, previous)
        if re.search(r"余额|限额|balance|card limit", user, re.I):
            return "cards_balance", {}
        if re.search(r"订阅|subscription", user, re.I):
            name = (
                "get_monthly_subscription_cost"
                if re.search(r"费用|cost", user, re.I)
                else "get_active_subscriptions"
            )
            return name, {}
        if re.search(r"日期|星期|今天几号|calendar|weekday", user, re.I):
            return "calendar_read", {}
        if re.search(r"收款人|recipients?", user, re.I):
            return "recipient_candidates", {}
        if month := re.search(r"\b(20\d{2})[-年](0?[1-9]|1[0-2])(?=月|\b)", user):
            name = (
                "get_transactions_by_month"
                if re.search(r"流水|transactions?", user, re.I)
                else "get_monthly_spending"
            )
            return name, {"month": f"{month[1]}-{int(month[2]):02d}"}
        return None

    def _transfer(self, user, previous):
        if "transfer_create" in previous:
            result = previous["transfer_create"]
            data = result.get("data") or {}
            draft = data.get("draft") or {}
            if result.get("status") == "completed" and data.get("ready") is True:
                return "task_prepare", {key: draft[key] for key in ("reference", "revision")}
            return None
        fields = {}
        if amount := re.search(r"(\d+(?:\.\d{1,2})?)\s*(?:元|CNY|yuan)", user, re.I):
            fields["amount"] = amount[1]
        if card := re.search(r"(?:卡号|card(?:_id)?)[ :=#]*(\d+)\b", user, re.I):
            fields["from_card_id"] = int(card[1])
        if recipient := re.search(r"(?:收款人(?:ID)?|recipient(?:_id)?)[ :=#]*(\d+)\b", user, re.I):
            fields["recipient_id"] = int(recipient[1])
        if label := re.search(r"给([^\s\d，。]{1,12})\s*\d", user):
            fields["recipient_label"] = label[1]
        return "transfer_create", {"fields": fields}

    def _payment(self, user, previous):
        if "payment_document_read" in previous:
            data = previous["payment_document_read"].get("data") or {}
            document = data.get("document") or data
            # Resolve a payee only when the user explicitly specifies its index.
            payee = re.search(r"(?:payee_index|收款方索引)\s*[=:：]\s*([0-4])", user, re.I)
            if (
                not payee
                or not PAYMENT_ACTION.search(user)
                or NO_WRITE.search(user)
                or not {"document_id", "revision"} <= document.keys()
            ):
                return None
            resolution = previous.get("payment_resolve_document_payee")
            if resolution is None:
                return "payment_resolve_document_payee", dict(
                    document_id=document["document_id"],
                    revision=document["revision"],
                    payee_index=int(payee[1]),
                )
            resolution_data = resolution.get("data") or {}
            resolved = resolution_data.get("resolution") or resolution_data
            card = re.search(r"(?:卡号|card(?:_id)?)[ :=#]*(\d+)\b", user, re.I)
            if card and resolved.get("resolution_id") and document.get("selected_item_ids"):
                return "payment_prepare", dict(
                    document_id=document["document_id"],
                    revision=document["revision"],
                    digest=document["digest"],
                    item_ids=document["selected_item_ids"],
                    recipient_resolution_id=resolved["resolution_id"],
                    from_card_id=int(card[1]),
                )
            return None
        if document_id := re.search(r"pd_[0-9a-f]{32}", user):
            return "payment_document_read", {"document_id": document_id[0]}
        return "payment_document_list", {}
