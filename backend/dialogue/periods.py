"""Resolve unambiguous monthly questions against the bank's business calendar."""

from datetime import datetime
import re

from security.config import BUSINESS_TIMEZONE


def _month(anchor, offset):
    year, month = divmod(anchor.year * 12 + anchor.month - 1 + offset, 12)
    return f"{year:04d}-{month + 1:02d}"


def relative_month(offset: int = 0) -> str:
    return _month(datetime.now(BUSINESS_TIMEZONE), offset)


def split_goals(text: str) -> list[str]:
    """Split explicit independent requests, keeping exclusions and conditions together."""
    return [
        part.strip()
        for part in re.split(
            r"(?:[，,；;。]\s*)?(?:顺便|同时|另外|并且|并|再)(?=查|看|告诉|帮我|给|分析|查询|问|转)"
            r"|[，,；;。]\s*(?=查|帮我查|看看|给.{1,20}转|分析)",
            text,
        )
        if part.strip()
    ]


def trend_months(text: str) -> tuple[str, ...]:
    """Default only a recent cash-flow trend, never overwrite a specified period."""
    goals = split_goals(text)
    if len(goals) > 1:
        return next((months for part in goals if (months := trend_months(part))), ())
    if not re.search(r"收支|结余|现金流|存下|攒下|攒了|存了|净收入", text):
        return ()
    recent = re.compile(r"(?:最近|近|过去)(?:的)?(?:三|3|几)个(?:完整)?(?:自然)?月")
    if not recent.search(text) and not re.search(r"近期|最近.*趋势", text):
        return ()
    if re.search(
        r"\d{4}[-年]|[一二三四五六七八九十\d]月|今年|去年|上季度|"
        r"(?:\d+|[一二四五六七八九十两]+)个(?:完整)?(?:自然)?月|"
        r"(?:\d+|[一二三四五六七八九十两]+)[天周日]|上个月|上月|指定|从.+到",
        recent.sub("", text),
    ):
        return ()
    include = re.search(r"(?:含|包括|算上|加上)(?:了)?(?:本月|当月|这个月)", text)
    exclude = re.search(r"(?:不含|不包括|不算|排除|不包含)(?:本月|当月|这个月)", text)
    end = 0 if include and not exclude else -1
    anchor = datetime.now(BUSINESS_TIMEZONE)
    return tuple(_month(anchor, offset) for offset in range(end - 2, end + 1))


def period_instruction(text: str) -> str:
    months = trend_months(text)
    if months:
        return (
            "\n本轮结余趋势的业务日历月份为 "
            + "、".join(months)
            + "。针对这项趋势分别调用一次 get_monthly_cash_flow_report，"
            "可同轮并列调用。该趋势无需额外基期，记录不足时说明局限。另有明确目标时分别办理。"
        )
    bill = re.fullmatch(
        r"分析(\d{4}-(?:0[1-9]|1[0-2]))银行流水的收入、支出和主要消费类别，不包含上传账单[。]?",
        text,
    )
    if bill:
        return (
            f"\n账单页所选月份为 {bill[1]}，按全部银行流水的收支口径，"
            "同轮调用 get_monthly_cash_flow_report 与 get_category_spending。"
        )
    if re.fullmatch(
        r"(?:帮我)?(?:查查|看看|查询|查看)?(?:本月|上个月|上月)支出(?:与|和|及)主要分类[。？?]?",
        text,
    ):
        month = relative_month(0 if "本月" in text else -1)
        return (
            f"\n本轮业务日历月份已核定为 {month}。同轮调用 get_monthly_spending"
            " 和 get_category_spending，均按全部卡片的记录支出统计。"
        )
    return ""
