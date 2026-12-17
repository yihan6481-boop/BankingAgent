-- KB V2: Parent-Child columns on public chunks + RLS-isolated per-tenant user documents/chunks.
ALTER TABLE kb.chunks
 ADD COLUMN parent_id TEXT NOT NULL DEFAULT '',
 ADD COLUMN parent_content TEXT NOT NULL DEFAULT '',
 ADD COLUMN char_start INTEGER NOT NULL DEFAULT 0,
 ADD COLUMN char_end INTEGER NOT NULL DEFAULT 0;

CREATE TABLE kb.user_documents (
 doc_id TEXT PRIMARY KEY,
 owner_uuid UUID NOT NULL DEFAULT core.require_owner() REFERENCES core.users(id),
 title TEXT NOT NULL CHECK(length(trim(title)) BETWEEN 1 AND 160),
 filename TEXT NOT NULL CHECK(length(trim(filename)) BETWEEN 1 AND 180),
 source_format TEXT NOT NULL CHECK(source_format IN ('md','txt','pdf')),
 category TEXT NOT NULL CHECK(length(trim(category)) BETWEEN 1 AND 40),
 version TEXT NOT NULL CHECK(length(trim(version)) BETWEEN 1 AND 40),
 content_hash TEXT NOT NULL CHECK(content_hash ~ '^[0-9a-f]{64}$'),
 char_count INTEGER NOT NULL CHECK(char_count >= 0),
 chunk_count INTEGER NOT NULL CHECK(chunk_count >= 0),
 created_at TIMESTAMPTZ NOT NULL DEFAULT now(),
 updated_at TIMESTAMPTZ NOT NULL DEFAULT now(),
 UNIQUE(owner_uuid, doc_id)
);

CREATE TABLE kb.user_chunks (
 chunk_id TEXT PRIMARY KEY,
 owner_uuid UUID NOT NULL DEFAULT core.require_owner(),
 doc_id TEXT NOT NULL,
 chunk_index INTEGER NOT NULL CHECK(chunk_index > 0),
 section_title TEXT NOT NULL,
 content TEXT NOT NULL,
 parent_id TEXT NOT NULL,
 parent_content TEXT NOT NULL,
 lex_tokens TEXT NOT NULL,
 lex_tsv TSVECTOR NOT NULL,
 embedding DOUBLE PRECISION[],
 embedding_model TEXT,
 content_hash TEXT NOT NULL CHECK(content_hash ~ '^[0-9a-f]{64}$'),
 created_at TIMESTAMPTZ NOT NULL DEFAULT now(),
 updated_at TIMESTAMPTZ NOT NULL DEFAULT now(),
 FOREIGN KEY(owner_uuid, doc_id) REFERENCES kb.user_documents(owner_uuid, doc_id) ON DELETE CASCADE,
 UNIQUE(owner_uuid, doc_id, chunk_index)
);

CREATE INDEX kb_user_docs_owner_idx ON kb.user_documents(owner_uuid, updated_at DESC);
CREATE INDEX kb_user_chunks_owner_doc_idx ON kb.user_chunks(owner_uuid, doc_id);
CREATE INDEX kb_user_chunks_lex_tsv_idx ON kb.user_chunks USING GIN (lex_tsv);

ALTER TABLE kb.user_documents ENABLE ROW LEVEL SECURITY;
ALTER TABLE kb.user_documents FORCE ROW LEVEL SECURITY;
ALTER TABLE kb.user_chunks ENABLE ROW LEVEL SECURITY;
ALTER TABLE kb.user_chunks FORCE ROW LEVEL SECURITY;

CREATE POLICY owner_scope ON kb.user_documents TO banking_runtime
 USING(owner_uuid = core.require_owner()) WITH CHECK(owner_uuid = core.require_owner());
CREATE POLICY migration_scope ON kb.user_documents TO banking_migrator USING(true) WITH CHECK(true);

CREATE POLICY owner_scope ON kb.user_chunks TO banking_runtime
 USING(owner_uuid = core.require_owner()) WITH CHECK(owner_uuid = core.require_owner());
CREATE POLICY migration_scope ON kb.user_chunks TO banking_migrator USING(true) WITH CHECK(true);

REVOKE ALL ON kb.user_documents, kb.user_chunks FROM PUBLIC;
GRANT SELECT, INSERT, UPDATE, DELETE ON kb.user_documents, kb.user_chunks TO banking_runtime;
