"""Render verified read results directly from the current owned call rows."""

import re
from decimal import Decimal

from pydantic import ValidationError

from .answer_contract import beijing_stamp, call_fact, category_label, money
from .projection import safe_text
from .read_results import effective
from .transfer_grounding import completed_call


_BALANCE = re.compile(
    r"(?:请|帮我)?(?:查(?:一下|询|查)?|看(?:一下|看)?|查看)?"
    r"(?:我(?:的)?|本人)?(?:银行卡|卡片|账户|卡)?余额(?:是多少|多少)?[。？?！!]?"
)
_SPENDING = re.compile(
    r"(?:帮我)?(?:查查|看看|查询|查看)?(?:本月|上个月|上月)支出(?:与|和|及)主要分类[。？?]?"
)
_LAST_MONTH = re.compile(r"那上个月呢[。？?]?")
_BILL = re.compile(
    r"分析(\d{4}-(?:0[1-9]|1[0-2]))银行流水的收入、支出和主要消费类别，不包含上传账单[。]?"
)
_TREND = re.compile(
    r"(?:请|帮我)?(?:分析(?:一下)?|看看|查看)?(?:我(?:的)?)?"
    r"(?:近期|(?:最近|近|过去)(?:[三3]个(?:完整)?(?:自然)?月)?)"
    r"(?:的)?(?:收支(?:和|与|及)?结余|收支|结余|现金流)(?:的)?趋势[。？?]?"
)
_CATEGORY = "get_category_spending"
_MONTHLY = "get_monthly_spending"
_REPORT = "get_monthly_cash_flow_report"
_COVERAGE = "仅统计已记录的银行流水，实际覆盖未知。"


def _read_scope(text, history):
    from .periods import relative_month, trend_months

    if _BALANCE.fullmatch(text):
        return {("cards_balance", None)}
    if _SPENDING.fullmatch(text):
        month = relative_month(0 if "本月" in text else -1)
        return {(_MONTHLY, month), (_CATEGORY, month)}
    if _LAST_MONTH.fullmatch(text) and history:
        last = history[-1]
        prior = last["user_text"].strip()
        if last["status"] == "completed" and "本月" in prior and _SPENDING.fullmatch(prior):
            month = relative_month(-1)
            return {(_MONTHLY, month), (_CATEGORY, month)}
    if match := _BILL.fullmatch(text):
        return {(_REPORT, match[1]), (_CATEGORY, match[1])}
    if _TREND.fullmatch(text) and (months := trend_months(text)):
        return {(_REPORT, month) for month in months}
    return set()


def _balance(data):
    cards = []
    for card in data["cards"]:
        tail = str(card.get("masked_card_number", "")).replace(" ", "")[-4:]
        name = card.get("bank_name") or "银行卡"
        suffix = "尾号" + tail if len(tail) == 4 and tail.isdecimal() else ""
        cards.append(f"{name}{suffix}可用余额{money(card['balance'])}元")
    lines = "。\n".join(cards) + "。" if cards else "本次未查到可展示的本人卡片记录。"
    return lines + "\n查询时间（北京时间）" + beijing_stamp(data.get("queried_at")) + "。"


def _categories(rows):
    top = sorted(rows, key=lambda row: (-Decimal(str(row["amount"])), row["name"]))[:3]
    if not top:
        return "本期未查到支出分类记录。"
    detail = "、".join(
        f"{category_label(row['name'])}{money(row['amount'])}元"
        + (f"（{row['percentage']}%）" if row.get("percentage") is not None else "")
        for row in top
    )
    return "主要支出分类为" + detail + "。"


def _month_label(month):
    year, number = map(int, month.split("-"))
    return f"{year}年{number}月"


def _cash_flow(month, totals):
    return (
        f"{_month_label(month)}记录收入{money(totals['income'])}元、"
        f"支出{money(totals['expense'])}元、"
        f"净现金流{money(totals['net_cash_flow'])}元，共{totals['transaction_count']}笔。"
    )


def covered_read(text, history, calls):
    """Finish only when the persisted results cover the exact simple request."""
    expected = _read_scope(text.strip(), history)
    if not expected or len(calls) != len(expected):
        return None
    values = {}
    for call in calls:
        if not completed_call(call) or call.get("resolution"):
            return None
        args = call["arguments"]
        name = call["name"]
        key = name, args.get("month")
        allowed_args = {"month", "card_id", "top_n"} if name == _REPORT else {"month", "card_id"}
        if (
            key not in expected
            or key in values
            or set(args) - (allowed_args if name != "cards_balance" else set())
            or args.get("card_id") is not None
        ):
            return None
        data = call["result"].get("data") or {}
        if name == "cards_balance":
            return safe_text(_balance(data)) if isinstance(data.get("cards"), list) else None
        raw = data.get("data")
        if data.get("status") != "success" or not isinstance(raw, dict):
            return None
        if name == _REPORT:
            from analysis_models import MonthReportArgs
            from .request_binding import period

            try:
                MonthReportArgs.model_validate(args)
            except ValidationError:
                return None
            span = raw.get("range") or {}
            bounds = period(*map(int, key[1].split("-")))
            if (
                raw.get("kind") != "monthly_cash_flow_report"
                or span.get("card_id") is not None
                or any(span.get(field) != value for field, value in bounds.items())
            ):
                return None
        elif raw.get("month") != key[1] or raw.get("card_id") is not None:
            return None
        values[key] = raw
    if len(values) == 3:
        totals = [(month, value["totals"]) for (_, month), value in sorted(values.items())]
        summary = [_cash_flow(month, row) for month, row in totals]
        if any(row["transaction_count"] == 0 for _, row in totals):
            summary.append("至少有一个月未查到流水记录，现有记录不足以判断三个月的结余趋势。")
        else:
            summary.append("以上净现金流为记录收入减记录支出，可逐月对照。")
        return "\n".join(summary) + "\n" + _COVERAGE
    month = next(iter(values))[1]
    categories = values[(_CATEGORY, month)]
    if (_REPORT, month) in values:
        totals = values[(_REPORT, month)]["totals"]
        if totals["expense"] != categories["total_spending"]:
            return None
        summary = _cash_flow(month, totals)
    else:
        monthly = values[(_MONTHLY, month)]
        if monthly["total_spending"] != categories["total_spending"]:
            return None
        summary = (
            f"{_month_label(month)}记录支出合计{money(monthly['total_spending'])}元，"
            f"共{monthly['transaction_count']}笔。"
        )
    return safe_text(
        summary
        + _categories(categories["categories"])
        + "记录支出包含转账和理财等支出。"
        + _COVERAGE
    )


def grounded_read(principal, dialogue_id, turn_id, calls):
    # The loop owns the turn lease and obtained these rows from the owned turn.
    # Authorization snapshots still pass their original scope/revocation checks.
    lines = []
    for supplied in calls:
        call = effective(supplied, principal, dialogue_id, turn_id)
        kind, text = call_fact(call)
        if kind not in {"source", "context"} and text:
            lines.append(safe_text(text))
    return "\n\n".join(dict.fromkeys(lines))
