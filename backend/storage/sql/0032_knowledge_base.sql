-- Public read-only Demo Bank knowledge base; no tenant data and no RLS changes.
CREATE SCHEMA kb AUTHORIZATION banking_migrator;
REVOKE ALL ON SCHEMA kb FROM PUBLIC;
GRANT USAGE ON SCHEMA kb TO banking_runtime;

CREATE TABLE kb.documents (
 doc_id TEXT PRIMARY KEY,
 title TEXT NOT NULL,
 category TEXT NOT NULL,
 version TEXT NOT NULL,
 effective_date TEXT NOT NULL,
 content_hash TEXT NOT NULL CHECK(content_hash ~ '^[0-9a-f]{64}$'),
 created_at TIMESTAMPTZ NOT NULL DEFAULT now(),
 updated_at TIMESTAMPTZ NOT NULL DEFAULT now()
);

CREATE TABLE kb.chunks (
 chunk_id TEXT PRIMARY KEY,
 doc_id TEXT NOT NULL REFERENCES kb.documents(doc_id) ON DELETE CASCADE,
 chunk_index INTEGER NOT NULL CHECK(chunk_index > 0),
 section_title TEXT NOT NULL,
 content TEXT NOT NULL,
 lex_tokens TEXT NOT NULL,
 lex_tsv TSVECTOR NOT NULL,
 embedding DOUBLE PRECISION[],
 embedding_model TEXT,
 content_hash TEXT NOT NULL CHECK(content_hash ~ '^[0-9a-f]{64}$'),
 created_at TIMESTAMPTZ NOT NULL DEFAULT now(),
 updated_at TIMESTAMPTZ NOT NULL DEFAULT now(),
 UNIQUE(doc_id, chunk_index)
);

CREATE INDEX kb_chunks_doc_idx ON kb.chunks(doc_id);
CREATE INDEX kb_chunks_lex_tsv_idx ON kb.chunks USING GIN (lex_tsv);

REVOKE ALL ON kb.documents, kb.chunks FROM PUBLIC;
GRANT SELECT ON kb.documents, kb.chunks TO banking_runtime;
