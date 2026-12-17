"""Multi-turn Chinese banking query rewriter (deterministic heuristic + optional LLM)."""

from dataclasses import dataclass
import os
import re
from typing import Sequence

import httpx

from dialogue.projection import safe_text

_DEMO_SAVINGS = re.compile(r"demo\s*savings|(?<!\d)901(?!\d)", re.I)

_SYNONYM_RULES: tuple[tuple[re.Pattern[str], tuple[str, ...]], ...] = (
    (
        re.compile(r"手抖|输错密码|密码错|锁卡|锁定|解锁"),
        ("借记卡", "锁卡", "解锁", "密码错误", "挂失"),
    ),
    (
        re.compile(r"丢卡|丢了|遗失|被盗|盗刷|挂失"),
        ("借记卡", "挂失", "冻结", "强认证"),
    ),
    (
        re.compile(r"余额宝|零钱|000198"),
        ("天弘余额宝货币", "000198", "货币基金", "招商招钱宝货币A", "000588"),
    ),
    (
        re.compile(r"招钱宝|000588"),
        ("招商招钱宝货币A", "000588", "货币基金"),
    ),
    (
        re.compile(r"招睿.{0,8}(?:一个月|30天|滚动)|110401|滚动持有"),
        ("招银理财招睿日开一个月滚动持有", "110401", "duration_days", "滚动持有期"),
    ),
    (
        re.compile(r"90天|债基|泓瑞|100763"),
        ("招银理财招睿泓瑞全明星债基90天持有", "100763", "90天持有期"),
    ),
    (
        re.compile(r"招睿.{0,8}(?:一年|1年)|一年持有|固收增强|508300|固收\+"),
        ("招银理财招睿量化稳健一年持有日开1号固收增强", "508300", "一年持有期"),
    ),
    (
        _DEMO_SAVINGS,
        ("Demo Savings Portfolio", "901", "R1", "T+1"),
    ),
    (
        re.compile(
            r"(?:转|转账|汇款).{0,10}(?:多少|超过|验证码|口令|强认证)|验证码.{0,6}转账|红灯|黄灯"
        ),
        ("转账", "限额", "1000元", "黄灯", "红灯", "强认证", "TOTP"),
    ),
    (
        re.compile(r"一类卡|二类卡|三类卡|i类|ii类|iii类|账户分类", re.I),
        ("I类户", "II类户", "III类户", "账户分类", "限额"),
    ),
    (
        re.compile(r"跨行"),
        ("跨行转账", "实时", "普通", "次日", "到账", "手续费"),
    ),
    (
        re.compile(r"多久到|几天到|到账时间|几天到账"),
        ("到账", "工作日", "T+1"),
    ),
    (
        re.compile(r"手续费|费率"),
        ("手续费", "费率"),
    ),
    (
        re.compile(r"退款|没到|退回|退单|争议|预授权|押金"),
        ("退款", "预授权", "退单", "冻结", "解冻"),
    ),
    (
        re.compile(r"境外|国外|出国|海淘|外币|线上支付|快捷支付|无卡"),
        ("境外交易", "跨境消费", "线上支付", "快捷支付"),
    ),
    (
        re.compile(r"屏幕共享|远程控制|安全账户|公检法|刷单|假冒客服|防骗|反诈|诈骗"),
        ("电信诈骗", "防骗", "反诈", "紧急止损"),
    ),
    (
        re.compile(r"直接转钱|跳过确认|不支持|边界|红线|能帮我|能做什么"),
        ("业务边界", "安全红线", "独立确认"),
    ),
    (
        re.compile(r"适当性|风险等级|风险评级|r[1-5]\b", re.I),
        ("风险等级", "适当性", "风险承受能力"),
    ),
    (
        re.compile(r"订阅|代扣|自动扣款|会员"),
        ("周期性订阅", "自动代扣", "取消订阅"),
    ),
    (
        re.compile(r"单据|发票|水电煤|缴费"),
        ("发票", "缴费单据", "复核", "付款"),
    ),
    (
        re.compile(r"账单|识图|截图|流水|净消费"),
        ("账单", "识图记账", "流水", "净消费"),
    ),
    (
        re.compile(r"人工|坐席|转人工|暂停|回滚|预约"),
        ("人工客服", "业务任务", "暂停", "预约", "回滚"),
    ),
    (
        re.compile(r"房租|租房|房东|房贷|车贷|备忘|合同|协议|备用金|分期"),
        ("补充协议", "合同", "备忘", "还款"),
    ),
)

_ANAPHORA_RE = re.compile(
    r"^(?:那(?:它|么|款|个|这|手续费|费率|赎回|到账|起购|限额|风险|怎么|多久|[，,\s])"
    r"|它|这个|这款|该产品|这张卡|这卡)|"
    r"(?:手续费|费率|赎回|到账|起购|限额|风险等级)(?:和(?:到账时间|手续费))?呢[？?]?$"
)

_CARRYOVER_ENTITIES: tuple[tuple[re.Pattern[str], str], ...] = (
    (re.compile(r"招商招钱宝货币A|招钱宝|000588"), "招商招钱宝货币A 000588"),
    (re.compile(r"天弘余额宝货币|余额宝|000198"), "天弘余额宝货币 000198"),
    (
        re.compile(r"招睿.{0,8}(?:一个月|30天|滚动)|一个月滚动持有|110401|招睿日开一个月"),
        "招银理财招睿日开一个月滚动持有 110401",
    ),
    (
        re.compile(r"招睿.{0,8}90天|90天持有|90天债基|泓瑞全明星|100763"),
        "招银理财招睿泓瑞全明星债基90天持有 100763",
    ),
    (
        re.compile(r"招睿.{0,8}(?:一年|1年)|一年持有|固收增强|固收\+|508300"),
        "招银理财招睿量化稳健一年持有日开1号固收增强 508300",
    ),
    (_DEMO_SAVINGS, "Demo Savings Portfolio 901"),
    (re.compile(r"(?<!I)I类户|一类卡", re.I), "I类户"),
    (re.compile(r"(?<!I)II类户|二类卡", re.I), "II类户"),
    (re.compile(r"III类户|三类卡", re.I), "III类户"),
    (re.compile(r"跨行"), "跨行转账"),
    (re.compile(r"预授权"), "预授权"),
    (re.compile(r"境外|跨境"), "境外交易 跨境消费"),
    (re.compile(r"借记卡|挂失"), "借记卡 挂失"),
    (re.compile(r"订阅|代扣"), "周期性订阅 自动代扣"),
    (re.compile(r"房屋租赁|房租|房东"), "房屋租赁补充协议 房租"),
    (re.compile(r"房贷|车贷"), "房贷车贷备忘"),
    (re.compile(r"理财|基金"), "理财产品"),
    (re.compile(r"转账"), "转账"),
)


@dataclass(frozen=True)
class RewriteResult:
    original_query: str
    rewritten_query: str
    expanded_terms: list[str]
    strategy: str


def _extract_history_texts(
    history: Sequence[dict] | None, *, include_answers: bool = True
) -> list[str]:
    if not history:
        return []
    texts: list[str] = []
    for item in list(history)[-6:]:
        if not isinstance(item, dict):
            continue
        status = item.get("status")
        if status is not None and status not in {"completed", "ok"}:
            continue
        for key in ("user_text", "message", "content", "query"):
            val = item.get(key)
            if isinstance(val, str) and val.strip():
                texts.append(safe_text(val).strip()[:200])
                break
        ans = item.get("answer")
        if include_answers and isinstance(ans, str) and ans.strip():
            texts.append(safe_text(ans).strip()[:200])
    return texts[-6:]


def _heuristic_rewrite(query: str, history: Sequence[dict] | None = None) -> RewriteResult:
    expanded: list[str] = []
    seen: set[str] = set()

    def add_term(term: str) -> None:
        t = term.strip()
        if t and t not in seen and t not in query:
            seen.add(t)
            expanded.append(t)

    # Resolve a follow-up against the latest request with a matching subject.
    # Text from earlier answers can contain comparison products and citations.
    carried: list[str] = []
    explicit_subject = any(pattern.search(query) for pattern, _ in _CARRYOVER_ENTITIES[:-2])
    if history and _ANAPHORA_RE.search(query) and not explicit_subject:
        for request in reversed(_extract_history_texts(history, include_answers=False)):
            entities = [
                entity for pattern, entity in _CARRYOVER_ENTITIES if pattern.search(request)
            ]
            if entities:
                for token in " ".join(entities).split():
                    if token not in carried:
                        carried.append(token)
                        add_term(token)
                break

    match_text = f"{' '.join(carried)} {query}".strip()
    for pattern, terms in _SYNONYM_RULES:
        if pattern.search(match_text):
            for term in terms:
                add_term(term)

    if expanded:
        rewritten = f"{query} {' '.join(expanded)}"[:260].strip()
    else:
        rewritten = query
    return RewriteResult(
        original_query=query,
        rewritten_query=rewritten,
        expanded_terms=expanded,
        strategy="heuristic",
    )


def _llm_rewrite(
    provider: str,
    query: str,
    history: Sequence[dict] | None,
    heuristic: RewriteResult,
) -> RewriteResult | None:
    timeout = min(4.0, float(os.getenv("RAG_REWRITE_TIMEOUT", "3.5")))
    hist_lines = _extract_history_texts(history)[-4:]
    hist_block = "\n".join(f"- {line}" for line in hist_lines) if hist_lines else "无"
    prompt = (
        "请将用户的银行业务问题改写为简短清晰的检索查询（保留原有实体、产品名、数字和业务词，补全指代，"
        "不超过80字，只输出改写后的一行中文查询，不要解释或输出多余符号）。\n"
        f"最近对话：{hist_block}\n"
        f"当前问题：{query}"
    )
    try:
        with httpx.Client(
            timeout=httpx.Timeout(timeout, connect=min(2.0, timeout)),
            trust_env=False,
        ) as client:
            if provider == "ollama":
                base = (os.getenv("RAG_REWRITE_BASE_URL") or "http://127.0.0.1:11434").rstrip("/")
                model = os.getenv("RAG_REWRITE_MODEL") or os.getenv(
                    "RAG_RERANK_MODEL", "qwen3.5:9b"
                )
                resp = client.post(
                    f"{base}/api/chat",
                    json={
                        "model": model,
                        "think": False,
                        "stream": False,
                        "messages": [{"role": "user", "content": prompt}],
                    },
                )
                if resp.status_code != 200:
                    return None
                content = (resp.json().get("message") or {}).get("content", "")
            elif provider == "openai":
                base = (
                    os.getenv("RAG_REWRITE_BASE_URL") or os.getenv("OPENAI_BASE_URL") or ""
                ).rstrip("/")
                key = os.getenv("RAG_REWRITE_API_KEY") or os.getenv("OPENAI_API_KEY") or ""
                model = os.getenv("RAG_REWRITE_MODEL") or os.getenv("OPENAI_MODEL", "deepseek-chat")
                if not base or not key:
                    return None
                resp = client.post(
                    f"{base}/chat/completions",
                    headers={"Authorization": f"Bearer {key}"},
                    json={
                        "model": model,
                        "temperature": 0,
                        "max_tokens": 120,
                        "messages": [{"role": "user", "content": prompt}],
                    },
                )
                if resp.status_code != 200:
                    return None
                choices = resp.json().get("choices") or []
                content = (choices[0].get("message") or {}).get("content", "") if choices else ""
            else:
                return None
    except (httpx.HTTPError, ValueError, KeyError, IndexError):
        return None

    cleaned = safe_text(str(content)).replace("\n", " ").strip(" \"'“”`。")
    if not cleaned or len(cleaned) > 160:
        return None
    if heuristic.expanded_terms:
        merged = f"{cleaned} {' '.join(heuristic.expanded_terms[:6])}"[:260].strip()
    else:
        merged = cleaned
    return RewriteResult(
        original_query=query,
        rewritten_query=merged,
        expanded_terms=heuristic.expanded_terms,
        strategy=provider,
    )


def rewrite_query(
    query: str,
    history: Sequence[dict] | None = None,
    *,
    mode: str | None = None,
) -> RewriteResult:
    """Sanitize query, expand banking domain terms, and optionally refine via LLM."""
    cleaned = safe_text(query or "").strip()[:200]
    if not cleaned:
        return RewriteResult(
            original_query="", rewritten_query="", expanded_terms=[], strategy="heuristic"
        )

    heuristic = _heuristic_rewrite(cleaned, history)
    provider = (
        mode or os.getenv("RAG_REWRITE_PROVIDER", "heuristic")
    ).strip().lower() or "heuristic"
    if provider in {"", "heuristic", "none", "off"}:
        return heuristic
    if provider in {"ollama", "openai"}:
        llm_result = _llm_rewrite(provider, cleaned, history, heuristic)
        if llm_result is not None:
            return llm_result
        return RewriteResult(
            original_query=heuristic.original_query,
            rewritten_query=heuristic.rewritten_query,
            expanded_terms=heuristic.expanded_terms,
            strategy="heuristic_fallback",
        )
    return heuristic
