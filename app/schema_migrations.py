"""Numbered database migrations and the check that a database is complete.

Every schema change, additive or not, is a new entry at the end of MIGRATIONS.
Never edit a step that has shipped: databases that already ran it will not run it
again. A step runs once, inside the runner's transaction, so it must not commit,
begin or use executescript (which commits on its own); use run_script instead.
Foreign keys are off while a step runs, so dropping a table to rebuild it does not
delete the rows that point to it. A step that leaves new orphans is undone.
"""

from __future__ import annotations

import re
import sqlite3
import time
from collections import Counter
from collections.abc import Callable
from contextlib import closing
from dataclasses import dataclass
from functools import lru_cache
from pathlib import Path

from app.anchor_store import ANCHOR_LATER_COLUMNS, ANCHOR_SCHEMA_SQL
from app.search_schema import SEARCH_LATER_COLUMNS, SEARCH_SCHEMA_SQL, install_mask_guard
from app.session_states import NOTES_SCHEMA_SQL
from app.topic_store import TOPIC_LATER_COLUMNS, TOPIC_SCHEMA_SQL

LOCK_TIMEOUT_SECONDS = 30
# Tables SQLite creates for itself; they may differ between SQLite versions.
_INTERNAL_PREFIXES = ("sqlite_", "search_documents_fts_")


def run_script(conn: sqlite3.Connection, script: str) -> None:
    """Run several statements inside the caller's transaction, unlike executescript."""
    statement = ""
    for line in script.splitlines(keepends=True):
        statement += line
        if sqlite3.complete_statement(statement):
            conn.execute(statement)
            statement = ""
    if statement.strip():
        raise ValueError(f"Unfinished SQL statement: {statement.strip()[:80]}")


def _baseline(conn: sqlite3.Connection) -> None:
    """Version 3: bring any version 1 or 2 database, or an empty one, to the December 2026
    shape. Versions 1 and 2 were extended without a new number, so nothing here may assume
    which tables or columns are already there."""
    run_script(
        conn,
        """
        CREATE TABLE IF NOT EXISTS schema_migrations (
            version INTEGER PRIMARY KEY,
            applied_at INTEGER NOT NULL
        );

        CREATE TABLE IF NOT EXISTS clients (
            client_id TEXT PRIMARY KEY,
            client_secret_hash TEXT,
            auth_method TEXT NOT NULL,
            redirect_uris TEXT NOT NULL,
            grant_types TEXT NOT NULL,
            response_types TEXT NOT NULL,
            scope TEXT NOT NULL,
            client_name TEXT,
            created_at INTEGER NOT NULL,
            secret_expires_at INTEGER,
            approved_at INTEGER
        );

        CREATE TABLE IF NOT EXISTS auth_challenges (
            challenge TEXT PRIMARY KEY,
            client_id TEXT NOT NULL,
            redirect_uri TEXT NOT NULL,
            scope TEXT NOT NULL,
            state TEXT,
            code_challenge TEXT NOT NULL,
            resource TEXT,
            expires_at INTEGER NOT NULL
        );

        CREATE TABLE IF NOT EXISTS auth_codes (
            code_hash TEXT PRIMARY KEY,
            client_id TEXT NOT NULL,
            redirect_uri TEXT NOT NULL,
            scopes TEXT NOT NULL,
            code_challenge TEXT NOT NULL,
            resource TEXT,
            expires_at INTEGER NOT NULL,
            used_at INTEGER
        );

        CREATE TABLE IF NOT EXISTS access_tokens (
            token_hash TEXT PRIMARY KEY,
            client_id TEXT NOT NULL,
            scopes TEXT NOT NULL,
            resource TEXT,
            expires_at INTEGER,
            created_at INTEGER NOT NULL,
            revoked_at INTEGER
        );

        CREATE TABLE IF NOT EXISTS refresh_tokens (
            token_hash TEXT PRIMARY KEY,
            client_id TEXT NOT NULL,
            scopes TEXT NOT NULL,
            resource TEXT,
            expires_at INTEGER,
            created_at INTEGER NOT NULL,
            revoked_at INTEGER
        );

        CREATE TABLE IF NOT EXISTS probe (
            key TEXT PRIMARY KEY,
            value TEXT NOT NULL,
            updated_by TEXT NOT NULL,
            updated_at INTEGER NOT NULL
        );

        CREATE TABLE IF NOT EXISTS app_settings (
            key TEXT PRIMARY KEY,
            value TEXT NOT NULL,
            updated_at INTEGER NOT NULL
        );

        CREATE TABLE IF NOT EXISTS output_probe_runs (
            run_id TEXT PRIMARY KEY,
            harness_label TEXT NOT NULL,
            content_profile TEXT NOT NULL,
            target_chars INTEGER NOT NULL,
            payload_char_count INTEGER NOT NULL,
            server_result_json_chars INTEGER NOT NULL,
            block_count INTEGER NOT NULL,
            block_size INTEGER NOT NULL,
            tool_output_mode TEXT NOT NULL DEFAULT 'maximum_compatibility',
            blocks_json TEXT NOT NULL,
            status TEXT NOT NULL,
            result_class TEXT,
            observed_canaries_json TEXT NOT NULL DEFAULT '[]',
            matched_checkpoints_json TEXT NOT NULL DEFAULT '[]',
            last_complete_block_index INTEGER,
            last_complete_canary TEXT,
            noticed_truncation INTEGER NOT NULL DEFAULT 0,
            notes TEXT NOT NULL DEFAULT '',
            created_by TEXT NOT NULL,
            created_at INTEGER NOT NULL,
            reported_at INTEGER
        );

        CREATE INDEX IF NOT EXISTS idx_output_probe_runs_created
            ON output_probe_runs(created_at DESC, run_id DESC);

        -- Adaptive harness limit tests.
        CREATE TABLE IF NOT EXISTS harness_probe_suites (
            suite_id TEXT PRIMARY KEY,
            harness_label TEXT NOT NULL,
            content_profile TEXT NOT NULL,
            mode TEXT NOT NULL DEFAULT 'simple',
            start_chars INTEGER NOT NULL,
            status TEXT NOT NULL DEFAULT 'running',
            verdict TEXT,
            verdict_json TEXT NOT NULL DEFAULT '{}',
            created_by TEXT NOT NULL,
            created_at INTEGER NOT NULL,
            updated_at INTEGER NOT NULL
        );

        CREATE INDEX IF NOT EXISTS idx_harness_probe_suites_label
            ON harness_probe_suites(harness_label, created_at DESC);

        CREATE TABLE IF NOT EXISTS harness_probe_sessions (
            test_session_id TEXT PRIMARY KEY,
            name TEXT NOT NULL,
            created_by TEXT NOT NULL,
            created_at INTEGER NOT NULL,
            updated_at INTEGER NOT NULL
        );

        CREATE INDEX IF NOT EXISTS idx_harness_probe_sessions_created
            ON harness_probe_sessions(created_at DESC, test_session_id DESC);

        CREATE TABLE IF NOT EXISTS session_groups (
            group_id TEXT PRIMARY KEY,
            name TEXT NOT NULL,
            color TEXT NOT NULL,
            icon_key TEXT NOT NULL,
            sort_order INTEGER NOT NULL DEFAULT 100,
            is_system INTEGER NOT NULL DEFAULT 0,
            is_sensitive INTEGER NOT NULL DEFAULT 0,
            description TEXT NOT NULL DEFAULT '',
            created_at INTEGER NOT NULL,
            updated_at INTEGER NOT NULL,
            deleted_at INTEGER
        );

        CREATE TABLE IF NOT EXISTS sessions (
            session_id TEXT PRIMARY KEY,
            title TEXT NOT NULL,
            group_id TEXT NOT NULL DEFAULT 'uncategorized',
            -- Retired context-pack columns. Nothing reads them; they are kept
            -- because dropping them would rewrite the table; that needs its own step.
            context_pack_id TEXT NOT NULL,
            context_pack_version TEXT,
            title_is_auto INTEGER NOT NULL DEFAULT 0,
            created_at INTEGER NOT NULL,
            updated_at INTEGER NOT NULL,
            pinned_at INTEGER
        );

        CREATE TABLE IF NOT EXISTS exchanges (
            exchange_id INTEGER PRIMARY KEY AUTOINCREMENT,
            session_id TEXT NOT NULL,
            model_name TEXT NOT NULL,
            user_message TEXT NOT NULL,
            assistant_response TEXT NOT NULL,
            assistant_created_at INTEGER NOT NULL,
            created_at INTEGER NOT NULL,
            assistant_masked_at INTEGER,
            deleted_at INTEGER,
            deleted_reason TEXT,
            edited_at INTEGER,
            request_id TEXT,
            FOREIGN KEY(session_id) REFERENCES sessions(session_id) ON DELETE CASCADE
        );

        CREATE TABLE IF NOT EXISTS session_files (
            file_id INTEGER PRIMARY KEY AUTOINCREMENT,
            scope_type TEXT NOT NULL,
            session_id TEXT,
            group_id TEXT,
            filename TEXT NOT NULL,
            mime_type TEXT NOT NULL,
            content TEXT NOT NULL,
            binary_content BLOB,
            sha256 TEXT NOT NULL,
            size_bytes INTEGER NOT NULL,
            created_by TEXT NOT NULL,
            created_at INTEGER NOT NULL,
            content_kind TEXT NOT NULL DEFAULT 'text',
            page_count INTEGER,
            extraction_status TEXT NOT NULL DEFAULT 'not_applicable',
            extracted_text_bytes INTEGER NOT NULL DEFAULT 0,
            FOREIGN KEY(session_id) REFERENCES sessions(session_id) ON DELETE CASCADE
        );

        CREATE INDEX IF NOT EXISTS idx_exchanges_session_created
            ON exchanges(session_id, created_at, exchange_id);

        CREATE INDEX IF NOT EXISTS idx_session_files_scope
            ON session_files(scope_type, session_id, group_id, created_at);

        -- Admin-only file labels. They belong to a session group, are never
        -- shown to models, and older Bridge versions simply ignore them.
        CREATE TABLE IF NOT EXISTS file_labels (
            label_id INTEGER PRIMARY KEY AUTOINCREMENT,
            group_id TEXT NOT NULL,
            name TEXT NOT NULL,
            color TEXT NOT NULL,
            created_at INTEGER NOT NULL,
            updated_at INTEGER NOT NULL
        );

        CREATE UNIQUE INDEX IF NOT EXISTS idx_file_labels_group_name
            ON file_labels(group_id, name COLLATE NOCASE);

        CREATE TABLE IF NOT EXISTS session_file_labels (
            file_id INTEGER NOT NULL,
            label_id INTEGER NOT NULL,
            created_at INTEGER NOT NULL,
            PRIMARY KEY(file_id, label_id),
            FOREIGN KEY(file_id) REFERENCES session_files(file_id) ON DELETE CASCADE,
            FOREIGN KEY(label_id) REFERENCES file_labels(label_id) ON DELETE CASCADE
        );

        CREATE INDEX IF NOT EXISTS idx_session_file_labels_label
            ON session_file_labels(label_id);

        -- Contexts: admin-built bundles of session and file snapshots that a
        -- model reads by context_id. Blocks keep their own copy of the source
        -- text, so they hold no foreign key to sessions or files and survive
        -- the source being edited or deleted. Older Bridge versions ignore both.
        CREATE TABLE IF NOT EXISTS contexts (
            context_id TEXT PRIMARY KEY,
            name TEXT NOT NULL,
            color TEXT NOT NULL,
            is_locked INTEGER NOT NULL DEFAULT 0,
            sort_order INTEGER NOT NULL DEFAULT 0,
            created_at INTEGER NOT NULL,
            updated_at INTEGER NOT NULL
        );

        CREATE TABLE IF NOT EXISTS context_blocks (
            block_id INTEGER PRIMARY KEY AUTOINCREMENT,
            context_id TEXT NOT NULL,
            position INTEGER NOT NULL,
            source_type TEXT NOT NULL CHECK (source_type IN ('session', 'file', 'topic')),
            source_key TEXT NOT NULL,
            source_session_id TEXT,
            source_file_id INTEGER,
            title TEXT NOT NULL,
            content TEXT NOT NULL,
            source_hash TEXT NOT NULL,
            found_ids TEXT NOT NULL DEFAULT '{}',
            token_count INTEGER NOT NULL DEFAULT 0,
            snapshot_at INTEGER NOT NULL,
            created_at INTEGER NOT NULL,
            source_meta TEXT NOT NULL DEFAULT '{}',
            FOREIGN KEY(context_id) REFERENCES contexts(context_id) ON DELETE CASCADE
        );

        CREATE UNIQUE INDEX IF NOT EXISTS idx_context_blocks_source
            ON context_blocks(context_id, source_key);

        CREATE INDEX IF NOT EXISTS idx_context_blocks_position
            ON context_blocks(context_id, position);

        CREATE TABLE IF NOT EXISTS exchange_admin_events (
            event_id INTEGER PRIMARY KEY AUTOINCREMENT,
            exchange_id INTEGER NOT NULL,
            session_id TEXT NOT NULL,
            action TEXT NOT NULL,
            actor TEXT NOT NULL,
            before_json TEXT,
            after_json TEXT,
            created_at INTEGER NOT NULL
        );

        -- Titles written by automatic naming, for the Codex activity panel.
        CREATE TABLE IF NOT EXISTS session_title_events (
            event_id INTEGER PRIMARY KEY AUTOINCREMENT,
            session_id TEXT NOT NULL,
            old_title TEXT NOT NULL,
            new_title TEXT NOT NULL,
            provider TEXT NOT NULL,
            estimated_tokens INTEGER NOT NULL DEFAULT 0,
            created_at INTEGER NOT NULL
        );

        CREATE INDEX IF NOT EXISTS idx_session_title_events_created
            ON session_title_events(created_at);
        """
    )
    # Admin-only highlights and strands (app.anchor_store), topics and notes.
    run_script(conn, ANCHOR_SCHEMA_SQL)
    run_script(conn, TOPIC_SCHEMA_SQL)
    run_script(conn, NOTES_SCHEMA_SQL)
    _allow_topic_context_blocks(conn)
    for table, column, declaration in TOPIC_LATER_COLUMNS:
        _ensure_column(conn, table, column, declaration)
    for table, column, declaration in ANCHOR_LATER_COLUMNS:
        _ensure_column(conn, table, column, declaration)
    _ensure_column(conn, "refresh_tokens", "resource", "TEXT")
    if _ensure_column(conn, "clients", "approved_at", "INTEGER"):
        # Clients that already hold tokens were signed in by the owner; keep them connected.
        conn.execute(
            """
            UPDATE clients SET approved_at = created_at
            WHERE client_id IN (
                SELECT client_id FROM access_tokens UNION SELECT client_id FROM refresh_tokens
            )
            """
        )
    _ensure_column(conn, "sessions", "context_pack_version", "TEXT")
    _ensure_column(conn, "sessions", "title_is_auto", "INTEGER NOT NULL DEFAULT 0")
    _ensure_column(conn, "sessions", "group_id", "TEXT NOT NULL DEFAULT 'uncategorized'")
    _ensure_column(conn, "sessions", "pinned_at", "INTEGER")
    # Who wrote the title: "derived" (cut from the first message), "manual", "ai" or "auto".
    # NULL on older rows; automatic naming only touches "derived" titles.
    _ensure_column(conn, "sessions", "title_source", "TEXT")
    # Until when the owner reopened a closed session; NULL when never reopened.
    _ensure_column(conn, "sessions", "reopened_until", "INTEGER")
    # The owner's session-state decision ("paused" or "done") and when it was made;
    # NULL means no decision. Expiring and Expired are derived (app.session_states).
    _ensure_column(conn, "sessions", "state", "TEXT")
    _ensure_column(conn, "sessions", "state_set_at", "INTEGER")
    # Notes for models reuse session_summaries: which state a note was written for
    # ("paused", "done" or "expired") and when the owner last edited it by hand.
    _ensure_column(conn, "session_summaries", "kind", "TEXT")
    _ensure_column(conn, "session_summaries", "edited_at", "INTEGER")
    _ensure_column(conn, "session_groups", "is_sensitive", "INTEGER NOT NULL DEFAULT 0")
    # The owner's one-line note on what the group is for; empty when unset.
    _ensure_column(conn, "session_groups", "description", "TEXT NOT NULL DEFAULT ''")
    _ensure_column(conn, "exchanges", "assistant_created_at", "INTEGER")
    _ensure_column(conn, "exchanges", "assistant_masked_at", "INTEGER")
    _ensure_column(conn, "exchanges", "deleted_at", "INTEGER")
    _ensure_column(conn, "exchanges", "deleted_reason", "TEXT")
    _ensure_column(conn, "exchanges", "edited_at", "INTEGER")
    # Optional per-session idempotency key for save_exchange.
    _ensure_column(conn, "exchanges", "request_id", "TEXT")
    conn.execute(
        "CREATE UNIQUE INDEX IF NOT EXISTS idx_exchanges_session_request_id "
        "ON exchanges(session_id, request_id) "
        "WHERE request_id IS NOT NULL"
    )
    _ensure_column(
        conn,
        "output_probe_runs",
        "tool_output_mode",
        "TEXT NOT NULL DEFAULT 'maximum_compatibility'",
    )
    # Suite steps of the adaptive harness test; NULL on standalone probe runs.
    for column, declaration in (
        ("suite_id", "TEXT"),
        ("step_index", "INTEGER"),
        ("outcome", "TEXT"),
        ("cut_at_chars", "INTEGER"),
        ("harness_error", "TEXT NOT NULL DEFAULT ''"),
        ("cumulative_chars", "INTEGER"),
        # Context phase vs delivery phase, and the memory check of a context step.
        ("phase", "TEXT"),
        ("recall_blocks_json", "TEXT NOT NULL DEFAULT '[]'"),
        ("recall_score", "INTEGER"),
        ("recall_hits_json", "TEXT NOT NULL DEFAULT '[]'"),
        ("delivery", "TEXT NOT NULL DEFAULT ''"),
        ("segment_hits_json", "TEXT NOT NULL DEFAULT '[]'"),
        ("head_chars", "INTEGER"),
        ("tail_chars", "INTEGER"),
        ("surviving_chars", "INTEGER"),
        ("saw_truncation_notice", "INTEGER NOT NULL DEFAULT 0"),
        ("saw_file_reference", "INTEGER NOT NULL DEFAULT 0"),
    ):
        _ensure_column(conn, "output_probe_runs", column, declaration)
    for column, declaration in (
        ("test_session_id", "TEXT"),
        ("include_in_safe_chunk", "INTEGER NOT NULL DEFAULT 1"),
    ):
        _ensure_column(conn, "harness_probe_suites", column, declaration)
    conn.execute(
        "CREATE INDEX IF NOT EXISTS idx_harness_probe_suites_session "
        "ON harness_probe_suites(test_session_id, created_at DESC)"
    )
    conn.execute(
        "CREATE INDEX IF NOT EXISTS idx_output_probe_runs_suite "
        "ON output_probe_runs(suite_id, step_index)"
    )
    _ensure_column(conn, "session_files", "binary_content", "BLOB")
    _ensure_column(conn, "session_files", "content_kind", "TEXT NOT NULL DEFAULT 'text'")
    _ensure_column(conn, "session_files", "page_count", "INTEGER")
    _ensure_column(
        conn,
        "session_files",
        "extraction_status",
        "TEXT NOT NULL DEFAULT 'not_applicable'",
    )
    _ensure_column(
        conn,
        "session_files",
        "extracted_text_bytes",
        "INTEGER NOT NULL DEFAULT 0",
    )
    _seed_uncategorized_group(conn)
    conn.execute(
        """
        UPDATE sessions
        SET group_id = 'uncategorized'
        WHERE group_id IS NULL OR group_id = ''
        """
    )
    conn.execute(
        """
        UPDATE exchanges
        SET assistant_created_at = created_at
        WHERE assistant_created_at IS NULL
        """
    )
    run_script(conn, SEARCH_SCHEMA_SQL)
    for table, column, declaration in SEARCH_LATER_COLUMNS:
        _ensure_column(conn, table, column, declaration)
    install_mask_guard(conn)


def _allow_topic_context_blocks(conn: sqlite3.Connection) -> None:
    """Older databases limit context blocks to sessions and files with a CHECK, which
    SQLite cannot alter; rebuild the table once with topics allowed. Every row
    and index is kept."""
    row = conn.execute("SELECT sql FROM sqlite_master WHERE type = 'table' AND name = 'context_blocks'").fetchone()
    if row is None or "'topic'" in row[0]:
        return
    columns = [info[1] for info in conn.execute("PRAGMA table_info(context_blocks)")]
    keep = ", ".join(column for column in columns if column != "source_meta")
    run_script(
        conn,
        f"""
        CREATE TABLE context_blocks_rebuilt (
            block_id INTEGER PRIMARY KEY AUTOINCREMENT,
            context_id TEXT NOT NULL,
            position INTEGER NOT NULL,
            source_type TEXT NOT NULL CHECK (source_type IN ('session', 'file', 'topic')),
            source_key TEXT NOT NULL,
            source_session_id TEXT,
            source_file_id INTEGER,
            title TEXT NOT NULL,
            content TEXT NOT NULL,
            source_hash TEXT NOT NULL,
            found_ids TEXT NOT NULL DEFAULT '{{}}',
            token_count INTEGER NOT NULL DEFAULT 0,
            snapshot_at INTEGER NOT NULL,
            created_at INTEGER NOT NULL,
            source_meta TEXT NOT NULL DEFAULT '{{}}',
            FOREIGN KEY(context_id) REFERENCES contexts(context_id) ON DELETE CASCADE
        );
        INSERT INTO context_blocks_rebuilt ({keep}) SELECT {keep} FROM context_blocks;
        DROP TABLE context_blocks;
        ALTER TABLE context_blocks_rebuilt RENAME TO context_blocks;
        CREATE UNIQUE INDEX IF NOT EXISTS idx_context_blocks_source ON context_blocks(context_id, source_key);
        CREATE INDEX IF NOT EXISTS idx_context_blocks_position ON context_blocks(context_id, position);
        """,
    )


def _ensure_column(conn: sqlite3.Connection, table: str, column: str, definition: str) -> bool:
    """Add the column when it is missing; return True when it was added just now."""
    columns = {row[1] for row in conn.execute(f"PRAGMA table_info({table})")}
    if column in columns:
        return False
    conn.execute(f"ALTER TABLE {table} ADD COLUMN {column} {definition}")
    return True


def _seed_uncategorized_group(conn: sqlite3.Connection) -> None:
    """Create or restore the one built-in group; older built-in groups become ordinary ones."""
    now = int(time.time())
    conn.execute(
        """
        INSERT INTO session_groups (
            group_id, name, color, icon_key, sort_order, is_system, created_at, updated_at
        ) VALUES ('uncategorized', 'Uncategorized', '#8b93a7', 'folder', 0, 1, ?, ?)
        ON CONFLICT(group_id) DO UPDATE SET
            name = excluded.name,
            color = excluded.color,
            icon_key = excluded.icon_key,
            sort_order = excluded.sort_order,
            is_system = 1,
            updated_at = excluded.updated_at,
            deleted_at = NULL
        """,
        (now, now),
    )
    conn.execute(
        """
        UPDATE session_groups
        SET is_system = 0, updated_at = ?
        WHERE group_id <> 'uncategorized' AND is_system = 1
        """,
        (now,),
    )


# (number, step), in order. The last number is the version this Bridge needs.
MIGRATIONS: tuple[tuple[int, Callable[[sqlite3.Connection], None]], ...] = (
    (3, _baseline),
)
SCHEMA_VERSION = MIGRATIONS[-1][0]


def schema_version(conn: sqlite3.Connection) -> int | None:
    """The number of the last migration this database ran; None when it ran none."""
    table = conn.execute(
        "SELECT 1 FROM sqlite_master WHERE type = 'table' AND name = 'schema_migrations'"
    ).fetchone()
    return conn.execute("SELECT MAX(version) FROM schema_migrations").fetchone()[0] if table else None


def migrate(db_path: Path) -> None:
    """Run the missing steps on the database file, then check that nothing is missing."""
    with closing(
        sqlite3.connect(db_path, timeout=LOCK_TIMEOUT_SECONDS, isolation_level=None)
    ) as conn:
        _refuse_newer(schema_version(conn))
        if schema_version(conn) != SCHEMA_VERSION:
            _use_wal(conn)
            _run_steps(conn)
        require_current_schema(conn)


def _use_wal(conn: sqlite3.Connection) -> None:
    """Switch to WAL, waiting for other processes: SQLite ignores its own lock timeout here."""
    deadline = time.monotonic() + LOCK_TIMEOUT_SECONDS
    while True:
        try:
            conn.execute("PRAGMA journal_mode=WAL")
            return
        except sqlite3.OperationalError as exc:
            if exc.sqlite_errorcode & 0xFF != sqlite3.SQLITE_BUSY or time.monotonic() > deadline:
                raise
            time.sleep(0.05)


def _run_steps(conn: sqlite3.Connection) -> None:
    # Has no effect inside a transaction, so it must come before every BEGIN.
    conn.execute("PRAGMA foreign_keys=OFF")
    for number, step in MIGRATIONS:
        conn.execute("BEGIN IMMEDIATE")
        try:
            # Read inside the write lock: another process may have just run this step.
            current = schema_version(conn)
            _refuse_newer(current)
            if (current or 0) < number:
                orphans = _count_orphans(conn)
                step(conn)
                _refuse_new_orphans(orphans, _count_orphans(conn))
                conn.execute(
                    "INSERT INTO schema_migrations(version, applied_at) VALUES (?, ?)",
                    (number, int(time.time())),
                )
            conn.execute("COMMIT")
        except BaseException:
            # Some errors make SQLite roll back by itself.
            if conn.in_transaction:
                conn.execute("ROLLBACK")
            raise


def _count_orphans(conn: sqlite3.Connection) -> Counter[tuple[str, str]]:
    """Rows that point to a missing row, by (table, table they point to)."""
    return Counter((row[0], row[2]) for row in conn.execute("PRAGMA foreign_key_check"))


def _refuse_new_orphans(before: Counter[tuple[str, str]], after: Counter[tuple[str, str]]) -> None:
    # Orphans that were already there are not this step's doing and must not block an upgrade.
    new = after - before
    if new:
        details = ", ".join(f"{count} in {table} (to {parent})" for (table, parent), count in sorted(new.items()))
        raise RuntimeError(f"Migration would leave rows without the row they belong to: {details}")


def _refuse_newer(version: int | None) -> None:
    if version is not None and version > SCHEMA_VERSION:
        raise RuntimeError(
            f"Database schema {version} is newer than this Bridge supports ({SCHEMA_VERSION}). "
            "Install a newer Bridge, or restore a backup made by this version."
        )


def require_current_schema(conn: sqlite3.Connection) -> None:
    """Raise unless the database has the current number and everything the code needs."""
    version = schema_version(conn)
    _refuse_newer(version)
    if version != SCHEMA_VERSION:
        raise RuntimeError(
            f"Database schema is {version!r}; Bridge requires {SCHEMA_VERSION}. "
            "Run mcp-bridge migrate before starting Bridge."
        )
    missing = _expected_structure().missing_from(read_structure(conn))
    if missing:
        raise RuntimeError(
            f"Database schema is {version}, but parts of it are missing or different: "
            f"{', '.join(missing)}. Migrations cannot repair this. Restore a database backup."
        )


# A key column is (name, descending, collation).
IndexDefinition = tuple[str, tuple[tuple[str | None, int, str], ...], bool, str]


@dataclass(frozen=True)
class Structure:
    """What the code relies on. Types and defaults are left out on purpose: a column added
    to an old table may differ there from the same column in a new database."""

    columns: frozenset[tuple[str, str]]
    # name -> (table, key columns, unique, WHERE clause of a partial index)
    indexes: dict[str, IndexDefinition]
    triggers: frozenset[tuple[str, str]]

    def missing_from(self, actual: Structure) -> list[str]:
        """Readable names of everything expected that `actual` lacks; extras are fine."""
        actual_tables = {table for table, _ in actual.columns}
        tables = {table for table, _ in self.columns} - actual_tables
        return [
            *(f"table {table}" for table in sorted(tables)),
            *(
                f"column {table}.{column}"
                for table, column in sorted(self.columns - actual.columns)
                if table not in tables
            ),
            *(
                f"index {name}"
                for name, definition in sorted(self.indexes.items())
                if actual.indexes.get(name) != definition
            ),
            *(f"trigger {name}" for name, _ in sorted(self.triggers - actual.triggers)),
        ]


def read_structure(conn: sqlite3.Connection) -> Structure:
    columns: set[tuple[str, str]] = set()
    indexes: dict[str, IndexDefinition] = {}
    triggers: set[tuple[str, str]] = set()
    unique = {}
    for kind, name, table, sql in conn.execute(
        "SELECT type, name, tbl_name, sql FROM sqlite_master ORDER BY type = 'index'"
    ).fetchall():
        if name.startswith(_INTERNAL_PREFIXES):
            continue
        quoted = '"' + name.replace('"', '""') + '"'
        if kind == "table":
            columns.update((name, row[1]) for row in conn.execute(f"PRAGMA table_info({quoted})"))
            unique.update({row[1]: bool(row[2]) for row in conn.execute(f"PRAGMA index_list({quoted})")})
        elif kind == "index":
            where = re.search(r"\bwhere\b(.*)", sql, flags=re.IGNORECASE | re.DOTALL)
            indexes[name] = (
                table,
                tuple(row[2:5] for row in conn.execute(f"PRAGMA index_xinfo({quoted})") if row[5]),
                unique[name],
                " ".join(where[1].lower().split()) if where else "",
            )
        elif kind == "trigger":
            triggers.add((name, table))
    return Structure(frozenset(columns), indexes, frozenset(triggers))


@lru_cache(maxsize=1)
def _expected_structure() -> Structure:
    """The structure of a new database, so there is no second list to keep up to date."""
    with closing(sqlite3.connect(":memory:", isolation_level=None)) as conn:
        _run_steps(conn)
        return read_structure(conn)
