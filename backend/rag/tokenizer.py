"""Lightweight Chinese + ASCII tokenizer for PG tsvector and in-memory BM25."""

import re

_ASCII_TERM = re.compile(r"[a-z0-9]+(?:[.+_-][a-z0-9]+)*")
_CJK_RUN = re.compile(r"[\u4e00-\u9fff]+")
_REDACTION_MARKER = re.compile(r"\[[^\]]*(?:已移除|已脱敏)\]")

_STOPWORDS = frozenset(
    {
        "请问",
        "一下",
        "是不是",
        "有没有",
        "怎么样",
        "怎么",
        "如何",
        "什么",
        "为什么",
        "可以",
        "能不",
        "不能",
        "需要",
        "想要",
        "告诉",
        "帮助",
        "我们",
        "你们",
        "他们",
        "自己",
        "这个",
        "那个",
        "这些",
        "那些",
        "哪些",
        "多少",
        "几天",
        "多久",
        "what",
        "how",
        "why",
        "when",
        "where",
        "which",
        "who",
        "is",
        "are",
        "was",
        "were",
        "do",
        "does",
        "did",
        "can",
        "could",
        "will",
        "would",
        "should",
        "the",
        "a",
        "an",
        "of",
        "to",
        "in",
        "on",
        "for",
        "with",
        "and",
        "or",
        "about",
        "my",
        "me",
        "i",
        "you",
    }
)

_SINGLE_CHAR_STOP = frozenset("的了和与或在是我你他它这那吗呢啊吧呀着过被把给从向到")

_DOMAIN_TERMS = (
    "demo savings portfolio",
    "advisory_risk",
    "idempotency_key",
    "execution_digest",
    "review_digest",
    "automation_paused",
    "银行卡",
    "借记卡",
    "信用卡",
    "理财产品",
    "理财",
    "风险等级",
    "适当性",
    "强认证",
    "验证码",
    "动态口令",
    "手续费",
    "费率",
    "起购",
    "年化收益率",
    "收益率",
    "锁定期",
    "赎回",
    "申购",
    "到账",
    "工作日",
    "营业日",
    "单日限额",
    "单笔限额",
    "限额",
    "转账",
    "汇款",
    "收款人",
    "挂失",
    "订阅",
    "代扣",
    "取消订阅",
    "账单",
    "流水",
    "退款",
    "净消费",
    "识图记账",
    "单据",
    "发票",
    "缴费",
    "人工客服",
    "坐席",
    "防骗",
    "反诈",
    "诈骗",
    "屏幕共享",
    "远程控制",
    "刷单",
    "返利",
    "保密",
    "知识库",
    "幂等",
    "回滚",
    "预约",
    "暂停",
    "预览",
    "招钱宝",
    "余额宝",
    "招睿",
    "固收增强",
    "滚动持有",
    "货币基金",
    "货币市场基金",
    "起购金额",
    "持有期",
    "锁定期",
    "一类户",
    "二类户",
    "三类户",
    "一类卡",
    "二类卡",
    "三类卡",
    "i类户",
    "ii类户",
    "iii类户",
    "跨行转账",
    "跨行",
    "实时到账",
    "普通到账",
    "次日到账",
    "节假日",
    "顺延",
    "境外交易",
    "跨境消费",
    "线上支付",
    "快捷支付",
    "无卡支付",
    "预授权",
    "冻结",
    "解冻",
    "退单",
    "争议",
    "原路退回",
    "假冒客服",
    "公检法",
    "安全账户",
    "业务边界",
    "安全红线",
    "000588",
    "000198",
    "110401",
    "100763",
    "508300",
    "房租",
    "租赁",
    "房贷",
    "车贷",
    "备用金",
    "分期",
)


def tokenize_terms(text: str, *, filter_stopwords: bool = False) -> list[str]:
    """Tokenize Chinese + ASCII text into normalized terms for lexical retrieval."""
    if not text:
        return []
    lowered = _REDACTION_MARKER.sub(" ", text).lower()
    terms: list[str] = []

    # Preserve canonical compound banking terms as single high-signal tokens.
    for phrase in _DOMAIN_TERMS:
        if phrase in lowered:
            terms.append(phrase.replace(" ", "_"))

    for match in _ASCII_TERM.finditer(lowered):
        token = match.group(0)
        if filter_stopwords and token in _STOPWORDS:
            continue
        terms.append(token)
        if "+" in token or "." in token or "_" in token or "-" in token:
            for sub in re.split(r"[.+_-]+", token):
                if sub and (not filter_stopwords or sub not in _STOPWORDS):
                    terms.append(sub)

    for run_match in _CJK_RUN.finditer(lowered):
        run = run_match.group(0)
        if len(run) == 1:
            if not filter_stopwords or run not in _SINGLE_CHAR_STOP:
                terms.append(run)
            continue
        for i in range(len(run) - 1):
            bigram = run[i : i + 2]
            if filter_stopwords and (
                bigram in _STOPWORDS or all(ch in _SINGLE_CHAR_STOP for ch in bigram)
            ):
                continue
            terms.append(bigram)
    return terms


def to_lex_string(text: str, *, filter_stopwords: bool = False) -> str:
    """Space-joined terms suitable for PostgreSQL to_tsvector/plainto_tsquery('simple', ...)."""
    return " ".join(tokenize_terms(text, filter_stopwords=filter_stopwords))
