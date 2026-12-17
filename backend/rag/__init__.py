"""Demo Bank public Knowledge Base RAG module."""

from .corpus import KBChunk, KBDocument, load_corpus
from .service import list_documents, search, sync_to_postgres

__all__ = [
    "KBChunk",
    "KBDocument",
    "list_documents",
    "load_corpus",
    "search",
    "sync_to_postgres",
]
