"""Databases as older Bridges left them, for upgrade tests."""

from __future__ import annotations

import sqlite3
from contextlib import closing
from pathlib import Path

AUGUST_SCHEMA = Path(__file__).parent / "fixtures" / "schema_v2_2026_08.sql"


def create_august_database(path: Path) -> None:
    """The structure of 2026-08-10 with a row wherever the upgrade changes or must keep data."""
    with closing(sqlite3.connect(path)) as conn:
        conn.executescript(AUGUST_SCHEMA.read_text(encoding="utf-8"))
        conn.executescript(
            """
            INSERT INTO schema_migrations(version, applied_at) VALUES (1, 1), (2, 2);
            INSERT INTO search_source_revision(singleton) VALUES (1);
            INSERT INTO search_index_state(singleton) VALUES (1);
            INSERT INTO session_groups(group_id, name, color, icon_key, sort_order, is_system, created_at, updated_at)
                VALUES ('uncategorized', 'Uncategorized', '#8b93a7', 'folder', 0, 1, 1, 1),
                       ('work', 'Work', '#3b82f6', 'folder', 10, 1, 1, 1);
            INSERT INTO sessions(session_id, title, group_id, context_pack_id, created_at, updated_at)
                VALUES ('s1', 'August session', 'work', 'manual-context', 100, 100);
            INSERT INTO exchanges(exchange_id, session_id, model_name, user_message, assistant_response,
                                  assistant_created_at, created_at, assistant_masked_at)
                VALUES (1, 's1', 'Claude', 'visible question', 'visible answer', 101, 100, NULL),
                       (2, 's1', 'ChatGPT', 'masked question', 'masked answer', 103, 102, 104);
            INSERT INTO session_files(scope_type, session_id, filename, mime_type, content, sha256, size_bytes,
                                      created_by, created_at)
                VALUES ('session', 's1', 'notes.md', 'text/markdown', 'file text', 'hash', 9, 'owner', 100);
            INSERT INTO clients(client_id, auth_method, redirect_uris, grant_types, response_types, scope, created_at)
                VALUES ('used', 'none', '[]', '[]', '[]', 'bridge', 50),
                       ('abandoned', 'none', '[]', '[]', '[]', 'bridge', 60);
            INSERT INTO refresh_tokens(token_hash, client_id, scopes, created_at) VALUES ('t', 'used', '[]', 50);
            INSERT INTO search_vector_chunks(generation, document_key, chunk_index, content, token_count, embedding)
                VALUES (1, 'exchange:1', 0, 'visible answer', 2, x'00'), (1, 'exchange:2', 0, 'masked answer', 2, x'00');
            ANALYZE;
            """
        )


def mark_as_version_2(path: Path) -> None:
    """Turn a current database that a test has cut down into an old one.

    Between August and December 2026 tables and columns were added without a new
    number, so a version 2 database with any later part missing really existed.
    """
    with closing(sqlite3.connect(path)) as conn:
        conn.execute("DELETE FROM schema_migrations")
        conn.execute("INSERT INTO schema_migrations(version, applied_at) VALUES (2, 1)")
        conn.commit()
