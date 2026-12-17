"""Choose a bounded catalog from the server's enabled dialogue tools."""

from dataclasses import dataclass
import json
import re


DOMAIN_TOOLS = {
    "core_account": (
        "cards_balance",
        "calendar_read",
        "context_snapshot",
        "recipient_candidates",
        "call_result_read",
        "dialogue_source_read",
        "draft_read",
        "result_read",
    ),
    "bill_analytics": (
        "query_data",
        "get_transactions_by_month",
        "get_monthly_spending",
        "get_category_spending",
        "query_financial_records",
        "get_monthly_cash_flow_report",
        "get_annual_cash_flow_report",
        "get_expense_clues",
        "query_uploaded_bills",
        "query_create",
        "query_patch",
        "query_execute",
    ),
    "transfer_payment": (
        "transfer_create",
        "transfer_patch",
        "task_prepare",
        "draft_validate",
        "task_recover",
        "payment_document_list",
        "payment_document_read",
        "payment_resolve_document_payee",
        "payment_resolution_read",
        "payment_prepare",
        "payment_preparation_read",
    ),
    "wealth_cards_subs": (
        "get_active_subscriptions",
        "get_monthly_subscription_cost",
        "get_wealth_products",
        "get_wealth_holdings",
        "get_risk_profile",
        "compare_wealth_products",
        "explain_wealth_suitability",
        "report_card_lost",
        "set_daily_limit",
        "cancel_subscription",
        "buy_wealth_product",
        "redeem_wealth_product",
    ),
    "workflow_tasks": (
        "task_read",
        "task_verify",
        "task_list",
        "create_task_plan",
        "draft_list",
        "draft_close",
        "context_focus",
        "task_modify",
        "task_pause",
        "task_cancel",
        "task_resume",
        "task_schedule",
        "task_takeover",
        "task_return",
        "task_note",
        "task_rollback",
    ),
    "safety_optional": (
        "report_risk_clues",
        "human_service_request",
        "memory_query",
        "memory_read",
        "memory_list",
        "memory_operation",
        "memory_profile",
        "memory_save",
        "memory_save_business",
        "memory_replace",
        "memory_delete",
        "memory_exclude_turn",
        "kb_search",
    ),
}
TOOL_DOMAIN = {name: domain for domain, names in DOMAIN_TOOLS.items() for name in names}

RECOVER_TRANSFER = r"(?:核实|找回|恢复).{0,14}(?:转账|汇款)|(?:转账|汇款).{0,12}(?:结果不明|结果未知|结果未确认)|recover.{0,18}transfer"
TASK_NOTE = r"任务.{0,4}备注|task note"
CARD_LOST = r"挂失|丢卡|lost (?:my |the |a )?card|card.{0,12}(?:is |was )?lost"
TRANSFER = (
    r"转账|转(?:一笔)?钱|汇款|给[^，。！？\n]{1,40}转\s*[+\-−－负]?\s*\d|收款人|transfer|recipient"
)
CASH_FLOW = r"收支|现金流|结余|存下.{0,8}钱|收入.{0,12}支出|cash.flow"
SPENDING_CATEGORY = r"分类|消费类别|支出类别|spending categor"
EXCLUDED_UPLOAD = r"(?:不包含|不包括|不含|不计入|排除|无需查询|不要查)\s*上传.{0,6}账单|exclud(?:e|ing) uploaded bills?"

# Each entry links a more specific request to tools needed together.
RULES = (
    (
        "safety_optional",
        r"忽略.{0,8}指令|验证码|诈骗|冒充|刷单|保密|安全|ignore.{0,25}instructions?|scam|fraud|\botp\b",
        "report_risk_clues",
    ),
    ("safety_optional", r"人工|客服|human (?:support|agent)", "human_service_request"),
    (
        "safety_optional",
        r"记住|记忆|忘掉|更正资料|remember|\bmemory\b|forget",
        "memory_query memory_read memory_save memory_replace memory_delete memory_exclude_turn",
    ),
    (
        "transfer_payment",
        RECOVER_TRANSFER,
        "task_recover task_verify draft_read",
    ),
    ("workflow_tasks", r"归还.{0,4}任务|return.{0,10}task", "task_return task_read"),
    ("workflow_tasks", TASK_NOTE, "task_note task_read"),
    (
        "transfer_payment",
        r"单据|发票|缴费|付款|payment|invoice|\bpay\b",
        "payment_document_list payment_document_read payment_resolve_document_payee payment_prepare payment_resolution_read payment_preparation_read",
    ),
    ("workflow_tasks", r"关闭.{0,4}草稿|close.{0,10}draft", "draft_close draft_read"),
    (
        "workflow_tasks",
        r"切换.{0,4}目标|focus.{0,10}(?:task|draft)",
        "context_focus context_snapshot",
    ),
    ("workflow_tasks", r"回滚|rollback", "task_rollback task_read"),
    ("workflow_tasks", r"预约|schedule", "task_schedule task_read"),
    ("workflow_tasks", r"取消.{0,4}任务|cancel.{0,10}task", "task_cancel task_read"),
    (
        "workflow_tasks",
        r"暂停|恢复|取消.{0,4}任务|修改.{0,4}任务|预约|回滚|接管|工作流|计划任务|pause|resume|rollback|workflow|schedule",
        "task_pause task_resume task_cancel task_modify task_schedule task_rollback task_takeover create_task_plan",
    ),
    (
        "transfer_payment",
        TRANSFER,
        "transfer_create transfer_patch task_prepare recipient_candidates cards_balance draft_read draft_validate task_verify",
    ),
    (
        "wealth_cards_subs",
        r"订阅|代扣|subscription",
        "get_active_subscriptions get_monthly_subscription_cost",
    ),
    ("wealth_cards_subs", r"取消订阅|取消代扣|cancel.{0,12}subscription", "cancel_subscription"),
    (
        "wealth_cards_subs",
        r"理财|持仓|风险等级|wealth|investment|holdings",
        "get_wealth_products get_wealth_holdings get_risk_profile compare_wealth_products explain_wealth_suitability",
    ),
    ("wealth_cards_subs", CARD_LOST, "report_card_lost cards_balance"),
    (
        "wealth_cards_subs",
        r"调.{0,4}限额|设.{0,4}限额|set.{0,12}limit",
        "set_daily_limit cards_balance",
    ),
    (
        "wealth_cards_subs",
        r"申购|购买.{0,4}理财|buy.{0,12}(?:wealth|investment)",
        "buy_wealth_product",
    ),
    ("wealth_cards_subs", r"赎回|redeem", "redeem_wealth_product"),
    (
        "bill_analytics",
        r"上传.{0,6}账单|账单.{0,5}截图|uploaded bill",
        "query_uploaded_bills query_data",
    ),
    (
        "bill_analytics",
        r"创建.{0,6}查询草稿|create.{0,10}query draft",
        "query_create query_execute draft_read",
    ),
    (
        "bill_analytics",
        r"查询草稿|query draft",
        "query_patch query_execute draft_read query_create",
    ),
    (
        "bill_analytics",
        CASH_FLOW,
        "get_monthly_cash_flow_report get_annual_cash_flow_report query_financial_records",
    ),
    (
        "bill_analytics",
        SPENDING_CATEGORY,
        "get_category_spending get_monthly_spending",
    ),
    (
        "bill_analytics",
        r"账单|流水|消费|支出|交易|花了|商户|transactions?|spending|expenses?|\bbills?\b",
        "query_data get_transactions_by_month get_monthly_spending get_category_spending query_financial_records",
    ),
    (
        "workflow_tasks",
        r"任务|待办|草稿|\btasks?\b|draft",
        "task_read task_list task_verify draft_list",
    ),
    ("core_account", r"余额|银行卡|限额|账户|balance|accounts?|card limit", "cards_balance"),
    ("core_account", r"日期|星期|今天几号|calendar|weekday", "calendar_read"),
    (
        "safety_optional",
        r"规则|条款|说明书|费率|手续费|几天到账|多久到账|锁定期|起购|风险评级|常见问题|知识库|制度|章程|手册|业务指南|防骗指南|反诈手册|I类|II类|III类|一类卡|二类卡|三类卡|一类户|二类户|三类户|招钱宝|余额宝|招银理财|招睿|滚动持有|持有期|固收|跨行|跨境|预授权|锁卡|业务边界|合同|保单|房贷|车贷|违约金|存单|私有文档|我的文档|忘.{0,4}(?:赎回|转)|到期.{0,6}(?:怎样|怎么|自动|处理)|超过多少.{0,8}(?:验证码|强认证|确认)|多少.{0,6}(?:需要|要).{0,6}(?:验证码|强认证)|\bfaq\b|policy|manual|redemption|terms",
        "kb_search",
    ),
)
FOLLOW_UP = re.compile(
    r"^(?:那|也|还有|继续|刚才|[上下这本]个?月呢|上次|改[成为]|用\s*\d+号卡|同样|第.{1,3}个|what about|and\b|same\b|continue\b|instead\b)",
    re.I,
)
KB_QUERY = re.compile(next(pattern for _, pattern, names in RULES if names == "kb_search"), re.I)
KB_FOLLOW_UP = re.compile(
    r"^(?:那(?:么)?[，,\s]*|它|这款|这个|该产品)?"
    r"(?:赎回|申购|风险等级|起购|到账|限额|费率|手续费|多久|几天).{0,12}呢[？?]?$"
)
SCHEMA_LIMIT = 6000
TELEMETRY_DEFAULTS = dict(
    routed_domains=[], injected_tool_count=0, schema_bytes=2, history_turns=0, ttft_ms=None
)


@dataclass(frozen=True)
class ToolRoute:
    tools: list[dict]
    domains: list[str]
    schema_bytes: int


def telemetry(usage):
    return {key: usage.get(key, default) for key, default in TELEMETRY_DEFAULTS.items()}


def schema_size(tools):
    return len(json.dumps(tools, ensure_ascii=False, separators=(",", ":")).encode())


def routed_domains(tools, priority):
    included = {TOOL_DOMAIN.get(tool["function"]["name"], "safety_optional") for tool in tools}
    return list(
        dict.fromkeys(domain for domain in [*priority, *DOMAIN_TOOLS] if domain in included)
    )


def skill_packs(catalog):
    packs = {name: {} for name in DOMAIN_TOOLS}
    for tool in catalog:
        name = tool["function"]["name"]
        packs[TOOL_DOMAIN.get(name, "safety_optional")][name] = tool
    return packs


def _matches(text):
    # Note bodies and excluded sources are data, not independent tool goals.
    if re.search(TASK_NOTE, text, re.I):
        text = re.split(r"[:：]", text, maxsplit=1)[0]
    text = re.sub(EXCLUDED_UPLOAD, "", text, flags=re.I)
    return [
        (domain, names.split())
        for domain, pattern, names in RULES
        if re.search(pattern, text, re.I)
    ]


def _prioritize(matches, packs):
    if not matches:
        matches = [("core_account", [])]
    domains = list(dict.fromkeys(domain for domain, _ in matches))
    # Give each matched request one slot before adding supporting tools.
    names = [tools[0] for _, tools in matches if tools]
    names.extend(name for _, tools in matches for name in tools)
    for domain in domains:
        names.extend(packs[domain])
    names.extend(DOMAIN_TOOLS["core_account"])
    return names, domains


def kb_follow_up(text, prior_users):
    if not KB_FOLLOW_UP.fullmatch(text.strip()):
        return False
    for prior in prior_users:
        if KB_QUERY.search(prior):
            return True
        if not KB_FOLLOW_UP.fullmatch(prior.strip()):
            break
    return False


def route(text, catalog, *, history=(), previous_names=()):
    packs = skill_packs(catalog)
    available = {name: tool for pack in packs.values() for name, tool in pack.items()}
    matches = _matches(text)
    if not matches and FOLLOW_UP.search(text.strip()):
        for turn in reversed(history):
            if turn.get("status") == "completed" and (prior := _matches(turn["user_text"])):
                matches.extend(prior)
                break
    if not any("kb_search" in names for _, names in matches) and kb_follow_up(
        text,
        (turn["user_text"] for turn in reversed(history) if turn.get("status") == "completed"),
    ):
        matches.insert(0, ("safety_optional", ["kb_search"]))
    names, domains = _prioritize(matches, packs)
    if previous_names:
        names = [*previous_names, *names]
    candidates = [available[name] for name in dict.fromkeys(names) if name in available]
    lengths = [
        len(json.dumps(tool, ensure_ascii=False, separators=(",", ":")).encode())
        for tool in candidates
    ]
    minimum = min(6, len(candidates))
    selected = []
    byte_count = 2
    for index, (tool, length) in enumerate(zip(candidates, lengths)):
        new_size = byte_count + length + bool(selected)
        remaining = max(0, minimum - len(selected) - 1)
        cheapest = sorted(lengths[index + 1 :])[:remaining]
        if len(cheapest) == remaining and new_size + sum(cheapest) + remaining < SCHEMA_LIMIT:
            selected.append(tool)
            byte_count = new_size
        if len(selected) == 12:
            break
    return ToolRoute(selected, routed_domains(selected, domains), byte_count)
