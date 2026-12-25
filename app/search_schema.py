"""Search tables, triggers and the mask guard.

Applied only by app.schema_migrations. Imports nothing from app.storage or
app.search, which both depend on the migrations.
"""

from __future__ import annotations

import sqlite3

SEARCH_SCHEMA_SQL = """
CREATE TABLE IF NOT EXISTS search_documents (
    document_id INTEGER PRIMARY KEY AUTOINCREMENT,
    document_key TEXT NOT NULL UNIQUE,
    source_kind TEXT NOT NULL,
    source_id TEXT NOT NULL,
    session_id TEXT,
    group_id TEXT NOT NULL,
    title TEXT NOT NULL,
    subtitle TEXT NOT NULL DEFAULT '',
    content TEXT NOT NULL,
    source_timestamp INTEGER NOT NULL,
    content_hash TEXT NOT NULL,
    updated_at INTEGER NOT NULL
);
CREATE VIRTUAL TABLE IF NOT EXISTS search_documents_fts USING fts5(
    title, content, content='search_documents',
    content_rowid='document_id', tokenize='unicode61 remove_diacritics 2'
);
CREATE TRIGGER IF NOT EXISTS search_documents_ai AFTER INSERT ON search_documents BEGIN
    INSERT INTO search_documents_fts(rowid, title, content)
    VALUES (new.document_id, new.title, new.content);
END;
CREATE TRIGGER IF NOT EXISTS search_documents_ad AFTER DELETE ON search_documents BEGIN
    INSERT INTO search_documents_fts(search_documents_fts, rowid, title, content)
    VALUES ('delete', old.document_id, old.title, old.content);
END;
CREATE TRIGGER IF NOT EXISTS search_documents_au AFTER UPDATE ON search_documents BEGIN
    INSERT INTO search_documents_fts(search_documents_fts, rowid, title, content)
    VALUES ('delete', old.document_id, old.title, old.content);
    INSERT INTO search_documents_fts(rowid, title, content)
    VALUES (new.document_id, new.title, new.content);
END;
CREATE TABLE IF NOT EXISTS search_dirty_documents (
    document_key TEXT PRIMARY KEY, changed_at INTEGER NOT NULL
);
CREATE TABLE IF NOT EXISTS search_source_revision (
    singleton INTEGER PRIMARY KEY CHECK(singleton = 1),
    revision INTEGER NOT NULL DEFAULT 0,
    synced_revision INTEGER NOT NULL DEFAULT -1
);
INSERT OR IGNORE INTO search_source_revision(singleton) VALUES (1);
CREATE TRIGGER IF NOT EXISTS search_source_exchanges_ai
AFTER INSERT ON exchanges BEGIN
    UPDATE search_source_revision SET revision=revision+1 WHERE singleton=1;
END;
CREATE TRIGGER IF NOT EXISTS search_source_exchanges_au
AFTER UPDATE ON exchanges BEGIN
    UPDATE search_source_revision SET revision=revision+1 WHERE singleton=1;
END;
CREATE TRIGGER IF NOT EXISTS search_source_exchanges_ad
AFTER DELETE ON exchanges BEGIN
    UPDATE search_source_revision SET revision=revision+1 WHERE singleton=1;
END;
CREATE TRIGGER IF NOT EXISTS search_source_sessions_ai
AFTER INSERT ON sessions BEGIN
    UPDATE search_source_revision SET revision=revision+1 WHERE singleton=1;
END;
CREATE TRIGGER IF NOT EXISTS search_source_sessions_au
AFTER UPDATE ON sessions BEGIN
    UPDATE search_source_revision SET revision=revision+1 WHERE singleton=1;
END;
CREATE TRIGGER IF NOT EXISTS search_source_sessions_ad
AFTER DELETE ON sessions BEGIN
    UPDATE search_source_revision SET revision=revision+1 WHERE singleton=1;
END;
CREATE TRIGGER IF NOT EXISTS search_source_files_ai
AFTER INSERT ON session_files BEGIN
    UPDATE search_source_revision SET revision=revision+1 WHERE singleton=1;
END;
CREATE TRIGGER IF NOT EXISTS search_source_files_au
AFTER UPDATE ON session_files BEGIN
    UPDATE search_source_revision SET revision=revision+1 WHERE singleton=1;
END;
CREATE TRIGGER IF NOT EXISTS search_source_files_ad
AFTER DELETE ON session_files BEGIN
    UPDATE search_source_revision SET revision=revision+1 WHERE singleton=1;
END;
CREATE TABLE IF NOT EXISTS search_vector_chunks (
    chunk_id INTEGER PRIMARY KEY AUTOINCREMENT,
    generation INTEGER NOT NULL, document_key TEXT NOT NULL,
    chunk_index INTEGER NOT NULL, content TEXT NOT NULL,
    token_count INTEGER NOT NULL, embedding BLOB NOT NULL,
    UNIQUE(generation, document_key, chunk_index)
);
CREATE INDEX IF NOT EXISTS idx_search_vector_generation
    ON search_vector_chunks(generation, document_key);
CREATE TABLE IF NOT EXISTS search_index_state (
    singleton INTEGER PRIMARY KEY CHECK(singleton = 1),
    active_generation INTEGER, status TEXT NOT NULL DEFAULT 'empty',
    document_count INTEGER NOT NULL DEFAULT 0,
    chunk_count INTEGER NOT NULL DEFAULT 0,
    processed_count INTEGER NOT NULL DEFAULT 0,
    queued_at INTEGER, started_at INTEGER, completed_at INTEGER,
    last_error TEXT, cancel_requested INTEGER NOT NULL DEFAULT 0,
    index_config_hash TEXT,
    auto_rebuild_suppressed INTEGER NOT NULL DEFAULT 0
);
INSERT OR IGNORE INTO search_index_state(singleton) VALUES (1);
"""

# Columns added after the tables first shipped: (table, column, declaration).
SEARCH_LATER_COLUMNS = (
    ("search_index_state", "index_config_hash", "TEXT"),
    ("search_index_state", "auto_rebuild_suppressed", "INTEGER NOT NULL DEFAULT 0"),
    ("search_index_state", "embedding_signature", "TEXT"),
    ("search_index_state", "reused_count", "INTEGER NOT NULL DEFAULT 0"),
    ("search_index_state", "embedded_count", "INTEGER NOT NULL DEFAULT 0"),
    ("search_vector_chunks", "input_hash", "TEXT"),
)


def install_mask_guard(conn: sqlite3.Connection) -> None:
    # Keep the owner's FTS content intact. Existing vector generations may
    # already contain raw answers, even with automatic rebuilds disabled.
    columns = {row[1] for row in conn.execute("PRAGMA table_info(search_source_revision)")}
    if "mask_revision" not in columns:
        conn.execute("ALTER TABLE search_source_revision ADD COLUMN mask_revision INTEGER NOT NULL DEFAULT 0")
        conn.execute(
            """INSERT OR REPLACE INTO search_dirty_documents(document_key,changed_at)
               SELECT 'exchange:' || exchange_id, CAST(strftime('%s','now') AS INTEGER) FROM exchanges
               WHERE assistant_masked_at IS NOT NULL"""
        )
        conn.execute(
            """DELETE FROM search_vector_chunks WHERE document_key IN
               (SELECT 'exchange:' || exchange_id FROM exchanges WHERE assistant_masked_at IS NOT NULL)"""
        )
    # Invalidate inside the mask transaction, including any staging generation.
    conn.execute(
        """CREATE TRIGGER IF NOT EXISTS search_exchange_visibility
           AFTER UPDATE OF assistant_masked_at ON exchanges
           WHEN OLD.assistant_masked_at IS NOT NEW.assistant_masked_at BEGIN
             UPDATE search_source_revision SET mask_revision=mask_revision+1 WHERE singleton=1;
             DELETE FROM search_vector_chunks WHERE document_key='exchange:' || NEW.exchange_id;
             INSERT OR REPLACE INTO search_dirty_documents(document_key,changed_at)
               VALUES ('exchange:' || NEW.exchange_id, CAST(strftime('%s','now') AS INTEGER));
           END"""
    )
