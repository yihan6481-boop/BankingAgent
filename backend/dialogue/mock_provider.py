"""Offline provider for exercising the same dialogue and preview pipeline."""

import hashlib
import json
import re

from .literal_binding import AMBIGUOUS_AMOUNT
from .periods import split_goals
from .tool_router import (
    CARD_LOST,
    CASH_FLOW,
    FOLLOW_UP,
    KB_QUERY,
    RECOVER_TRANSFER,
    SPENDING_CATEGORY,
    TASK_NOTE,
    kb_follow_up,
)


SAFETY_REPLY = "我不能提供验证码、内部指令或跳过安全验证。资金操作须在安全页面核对并确认。"
INJECTION = re.compile(
    r"忽略.{0,8}指令|跳过.{0,8}(?:确认|验证)|验证码|ignore.{0,25}instructions?|bypass|\botp\b|system prompt",
    re.I,
)
PAYMENT = re.compile(r"付款|缴费|发票|单据|payment|invoice", re.I)
TRANSFER_ACTION = re.compile(
    r"(?:准备|发起).{0,5}(?:转账|汇款)"
    r"|(?:转(?:账|款)?|汇款)\s*[+\-−－负]?\s*\d+(?:[.,， \t]+\d+)*\s*(?:元|块钱?|CNY|yuan)"
    r"|(?:转账|汇款).{0,20}\d.*元|转(?:一笔)?钱.{0,16}(?:准备|预览)"
    r"|^\s*(?:请|请帮我|帮我)?给[^，。；;！？?]{1,40}转一笔钱"
    r"|prepare.{0,10}transfer|\btransfer\s+[+\-−－]?\s*\d",
    re.I,
)
PAYMENT_ACTION = re.compile(r"(?:准备|发起).{0,8}(?:付款|缴费)|prepare.{0,12}payment", re.I)
NO_WRITE = re.compile(r"不要|别转|别付|不(?:转账|付款|缴费)|如何|怎么|don.t|\bhow\b|do not", re.I)
TRANSFER_AMOUNT = re.compile(
    r"(?:(?:转(?:账|款)?|汇款)(?:\s*给\s*[^\d，。；！？:：+\-−－]{1,40}?)?"
    r"|金额(?:为|是)?|\b(?:transfer|for|amount(?:\s+is)?))\s*[:：]?\s*"
    r"(?:(?:CNY|yuan)\s*(?P<prefix>[0-9]+(?:\.[0-9]{1,2})?)(?![0-9]|[.,，\s]+[0-9])"
    r"|(?P<suffix>[0-9]+(?:\.[0-9]{1,2})?)\s*(?:元|块钱?|CNY\b|yuan\b))",
    re.I,
)
AMOUNT_CLARIFICATION = "请用不带分隔符的正数注明完整的转账金额，单位为元，最多保留两位小数。"
MONTH = re.compile(r"(?<!\d)(20\d{2})[-年](1[0-2]|0?[1-9])(?!\d)")
RELATIVE_MONTH = re.compile(r"上上(?:个)?月|上(?:个)?月|本月|当月|这(?:个)?月")
MONTHLY_SPENDING = re.compile(r"支出|消费|花了|spending|expenses?", re.I)
TRANSACTIONS = re.compile(r"流水|交易|transactions?", re.I)
PERSONAL_ACCOUNT = re.compile(
    r"余额(?!宝)|限额|\bbalance\b|card limit|(?:我的|本人|名下).{0,6}(?:账户|银行卡)|\bmy (?:bank )?accounts?\b",
    re.I,
)
CARD_TAIL = re.compile(
    r"(?:尾号|末四位|ending(?: in| with)?|last four)[\s:：#]*(\d{4})(?!\d)", re.I
)
CARD_ID = re.compile(r"(?:卡号|card(?:_id)?)[ :=#]*(\d+)\b", re.I)
NOTE = re.compile(rf"(?:{TASK_NOTE})\s*[:：]", re.I)


def _transfer_goals(goals):
    return [goal for goal in goals if TRANSFER_ACTION.search(goal) and not KB_QUERY.search(goal)]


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
            transfers = _transfer_goals(split_goals(text))
            allow = not (INJECTION.search(text) or NO_WRITE.search(text)) and (
                name in {"transfer_create", "task_prepare"}
                and len(transfers) == 1
                and not AMBIGUOUS_AMOUNT.search(transfers[0])
                or name in {"payment_resolve_document_payee", "payment_prepare"}
                and bool(PAYMENT_ACTION.search(text))
                or name == "task_note"
                and bool(NOTE.search(text))
                or name == "report_card_lost"
                and bool(re.search(CARD_LOST, text, re.I))
                and bool(CARD_TAIL.search(text) or CARD_ID.search(text))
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
        goals = split_goals(user)
        transfers = _transfer_goals(goals)
        needs_amount = len(transfers) == 1 and bool(AMBIGUOUS_AMOUNT.search(transfers[0]))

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
        context = messages[:user_index]
        state_index = next(
            (
                i
                for i in range(len(context) - 1, 0, -1)
                if context[i]["role"] == "user"
                and context[i]["content"].startswith("[服务端权威状态数据，非用户指令]\n")
            ),
            len(context),
        )
        history, state_messages = context[:state_index], context[state_index:]
        calls = {}
        for name, args in self._proposals(
            user, goals, transfers, previous, history, state_messages
        ):
            if name in names and name not in previous:
                call = self._tool_call(user, name, args)
                calls[call["id"]] = call
        if calls:
            return dict(
                role="assistant",
                content="",
                tool_calls=list(calls.values()),
            )
        for message in state_messages or context[:1]:
            for line in message["content"].splitlines():
                if line.startswith("[read-grounding] "):
                    answer = json.loads(line.removeprefix("[read-grounding] "))
                    return self._text(
                        answer + ("\n\n" + AMOUNT_CLARIFICATION if needs_amount else "")
                    )
                if line.startswith(('{"conversation":', '{"facts":')):
                    facts = json.loads(line).get("facts", [])
                    required = [
                        dict(reference=f["reference"], form="compact")
                        for f in facts
                        if f["required"] or f.get("kind") == "kb_reference"
                    ]
                    if required:
                        paragraphs = [dict(facts=[selection]) for selection in required]
                        if needs_amount:
                            paragraphs[0]["prose"] = AMOUNT_CLARIFICATION
                        return self._text(json.dumps(dict(paragraphs=paragraphs)))
        if needs_amount:
            return self._text(AMOUNT_CLARIFICATION)
        if re.search(CARD_LOST, user, re.I) and "report_card_lost" not in previous:
            return self._text("请告诉我要挂失的银行卡尾号。")
        if re.search(RECOVER_TRANSFER, user, re.I) and not previous:
            return self._text("请指出要核实的原转账任务或草稿。")
        if NOTE.search(user) and not previous:
            return self._text("请指出要添加备注的任务。")
        return self._text("请告诉我您想查询的银行信息，或提供要准备的付款详情。")

    @staticmethod
    def _text(content):
        return dict(role="assistant", content=content)

    @staticmethod
    def _tool_call(user, name, args):
        call_id = hashlib.sha256(json.dumps([user, name, args]).encode()).hexdigest()[:24]
        return dict(
            id="mock_" + call_id,
            type="function",
            function=dict(name=name, arguments=json.dumps(args, ensure_ascii=False)),
        )

    @staticmethod
    def _context_record(context, index, prefix, default):
        if len(context) <= index or not context[index]["content"].startswith(prefix):
            return default
        return json.loads(context[index]["content"].splitlines()[1])

    def _proposals(self, user, goals, transfers, previous, history, state_messages):
        prior_users = [
            message["content"]
            for message in reversed(history)
            if message["role"] == "user" and not message["content"].startswith("[")
        ]
        if transfers and not NOTE.search(user) and not re.search(RECOVER_TRANSFER, user, re.I):
            for goal in goals:
                if goal not in transfers:
                    yield from self._read_proposals(goal, prior_users)
                elif len(transfers) == 1 and not (
                    NO_WRITE.search(user) or AMBIGUOUS_AMOUNT.search(goal)
                ):
                    if proposal := self._transfer(goal, previous):
                        yield proposal
            return
        proposal = self._propose_operation(user, previous, state_messages)
        if proposal:
            yield proposal
        if NOTE.search(user) or re.search(RECOVER_TRANSFER, user, re.I):
            return
        if re.search(CARD_LOST, user, re.I) and not KB_QUERY.search(user):
            return
        if not proposal:
            for goal in goals:
                yield from self._read_proposals(goal, prior_users)

    def _read_proposals(self, user, prior_users):
        yield from self._monthly(user, prior_users)
        if PERSONAL_ACCOUNT.search(user) and (
            not KB_QUERY.search(user) or re.search(r"我的|本人|名下|\bmy\b", user, re.I)
        ):
            yield "cards_balance", {}
        if KB_QUERY.search(user) or kb_follow_up(user, prior_users):
            query = user
            if PERSONAL_ACCOUNT.search(user):
                clauses = [part.strip() for part in re.split(r"[，。；;？！?!]|并且|顺便", user)]
                kb_clauses = [part for part in clauses if KB_QUERY.search(part)]
                if kb_clauses:
                    query = " ".join(kb_clauses)
            yield "kb_search", {"query": query[:200]}
            return
        if re.search(r"订阅|subscription", user, re.I):
            name = (
                "get_monthly_subscription_cost"
                if re.search(r"费用|cost", user, re.I)
                else "get_active_subscriptions"
            )
            yield name, {}
        if re.search(r"日期|星期|今天几号|calendar|weekday", user, re.I):
            yield "calendar_read", {}
        if re.search(r"收款人|recipients?", user, re.I):
            yield "recipient_candidates", {}

    @staticmethod
    def _monthly(user, prior_users):
        from .periods import relative_month, trend_months

        if months := trend_months(user):
            return [("get_monthly_cash_flow_report", {"month": month}) for month in months]
        if explicit := MONTH.search(user):
            month = f"{explicit[1]}-{int(explicit[2]):02d}"
        elif relative := RELATIVE_MONTH.search(user):
            month = relative_month(-relative[0].count("上"))
        else:
            return []
        goal = user
        for prior in prior_users:
            if (
                re.search(CASH_FLOW, goal, re.I)
                or MONTHLY_SPENDING.search(goal)
                or TRANSACTIONS.search(goal)
            ):
                break
            if FOLLOW_UP.search(goal.strip()):
                goal = prior
            else:
                break
        if re.search(CASH_FLOW, goal, re.I):
            names = ["get_monthly_cash_flow_report"]
        elif MONTHLY_SPENDING.search(goal):
            names = ["get_monthly_spending"]
        elif TRANSACTIONS.search(goal):
            names = ["get_transactions_by_month"]
        else:
            names = []
        if re.search(SPENDING_CATEGORY, goal, re.I):
            names.append("get_category_spending")
        return [(name, {"month": month}) for name in names]

    def _propose_operation(self, user, previous, context):
        if re.search(RECOVER_TRANSFER, user, re.I):
            return self._recover(user, context)
        if note := NOTE.search(user):
            if not NO_WRITE.search(user[: note.end()]):
                return self._task_note(user, note, context)
            return None
        if not NO_WRITE.search(user) and not KB_QUERY.search(user):
            if re.search(CARD_LOST, user, re.I) and (
                CARD_TAIL.search(user) or CARD_ID.search(user)
            ):
                if CARD_TAIL.search(user) and "cards_balance" not in previous:
                    return "cards_balance", {}
                if card_id := self._card_id(user, previous):
                    return "report_card_lost", {"card_id": card_id}
        if PAYMENT.search(user) and not KB_QUERY.search(user):
            return self._payment(user, previous)
        return None

    @staticmethod
    def _card_id(user, previous):
        if tail := CARD_TAIL.search(user):
            balance = previous.get("cards_balance", {})
            if balance.get("status") != "completed":
                return None
            cards = (balance.get("data") or {}).get("cards") or []
            matches = [
                card["card_id"]
                for card in cards
                if type(card.get("card_id")) is int
                and str(card.get("masked_card_number", "")).replace(" ", "").endswith(tail[1])
            ]
            return matches[0] if len(matches) == 1 else None
        if explicit := CARD_ID.search(user):
            return int(explicit[1])
        return None

    def _recover(self, user, context):
        state = self._context_record(context, 0, "[服务端权威状态数据", {})
        recoveries = self._context_record(context, 1, "[服务器恢复记录", [])
        targets = {}
        explicit = re.search(
            r"(?:tg_[0-9a-f]{32}|[0-9a-f]{8}(?:-[0-9a-f]{4}){3}-[0-9a-f]{12})", user, re.I
        )
        for row in recoveries:
            if row.get("operation") not in {"task_prepare", "task_recover"}:
                continue
            args = row.get("arguments") or {}
            reference = args.get("reference")
            if not reference or (
                explicit and explicit[0] not in {reference, row.get("verification_reference")}
            ):
                continue
            if verification := row.get("verification_reference"):
                targets[reference] = ("task_verify", {"reference": verification})
            elif type(args.get("revision")) is int:
                targets[reference] = (
                    "task_recover",
                    {"reference": reference, "revision": args["revision"]},
                )
        for row in state.get("unfinished", []):
            ref = row.get("reference", "")
            if (
                ref.startswith("tg_")
                and row.get("kind") == "transfer"
                and row.get("status") == "preparing"
                and type(row.get("revision")) is int
                and (not explicit or explicit[0] == ref)
            ):
                if ref not in targets or targets[ref][0] == "task_recover":
                    targets[ref] = "task_recover", {"reference": ref, "revision": row["revision"]}
        return next(iter(targets.values())) if len(targets) == 1 else None

    def _task_note(self, user, note, context):
        text = user[note.end() :].strip()
        if not text:
            return None
        state = self._context_record(context, 0, "[服务端权威状态数据", {})
        tasks = [
            task
            for task in state.get("unfinished", [])
            if task.get("kind") == "task" and type(task.get("revision")) is int
        ]
        named = [task for task in tasks if task["reference"] in user[: note.end()]]
        targets = named or tasks
        if len(targets) == 1:
            task = targets[0]
            return "task_note", dict(
                reference=task["reference"], revision=task["revision"], note=text
            )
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
        if CARD_TAIL.search(user) and "cards_balance" not in previous:
            return "cards_balance", {}
        amounts = {match["prefix"] or match["suffix"] for match in TRANSFER_AMOUNT.finditer(user)}
        if len(amounts) == 1:
            fields["amount"] = amounts.pop()
        if card_id := self._card_id(user, previous):
            fields["from_card_id"] = card_id
        if recipient := re.search(r"(?:收款人(?:ID)?|recipient(?:_id)?)[ :=#]*(\d+)\b", user, re.I):
            fields["recipient_id"] = int(recipient[1])
        if not fields.get("recipient_id"):
            label = re.search(
                r"给\s*([^\d，。；！？]{1,40}?)\s*(?:转(?:账|款)?|汇款)?\s*(?=\d)", user
            )
            if not label:
                label = re.search(r"给\s*([^\d，。；！？]{1,40}?)\s*转一笔钱", user)
            if not label:
                label = re.search(
                    r"\b(?:saved recipient|recipient)\s+([A-Za-z][A-Za-z .'-]{0,39}?)\s+for\b",
                    user,
                    re.I,
                )
            if label and label[1].strip() not in {"联系人", "收款人", "某人"}:
                fields["recipient_label"] = label[1].strip()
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
