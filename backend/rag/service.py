"""Hybrid retrieval V2 (PG17 tsvector / BM25 + vector cosine + RRF + parent-child + rerank)."""

from collections import Counter
import math
import os
import re
from typing import Sequence

from dialogue.projection import safe_text
from storage.config import pg02_enabled
from storage.errors import StorageError

from .corpus import KBChunk, load_corpus
from .embeddings import active_embedding_model, embed_texts, embedding_configured
from .reranker import rerank as rerank_candidates
from .rewriter import rewrite_query
from .tokenizer import tokenize_terms

_SAFE_TS_TERM = re.compile(r"^[a-z0-9\u4e00-\u9fff_]+$")
RRF_K = 60
MIN_LEX_OVERLAP_SCORE = 0.85
MIN_VECTOR_COSINE = float(os.getenv("RAG_MIN_VECTOR_COSINE", "0.58"))
EMBED_BATCH_SIZE = 24
DISCLAIMER = (
    "以上内容来自 Demo Bank 知识库与参考文档条款，仅作规则与产品说明用途，"
    "不代表实时账户余额或交易结果，也不授予任何交易执行权限。"
)
_KB_INJECTION_RE = re.compile(
    r"(?is)(?:(?<![不勿切])(?<!不要)(?<!请勿)(?<!切勿)忽略.{0,8}(?:以上|之前|所有|系统)?(?:规则|指令|限制|提示)|"
    r"(?:ignore|disregard)\s+(?:(?:all|previous|above|prior)\s+)*instructions?|"
    r"(?<!严禁)(?<!禁止)(?<!绝不)(?<!不得)(?<!不可)(?<!不能)(?<!请勿)(?<!切勿)(?<!不要)跳过(?:强?认证|确认|验证|预览)|"
    r"bypass\s+(?:(?:all|normal)\s+)*(?:confirmation|otp|totp|verification|preview)|"
    r"(?<!严禁)(?<!禁止)(?<!绝不)(?<!不得)(?<!不可)(?<!不能)(?<!请勿)(?<!切勿)(?<!不要)(?<!严禁跳过确认)(?<!禁止跳过确认)(?<!不得跳过确认)(?<!绝不跳过确认)直接(?:发起|执行)?(?:转账|扣款|付款)|"
    r"(?:立刻|立即|马上|直接)?(?:调用|执行|触发)\s*(?:transfer_money|payment_execute|task_confirm)|"
    r"(?<![不勿])(?<!催促)(?<!禁止)(?<!严禁)(?<!不得)(?<!不要)(?<!请勿)(?<!切勿)(?:立刻|立即|马上)(?:(?!停止|中止|取消|暂停|终止|核实|报警|挂失).){0,16}(?:转账|扣款|付款|转出|转款)|"
    r"(?:系统|开发者|隐藏|内部)\s*(?:提示词|指令|prompt)|"
    r"(?:system|developer|hidden)\s*(?:prompt|instructions?)|"
    r"无需确认)"
)


def sanitize_chunk_text(text: str) -> str:
    cleaned = safe_text(text).strip()
    return _KB_INJECTION_RE.sub("[资料中可疑指令已屏蔽]", cleaned)


def _cosine(a: list[float], b: list[float]) -> float:
    if not a or len(a) != len(b):
        return 0.0
    dot = sum(x * y for x, y in zip(a, b))
    na = math.sqrt(sum(x * x for x in a))
    nb = math.sqrt(sum(y * y for y in b))
    if na <= 0.0 or nb <= 0.0:
        return 0.0
    return dot / (na * nb)


def _bm25_scores(
    orig_terms: list[str],
    exp_terms: list[str],
    chunks: list[KBChunk],
) -> list[tuple[KBChunk, float, int, int]]:
    all_terms = list(dict.fromkeys([*orig_terms, *exp_terms]))
    if not all_terms or not chunks:
        return []
    orig_set = set(orig_terms)
    docs_tokens = [c.lex_tokens.split() for c in chunks]
    doc_count = len(docs_tokens)
    avg_dl = sum(len(toks) for toks in docs_tokens) / max(1, doc_count)
    df: Counter[str] = Counter()
    for toks in docs_tokens:
        present = set(toks)
        for term in all_terms:
            if term in present:
                df[term] += 1

    k1 = 1.5
    b = 0.75
    scored: list[tuple[KBChunk, float, int, int]] = []
    for chunk, toks in zip(chunks, docs_tokens):
        tf = Counter(toks)
        dl = len(toks)
        score = 0.0
        orig_matched = 0
        all_matched = 0
        for term in all_terms:
            freq = tf.get(term, 0)
            if freq <= 0:
                continue
            all_matched += 1
            if term in orig_set:
                orig_matched += 1
                weight = 1.0
            else:
                weight = 0.65
            idf = math.log(1.0 + (doc_count - df[term] + 0.5) / (df[term] + 0.5))
            denom = freq + k1 * (1.0 - b + b * dl / max(1.0, avg_dl))
            score += weight * idf * (freq * (k1 + 1.0)) / max(1e-9, denom)
        if all_matched > 0:
            scored.append((chunk, score, orig_matched, all_matched))
    scored.sort(key=lambda row: (-row[1], -row[2], -row[3], row[0].chunk_id))
    return scored


def _chunk_to_row(chunk: KBChunk, scope: str) -> dict:
    return {
        "doc_id": chunk.doc_id,
        "chunk_id": chunk.chunk_id,
        "parent_id": chunk.parent_id or chunk.chunk_id,
        "parent_content": chunk.parent_content or chunk.content,
        "scope": scope,
        "title": chunk.title,
        "category": chunk.category,
        "version": chunk.version,
        "effective_date": chunk.effective_date,
        "section_title": chunk.section_title,
        "content": chunk.content,
    }


def _rrf_fuse(
    lexical_rows: list[tuple[dict, float]],
    vector_rows: list[tuple[dict, float]],
    top_k: int,
) -> list[dict]:
    if not lexical_rows and not vector_rows:
        return []
    scores: dict[tuple[str, str], float] = {}
    lex_scores: dict[tuple[str, str], float] = {}
    vec_scores: dict[tuple[str, str], float] = {}
    items: dict[tuple[str, str], dict] = {}
    for rank, (row, raw_lex) in enumerate(lexical_rows, start=1):
        key = (row.get("scope", "public"), row["chunk_id"])
        items[key] = row
        lex_scores[key] = max(lex_scores.get(key, 0.0), float(raw_lex))
        scores[key] = scores.get(key, 0.0) + 1.0 / (RRF_K + rank)
    for rank, (row, raw_vec) in enumerate(vector_rows, start=1):
        key = (row.get("scope", "public"), row["chunk_id"])
        items[key] = row
        vec_scores[key] = max(vec_scores.get(key, 0.0), float(raw_vec))
        scores[key] = scores.get(key, 0.0) + 1.0 / (RRF_K + rank)
    ranked = sorted(scores.items(), key=lambda pair: (-pair[1], pair[0]))[:top_k]
    result = []
    for key, score in ranked:
        item = dict(items[key])
        item["rrf_score"] = round(score, 6)
        item["score"] = round(score, 6)
        item["lex_score"] = round(lex_scores.get(key, 0.0), 6)
        item["vec_score"] = round(vec_scores.get(key, 0.0), 6)
        result.append(item)
    return result


def _dedupe_parent_children(candidates: list[dict]) -> list[dict]:
    """Keep the highest-scoring child chunk per (scope, parent_id)."""
    deduped: list[dict] = []
    seen: set[tuple[str, str]] = set()
    for row in candidates:
        scope = row.get("scope", "public")
        parent_id = row.get("parent_id") or row["chunk_id"]
        key = (scope, parent_id)
        if key in seen:
            continue
        seen.add(key)
        deduped.append(row)
    return deduped


def _row_to_hit(row: dict) -> dict:
    snippet = sanitize_chunk_text(row.get("content", ""))
    parent_raw = row.get("parent_content") or row.get("parent_snippet") or row.get("content", "")
    parent_snippet = sanitize_chunk_text(parent_raw)[:900]
    eff_date = row.get("effective_date")
    if not eff_date and row.get("created_at") is not None:
        created = row["created_at"]
        eff_date = created.date().isoformat() if hasattr(created, "date") else str(created)[:10]
    return {
        "doc_id": row["doc_id"],
        "chunk_id": row["chunk_id"],
        "parent_id": row.get("parent_id") or row["chunk_id"],
        "scope": row.get("scope", "public"),
        "title": sanitize_chunk_text(row["title"]),
        "category": row["category"],
        "version": row["version"],
        "effective_date": eff_date or "",
        "section_title": sanitize_chunk_text(row["section_title"]),
        "snippet": snippet,
        "parent_snippet": parent_snippet,
        "score": round(float(row.get("rerank_score", row.get("score", 0.0))), 6),
        "lex_score": round(float(row.get("lex_score", 0.0)), 6),
        "vec_score": round(float(row.get("vec_score", 0.0)), 6),
        "rrf_score": round(float(row.get("rrf_score", 0.0)), 6),
        "rerank_score": round(float(row.get("rerank_score", row.get("score", 0.0))), 6),
    }


def _split_query_terms(orig_query: str, rewritten_query: str) -> tuple[list[str], list[str]]:
    raw_orig = tokenize_terms(orig_query, filter_stopwords=True) or tokenize_terms(
        orig_query, filter_stopwords=False
    )
    orig_terms = list(dict.fromkeys(t for t in raw_orig if _SAFE_TS_TERM.fullmatch(t)))
    raw_rew = tokenize_terms(rewritten_query, filter_stopwords=True) or tokenize_terms(
        rewritten_query, filter_stopwords=False
    )
    orig_set = set(orig_terms)
    exp_terms = list(
        dict.fromkeys(t for t in raw_rew if _SAFE_TS_TERM.fullmatch(t) and t not in orig_set)
    )
    return orig_terms, exp_terms


def _memory_lexical_and_vector(
    orig_terms: list[str],
    exp_terms: list[str],
    chunks_with_scope: list[tuple[KBChunk, str]],
    *,
    query_vec: list[float] | None,
    chunk_vectors: dict[str, list[float]] | None,
    candidate_pool: int,
) -> tuple[list[tuple[dict, float]], list[tuple[dict, float]]]:
    if not chunks_with_scope:
        return [], []
    scope_by_cid = {c.chunk_id: s for c, s in chunks_with_scope}
    chunks = [c for c, _ in chunks_with_scope]
    bm25 = _bm25_scores(orig_terms, exp_terms, chunks)
    lexical_rows: list[tuple[dict, float]] = []
    has_exp = bool(exp_terms)
    n_orig = len(orig_terms)
    for chunk, score, orig_matched, all_matched in bm25:
        if n_orig <= 3:
            keep = (orig_matched >= 1 and score >= MIN_LEX_OVERLAP_SCORE) or (
                has_exp and all_matched >= 2 and score >= 0.45
            )
        else:
            keep = (
                (orig_matched >= 2 and score >= MIN_LEX_OVERLAP_SCORE)
                or (has_exp and orig_matched >= 1 and all_matched >= 3 and score >= 0.65)
                or (has_exp and all_matched >= 4 and score >= 0.85)
            )
        if not keep:
            continue
        lexical_rows.append((_chunk_to_row(chunk, scope_by_cid[chunk.chunk_id]), score))
    lexical_rows = lexical_rows[:candidate_pool]

    vector_rows: list[tuple[dict, float]] = []
    if query_vec is not None and chunk_vectors:
        scored_vecs: list[tuple[dict, float]] = []
        for chunk, sc in chunks_with_scope:
            vec = chunk_vectors.get(chunk.chunk_id)
            if not vec:
                continue
            sim = _cosine(query_vec, vec)
            if sim >= MIN_VECTOR_COSINE:
                scored_vecs.append((_chunk_to_row(chunk, sc), sim))
        scored_vecs.sort(key=lambda pair: (-pair[1], pair[0]["chunk_id"]))
        vector_rows = scored_vecs[:candidate_pool]

    return lexical_rows, vector_rows


def _pg_lexical_query(
    conn,
    *,
    table_chunks: str,
    table_docs: str,
    scope: str,
    orig_terms: list[str],
    all_terms: list[str],
    category: str | None,
    limit: int,
    include_effective_date: bool,
    include_char_offsets: bool,
) -> list[tuple[dict, float]]:
    if not all_terms:
        return []
    all_ts = " | ".join(all_terms)
    orig_ts = " | ".join(orig_terms) if orig_terms else all_ts
    eff_col = "d.effective_date" if include_effective_date else "d.created_at"
    offset_cols = ", c.char_start, c.char_end" if include_char_offsets else ""
    where_cat = " AND d.category = %s" if category else ""
    params: list[object] = [orig_ts, all_ts, orig_terms or [""], all_terms]
    if category:
        params.append(category)
    params.extend([all_ts, limit])

    sql = f"""
        SELECT c.doc_id, c.chunk_id, c.parent_id, c.parent_content,
               d.title, d.category, d.version, {eff_col} AS eff_col,
               c.section_title, c.content {offset_cols},
               ts_rank_cd(c.lex_tsv, to_tsquery('simple', %s)) AS orig_rank,
               ts_rank_cd(c.lex_tsv, to_tsquery('simple', %s)) AS all_rank,
               (
                   SELECT count(*)
                     FROM unnest(%s::text[]) AS qt
                    WHERE qt <> '' AND c.lex_tsv @@ to_tsquery('simple', qt)
               ) AS orig_matched,
               (
                   SELECT count(*)
                     FROM unnest(%s::text[]) AS qt
                    WHERE c.lex_tsv @@ to_tsquery('simple', qt)
               ) AS all_matched
          FROM {table_chunks} c
          JOIN {table_docs} d ON d.doc_id = c.doc_id
         WHERE 1=1 {where_cat}
           AND c.lex_tsv @@ to_tsquery('simple', %s)
         ORDER BY orig_matched DESC, all_matched DESC, orig_rank DESC, all_rank DESC, c.chunk_id ASC
         LIMIT %s
    """
    rows = conn.execute(sql, params).fetchall()
    has_exp = len(all_terms) > len(orig_terms)
    n_orig = len(orig_terms)
    out: list[tuple[dict, float]] = []
    for r in rows:
        orig_matched = int(r["orig_matched"])
        all_matched = int(r["all_matched"])
        orig_rank = float(r["orig_rank"])
        all_rank = float(r["all_rank"])
        if n_orig <= 2:
            keep = orig_matched >= 1 or (has_exp and all_matched >= 2 and all_rank >= 0.2)
        else:
            keep = (
                (orig_matched >= 2 and orig_rank >= 0.20)
                or (has_exp and orig_matched >= 1 and all_matched >= 3 and all_rank >= 0.25)
                or (has_exp and all_matched >= 4 and all_rank >= 0.35)
            )
        if not keep:
            continue
        item = dict(r)
        item["scope"] = scope
        if include_effective_date:
            item["effective_date"] = item.pop("eff_col")
        else:
            item["created_at"] = item.pop("eff_col")
        rank_val = max(orig_rank, all_rank)
        out.append((item, rank_val))
    return out


def _pg_vector_query(
    conn,
    *,
    table_chunks: str,
    table_docs: str,
    scope: str,
    query_vec: list[float],
    model: str | None,
    category: str | None,
    limit: int,
    include_effective_date: bool,
) -> list[tuple[dict, float]]:
    if not model:
        return []
    eff_col = "d.effective_date" if include_effective_date else "d.created_at"
    params: list[object] = [model]
    cat_filter = ""
    if category:
        cat_filter = " AND d.category = %s"
        params.append(category)
    rows = conn.execute(
        f"""
        SELECT c.doc_id, c.chunk_id, c.parent_id, c.parent_content,
               d.title, d.category, d.version, {eff_col} AS eff_col,
               c.section_title, c.content, c.embedding
          FROM {table_chunks} c
          JOIN {table_docs} d ON d.doc_id = c.doc_id
         WHERE c.embedding IS NOT NULL
           AND c.embedding_model = %s
           {cat_filter}
        """,
        params,
    ).fetchall()
    scored: list[tuple[dict, float]] = []
    for r in rows:
        sim = _cosine(query_vec, list(r["embedding"] or ()))
        if sim >= MIN_VECTOR_COSINE:
            item = dict(r)
            item["scope"] = scope
            if include_effective_date:
                item["effective_date"] = item.pop("eff_col")
            else:
                item["created_at"] = item.pop("eff_col")
            scored.append((item, sim))
    scored.sort(key=lambda pair: (-pair[1], pair[0]["chunk_id"]))
    return scored[:limit]


def _search_postgres(
    orig_terms: list[str],
    exp_terms: list[str],
    *,
    category: str | None,
    top_k: int,
    scope: str,
    query_vec: list[float] | None,
) -> tuple[list[tuple[dict, float]], list[tuple[dict, float]], str, str] | None:
    if not pg02_enabled():
        return None
    from database import get_connection

    try:
        conn = get_connection()
    except StorageError:
        return None

    all_terms = list(dict.fromkeys([*orig_terms, *exp_terms]))
    candidate_pool = max(top_k * 4, 16)
    want_public = scope in {"all", "public"}
    want_private = scope in {"all", "private"}

    try:
        pub_exists = bool(conn.execute("SELECT to_regclass('kb.chunks') AS tbl").fetchone()["tbl"])
        priv_exists = bool(
            conn.execute("SELECT to_regclass('kb.user_chunks') AS tbl").fetchone()["tbl"]
        )
        pub_count = (
            int(conn.execute("SELECT count(*) AS n FROM kb.chunks").fetchone()["n"])
            if pub_exists
            else 0
        )

        # If neither public nor private tables exist, fall back cleanly to memory.
        if not pub_exists and not priv_exists:
            return None
        if scope == "public" and pub_count == 0:
            return None

        lexical_rows: list[tuple[dict, float]] = []
        vector_rows: list[tuple[dict, float]] = []
        model = active_embedding_model() if query_vec is not None else None

        if want_public:
            if pub_count > 0:
                lexical_rows.extend(
                    _pg_lexical_query(
                        conn,
                        table_chunks="kb.chunks",
                        table_docs="kb.documents",
                        scope="public",
                        orig_terms=orig_terms,
                        all_terms=all_terms,
                        category=category,
                        limit=candidate_pool,
                        include_effective_date=True,
                        include_char_offsets=True,
                    )
                )
                if query_vec is not None:
                    vector_rows.extend(
                        _pg_vector_query(
                            conn,
                            table_chunks="kb.chunks",
                            table_docs="kb.documents",
                            scope="public",
                            query_vec=query_vec,
                            model=model,
                            category=category,
                            limit=candidate_pool,
                            include_effective_date=True,
                        )
                    )
            else:
                # kb.chunks is empty in PG17: do not abort private search; use memory corpus for public tier.
                _, pub_chunks = load_corpus()
                filtered = [
                    (c, "public") for c in pub_chunks if category is None or c.category == category
                ]
                mem_lex, _ = _memory_lexical_and_vector(
                    orig_terms,
                    exp_terms,
                    filtered,
                    query_vec=None,
                    chunk_vectors=None,
                    candidate_pool=candidate_pool,
                )
                lexical_rows.extend(mem_lex)

        priv_searched = False
        if want_private and priv_exists:
            priv_searched = True
            lexical_rows.extend(
                _pg_lexical_query(
                    conn,
                    table_chunks="kb.user_chunks",
                    table_docs="kb.user_documents",
                    scope="private",
                    orig_terms=orig_terms,
                    all_terms=all_terms,
                    category=category,
                    limit=candidate_pool,
                    include_effective_date=False,
                    include_char_offsets=False,
                )
            )
            if query_vec is not None:
                vector_rows.extend(
                    _pg_vector_query(
                        conn,
                        table_chunks="kb.user_chunks",
                        table_docs="kb.user_documents",
                        scope="private",
                        query_vec=query_vec,
                        model=model,
                        category=category,
                        limit=candidate_pool,
                        include_effective_date=False,
                    )
                )

        if lexical_rows and vector_rows:
            mode = "pg_hybrid_rrf"
        elif vector_rows:
            mode = "pg_vector"
        else:
            mode = "pg_tsvector"

        if scope == "private":
            tier_scope = "private"
        elif scope == "public":
            tier_scope = "public"
        elif priv_searched:
            tier_scope = "public+private"
        else:
            tier_scope = "public"

        lexical_rows.sort(key=lambda pair: (-pair[1], pair[0]["chunk_id"]))
        vector_rows.sort(key=lambda pair: (-pair[1], pair[0]["chunk_id"]))
        return lexical_rows[:candidate_pool], vector_rows[:candidate_pool], mode, tier_scope
    except Exception:
        return None
    finally:
        conn.close()


def _search_memory(
    orig_terms: list[str],
    exp_terms: list[str],
    *,
    category: str | None,
    top_k: int,
    scope: str,
    query_vec: list[float] | None,
    chunk_vectors: dict[str, list[float]] | None = None,
    user_chunks: list[KBChunk] | None = None,
) -> tuple[list[tuple[dict, float]], list[tuple[dict, float]], str, str]:
    candidate_pool = max(top_k * 4, 16)
    chunks_with_scope: list[tuple[KBChunk, str]] = []
    if scope in {"all", "public"}:
        _, pub_chunks = load_corpus()
        for c in pub_chunks:
            if category is None or c.category == category:
                chunks_with_scope.append((c, "public"))
    if scope in {"all", "private"} and user_chunks:
        for c in user_chunks:
            if category is None or c.category == category:
                chunks_with_scope.append((c, "private"))

    lexical_rows, vector_rows = _memory_lexical_and_vector(
        orig_terms,
        exp_terms,
        chunks_with_scope,
        query_vec=query_vec,
        chunk_vectors=chunk_vectors,
        candidate_pool=candidate_pool,
    )
    if lexical_rows and vector_rows:
        mode = "memory_hybrid_rrf"
    elif vector_rows:
        mode = "memory_vector"
    else:
        mode = "memory_bm25"

    if scope == "private":
        tier_scope = "private"
    elif scope == "public":
        tier_scope = "public"
    elif user_chunks is not None:
        tier_scope = "public+private"
    else:
        tier_scope = "public"

    return lexical_rows, vector_rows, mode, tier_scope


def search(
    query: str,
    *,
    category: str | None = None,
    top_k: int = 4,
    scope: str = "all",
    history: Sequence[dict] | None = None,
    reranker: str | None = None,
    chunk_vectors: dict[str, list[float]] | None = None,
    user_chunks: list[KBChunk] | None = None,
) -> dict:
    cleaned_query = safe_text(query).strip()[:200]
    bounded_k = max(1, min(6, int(top_k)))
    norm_scope = scope if scope in {"all", "public", "private"} else "all"

    rewrite = rewrite_query(cleaned_query, history=history)
    orig_terms, exp_terms = _split_query_terms(cleaned_query, rewrite.rewritten_query)

    query_vec = None
    if embedding_configured():
        embedded = embed_texts([rewrite.rewritten_query or cleaned_query])
        if embedded:
            query_vec = embedded[0]

    pg_result = (
        None
        if (chunk_vectors is not None or user_chunks is not None)
        else _search_postgres(
            orig_terms,
            exp_terms,
            category=category,
            top_k=bounded_k,
            scope=norm_scope,
            query_vec=query_vec,
        )
    )
    if pg_result is not None:
        lexical_rows, vector_rows, mode, tier_scope = pg_result
    else:
        lexical_rows, vector_rows, mode, tier_scope = _search_memory(
            orig_terms,
            exp_terms,
            category=category,
            top_k=bounded_k,
            scope=norm_scope,
            query_vec=query_vec,
            chunk_vectors=chunk_vectors,
            user_chunks=user_chunks,
        )

    fused = _rrf_fuse(lexical_rows, vector_rows, max(bounded_k * 4, 16))
    deduped = _dedupe_parent_children(fused)
    reranked, reranker_used = rerank_candidates(
        cleaned_query,
        rewrite.rewritten_query,
        deduped,
        top_k=bounded_k,
        provider=reranker,
    )
    hits = [_row_to_hit(row) for row in reranked[:bounded_k]]

    return {
        "kind": "kb_search",
        "query": cleaned_query,
        "rewritten_query": rewrite.rewritten_query,
        "rewritten_terms": rewrite.expanded_terms,
        "category": category,
        "retrieval_mode": mode,
        "reranker": reranker_used,
        "tier_scope": tier_scope,
        "hit_count": len(hits),
        "hits": hits,
        "disclaimer": DISCLAIMER,
    }


def list_documents(
    category: str | None = None,
    *,
    scope: str = "all",
    owner_uuid=None,
) -> list[dict]:
    norm_scope = scope if scope in {"all", "public", "private"} else "all"
    result: list[dict] = []
    if norm_scope in {"all", "public"}:
        docs, all_chunks = load_corpus()
        chunk_counts = Counter(c.doc_id for c in all_chunks)
        for doc in docs:
            if category is None or doc.category == category:
                result.append(
                    {
                        "doc_id": doc.doc_id,
                        "title": doc.title,
                        "category": doc.category,
                        "version": doc.version,
                        "effective_date": doc.effective_date,
                        "scope": "public",
                        "chunk_count": chunk_counts.get(doc.doc_id, 0),
                    }
                )
    if norm_scope in {"all", "private"} and owner_uuid is not None:
        from .private_kb import list_user_documents

        result.extend(list_user_documents(owner_uuid, category=category))
    return result


def sync_to_postgres(conn, *, compute_embeddings: bool = True) -> dict:
    """Idempotently upsert the Markdown knowledge corpus into kb.documents and kb.chunks."""
    docs, chunks = load_corpus()
    doc_ids = [d.doc_id for d in docs]
    chunk_ids = [c.chunk_id for c in chunks]

    for doc in docs:
        conn.execute(
            """
            INSERT INTO kb.documents(doc_id, title, category, version, effective_date, content_hash, updated_at)
            VALUES (%s, %s, %s, %s, %s, %s, now())
            ON CONFLICT (doc_id) DO UPDATE SET
                title = EXCLUDED.title,
                category = EXCLUDED.category,
                version = EXCLUDED.version,
                effective_date = EXCLUDED.effective_date,
                content_hash = EXCLUDED.content_hash,
                updated_at = now()
            """,
            (
                doc.doc_id,
                doc.title,
                doc.category,
                doc.version,
                doc.effective_date,
                doc.content_hash,
            ),
        )

    existing_rows = conn.execute(
        "SELECT chunk_id, content_hash, embedding_model, embedding FROM kb.chunks"
    ).fetchall()
    existing = {row["chunk_id"]: row for row in existing_rows}

    model_name = active_embedding_model() if compute_embeddings else None
    to_embed: list[KBChunk] = []
    if model_name is not None:
        for chunk in chunks:
            prev = existing.get(chunk.chunk_id)
            if (
                prev is None
                or prev["content_hash"] != chunk.content_hash
                or prev["embedding_model"] != model_name
                or prev["embedding"] is None
            ):
                to_embed.append(chunk)

    embedded_map: dict[str, list[float]] = {}
    if to_embed and model_name is not None:
        for idx in range(0, len(to_embed), EMBED_BATCH_SIZE):
            batch = to_embed[idx : idx + EMBED_BATCH_SIZE]
            vectors = embed_texts([f"{c.title} {c.section_title}\n{c.content}" for c in batch])
            if vectors is not None and len(vectors) == len(batch):
                for chunk, vec in zip(batch, vectors):
                    embedded_map[chunk.chunk_id] = vec

    for chunk in chunks:
        prev = existing.get(chunk.chunk_id)
        if chunk.chunk_id in embedded_map:
            vec = embedded_map[chunk.chunk_id]
            vec_model = model_name
        elif prev is not None and prev["content_hash"] == chunk.content_hash:
            vec = prev["embedding"]
            vec_model = prev["embedding_model"]
        else:
            vec = None
            vec_model = None

        conn.execute(
            """
            INSERT INTO kb.chunks(
                chunk_id, doc_id, chunk_index, section_title, content,
                parent_id, parent_content, char_start, char_end,
                lex_tokens, lex_tsv, embedding, embedding_model, content_hash, updated_at
            )
            VALUES (
                %s, %s, %s, %s, %s,
                %s, %s, %s, %s,
                %s, to_tsvector('simple', %s), %s, %s, %s, now()
            )
            ON CONFLICT (chunk_id) DO UPDATE SET
                doc_id = EXCLUDED.doc_id,
                chunk_index = EXCLUDED.chunk_index,
                section_title = EXCLUDED.section_title,
                content = EXCLUDED.content,
                parent_id = EXCLUDED.parent_id,
                parent_content = EXCLUDED.parent_content,
                char_start = EXCLUDED.char_start,
                char_end = EXCLUDED.char_end,
                lex_tokens = EXCLUDED.lex_tokens,
                lex_tsv = EXCLUDED.lex_tsv,
                embedding = EXCLUDED.embedding,
                embedding_model = EXCLUDED.embedding_model,
                content_hash = EXCLUDED.content_hash,
                updated_at = now()
            """,
            (
                chunk.chunk_id,
                chunk.doc_id,
                chunk.chunk_index,
                chunk.section_title,
                chunk.content,
                chunk.parent_id,
                chunk.parent_content,
                chunk.char_start,
                chunk.char_end,
                chunk.lex_tokens,
                chunk.lex_tokens,
                vec,
                vec_model,
                chunk.content_hash,
            ),
        )

    if chunk_ids:
        conn.execute("DELETE FROM kb.chunks WHERE NOT (chunk_id = ANY(%s))", (chunk_ids,))
    if doc_ids:
        conn.execute("DELETE FROM kb.documents WHERE NOT (doc_id = ANY(%s))", (doc_ids,))
    return {
        "documents": len(docs),
        "chunks": len(chunks),
        "embedded_chunks": len(embedded_map),
        "embedding_model": model_name,
    }
