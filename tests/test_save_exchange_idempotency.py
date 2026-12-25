from __future__ import annotations

import asyncio
import json
import sqlite3
import threading
import time
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from typing import Any

import pytest

from app.session_states import (
    ACTIVE,
    DAY_SECONDS,
    DONE,
    EXPIRED,
    PAUSED,
    SETTINGS_KEY,
    default_settings,
)
from app.storage import (
    EXCHANGE_REQUEST_ID_INDEX,
    MAX_EXCHANGE_REQUEST_ID_CHARS,
    SCHEMA_VERSION,
    ExchangeConflictError,
    Store,
)
from bridge_cli.migrations import migrate_database


def _age_session(store: Store, session_id: str, *, days_ago: float) -> None:
    stamp = int(time.time() - days_ago * DAY_SECONDS)
    with store._connect() as conn:
        conn.execute(
            "UPDATE exchanges SET created_at = ?, assistant_created_at = ? WHERE session_id = ?",
            (stamp, stamp, session_id),
        )
        conn.execute(
            "UPDATE sessions SET created_at = ?, updated_at = ? WHERE session_id = ?",
            (stamp, stamp, session_id),
        )


def _create_legacy_v2_db_without_request_id(db_path: Path) -> None:
    """Create a schema v2 database as it existed before exchanges.request_id."""
    store = Store(db_path)
    store.create_session("legacy-s1", "Legacy session")
    store.save_exchange("legacy-s1", "Claude", "Old question", "Old answer")
    with sqlite3.connect(db_path) as conn:
        conn.execute("PRAGMA foreign_keys=OFF")
        conn.executescript(
            f"""
            BEGIN;
            DROP INDEX IF EXISTS {EXCHANGE_REQUEST_ID_INDEX};
            CREATE TABLE exchanges_legacy (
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
                FOREIGN KEY(session_id) REFERENCES sessions(session_id) ON DELETE CASCADE
            );
            INSERT INTO exchanges_legacy (
                exchange_id, session_id, model_name, user_message, assistant_response,
                assistant_created_at, created_at, assistant_masked_at, deleted_at,
                deleted_reason, edited_at
            )
            SELECT
                exchange_id, session_id, model_name, user_message, assistant_response,
                assistant_created_at, created_at, assistant_masked_at, deleted_at,
                deleted_reason, edited_at
            FROM exchanges;
            DROP TABLE exchanges;
            ALTER TABLE exchanges_legacy RENAME TO exchanges;
            CREATE INDEX idx_exchanges_session_created
                ON exchanges(session_id, created_at, exchange_id);
            COMMIT;
            """
        )


# ---------- idempotency, conflicts, and backwards compatibility ----------


def test_save_exchange_idempotent_retry_returns_original_without_side_effects(
    load_main, monkeypatch
) -> None:
    main = load_main()
    main.store.create_session("s1", "Untitled", title_is_auto=True)
    title_notifications: list[str] = []
    monkeypatch.setattr(
        main.admin.titles,
        "notify_exchange_saved",
        lambda session_id: title_notifications.append(session_id),
    )

    first = main.save_exchange(
        "s1",
        "Claude",
        "First message",
        "First answer",
        request_id="req-turn-1",
    )
    assert first["ok"] is True
    assert first["deduplicated"] is False
    assert first["request_id"] == "req-turn-1"
    assert title_notifications == ["s1"]

    # Mutate title and updated_at, and re-pause the session, then replay the same request.
    main.store.set_session_title("s1", "Owner chosen title", "manual")
    main.store.set_session_state("s1", PAUSED)
    before_session = main.store.get_session("s1")
    before_activity = main.store.get_session_activity("s1")

    retry = main.save_exchange(
        "s1",
        "  Claude  ",
        "  First message  ",
        "  First answer  ",
        request_id="  req-turn-1  ",
    )
    assert retry["ok"] is True
    assert retry["deduplicated"] is True
    assert retry["exchange_id"] == first["exchange_id"]
    assert retry["created_at"] == first["created_at"]
    assert retry["assistant_created_at"] == first["assistant_created_at"]
    assert retry["assistant_created_at_display"] == first["assistant_created_at_display"]
    assert retry["request_id"] == "req-turn-1"
    assert len(main.store.list_exchanges("s1")) == 1
    # Replay must not duplicate title notifications, alter title/updated_at, or clear Paused again.
    assert title_notifications == ["s1"]
    assert main.store.get_session("s1") == before_session
    assert main.store.get_session_activity("s1")["state"] == PAUSED
    assert main.store.get_session_activity("s1")["state_set_at"] == before_activity["state_set_at"]


@pytest.mark.parametrize(
    "overrides",
    [
        {"user_message": "Different question"},
        {"assistant_response": "Different answer"},
        {"model_name": "ChatGPT"},
    ],
)
def test_save_exchange_same_request_id_with_different_content_is_conflict(
    load_main, overrides: dict[str, str]
) -> None:
    main = load_main()
    main.store.create_session("s1", "Conflict test")
    first = main.save_exchange(
        "s1",
        "Claude",
        "Original question",
        "Original answer",
        request_id="req-1",
    )

    kwargs = {
        "session_id": "s1",
        "model_name": "Claude",
        "user_message": "Original question",
        "assistant_response": "Original answer",
        "request_id": "req-1",
        **overrides,
    }
    with pytest.raises(ExchangeConflictError, match="Conflict"):
        main.save_exchange(**kwargs)

    exchanges = main.store.list_exchanges("s1")
    assert len(exchanges) == 1
    assert exchanges[0].exchange_id == first["exchange_id"]
    assert exchanges[0].user_message == "Original question"
    assert exchanges[0].assistant_response == "Original answer"
    assert exchanges[0].model_name == "Claude"


def test_request_id_is_scoped_per_session_and_optional_for_older_clients(load_main) -> None:
    main = load_main()
    main.store.create_session("s1", "Session 1")
    main.store.create_session("s2", "Session 2")

    # Older clients omit request_id (or pass None / blank): every call creates a distinct exchange.
    legacy_one = main.save_exchange("s1", "Claude", "Same text", "Same answer")
    legacy_two = main.save_exchange("s1", "Claude", "Same text", "Same answer")
    legacy_blank = main.save_exchange("s1", "Claude", "Same text", "Same answer", request_id="   ")
    assert len({legacy_one["exchange_id"], legacy_two["exchange_id"], legacy_blank["exchange_id"]}) == 3
    assert "request_id" not in legacy_one
    assert "request_id" not in legacy_blank
    assert legacy_one["deduplicated"] is False
    assert legacy_two["deduplicated"] is False

    # Same request_id in two different sessions is allowed.
    in_s1 = main.save_exchange("s1", "Claude", "Turn in s1", "Reply 1", request_id="shared-key")
    in_s2 = main.save_exchange("s2", "ChatGPT", "Turn in s2", "Reply 2", request_id="shared-key")
    assert in_s1["exchange_id"] != in_s2["exchange_id"]
    assert in_s1["request_id"] == in_s2["request_id"] == "shared-key"


def test_request_id_validation_rejects_oversized_or_control_chars(tmp_path: Path) -> None:
    store = Store(tmp_path / "bridge.sqlite3")
    store.create_session("s1", "Validation")

    with pytest.raises(ValueError, match=str(MAX_EXCHANGE_REQUEST_ID_CHARS)):
        store.save_exchange("s1", "Claude", "Q", "A", request_id="x" * (MAX_EXCHANGE_REQUEST_ID_CHARS + 1))

    with pytest.raises(ValueError, match="control characters"):
        store.save_exchange("s1", "Claude", "Q", "A", request_id="bad\nkey")


# ---------- concurrent retries ----------


def test_concurrent_retries_through_mcp_create_single_exchange_and_one_side_effect(
    load_main, monkeypatch
) -> None:
    main = load_main()
    main.store.create_session("s1", "Concurrent MCP")
    notify_lock = threading.Lock()
    notifications: list[str] = []

    def record_notify(session_id: str) -> None:
        with notify_lock:
            notifications.append(session_id)

    monkeypatch.setattr(main.admin.titles, "notify_exchange_saved", record_notify)

    workers = 12
    barrier = threading.Barrier(workers)

    def worker(_index: int) -> dict[str, Any]:
        barrier.wait(timeout=5)
        return main.save_exchange(
            "s1",
            "Claude",
            "Parallel question",
            "Parallel answer",
            request_id="race-key-1",
        )

    with ThreadPoolExecutor(max_workers=workers) as pool:
        results = list(pool.map(worker, range(workers)))

    exchange_ids = {item["exchange_id"] for item in results}
    assert len(exchange_ids) == 1
    assert sum(1 for item in results if item["deduplicated"] is False) == 1
    assert sum(1 for item in results if item["deduplicated"] is True) == workers - 1
    assert len(main.store.list_exchanges("s1")) == 1
    assert notifications == ["s1"]


def test_concurrent_retries_across_separate_store_instances_use_sqlite_uniqueness(
    tmp_path: Path,
) -> None:
    db_path = tmp_path / "bridge.sqlite3"
    seed = Store(db_path)
    seed.create_session("s1", "Cross-connection")

    workers = 8
    stores = [Store(db_path, allow_startup_migrations=False) for _ in range(workers)]
    barrier = threading.Barrier(workers)

    def worker(store: Store) -> tuple[int, bool]:
        barrier.wait(timeout=5)
        result = store.save_exchange_with_status(
            "s1",
            "Codex",
            "Multi-conn question",
            "Multi-conn answer",
            request_id="multi-conn-key",
        )
        return result.exchange.exchange_id, result.created

    with ThreadPoolExecutor(max_workers=workers) as pool:
        outcomes = list(pool.map(worker, stores))

    assert len({exchange_id for exchange_id, _ in outcomes}) == 1
    assert sum(1 for _, created in outcomes if created) == 1
    assert sum(1 for _, created in outcomes if not created) == workers - 1
    assert len(seed.list_exchanges("s1")) == 1


def test_concurrent_same_key_with_conflicting_payloads_commits_one_and_rejects_other(
    tmp_path: Path,
) -> None:
    db_path = tmp_path / "bridge.sqlite3"
    seed = Store(db_path)
    seed.create_session("s1", "Conflict race")

    workers = 8
    stores = [Store(db_path, allow_startup_migrations=False) for _ in range(workers)]
    barrier = threading.Barrier(workers)

    def worker(index: int) -> tuple[str, int | None]:
        variant = "A" if index % 2 == 0 else "B"
        barrier.wait(timeout=5)
        try:
            saved = stores[index].save_exchange_with_status(
                "s1",
                "Claude",
                f"Question {variant}",
                f"Answer {variant}",
                request_id="conflicting-race-key",
            )
            return ("ok", saved.exchange.exchange_id)
        except ExchangeConflictError:
            return ("conflict", None)

    with ThreadPoolExecutor(max_workers=workers) as pool:
        outcomes = list(pool.map(worker, range(workers)))

    ok_ids = {exchange_id for status, exchange_id in outcomes if status == "ok"}
    conflicts = [status for status, _ in outcomes if status == "conflict"]
    assert len(ok_ids) == 1
    assert len(conflicts) == workers // 2
    assert len(seed.list_exchanges("s1")) == 1


# ---------- SessionStates rules, atomicity, and post-commit safety ----------


def test_store_save_exchange_enforces_session_states_and_clears_paused_atomically(
    tmp_path: Path,
) -> None:
    store = Store(tmp_path / "bridge.sqlite3")
    store.set_app_setting(SETTINGS_KEY, json.dumps({**default_settings(), "enabled": True}))

    # Done session: refused
    store.create_session("done", "Done session")
    store.save_exchange("done", "Claude", "Q1", "A1", request_id="before-done")
    store.set_session_state("done", DONE)
    with pytest.raises(ValueError, match="is Done"):
        store.save_exchange("done", "Claude", "Q2", "A2")
    with pytest.raises(ValueError, match="is Done"):
        store.save_exchange("done", "Claude", "Q2", "A2", request_id="new-after-done")
    # Replay of the already-saved request_id still returns original exchange without mutating Done.
    replayed = store.save_exchange_with_status(
        "done", "Claude", "Q1", "A1", request_id="before-done"
    )
    assert replayed.created is False
    assert store.get_session_activity("done")["state"] == DONE
    assert len(store.list_exchanges("done")) == 1

    # Expired session: refused
    store.create_session("expired", "Expired session")
    store.save_exchange("expired", "Claude", "Old Q", "Old A")
    _age_session(store, "expired", days_ago=40)
    with pytest.raises(ValueError, match="is Expired"):
        store.save_exchange("expired", "Claude", "Too late", "Answer")

    # Paused past ask_again + decide_within (derived Expired): refused and keeps stored state
    store.create_session("paused-expired", "Long paused")
    store.save_exchange("paused-expired", "Claude", "Old Q", "Old A")
    _age_session(store, "paused-expired", days_ago=120)
    store.set_session_state("paused-expired", PAUSED, now=int(time.time() - 105 * DAY_SECONDS))
    with pytest.raises(ValueError, match="is Expired"):
        store.save_exchange("paused-expired", "Claude", "Late", "Answer")
    assert store.get_session_activity("paused-expired")["state"] == PAUSED

    # Active Paused session: save and clearing Paused happen atomically inside Store.save_exchange
    store.create_session("paused", "Paused session")
    store.save_exchange("paused", "Claude", "Before pause", "Answer")
    _age_session(store, "paused", days_ago=10)
    store.set_session_state("paused", PAUSED)
    saved = store.save_exchange("paused", "Claude", "Back again", "Welcome", request_id="resume-1")
    assert saved.exchange_id > 0
    activity = store.get_session_activity("paused")
    assert activity["state"] is None
    assert activity["state_set_at"] is None


def test_paused_clearing_and_exchange_insert_rollback_together_on_failure(tmp_path: Path) -> None:
    store = Store(tmp_path / "bridge.sqlite3")
    store.set_app_setting(SETTINGS_KEY, json.dumps({**default_settings(), "enabled": True}))
    store.create_session("paused", "Atomic rollback")
    store.save_exchange("paused", "Claude", "Turn 1", "Answer 1")
    store.set_session_state("paused", PAUSED)

    # Inject a trigger that aborts the sessions UPDATE after the exchanges INSERT.
    with sqlite3.connect(store.db_path) as conn:
        conn.execute(
            """
            CREATE TRIGGER fail_session_update
            BEFORE UPDATE ON sessions
            WHEN NEW.session_id = 'paused'
            BEGIN
                SELECT RAISE(ABORT, 'simulated session update failure');
            END;
            """
        )

    with pytest.raises(sqlite3.IntegrityError, match="simulated session update failure"):
        store.save_exchange("paused", "Claude", "Turn 2", "Answer 2", request_id="atomic-fail")

    # Both the exchange insert and the Paused clearing must have rolled back together.
    assert len(store.list_exchanges("paused")) == 1
    assert store.get_session_activity("paused")["state"] == PAUSED


def test_never_expire_group_pinned_and_reopened_sessions_remain_writable(tmp_path: Path) -> None:
    store = Store(tmp_path / "bridge.sqlite3")
    kept_group = store.create_session_group("Forever", "#7a7df0", "code")
    store.set_app_setting(
        SETTINGS_KEY,
        json.dumps(
            {**default_settings(), "enabled": True, "never_expire_group_ids": [kept_group.group_id]}
        ),
    )

    store.create_session("in-group", "Group kept", group_id=kept_group.group_id)
    store.save_exchange("in-group", "Claude", "Q", "A")
    _age_session(store, "in-group", days_ago=90)
    assert store.save_exchange("in-group", "Claude", "Q2", "A2").exchange_id > 0

    store.create_session("pinned", "Pinned kept")
    store.save_exchange("pinned", "Claude", "Q", "A")
    _age_session(store, "pinned", days_ago=90)
    store.set_session_pinned("pinned", True)
    assert store.save_exchange("pinned", "Claude", "Q2", "A2").exchange_id > 0

    store.create_session("reopened", "Reopened kept")
    store.save_exchange("reopened", "Claude", "Q", "A")
    _age_session(store, "reopened", days_ago=90)
    store.set_session_reopened_until("reopened", int(time.time() + 10 * DAY_SECONDS))
    assert store.save_exchange("reopened", "Claude", "Q2", "A2").exchange_id > 0


def test_post_commit_side_effect_errors_do_not_fail_saved_exchange(
    load_main, monkeypatch
) -> None:
    main = load_main()
    main.store.create_session("s1", "Post-commit safety")

    def boom_title(_session_id: str) -> None:
        raise RuntimeError("title hook crashed")

    monkeypatch.setattr(main.admin.titles, "notify_exchange_saved", boom_title)
    first = main.save_exchange("s1", "Claude", "Q1", "A1", request_id="post-1")
    assert first["ok"] is True
    assert first["deduplicated"] is False
    assert len(main.store.list_exchanges("s1")) == 1

    def boom_tz() -> str:
        raise RuntimeError("timezone lookup crashed")

    monkeypatch.setattr(main, "_display_timezone_name", boom_tz)
    second = main.save_exchange("s1", "Claude", "Q2", "A2", request_id="post-2")
    assert second["ok"] is True
    assert second["assistant_created_at_timezone"] == "UTC"
    assert second["assistant_created_at_display"]
    assert len(main.store.list_exchanges("s1")) == 2


def test_concurrent_save_exchange_and_session_state_transitions_do_not_deadlock(
    load_main,
) -> None:
    main = load_main()
    main.admin.states.save_settings({"enabled": True})
    main.store.create_session("s1", "State race")
    main.store.save_exchange("s1", "Claude", "Seed", "Seed reply", request_id="seed")
    main.store.set_session_state("s1", PAUSED)

    barrier = threading.Barrier(3)
    errors: list[BaseException] = []

    def saver() -> None:
        try:
            barrier.wait(timeout=5)
            for idx in range(10):
                try:
                    main.save_exchange(
                        "s1",
                        "Claude",
                        f"Turn {idx}",
                        f"Reply {idx}",
                        request_id=f"turn-{idx}",
                    )
                except ValueError as exc:
                    if "is Done" not in str(exc):
                        raise
        except BaseException as exc:
            errors.append(exc)

    def state_toggler() -> None:
        try:
            barrier.wait(timeout=5)
            for _ in range(5):
                main.store.set_session_state("s1", PAUSED)
                main.admin.states.state_for("s1")
            main.store.set_session_state("s1", DONE)
        except BaseException as exc:
            errors.append(exc)

    def reader() -> None:
        try:
            barrier.wait(timeout=5)
            for _ in range(10):
                main.admin.states.state_for("s1")
                main.save_exchange("s1", "Claude", "Seed", "Seed reply", request_id="seed")
        except BaseException as exc:
            errors.append(exc)

    threads = [
        threading.Thread(target=saver),
        threading.Thread(target=state_toggler),
        threading.Thread(target=reader),
    ]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join(timeout=10)
        assert not thread.is_alive(), "Deadlock detected during concurrent state transitions"

    assert errors == []
    assert main.admin.states.state_for("s1")["state"] == DONE
    # Seed replay still succeeds after Done, while a brand-new turn is refused.
    replayed = main.save_exchange("s1", "Claude", "Seed", "Seed reply", request_id="seed")
    assert replayed["deduplicated"] is True
    with pytest.raises(ValueError, match="is Done"):
        main.save_exchange("s1", "Claude", "After done", "Reply", request_id="after-done")


# ---------- additive migration and allow_startup_migrations=False ----------


def test_additive_migration_keeps_schema_version_and_strict_startup_checks_column_and_index(
    tmp_path: Path,
) -> None:
    assert SCHEMA_VERSION == 2
    db_path = tmp_path / "bridge.sqlite3"
    _create_legacy_v2_db_without_request_id(db_path)

    # 1. Missing exchanges.request_id must fail when allow_startup_migrations=False.
    with pytest.raises(RuntimeError, match="exchanges\\.request_id"):
        Store(db_path, allow_startup_migrations=False)

    # 2. Explicit migration adds column + partial index without bumping SCHEMA_VERSION.
    migrated = migrate_database(db_path)
    assert migrated["schema_version"] == 2
    managed = Store(db_path, allow_startup_migrations=False)
    existing = managed.list_exchanges("legacy-s1")
    assert len(existing) == 1
    assert existing[0].request_id is None

    # Idempotency works immediately after migration.
    a = managed.save_exchange("legacy-s1", "Claude", "New Q", "New A", request_id="after-mig")
    b = managed.save_exchange("legacy-s1", "Claude", "New Q", "New A", request_id="after-mig")
    assert a.exchange_id == b.exchange_id

    # 3. Missing partial unique index must fail when allow_startup_migrations=False.
    with sqlite3.connect(db_path) as conn:
        conn.execute(f"DROP INDEX {EXCHANGE_REQUEST_ID_INDEX}")
    with pytest.raises(RuntimeError, match=EXCHANGE_REQUEST_ID_INDEX):
        Store(db_path, allow_startup_migrations=False)

    # 4. Wrongly defined (non-partial or non-unique) index must also fail.
    with sqlite3.connect(db_path) as conn:
        conn.execute(
            f"CREATE INDEX {EXCHANGE_REQUEST_ID_INDEX} ON exchanges(session_id, request_id)"
        )
    with pytest.raises(RuntimeError, match=EXCHANGE_REQUEST_ID_INDEX):
        Store(db_path, allow_startup_migrations=False)

    with sqlite3.connect(db_path) as conn:
        conn.execute(f"DROP INDEX {EXCHANGE_REQUEST_ID_INDEX}")
        conn.execute(
            f"CREATE UNIQUE INDEX {EXCHANGE_REQUEST_ID_INDEX} ON exchanges(session_id, request_id)"
        )
    with pytest.raises(RuntimeError, match=EXCHANGE_REQUEST_ID_INDEX):
        Store(db_path, allow_startup_migrations=False)

    # Restoring via migrate_database recovers cleanly.
    with sqlite3.connect(db_path) as conn:
        conn.execute(f"DROP INDEX {EXCHANGE_REQUEST_ID_INDEX}")
    assert migrate_database(db_path)["schema_version"] == 2
    assert Store(db_path, allow_startup_migrations=False).schema_version() == 2


# ---------- MCP schema and client instructions ----------


def test_mcp_tool_schema_and_client_instructions_document_optional_request_id(load_main) -> None:
    main = load_main()
    tools = asyncio.run(main.mcp.list_tools())
    save_tool = next(tool for tool in tools if tool.name == "save_exchange")

    assert "request_id" in save_tool.inputSchema["properties"]
    assert "request_id" not in save_tool.inputSchema["required"]
    assert "request_id" in main.SERVER_INSTRUCTIONS
    assert len(main.SERVER_INSTRUCTIONS) <= 512

    model_instructions = Path("docs/model-instructions.md").read_text(encoding="utf-8")
    prompt_template = Path("docs/project-prompt-template.md").read_text(encoding="utf-8")
    for text in (model_instructions, prompt_template):
        assert "`request_id`" in text
        assert "conflict" in text.lower()


def test_retry_after_owner_edit_matches_original_request_without_reverting_edit(load_main):
    main = load_main()
    main.store.create_session("s1", "Edited")
    original = ("s1", "Claude", "Q", "Initial answer")
    first = main.save_exchange(*original, request_id="turn")
    exchange_id = first["exchange_id"]
    main.store.mask_exchange_response(exchange_id)
    main.store.update_exchange(exchange_id, assistant_response="Correction")
    edited = main.store.update_exchange(exchange_id, assistant_response="Final")
    replay = main.save_exchange(*original, request_id="turn")
    assert replay == {**first, "deduplicated": True}
    with pytest.raises(ExchangeConflictError):
        main.save_exchange("s1", "Claude", "Q", "Final", request_id="turn")
    assert main.store.list_exchanges("s1") == [edited]


def test_broken_display_formatter_does_not_turn_commit_into_failure(load_main, monkeypatch):
    main = load_main()
    main.store.create_session("s1", "Formatting")

    def fail(*args, **kwargs):
        raise ValueError("formatter unavailable")

    monkeypatch.setattr(main, "format_response_timestamp", fail)
    result = main.save_exchange("s1", "Claude", "Q", "A")
    assert result["ok"] and result["assistant_created_at_display"]
    assert result["assistant_created_at_timezone"] == "UTC"
    assert len(main.store.list_exchanges("s1")) == 1
