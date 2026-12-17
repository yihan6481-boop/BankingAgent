"""Load and parent-child chunk the Demo Bank Markdown knowledge base corpus."""

from dataclasses import dataclass
from functools import lru_cache
import hashlib
from pathlib import Path
import re

from .tokenizer import to_lex_string

CORPUS_DIR = Path(__file__).with_name("corpus")
MAX_SECTION_CHARS = 700
MAX_PARENT_CHARS = 1400
CHILD_TARGET_CHARS = 380
CHILD_MAX_CHARS = 420
CHILD_MIN_CHARS = 280
CHILD_OVERLAP_CHARS = 60

_SENTENCE_BREAK_RE = re.compile(r"(?:\n\n|\n|[。！？；.!?;])")


@dataclass(frozen=True)
class KBDocument:
    doc_id: str
    title: str
    category: str
    version: str
    effective_date: str
    content_hash: str
    source_path: str


@dataclass(frozen=True)
class KBChunk:
    chunk_id: str
    doc_id: str
    chunk_index: int
    title: str
    category: str
    version: str
    effective_date: str
    section_title: str
    content: str
    lex_tokens: str
    content_hash: str
    parent_id: str = ""
    parent_content: str = ""
    char_start: int = 0
    char_end: int = 0


def _parse_frontmatter(raw: str, path: Path) -> tuple[dict[str, str], str]:
    lines = raw.splitlines()
    try:
        sep = lines.index("---")
    except ValueError:
        raise ValueError(f"Missing frontmatter separator '---' in {path}") from None
    meta: dict[str, str] = {}
    for line in lines[:sep]:
        stripped = line.strip()
        if not stripped or ":" not in stripped:
            continue
        key, value = stripped.split(":", 1)
        meta[key.strip()] = value.strip()
    required = ("doc_id", "title", "category", "version", "effective_date")
    for key in required:
        if not meta.get(key):
            raise ValueError(f"Missing required metadata '{key}' in {path}")
    body = "\n".join(lines[sep + 1 :]).strip()
    if not body:
        raise ValueError(f"Empty document body in {path}")
    return meta, body


def _extract_sections_with_offsets(body: str, title: str) -> list[tuple[str, int, str]]:
    """Split Markdown body on `## ` headings while tracking character offsets in `body`."""
    sections: list[tuple[str, int, str]] = []
    heading = title
    buf: list[str] = []
    buf_start: int | None = None
    pos = 0
    for line in body.splitlines(keepends=True):
        stripped = line.rstrip("\r\n")
        if stripped.startswith("## "):
            if buf and buf_start is not None:
                raw_sec = "".join(buf)
                trimmed = raw_sec.strip()
                if trimmed:
                    lead = len(raw_sec) - len(raw_sec.lstrip())
                    sections.append((heading, buf_start + lead, trimmed))
            heading = stripped[3:].strip() or title
            buf = []
            buf_start = None
        else:
            if buf_start is None:
                buf_start = pos
            buf.append(line)
        pos += len(line)
    if buf and buf_start is not None:
        raw_sec = "".join(buf)
        trimmed = raw_sec.strip()
        if trimmed:
            lead = len(raw_sec) - len(raw_sec.lstrip())
            sections.append((heading, buf_start + lead, trimmed))
    if not sections and body.strip():
        lead = len(body) - len(body.lstrip())
        sections.append((title, lead, body.strip()))
    return sections


def _find_split_point(text: str, start: int, min_end: int, max_end: int) -> int:
    if max_end >= len(text):
        return len(text)
    window = text[min_end:max_end]
    # Prefer paragraph breaks, then newlines, then sentence punctuation.
    for sep in ("\n\n", "\n"):
        idx = window.rfind(sep)
        if idx != -1:
            return min_end + idx + len(sep)
    best = -1
    for m in _SENTENCE_BREAK_RE.finditer(window):
        best = m.end()
    if best > 0:
        return min_end + best
    return max_end


def _split_parent_windows(
    text: str, base_offset: int, limit: int = MAX_PARENT_CHARS
) -> list[tuple[int, str]]:
    if len(text) <= limit:
        return [(base_offset, text)]
    windows: list[tuple[int, str]] = []
    cur = 0
    n = len(text)
    while cur < n:
        if n - cur <= limit:
            part = text[cur:].strip()
            if part:
                lead = len(text[cur:]) - len(text[cur:].lstrip())
                windows.append((base_offset + cur + lead, part))
            break
        end = _find_split_point(text, cur, cur + int(limit * 0.6), cur + limit)
        if end <= cur:
            end = min(n, cur + limit)
        raw_part = text[cur:end]
        part = raw_part.strip()
        if part:
            lead = len(raw_part) - len(raw_part.lstrip())
            windows.append((base_offset + cur + lead, part))
        cur = end
    return windows or [(base_offset, text)]


def _split_child_windows(
    parent_text: str,
    parent_offset: int,
    *,
    min_chars: int = CHILD_MIN_CHARS,
    target_chars: int = CHILD_TARGET_CHARS,
    max_chars: int = CHILD_MAX_CHARS,
    overlap: int = CHILD_OVERLAP_CHARS,
) -> list[tuple[int, int, str]]:
    if len(parent_text) <= max_chars:
        return [(parent_offset, parent_offset + len(parent_text), parent_text)]

    children: list[tuple[int, int, str]] = []
    cur = 0
    n = len(parent_text)
    while cur < n:
        if n - cur <= max_chars:
            raw_part = parent_text[cur:]
            part = raw_part.strip()
            if part:
                lead = len(raw_part) - len(raw_part.lstrip())
                start = parent_offset + cur + lead
                children.append((start, start + len(part), part))
            break
        end = _find_split_point(parent_text, cur, min(n, cur + min_chars), min(n, cur + max_chars))
        if end <= cur:
            end = min(n, cur + target_chars)
        # Avoid leaving a tiny trailing sliver.
        if 0 < n - end < 80 and end - cur <= max_chars - 20:
            end = n
        raw_part = parent_text[cur:end]
        part = raw_part.strip()
        if part:
            lead = len(raw_part) - len(raw_part.lstrip())
            start = parent_offset + cur + lead
            children.append((start, start + len(part), part))
        if end >= n:
            break
        next_cur = max(cur + 1, end - overlap)
        # Advance past leading whitespace so overlap starts cleanly.
        while next_cur < end and parent_text[next_cur].isspace():
            next_cur += 1
        cur = next_cur
    return children


def build_parent_child_chunks(
    *,
    doc_id: str,
    title: str,
    category: str,
    version: str,
    effective_date: str,
    body: str,
) -> list[KBChunk]:
    """Chunk a document body into bounded parent windows and overlapping child chunks."""
    chunks: list[KBChunk] = []
    p_idx = 0
    c_idx = 0
    for section_title, sec_offset, sec_text in _extract_sections_with_offsets(body, title):
        for p_offset, parent_text in _split_parent_windows(sec_text, sec_offset):
            p_idx += 1
            parent_id = f"{doc_id}#p{p_idx}"
            for c_start, c_end, child_text in _split_child_windows(parent_text, p_offset):
                c_idx += 1
                chunk_id = f"{doc_id}#s{c_idx}"
                lex_source = f"{title} {section_title} {child_text}"
                chunk_hash = hashlib.sha256(
                    f"{chunk_id}:{version}:{section_title}:{parent_id}:{child_text}".encode("utf-8")
                ).hexdigest()
                chunks.append(
                    KBChunk(
                        chunk_id=chunk_id,
                        doc_id=doc_id,
                        chunk_index=c_idx,
                        title=title,
                        category=category,
                        version=version,
                        effective_date=effective_date,
                        section_title=section_title,
                        content=child_text,
                        lex_tokens=to_lex_string(lex_source, filter_stopwords=False),
                        content_hash=chunk_hash,
                        parent_id=parent_id,
                        parent_content=parent_text,
                        char_start=c_start,
                        char_end=c_end,
                    )
                )
    return chunks


@lru_cache(maxsize=4)
def load_corpus(directory: str | None = None) -> tuple[list[KBDocument], list[KBChunk]]:
    target = Path(directory) if directory else CORPUS_DIR
    documents: list[KBDocument] = []
    chunks: list[KBChunk] = []
    seen_doc_ids: set[str] = set()
    for path in sorted(target.glob("*.md")):
        raw = path.read_text(encoding="utf-8-sig")
        meta, body = _parse_frontmatter(raw, path)
        doc_id = meta["doc_id"]
        if doc_id in seen_doc_ids:
            raise ValueError(f"Duplicate doc_id {doc_id}")
        seen_doc_ids.add(doc_id)
        doc_hash = hashlib.sha256(raw.encode("utf-8")).hexdigest()
        documents.append(
            KBDocument(
                doc_id=doc_id,
                title=meta["title"],
                category=meta["category"],
                version=meta["version"],
                effective_date=meta["effective_date"],
                content_hash=doc_hash,
                source_path=str(path),
            )
        )
        chunks.extend(
            build_parent_child_chunks(
                doc_id=doc_id,
                title=meta["title"],
                category=meta["category"],
                version=meta["version"],
                effective_date=meta["effective_date"],
                body=body,
            )
        )
    return documents, chunks
