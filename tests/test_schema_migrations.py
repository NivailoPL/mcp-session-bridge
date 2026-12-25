from __future__ import annotations

import gc
import hashlib
import json
import re
import sqlite3
import subprocess
import sys
from contextlib import closing
from dataclasses import replace
from pathlib import Path

import pytest

from app import schema_migrations
from app.conversation_export import export_database_to_markdown
from app.schema_migrations import MIGRATIONS, SCHEMA_VERSION, read_structure, run_script
from app.search import SearchService
from app.storage import Store
from bridge_cli.database import DatabaseManager
from bridge_cli.layout import Layout
from bridge_cli.migrations import migrate_database
from tests.legacy_database import create_august_database

# One line per version. When a test below fails because the schema changed, do not
# replace a line: add a numbered step to MIGRATIONS and a new line here.
SCHEMA_FINGERPRINTS = {
    3: "54023814f87ce095372302302703c9dff1cdfe903d05719e7ff0bdbcff9971f9",
}


def dump(path: Path) -> list[str]:
    """Every object and row, to prove that nothing at all changed."""
    with closing(sqlite3.connect(path)) as conn:
        return list(conn.iterdump())


def rows(path: Path, sql: str) -> list[tuple]:
    with closing(sqlite3.connect(path)) as conn:
        return conn.execute(sql).fetchall()


def run_sql(path: Path, script: str) -> None:
    with closing(sqlite3.connect(path)) as conn:
        conn.executescript(script)


@pytest.fixture
def with_migrations(monkeypatch):
    """Replace the list of steps, as a later release would."""

    def apply(*steps) -> None:
        monkeypatch.setattr(schema_migrations, "MIGRATIONS", steps)
        monkeypatch.setattr(schema_migrations, "SCHEMA_VERSION", steps[-1][0])
        schema_migrations._expected_structure.cache_clear()

    yield apply
    monkeypatch.undo()
    schema_migrations._expected_structure.cache_clear()


# ---------- upgrading a real old database ----------


def test_august_database_upgrades_with_all_data_and_starts(tmp_path: Path) -> None:
    db = tmp_path / "bridge.sqlite3"
    create_august_database(db)
    kept = {
        "sessions": "SELECT session_id, title, group_id, created_at, updated_at FROM sessions",
        "exchanges": "SELECT exchange_id, session_id, model_name, user_message, assistant_response, "
        "assistant_created_at, created_at, assistant_masked_at FROM exchanges ORDER BY exchange_id",
        "files": "SELECT filename, content, sha256 FROM session_files",
        "tokens": "SELECT token_hash, client_id FROM refresh_tokens",
    }
    before = {name: rows(db, sql) for name, sql in kept.items()}
    assert all(before.values())

    assert migrate_database(db)["schema_version"] == SCHEMA_VERSION == 3

    assert {name: rows(db, sql) for name, sql in kept.items()} == before
    assert rows(db, "SELECT version FROM schema_migrations ORDER BY version") == [(1,), (2,), (3,)]
    # Clients that were connected stay connected; the others still need the owner's consent.
    assert rows(db, "SELECT client_id, approved_at FROM clients ORDER BY client_id") == [
        ("abandoned", None),
        ("used", 50),
    ]
    # The masked answer leaves the vector index during the migration, before the service starts.
    assert rows(db, "SELECT document_key FROM search_vector_chunks") == [("exchange:1",)]
    assert rows(db, "SELECT document_key FROM search_dirty_documents") == [("exchange:2",)]
    assert rows(db, "SELECT group_id FROM session_groups WHERE is_system = 1") == [("uncategorized",)]
    # Leftovers of removed features do no harm and are not touched.
    tables = {name for (name,) in rows(db, "SELECT name FROM sqlite_master")}
    assert {"graph_jobs", "idx_graph_jobs_claim", "sqlite_stat1"} <= tables

    store = Store(db, allow_startup_migrations=False)
    assert [exchange.exchange_id for exchange in store.list_exchanges("s1")] == [1, 2]
    assert store.get_session("s1").title == "August session"
    SearchService(store)


def test_older_nullable_column_passes_the_check(tmp_path: Path) -> None:
    # An upgraded database keeps assistant_created_at nullable; a new one has it NOT NULL.
    db = tmp_path / "bridge.sqlite3"
    create_august_database(db)
    run_sql(
        db,
        """
        DROP INDEX idx_exchanges_session_created;
        CREATE TABLE exchanges_old AS SELECT exchange_id, session_id, model_name, user_message,
            assistant_response, created_at FROM exchanges;
        DROP TABLE exchanges;
        CREATE TABLE exchanges (exchange_id INTEGER PRIMARY KEY AUTOINCREMENT, session_id TEXT NOT NULL,
            model_name TEXT NOT NULL, user_message TEXT NOT NULL, assistant_response TEXT NOT NULL,
            created_at INTEGER NOT NULL);
        INSERT INTO exchanges SELECT * FROM exchanges_old;
        DROP TABLE exchanges_old;
        """,
    )

    migrate_database(db)

    Store(db, allow_startup_migrations=False)
    assert rows(db, "SELECT assistant_created_at FROM exchanges ORDER BY exchange_id") == [(100,), (102,)]


def test_empty_migrations_table_counts_as_no_version(tmp_path: Path) -> None:
    db = tmp_path / "bridge.sqlite3"
    create_august_database(db)
    run_sql(db, "DELETE FROM schema_migrations;")

    assert migrate_database(db)["schema_version"] == SCHEMA_VERSION


def test_migrating_twice_changes_nothing(tmp_path: Path) -> None:
    db = tmp_path / "bridge.sqlite3"
    create_august_database(db)
    migrate_database(db)
    before = dump(db)

    migrate_database(db)
    Store(db)

    assert dump(db) == before


def test_search_never_changes_the_schema(tmp_path: Path) -> None:
    db = tmp_path / "bridge.sqlite3"
    migrate_database(db)
    assert rows(db, "SELECT singleton FROM search_source_revision") == [(1,)]
    assert rows(db, "SELECT singleton FROM search_index_state") == [(1,)]

    for allow_startup_migrations in (False, True):
        store = Store(db, allow_startup_migrations=allow_startup_migrations)
        before = rows(db, "PRAGMA schema_version")
        assert SearchService(store).index_status()["status"] == "empty"
        assert rows(db, "PRAGMA schema_version") == before


# ---------- all or nothing ----------


def test_failure_at_the_end_of_the_baseline_undoes_all_of_it(tmp_path: Path, monkeypatch) -> None:
    db = tmp_path / "bridge.sqlite3"
    create_august_database(db)
    before = dump(db)

    def fail(conn: sqlite3.Connection) -> None:
        columns = {row[1] for row in conn.execute("PRAGMA table_info(clients)")}
        assert "approved_at" in columns  # The step really was most of the way through.
        raise KeyboardInterrupt

    with monkeypatch.context() as patch:
        patch.setattr(schema_migrations, "install_mask_guard", fail)
        with pytest.raises(KeyboardInterrupt):
            migrate_database(db)
    assert dump(db) == before

    migrate_database(db)
    assert rows(db, "SELECT approved_at FROM clients WHERE client_id = 'used'") == [(50,)]


def test_failed_later_step_keeps_the_earlier_version(tmp_path: Path, with_migrations) -> None:
    db = tmp_path / "bridge.sqlite3"
    create_august_database(db)
    migrate_database(db)
    before = dump(db)

    def step_4(conn: sqlite3.Connection) -> None:
        run_script(conn, "CREATE TABLE later (id INTEGER);\nALTER TABLE sessions ADD COLUMN later TEXT;\n")
        conn.execute("UPDATE sessions SET title = 'changed'")
        conn.execute("SELECT * FROM no_such_table")

    with_migrations(*MIGRATIONS, (4, step_4))
    with pytest.raises(sqlite3.OperationalError, match="no_such_table"):
        migrate_database(db)

    assert dump(db) == before


def test_later_steps_run_once_and_in_order(tmp_path: Path, with_migrations) -> None:
    db = tmp_path / "bridge.sqlite3"
    create_august_database(db)

    def step_4(conn: sqlite3.Connection) -> None:
        conn.execute("ALTER TABLE sessions ADD COLUMN counter INTEGER NOT NULL DEFAULT 0")

    def step_5(conn: sqlite3.Connection) -> None:
        conn.execute("UPDATE sessions SET counter = counter + 1")

    with_migrations(*MIGRATIONS, (4, step_4), (5, step_5))
    migrate_database(db)
    migrate_database(db)

    assert rows(db, "SELECT counter FROM sessions") == [(1,)]
    assert rows(db, "SELECT MAX(version), COUNT(*) FROM schema_migrations") == [(5, 5)]


@pytest.mark.parametrize("existing", [True, False], ids=["august", "new"])
def test_two_processes_can_migrate_at_once(tmp_path: Path, existing: bool) -> None:
    db = tmp_path / "bridge.sqlite3"
    if existing:
        create_august_database(db)
    code = (
        "import sys, time; from pathlib import Path; from bridge_cli.migrations import migrate_database\n"
        "print('ready', flush=True); sys.stdin.readline(); migrate_database(Path(sys.argv[1]))"
    )
    root = Path(__file__).parents[1]
    processes = [
        subprocess.Popen(
            [sys.executable, "-c", code, str(db)],
            cwd=root,
            stdin=subprocess.PIPE,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            text=True,
        )
        for _ in range(3)
    ]
    for process in processes:
        assert process.stdout.readline() == "ready\n"
    for process in processes:
        process.stdin.write("go\n")
        process.stdin.flush()
    errors = [process.communicate(timeout=60)[1] for process in processes]

    assert [process.returncode for process in processes] == [0, 0, 0], errors
    assert rows(db, "SELECT COUNT(*) FROM schema_migrations WHERE version = 3") == [(1,)]
    Store(db, allow_startup_migrations=False)


# ---------- the startup check ----------


@pytest.mark.parametrize(
    ("damage", "message"),
    [
        ("DROP TABLE file_labels;", "table file_labels"),
        ("ALTER TABLE sessions DROP COLUMN title_source;", r"column sessions\.title_source"),
        ("ALTER TABLE search_vector_chunks DROP COLUMN input_hash;", r"column search_vector_chunks\.input_hash"),
        ("DROP INDEX idx_exchanges_session_request_id;", "index idx_exchanges_session_request_id"),
        ("DROP TRIGGER search_exchange_visibility;", "trigger search_exchange_visibility"),
        (
            "DROP INDEX idx_exchanges_session_request_id; CREATE INDEX idx_exchanges_session_request_id "
            "ON exchanges(session_id, request_id) WHERE request_id IS NOT NULL;",
            "index idx_exchanges_session_request_id",
        ),
        (
            "DROP INDEX idx_exchanges_session_request_id; CREATE UNIQUE INDEX idx_exchanges_session_request_id "
            "ON exchanges(session_id, request_id);",
            "index idx_exchanges_session_request_id",
        ),
        (
            "DROP INDEX idx_exchanges_session_request_id; CREATE UNIQUE INDEX idx_exchanges_session_request_id "
            "ON exchanges(request_id) WHERE request_id IS NOT NULL;",
            "index idx_exchanges_session_request_id",
        ),
    ],
    ids=["table", "column", "search-column", "index", "trigger", "not-unique", "not-partial", "other-columns"],
)
def test_incomplete_database_is_refused_and_never_repaired(tmp_path: Path, damage: str, message: str) -> None:
    db = tmp_path / "bridge.sqlite3"
    migrate_database(db)
    run_sql(db, damage)
    before = dump(db)

    for open_database in (
        lambda: Store(db, allow_startup_migrations=False),
        lambda: Store(db),
        lambda: migrate_database(db),
    ):
        with pytest.raises(RuntimeError, match=message):
            open_database()
    assert dump(db) == before


def test_check_covers_every_table_column_index_and_trigger(tmp_path: Path) -> None:
    db = tmp_path / "bridge.sqlite3"
    migrate_database(db)
    with closing(sqlite3.connect(db)) as conn:
        full = read_structure(conn)
    expected = schema_migrations._expected_structure()
    assert expected.missing_from(full) == []
    assert ("search_documents_fts", "content") in expected.columns
    assert not any(table.startswith("search_documents_fts_") for table, _ in expected.columns)

    for table, column in full.columns:
        rest = replace(full, columns=full.columns - {(table, column)})
        assert expected.missing_from(rest) in ([f"column {table}.{column}"], [f"table {table}"])
    for name in full.indexes:
        rest = replace(full, indexes={key: value for key, value in full.indexes.items() if key != name})
        assert expected.missing_from(rest) == [f"index {name}"]
    for name, table in full.triggers:
        assert expected.missing_from(replace(full, triggers=full.triggers - {(name, table)})) == [f"trigger {name}"]


def test_extra_objects_and_index_formatting_are_accepted(tmp_path: Path) -> None:
    db = tmp_path / "bridge.sqlite3"
    migrate_database(db)
    run_sql(
        db,
        """
        CREATE TABLE extra (id INTEGER);
        CREATE INDEX idx_extra ON extra(id);
        ALTER TABLE sessions ADD COLUMN extra TEXT;
        DROP INDEX idx_exchanges_session_request_id;
        create unique index idx_exchanges_session_request_id
            on exchanges (session_id, request_id)   where  request_id  is not   null;
        """,
    )

    Store(db, allow_startup_migrations=False)


def test_old_database_is_refused_until_migrated(tmp_path: Path) -> None:
    db = tmp_path / "bridge.sqlite3"
    create_august_database(db)

    with pytest.raises(RuntimeError, match="requires 3.*mcp-bridge migrate"):
        Store(db, allow_startup_migrations=False)


def test_newer_database_is_refused_everywhere_and_left_alone(tmp_path: Path) -> None:
    layout = Layout.for_root(tmp_path / "root")
    db = layout.db_path
    migrate_database(db)
    run_sql(db, "INSERT INTO schema_migrations(version, applied_at) VALUES (99, 1);")
    before = dump(db)

    for open_database in (
        lambda: Store(db, allow_startup_migrations=False),
        lambda: Store(db),
        lambda: migrate_database(db),
    ):
        with pytest.raises(RuntimeError, match="99 is newer than this Bridge"):
            open_database()
    assert "newer" in DatabaseManager(layout, None).inspect().error
    with pytest.raises(RuntimeError, match="99"):
        export_database_to_markdown(db, export_root=tmp_path / "export")
    assert dump(db) == before


# ---------- the convention ----------


def test_schema_change_needs_a_new_number(tmp_path: Path) -> None:
    db = tmp_path / "bridge.sqlite3"
    migrate_database(db)
    objects = [
        (kind, name, table, " ".join(re.sub(r"--[^\n]*", "", sql).split()))
        for kind, name, table, sql in rows(
            db, "SELECT type, name, tbl_name, sql FROM sqlite_master WHERE sql IS NOT NULL ORDER BY type, name"
        )
        if not name.startswith(("sqlite_", "search_documents_fts_"))
    ]
    fingerprint = hashlib.sha256(json.dumps(objects).encode()).hexdigest()

    assert [number for number, _ in MIGRATIONS] == sorted(SCHEMA_FINGERPRINTS)
    assert fingerprint == SCHEMA_FINGERPRINTS[SCHEMA_VERSION], (
        "The database schema changed. Add a numbered step to MIGRATIONS and its fingerprint here."
    )


def test_run_script_handles_triggers_and_rejects_leftovers() -> None:
    with closing(sqlite3.connect(":memory:", isolation_level=None)) as conn:
        conn.execute("BEGIN")
        run_script(
            conn,
            "CREATE TABLE t (id INTEGER); \n-- note; with a semicolon\nCREATE TRIGGER g AFTER INSERT ON t BEGIN\n"
            "  UPDATE t SET id = 1;\n  DELETE FROM t;\nEND;\n",
        )
        assert conn.in_transaction
        with pytest.raises(ValueError, match="Unfinished"):
            run_script(conn, "CREATE TABLE u (id INTEGER)")
        conn.execute("ROLLBACK")
        assert conn.execute("SELECT COUNT(*) FROM sqlite_master").fetchone() == (0,)


# ---------- review findings ----------


def rebuild_sessions(conn: sqlite3.Connection, *, lose_rows: bool = False) -> None:
    """The usual way to change a table SQLite cannot alter: copy, drop, rename."""
    sql = conn.execute("SELECT sql FROM sqlite_master WHERE name = 'sessions'").fetchone()[0]
    triggers = conn.execute(
        "SELECT sql FROM sqlite_master WHERE type = 'trigger' AND tbl_name = 'sessions'"
    ).fetchall()
    conn.execute(sql.replace("sessions", "sessions_rebuilt", 1))
    if not lose_rows:
        conn.execute("INSERT INTO sessions_rebuilt SELECT * FROM sessions")
    conn.execute("DROP TABLE sessions")
    conn.execute("ALTER TABLE sessions_rebuilt RENAME TO sessions")
    for (trigger,) in triggers:
        conn.execute(trigger)


def test_a_later_step_can_rebuild_a_table_without_deleting_its_children(tmp_path: Path, with_migrations) -> None:
    db = tmp_path / "bridge.sqlite3"
    create_august_database(db)

    with_migrations(*MIGRATIONS, (4, rebuild_sessions))
    migrate_database(db)

    assert rows(db, "SELECT session_id FROM sessions") == [("s1",)]
    assert rows(db, "SELECT exchange_id, session_id FROM exchanges ORDER BY exchange_id") == [(1, "s1"), (2, "s1")]
    assert rows(db, "SELECT filename FROM session_files") == [("notes.md",)]


def test_a_step_that_orphans_rows_is_undone(tmp_path: Path, with_migrations) -> None:
    db = tmp_path / "bridge.sqlite3"
    create_august_database(db)
    migrate_database(db)
    before = dump(db)

    with_migrations(*MIGRATIONS, (4, lambda conn: rebuild_sessions(conn, lose_rows=True)))
    with pytest.raises(RuntimeError, match="exchanges.*sessions"):
        migrate_database(db)

    assert dump(db) == before


def test_orphans_that_were_already_there_do_not_block_a_migration(tmp_path: Path) -> None:
    db = tmp_path / "bridge.sqlite3"
    create_august_database(db)
    run_sql(db, "UPDATE exchanges SET session_id = 'long-gone' WHERE exchange_id = 2;")

    assert migrate_database(db)["schema_version"] == SCHEMA_VERSION


def test_migration_leaves_no_open_connection_behind(tmp_path: Path) -> None:
    # mcp-bridge migrates as root; a leftover -wal file would belong to root, not to the service.
    db = tmp_path / "bridge.sqlite3"
    gc.disable()
    try:
        migrate_database(db)
        assert sorted(path.name for path in tmp_path.iterdir()) == ["bridge.sqlite3"]
    finally:
        gc.enable()


def test_refused_database_file_is_not_touched(tmp_path: Path) -> None:
    db = tmp_path / "bridge.sqlite3"
    migrate_database(db)
    run_sql(db, "PRAGMA journal_mode = DELETE; DROP TABLE file_labels;")
    before = db.read_bytes()

    with pytest.raises(RuntimeError, match="table file_labels"):
        migrate_database(db)

    assert db.read_bytes() == before


def test_check_sees_collation_and_order_and_accepts_quoted_names(tmp_path: Path) -> None:
    db = tmp_path / "bridge.sqlite3"
    migrate_database(db)
    run_sql(db, 'CREATE TABLE "odd ""name" (id INTEGER); CREATE INDEX "odd ""index" ON "odd ""name"(id);')
    Store(db, allow_startup_migrations=False)

    run_sql(
        db,
        "DROP INDEX idx_file_labels_group_name; "
        "CREATE UNIQUE INDEX idx_file_labels_group_name ON file_labels(group_id, name);",
    )
    with pytest.raises(RuntimeError, match="index idx_file_labels_group_name"):
        Store(db, allow_startup_migrations=False)


def test_verify_agrees_with_startup_but_backup_still_takes_an_old_database(tmp_path: Path) -> None:
    layout = Layout.for_root(tmp_path / "root")
    layout.db_path.parent.mkdir(parents=True)
    create_august_database(layout.db_path)
    manager = DatabaseManager(layout, None)

    with pytest.raises(RuntimeError, match="mcp-bridge migrate"):
        manager.verify(writable=False)
    assert not layout.database_status_file.exists()
    manager.backup(tmp_path / "copy.sqlite3")

    migrate_database(layout.db_path)
    assert manager.verify(writable=False)["database"]["healthy"]
