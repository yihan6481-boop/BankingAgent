"""Tenant-isolated private knowledge base ingestion, listing, inspection, and cascade deletion."""

from contextlib import contextmanager
from datetime import date
import hashlib
import io
from pathlib import Path
from uuid import UUID, uuid4

from dialogue.projection import safe_text
from storage.config import pg02_enabled
from storage.errors import StorageError
from storage.pg02 import store as pg_store

from .corpus import KBChunk, build_parent_child_chunks, load_corpus
from .embeddings import active_embedding_model, embed_texts

MAX_UPLOAD_BYTES = 5 * 1024 * 1024
MAX_EXTRACTED_CHARS = 200_000
EMBED_BATCH_SIZE = 24
ALLOWED_FORMATS = frozenset({"md", "txt", "pdf"})


class PrivateKBError(Exception):
    def __init__(self, code: str, message: str, status: int = 400):
        super().__init__(message)
        self.code = code
        self.message = message
        self.status = status


@contextmanager
def owner_transaction(owner_uuid: UUID | str):
    with pg_store()._pool.connection() as conn, conn.transaction():
        conn.execute("SELECT set_config('banking.owner_id', %s, true)", (str(owner_uuid),))
        yield conn


def _embed_in_batches(chunks: list[KBChunk]) -> tuple[dict[str, list[float]], str | None]:
    model_name = active_embedding_model()
    if model_name is None or not chunks:
        return {}, None
    embedded: dict[str, list[float]] = {}
    for idx in range(0, len(chunks), EMBED_BATCH_SIZE):
        batch = chunks[idx : idx + EMBED_BATCH_SIZE]
        texts = [f"{c.title} {c.section_title}\n{c.content}" for c in batch]
        vectors = embed_texts(texts)
        if not vectors or len(vectors) != len(batch):
            return {}, None
        for chunk, vec in zip(batch, vectors):
            embedded[chunk.chunk_id] = vec
    return embedded, model_name


def extract_text_from_upload(filename: str, data: bytes) -> tuple[str, str]:
    """Validate format/size and extract sanitized plain text from .md/.txt/.pdf."""
    clean_name = Path(filename or "").name.strip()
    if not clean_name:
        raise PrivateKBError("invalid_filename", "文件名不能为空", 400)
    ext = Path(clean_name).suffix.lower().lstrip(".")
    if ext not in ALLOWED_FORMATS:
        raise PrivateKBError(
            "unsupported_format",
            "仅支持上传 .md、.txt 或 .pdf 格式文件",
            400,
        )
    if not data:
        raise PrivateKBError("empty_file", "上传文件不能为空", 400)
    if len(data) > MAX_UPLOAD_BYTES:
        raise PrivateKBError("file_too_large", "文件大小不能超过 5 MiB", 413)

    if ext == "pdf":
        try:
            from pypdf import PdfReader

            reader = PdfReader(io.BytesIO(data))
            pages = [(page.extract_text() or "").strip() for page in reader.pages]
            raw_text = "\n\n".join(p for p in pages if p)
        except Exception:
            raise PrivateKBError("pdf_parse_failed", "无法解析 PDF 文件内容", 422) from None
    else:
        raw_text = ""
        decoded = False
        for encoding in ("utf-8-sig", "gb18030"):
            try:
                raw_text = data.decode(encoding)
                decoded = True
                break
            except UnicodeDecodeError:
                continue
        if not decoded:
            raise PrivateKBError("decode_failed", "文本编码不支持，请使用 UTF-8 或 GB18030", 422)

    cleaned = safe_text(raw_text.replace("\x00", "")).strip()
    if not cleaned:
        raise PrivateKBError("empty_document", "未能从文件中提取到有效文本内容", 422)
    if len(cleaned) > MAX_EXTRACTED_CHARS:
        raise PrivateKBError(
            "document_too_long",
            f"提取文本超过最大长度限制（{MAX_EXTRACTED_CHARS} 字符）",
            413,
        )
    return ext, cleaned


def _format_private_doc_row(row: dict) -> dict:
    created = row.get("created_at")
    effective_date = (
        created.date().isoformat()
        if hasattr(created, "date")
        else str(created)[:10]
        if created
        else date.today().isoformat()
    )
    return {
        "doc_id": row["doc_id"],
        "title": safe_text(row["title"]),
        "category": row["category"],
        "version": row["version"],
        "effective_date": effective_date,
        "scope": "private",
        "filename": row["filename"],
        "source_format": row["source_format"],
        "char_count": int(row["char_count"]),
        "chunk_count": int(row["chunk_count"]),
        "content_hash": row["content_hash"],
    }


def ingest_user_document(
    owner_uuid: UUID | str,
    *,
    filename: str,
    data: bytes,
    title: str | None = None,
    category: str = "faq",
    version: str = "1.0",
) -> dict:
    """Validate, sanitize, parent-child chunk, embed, and persist a tenant private document."""
    source_format, cleaned_text = extract_text_from_upload(filename, data)
    clean_filename = Path(filename).name.strip()[:180]
    raw_title = title.strip() if title and title.strip() else Path(clean_filename).stem
    effective_title = (safe_text(raw_title).strip() or "未命名文档")[:160]
    effective_category = (category or "faq").strip()[:40] or "faq"
    effective_version = safe_text(version or "1.0").strip()[:40] or "1.0"

    doc_id = f"usr_{uuid4().hex[:16]}"
    today_str = date.today().isoformat()
    content_hash = hashlib.sha256(cleaned_text.encode("utf-8")).hexdigest()

    chunks = build_parent_child_chunks(
        doc_id=doc_id,
        title=effective_title,
        category=effective_category,
        version=effective_version,
        effective_date=today_str,
        body=cleaned_text,
    )
    embedded_map, model_name = _embed_in_batches(chunks)

    with owner_transaction(owner_uuid) as conn:
        doc_row = conn.execute(
            """
            INSERT INTO kb.user_documents(
                doc_id, owner_uuid, title, filename, source_format,
                category, version, content_hash, char_count, chunk_count
            )
            VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s)
            RETURNING doc_id, title, filename, source_format, category, version,
                      content_hash, char_count, chunk_count, created_at, updated_at
            """,
            (
                doc_id,
                str(owner_uuid),
                effective_title,
                clean_filename,
                source_format,
                effective_category,
                effective_version,
                content_hash,
                len(cleaned_text),
                len(chunks),
            ),
        ).fetchone()

        for chunk in chunks:
            vec = embedded_map.get(chunk.chunk_id)
            vec_model = model_name if vec is not None else None
            conn.execute(
                """
                INSERT INTO kb.user_chunks(
                    chunk_id, owner_uuid, doc_id, chunk_index, section_title,
                    content, parent_id, parent_content, lex_tokens, lex_tsv,
                    embedding, embedding_model, content_hash
                )
                VALUES (
                    %s, %s, %s, %s, %s,
                    %s, %s, %s, %s, to_tsvector('simple', %s),
                    %s, %s, %s
                )
                """,
                (
                    chunk.chunk_id,
                    str(owner_uuid),
                    doc_id,
                    chunk.chunk_index,
                    chunk.section_title,
                    chunk.content,
                    chunk.parent_id,
                    chunk.parent_content,
                    chunk.lex_tokens,
                    chunk.lex_tokens,
                    vec,
                    vec_model,
                    chunk.content_hash,
                ),
            )
    return _format_private_doc_row(dict(doc_row))


def list_user_documents(owner_uuid: UUID | str, category: str | None = None) -> list[dict]:
    if not pg02_enabled():
        return []
    with owner_transaction(owner_uuid) as conn:
        if category:
            rows = conn.execute(
                """
                SELECT doc_id, title, filename, source_format, category, version,
                       content_hash, char_count, chunk_count, created_at, updated_at
                  FROM kb.user_documents
                 WHERE category = %s
                 ORDER BY updated_at DESC, doc_id ASC
                """,
                (category,),
            ).fetchall()
        else:
            rows = conn.execute(
                """
                SELECT doc_id, title, filename, source_format, category, version,
                       content_hash, char_count, chunk_count, created_at, updated_at
                  FROM kb.user_documents
                 ORDER BY updated_at DESC, doc_id ASC
                """
            ).fetchall()
    return [_format_private_doc_row(dict(r)) for r in rows]


def get_document_detail(owner_uuid: UUID | str | None, doc_id: str) -> dict:
    # Private tenant document check
    if doc_id.startswith("usr_"):
        if owner_uuid is None or not pg02_enabled():
            raise PrivateKBError("storage_unavailable", "私有知识库需要数据库连接", 503)
        with owner_transaction(owner_uuid) as conn:
            doc_row = conn.execute(
                """
                SELECT doc_id, title, filename, source_format, category, version,
                       content_hash, char_count, chunk_count, created_at, updated_at
                  FROM kb.user_documents
                 WHERE doc_id = %s
                """,
                (doc_id,),
            ).fetchone()
            if doc_row is None:
                raise PrivateKBError("document_not_found", "未找到指定私有文档", 404)
            chunk_rows = conn.execute(
                """
                SELECT chunk_id, doc_id, chunk_index, section_title, content,
                       parent_id, parent_content
                  FROM kb.user_chunks
                 WHERE doc_id = %s
                 ORDER BY chunk_index ASC
                """,
                (doc_id,),
            ).fetchall()
        doc = _format_private_doc_row(dict(doc_row))
        chunks = [
            {
                "chunk_id": r["chunk_id"],
                "doc_id": r["doc_id"],
                "chunk_index": int(r["chunk_index"]),
                "section_title": safe_text(r["section_title"]),
                "content": safe_text(r["content"]),
                "parent_id": r["parent_id"],
                "parent_content": safe_text(r["parent_content"]),
                "scope": "private",
            }
            for r in chunk_rows
        ]
        return {"document": doc, "chunks": chunks}

    # Public KB lookup: prefer PG if populated, fallback to in-memory corpus.
    if pg02_enabled() and owner_uuid is not None:
        try:
            with owner_transaction(owner_uuid) as conn:
                doc_row = conn.execute(
                    """
                    SELECT doc_id, title, category, version, effective_date, content_hash
                      FROM kb.documents
                     WHERE doc_id = %s
                    """,
                    (doc_id,),
                ).fetchone()
                if doc_row is not None:
                    chunk_rows = conn.execute(
                        """
                        SELECT chunk_id, doc_id, chunk_index, section_title, content,
                               parent_id, parent_content, char_start, char_end
                          FROM kb.chunks
                         WHERE doc_id = %s
                         ORDER BY chunk_index ASC
                        """,
                        (doc_id,),
                    ).fetchall()
                    doc = {
                        "doc_id": doc_row["doc_id"],
                        "title": safe_text(doc_row["title"]),
                        "category": doc_row["category"],
                        "version": doc_row["version"],
                        "effective_date": doc_row["effective_date"],
                        "scope": "public",
                        "content_hash": doc_row["content_hash"],
                        "chunk_count": len(chunk_rows),
                    }
                    chunks = [
                        {
                            "chunk_id": r["chunk_id"],
                            "doc_id": r["doc_id"],
                            "chunk_index": int(r["chunk_index"]),
                            "section_title": safe_text(r["section_title"]),
                            "content": safe_text(r["content"]),
                            "parent_id": r["parent_id"],
                            "parent_content": safe_text(r["parent_content"]),
                            "char_start": int(r.get("char_start") or 0),
                            "char_end": int(r.get("char_end") or 0),
                            "scope": "public",
                        }
                        for r in chunk_rows
                    ]
                    return {"document": doc, "chunks": chunks}
        except StorageError:
            pass

    docs, all_chunks = load_corpus()
    pub_doc = next((d for d in docs if d.doc_id == doc_id), None)
    if pub_doc is None:
        raise PrivateKBError("document_not_found", "未找到指定知识库文档", 404)
    pub_chunks = [c for c in all_chunks if c.doc_id == doc_id]
    return {
        "document": {
            "doc_id": pub_doc.doc_id,
            "title": safe_text(pub_doc.title),
            "category": pub_doc.category,
            "version": pub_doc.version,
            "effective_date": pub_doc.effective_date,
            "scope": "public",
            "content_hash": pub_doc.content_hash,
            "chunk_count": len(pub_chunks),
        },
        "chunks": [
            {
                "chunk_id": c.chunk_id,
                "doc_id": c.doc_id,
                "chunk_index": c.chunk_index,
                "section_title": safe_text(c.section_title),
                "content": safe_text(c.content),
                "parent_id": c.parent_id,
                "parent_content": safe_text(c.parent_content),
                "char_start": c.char_start,
                "char_end": c.char_end,
                "scope": "public",
            }
            for c in pub_chunks
        ],
    }


def delete_user_document(owner_uuid: UUID | str, doc_id: str) -> dict:
    with owner_transaction(owner_uuid) as conn:
        row = conn.execute(
            "DELETE FROM kb.user_documents WHERE doc_id = %s RETURNING doc_id",
            (doc_id,),
        ).fetchone()
    if row is None:
        raise PrivateKBError("document_not_found", "未找到指定私有文档或无权删除", 404)
    return {"deleted": True, "doc_id": row["doc_id"]}
