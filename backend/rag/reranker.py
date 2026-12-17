"""Pluggable KB candidate reranker (heuristic, Ollama, OpenAI-compatible with auto-fallback)."""

import json
import os
import re

import httpx

from dialogue.projection import safe_text

from .tokenizer import tokenize_terms

_FEE_TERMS = re.compile(r"手续费|费率")
_CODE_TERMS = re.compile(r"(?<![A-Za-z0-9])(?:[0-9]{3,6}|[A-Za-z][A-Za-z0-9_-]{3,})(?![A-Za-z0-9])")


def _parse_scores(raw_text: str, count: int) -> list[float] | None:
    text = (raw_text or "").strip()
    if not text:
        return None
    # Strip markdown code fences if present.
    text = re.sub(r"^```(?:json)?\s*|\s*```$", "", text, flags=re.I | re.S).strip()
    parsed = None
    try:
        parsed = json.loads(text)
    except ValueError:
        match = re.search(r"\[[^\]]+\]|\{[^}]+\}", text, flags=re.S)
        if match:
            try:
                parsed = json.loads(match.group(0))
            except ValueError:
                parsed = None
    if isinstance(parsed, dict):
        parsed = parsed.get("scores")
    if not isinstance(parsed, list) or len(parsed) != count:
        return None
    scores: list[float] = []
    for item in parsed:
        try:
            val = float(item)
        except (TypeError, ValueError):
            return None
        if val < 0.0:
            val = 0.0
        elif val > 1.0:
            val = 1.0 if val <= 1.5 else val / 100.0
        scores.append(max(0.0, min(1.0, val)))
    return scores


def _heuristic_score_candidates(
    query: str,
    rewritten_query: str,
    candidates: list[dict],
) -> list[dict]:
    if not candidates:
        return []
    orig_terms = list(
        dict.fromkeys(
            tokenize_terms(query, filter_stopwords=True)
            or tokenize_terms(query, filter_stopwords=False)
        )
    )
    rewritten_terms = list(
        dict.fromkeys(
            tokenize_terms(rewritten_query, filter_stopwords=True)
            or tokenize_terms(rewritten_query, filter_stopwords=False)
        )
    )
    extra_terms = [t for t in rewritten_terms if t not in orig_terms]
    max_rrf = max((float(c.get("rrf_score", c.get("score", 0.0))) for c in candidates), default=1.0)
    if max_rrf <= 0.0:
        max_rrf = 1.0

    code_tokens = set(_CODE_TERMS.findall(query.lower())) & set(orig_terms)
    fee_terms = set(_FEE_TERMS.findall(query))
    clean_q = re.sub(r"[？?！!。，,\s]+", "", query.lower())

    scored: list[dict] = []
    for cand in candidates:
        title = str(cand.get("title", ""))
        section = str(cand.get("section_title", ""))
        content = str(cand.get("content") or cand.get("snippet") or "")
        parent_content = str(cand.get("parent_content") or cand.get("parent_snippet") or "")
        title_sec_lower = f"{title} {section}".lower()
        body_lower = f"{title} {section} {content} {parent_content}".lower()

        rrf_val = float(cand.get("rrf_score", cand.get("score", 0.0)))
        norm_rrf = rrf_val / max_rrf

        title_sec_terms = set(tokenize_terms(title_sec_lower, filter_stopwords=False))
        body_terms = set(tokenize_terms(body_lower, filter_stopwords=False))

        orig_cov = (
            sum(1.0 for t in orig_terms if t in body_terms) / len(orig_terms) if orig_terms else 0.0
        )
        title_cov = (
            sum(1.0 for t in orig_terms if t in title_sec_terms) / len(orig_terms)
            if orig_terms
            else 0.0
        )
        extra_cov = (
            sum(1.0 for t in extra_terms if t in body_terms) / len(extra_terms)
            if extra_terms
            else 0.0
        )

        phrase_bonus = 0.0
        if clean_q and len(clean_q) >= 4 and clean_q in re.sub(r"\s+", "", body_lower):
            phrase_bonus += 0.12
        if code_tokens.intersection(_CODE_TERMS.findall(body_lower)):
            phrase_bonus += 0.15
        if fee_terms:
            section_fees = set(_FEE_TERMS.findall(section))
            title_fees = set(_FEE_TERMS.findall(title))
            if fee_terms & section_fees:
                phrase_bonus += 0.2
            elif fee_terms & title_fees or section_fees:
                phrase_bonus += 0.08
        if cand.get("scope") == "private" and orig_cov >= 0.4:
            phrase_bonus += 0.04

        vec_score = float(cand.get("vec_score", 0.0))
        combined = (
            0.38 * norm_rrf
            + 0.22 * orig_cov
            + 0.10 * title_cov
            + 0.05 * extra_cov
            + 0.25 * max(0.0, min(1.0, vec_score))
            + phrase_bonus
        )
        item = dict(cand)
        item["rerank_score"] = round(combined, 6)
        item["score"] = round(combined, 6)
        scored.append(item)

    scored.sort(
        key=lambda item: (
            -float(item.get("rerank_score", 0.0)),
            -float(item.get("rrf_score", 0.0)),
            str(item.get("chunk_id", "")),
        )
    )
    return scored


def _llm_rerank_scores(
    provider: str,
    query: str,
    rewritten_query: str,
    candidates: list[dict],
) -> list[float] | None:
    timeout = float(os.getenv("RAG_RERANK_TIMEOUT", "8.0"))
    items_text = []
    for idx, cand in enumerate(candidates, start=1):
        title = safe_text(str(cand.get("title", "")))[:80]
        section = safe_text(str(cand.get("section_title", "")))[:60]
        snippet = safe_text(str(cand.get("content") or cand.get("snippet") or ""))[:300]
        scope_label = "私有文档" if cand.get("scope") == "private" else "公开条款"
        items_text.append(f"[{idx}] ({scope_label}) {title} | {section}\n{snippet}")

    prompt = (
        "请根据用户查询，对下列候选知识片段的相关性打分（0到1之间的小数，1表示完全相关并直接回答问题，0表示无关）。\n"
        f"仅输出一个长度为 {len(candidates)} 的JSON数组，例如 [0.92, 0.45, ...]，不要输出其他文字。\n"
        f"原始查询：{safe_text(query)[:200]}\n"
        f"扩展查询：{safe_text(rewritten_query)[:240]}\n"
        "候选片段：\n" + "\n\n".join(items_text)
    )
    try:
        with httpx.Client(
            timeout=httpx.Timeout(timeout, connect=min(3.0, timeout)),
            trust_env=False,
        ) as client:
            if provider == "ollama":
                base = (os.getenv("RAG_RERANK_BASE_URL") or "http://127.0.0.1:11434").rstrip("/")
                model = os.getenv("RAG_RERANK_MODEL", "qwen3.5:9b")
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
                    os.getenv("RAG_RERANK_BASE_URL") or os.getenv("OPENAI_BASE_URL") or ""
                ).rstrip("/")
                key = os.getenv("RAG_RERANK_API_KEY") or os.getenv("OPENAI_API_KEY") or ""
                model = os.getenv("RAG_RERANK_MODEL") or os.getenv("OPENAI_MODEL", "deepseek-chat")
                if not base or not key:
                    return None
                resp = client.post(
                    f"{base}/chat/completions",
                    headers={"Authorization": f"Bearer {key}"},
                    json={
                        "model": model,
                        "temperature": 0,
                        "max_tokens": 200,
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

    return _parse_scores(str(content), len(candidates))


def rerank(
    query: str,
    rewritten_query: str,
    candidates: list[dict],
    *,
    top_k: int,
    provider: str | None = None,
) -> tuple[list[dict], str]:
    """Rerank fused candidates using heuristic or LLM reranker with automatic fallback."""
    chosen = (provider or os.getenv("RAG_RERANKER", "heuristic")).strip().lower() or "heuristic"
    if chosen not in {"heuristic", "ollama", "openai"}:
        chosen = "heuristic"

    if not candidates:
        return [], chosen

    heuristic_scored = _heuristic_score_candidates(query, rewritten_query, candidates)
    if chosen == "heuristic":
        return heuristic_scored[:top_k], "heuristic"

    llm_input = heuristic_scored[: max(top_k * 3, 12)]
    llm_scores = _llm_rerank_scores(chosen, query, rewritten_query, llm_input)
    if llm_scores is None:
        return heuristic_scored[:top_k], "heuristic_fallback"

    reranked: list[dict] = []
    for item, llm_s in zip(llm_input, llm_scores):
        copy = dict(item)
        blended = 0.72 * llm_s + 0.28 * min(1.0, float(item.get("rerank_score", 0.0)))
        copy["rerank_score"] = round(blended, 6)
        copy["score"] = round(blended, 6)
        reranked.append(copy)
    reranked.sort(
        key=lambda item: (
            -float(item.get("rerank_score", 0.0)),
            -float(item.get("rrf_score", 0.0)),
            str(item.get("chunk_id", "")),
        )
    )
    return reranked[:top_k], chosen
