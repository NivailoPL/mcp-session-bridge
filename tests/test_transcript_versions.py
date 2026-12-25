"""Tests for Part A: transcript_version, context_version, and expected_version checks."""

from __future__ import annotations

import asyncio
import hashlib
from pathlib import Path
from typing import Any

import pytest

from app import session_package
from app.contexts import assemble_context, build_redactor, context_chunk, snapshot_file, snapshot_session
from app.session_package import (
    MASKED_MODEL_RESPONSE,
    render_session_overview,
    render_session_transcript,
    render_session_transcript_chunk,
)
from app.time_format import DISPLAY_TIMEZONE_SETTING_KEY


def _call_tool(main, name: str, arguments: dict[str, Any]) -> dict[str, Any]:
    async def _call():
        return await main.mcp._tool_manager.call_tool(name, arguments, convert_result=False)

    return asyncio.run(_call())


def _list_tools(main) -> dict[str, Any]:
    async def _list():
        return {tool.name: tool for tool in await main.mcp.list_tools()}

    return asyncio.run(_list())


def _seed_multi_chunk_session(
    main,
    session_id: str = "20261225-120000-versioned-session-abc123",
    *,
    title: str = "Versioned read session",
    exchange_count: int = 8,
) -> list[int]:
    main.store.create_session(session_id, title)
    exchange_ids: list[int] = []
    for index in range(1, exchange_count + 1):
        exchange = main.store.save_exchange(
            session_id,
            "Claude" if index % 2 else "ChatGPT",
            f"User question {index}: " + (f"q{index} " * 20),
            f"Model answer {index}: " + (f"a{index} " * 25),
        )
        exchange_ids.append(exchange.exchange_id)
    return exchange_ids


def _seed_multi_chunk_context(main) -> tuple[str, list[dict[str, Any]]]:
    s1 = "20261225-120100-ctx-source-one-111111"
    s2 = "20261225-120200-ctx-source-two-222222"
    main.store.create_session(s1, "First source session")
    main.store.create_session(s2, "Second source session")
    for idx in range(1, 5):
        main.store.save_exchange(s1, "Claude", f"Alpha Q{idx} " + ("x" * 60), f"Alpha A{idx} " + ("y" * 70))
        main.store.save_exchange(s2, "ChatGPT", f"Beta Q{idx} " + ("m" * 60), f"Beta A{idx} " + ("n" * 70))

    ctx = main.store.create_context("Synthetic context")["context_id"]
    redactor = build_redactor(main.store, public_base_url=main.settings.public_base_url)
    b1 = main.store.add_context_block(ctx, snapshot_session(main.store, s1, redactor=redactor))
    b2 = main.store.add_context_block(ctx, snapshot_session(main.store, s2, redactor=redactor))
    return ctx, [b1, b2]


def _assert_version_changed_reply(
    reply: dict[str, Any],
    *,
    id_key: str,
    expected_id: str,
    version_key: str,
    text_key: str,
) -> None:
    assert reply["ok"] is False
    assert reply["error_code"] == "version_changed"
    assert reply[id_key] == expected_id
    assert isinstance(reply[version_key], str) and reply[version_key]
    assert isinstance(reply["chunk_count"], int) and reply["chunk_count"] >= 1
    assert reply["restart_from_chunk"] == 1
    assert text_key not in reply
    assert "transcript_markdown" not in reply
    assert "context_markdown" not in reply
    error_lower = reply["error"].lower()
    assert "discard" in error_lower
    assert "chunk 1" in error_lower
    assert "two restarts" in error_lower
    assert "being changed" in error_lower


def _read_session_with_restart(
    main,
    session_id: str,
    *,
    mutate_after_chunk: int,
    mutate,
) -> tuple[str, dict[str, Any], int]:
    """Simulate a model reading every chunk with expected_version and restarting once after a mutation."""
    overview = _call_tool(main, "get_session_overview", {"session_id": session_id})
    assert overview["ok"] is True
    version = overview["transcript_version"]
    chunk_count = overview["transcript_chunk_count"]
    assert chunk_count >= mutate_after_chunk + 1

    held_chunks: list[str] = []
    mismatch_reply: dict[str, Any] | None = None
    restarts = 0
    mutated = False
    index = 1

    while index <= chunk_count:
        reply = _call_tool(
            main,
            "get_session_transcript_chunk",
            {
                "session_id": session_id,
                "chunk_index": index,
                "expected_version": version,
            },
        )
        if not reply["ok"]:
            assert reply["error_code"] == "version_changed"
            mismatch_reply = reply
            restarts += 1
            assert restarts <= 2
            held_chunks.clear()
            version = reply["transcript_version"]
            chunk_count = reply["chunk_count"]
            index = reply["restart_from_chunk"]
            continue

        assert reply["transcript_version"] == version
        held_chunks.append(reply["transcript_markdown"])
        if not mutated and index == mutate_after_chunk:
            mutate()
            mutated = True
        index += 1

    assert mismatch_reply is not None
    return "".join(held_chunks), mismatch_reply, restarts


def _read_context_with_restart(
    main,
    context_id: str,
    *,
    mutate_after_chunk: int,
    mutate,
) -> tuple[str, dict[str, Any], int]:
    """Simulate a model reading a context from chunk 1 with expected_version and restarting after a mutation."""
    first = _call_tool(main, "get_context", {"context_id": context_id, "chunk_index": 1})
    assert first["ok"] is True
    version = first["context_version"]
    chunk_count = first["chunk_count"]
    assert chunk_count >= mutate_after_chunk + 1

    held_chunks: list[str] = [first["context_markdown"]]
    mismatch_reply: dict[str, Any] | None = None
    restarts = 0
    mutated = False
    if mutate_after_chunk == 1:
        mutate()
        mutated = True
    index = 2

    while index <= chunk_count:
        reply = _call_tool(
            main,
            "get_context",
            {
                "context_id": context_id,
                "chunk_index": index,
                "expected_version": version,
            },
        )
        if not reply["ok"]:
            assert reply["error_code"] == "version_changed"
            mismatch_reply = reply
            restarts += 1
            assert restarts <= 2
            held_chunks.clear()
            version = reply["context_version"]
            chunk_count = reply["chunk_count"]
            index = reply["restart_from_chunk"]
            continue

        assert reply["context_version"] == version
        held_chunks.append(reply["context_markdown"])
        if not mutated and index == mutate_after_chunk:
            mutate()
            mutated = True
        index += 1

    assert mismatch_reply is not None
    return "".join(held_chunks), mismatch_reply, restarts


def _expected_current_transcript(main, session_id: str) -> str:
    session = main.store.get_session(session_id)
    assert session is not None
    exchanges = main.store.list_exchanges(session_id)
    tz = main._display_timezone_name()
    return render_session_transcript(session, exchanges, timezone_name=tz)["transcript_markdown"]


# ---------- Helper & determinism ----------


def test_shared_chunk_version_covers_text_limits_and_algorithm(monkeypatch) -> None:
    text = "line 1\nline 2\nline 3\n"
    base = session_package.chunk_version(text, max_lines=10, max_chars=100)

    assert isinstance(base, str) and len(base) >= 12
    assert session_package.chunk_version(text, max_lines=10, max_chars=100) == base
    assert session_package.chunk_version(text + "x", max_lines=10, max_chars=100) != base
    assert session_package.chunk_version(text, max_lines=11, max_chars=100) != base
    assert session_package.chunk_version(text, max_lines=10, max_chars=101) != base

    monkeypatch.setattr(session_package, "CHUNK_ALGORITHM_VERSION", "v999")
    assert session_package.chunk_version(text, max_lines=10, max_chars=100) != base


def test_unchanged_session_and_context_keep_stable_versions_and_sha256(load_main) -> None:
    main = load_main(transcript_max_lines=12, transcript_max_chars=350)
    sid = "20261225-120000-stable-session-abc123"
    _seed_multi_chunk_session(main, sid, exchange_count=5)

    overview_1 = _call_tool(main, "get_session_overview", {"session_id": sid})
    overview_2 = _call_tool(main, "get_session_overview", {"session_id": sid})
    assert overview_1["transcript_version"] == overview_2["transcript_version"]

    expected_markdown = _expected_current_transcript(main, sid)
    expected_sha = hashlib.sha256(expected_markdown.encode("utf-8")).hexdigest()
    assert overview_1["transcript_sha256"] == expected_sha

    chunks = [
        _call_tool(
            main,
            "get_session_transcript_chunk",
            {
                "session_id": sid,
                "chunk_index": idx,
                "expected_version": overview_1["transcript_version"],
            },
        )
        for idx in range(1, overview_1["transcript_chunk_count"] + 1)
    ]
    assert all(chunk["ok"] is True for chunk in chunks)
    assert all(chunk["transcript_version"] == overview_1["transcript_version"] for chunk in chunks)
    assert all(chunk["transcript_sha256"] == expected_sha for chunk in chunks)
    assert "".join(chunk["transcript_markdown"] for chunk in chunks) == expected_markdown

    ctx_id, _ = _seed_multi_chunk_context(main)
    assembled = assemble_context(main.store, ctx_id, public_base_url=main.settings.public_base_url)
    expected_ctx_sha = hashlib.sha256(assembled.markdown.encode("utf-8")).hexdigest()
    first = _call_tool(main, "get_context", {"context_id": ctx_id, "chunk_index": 1})
    second_first = _call_tool(main, "get_context", {"context_id": ctx_id, "chunk_index": 1})
    assert first["context_version"] == second_first["context_version"]
    assert first["context_sha256"] == expected_ctx_sha

    ctx_chunks = [first]
    for idx in range(2, first["chunk_count"] + 1):
        part = _call_tool(
            main,
            "get_context",
            {"context_id": ctx_id, "chunk_index": idx, "expected_version": first["context_version"]},
        )
        assert part["ok"] is True
        assert part["context_version"] == first["context_version"]
        assert part["context_sha256"] == expected_ctx_sha
        ctx_chunks.append(part)
    assert "".join(chunk["context_markdown"] for chunk in ctx_chunks) == assembled.markdown


def test_direct_render_and_context_chunk_helpers_include_versions(load_main) -> None:
    main = load_main(transcript_max_lines=10, transcript_max_chars=300)
    sid = "20261225-120000-helper-check-123456"
    _seed_multi_chunk_session(main, sid, exchange_count=3)
    session = main.store.get_session(sid)
    exchanges = main.store.list_exchanges(sid)

    overview = render_session_overview(session, exchanges, max_lines=10, max_chars=300)
    chunk = render_session_transcript_chunk(session, exchanges, chunk_index=1, max_lines=10, max_chars=300)
    assert overview["transcript_version"] == chunk["transcript_version"]

    ctx_id, _ = _seed_multi_chunk_context(main)
    assembled = assemble_context(main.store, ctx_id, public_base_url=main.settings.public_base_url)
    c1 = context_chunk(assembled, 1, max_lines=10, max_chars=300)
    assert c1["context_version"] == session_package.chunk_version(assembled.markdown, max_lines=10, max_chars=300)


# ---------- Session mid-read mutations ----------


def test_session_chunk_limit_change_mid_read_rejects_and_restart_yields_full_text(load_main) -> None:
    main = load_main(transcript_max_lines=180, transcript_max_chars=1_000)
    sid = "20261225-120000-limit-change-abc123"
    _seed_multi_chunk_session(main, sid, exchange_count=12)

    before_overview = _call_tool(main, "get_session_overview", {"session_id": sid})

    def change_limit() -> None:
        main.store.set_app_setting("transcript.chunk_max_chars", "2400")

    text, mismatch, restarts = _read_session_with_restart(
        main,
        sid,
        mutate_after_chunk=1,
        mutate=change_limit,
    )
    after_overview = _call_tool(main, "get_session_overview", {"session_id": sid})

    assert restarts == 1
    _assert_version_changed_reply(
        mismatch,
        id_key="session_id",
        expected_id=sid,
        version_key="transcript_version",
        text_key="transcript_markdown",
    )
    assert before_overview["transcript_sha256"] == after_overview["transcript_sha256"]
    assert before_overview["transcript_version"] != after_overview["transcript_version"]
    assert mismatch["transcript_version"] == after_overview["transcript_version"]
    assert mismatch["chunk_count"] == after_overview["transcript_chunk_count"]
    assert text == _expected_current_transcript(main, sid)


def test_session_max_lines_limit_change_mid_read_rejects(load_main) -> None:
    main = load_main(transcript_max_lines=10, transcript_max_chars=12_000)
    sid = "20261225-120000-lines-change-abc123"
    _seed_multi_chunk_session(main, sid, exchange_count=6)

    before = _call_tool(main, "get_session_overview", {"session_id": sid})
    text, mismatch, restarts = _read_session_with_restart(
        main,
        sid,
        mutate_after_chunk=1,
        mutate=lambda: main.store.set_app_setting("transcript.chunk_max_lines", "25"),
    )
    after = _call_tool(main, "get_session_overview", {"session_id": sid})

    assert restarts == 1
    assert before["transcript_sha256"] == after["transcript_sha256"]
    assert before["transcript_version"] != after["transcript_version"]
    assert mismatch["error_code"] == "version_changed"
    assert text == _expected_current_transcript(main, sid)


def test_session_mask_mid_read_rejects_without_leaking_masked_text(load_main) -> None:
    main = load_main(transcript_max_lines=12, transcript_max_chars=350)
    sid = "20261225-120000-mask-mid-read-abc123"
    main.store.create_session(sid, "Mask mid-read")
    secret_answer = "SECRET-SYNTHETIC-RESPONSE-DO-NOT-RETURN-999"
    first = main.store.save_exchange(sid, "Claude", "Prompt 1 " + ("q" * 80), secret_answer + (" " + "z" * 120))
    for idx in range(2, 7):
        main.store.save_exchange(sid, "ChatGPT", f"Prompt {idx} " + ("q" * 80), f"Reply {idx} " + ("r" * 120))

    text, mismatch, restarts = _read_session_with_restart(
        main,
        sid,
        mutate_after_chunk=2,
        mutate=lambda: main.store.mask_exchange_response(first.exchange_id, actor="owner"),
    )

    assert restarts == 1
    _assert_version_changed_reply(
        mismatch,
        id_key="session_id",
        expected_id=sid,
        version_key="transcript_version",
        text_key="transcript_markdown",
    )
    assert secret_answer not in str(mismatch)
    assert MASKED_MODEL_RESPONSE not in str(mismatch)
    assert secret_answer not in text
    assert MASKED_MODEL_RESPONSE in text
    assert text == _expected_current_transcript(main, sid)


def test_session_edit_delete_and_add_exchange_mid_read_reject_and_recover(load_main) -> None:
    # Edit
    main = load_main(transcript_max_lines=12, transcript_max_chars=350)
    sid_edit = "20261225-120000-edit-mid-read-111111"
    ids = _seed_multi_chunk_session(main, sid_edit, exchange_count=6)
    text, mismatch, _ = _read_session_with_restart(
        main,
        sid_edit,
        mutate_after_chunk=1,
        mutate=lambda: main.store.update_exchange(ids[2], assistant_response="Edited answer payload " + ("e" * 90)),
    )
    _assert_version_changed_reply(
        mismatch,
        id_key="session_id",
        expected_id=sid_edit,
        version_key="transcript_version",
        text_key="transcript_markdown",
    )
    assert "Edited answer payload" in text
    assert text == _expected_current_transcript(main, sid_edit)

    # Delete
    sid_del = "20261225-120000-del-mid-read-222222"
    ids_del = _seed_multi_chunk_session(main, sid_del, exchange_count=6)
    text_del, mismatch_del, _ = _read_session_with_restart(
        main,
        sid_del,
        mutate_after_chunk=1,
        mutate=lambda: main.store.delete_exchange(ids_del[1], reason="cleanup", actor="owner"),
    )
    _assert_version_changed_reply(
        mismatch_del,
        id_key="session_id",
        expected_id=sid_del,
        version_key="transcript_version",
        text_key="transcript_markdown",
    )
    assert "User question 2:" not in text_del
    assert text_del == _expected_current_transcript(main, sid_del)

    # Add
    sid_add = "20261225-120000-add-mid-read-333333"
    _seed_multi_chunk_session(main, sid_add, exchange_count=6)
    text_add, mismatch_add, _ = _read_session_with_restart(
        main,
        sid_add,
        mutate_after_chunk=1,
        mutate=lambda: main.store.save_exchange(sid_add, "Gemini", "Brand new question", "Brand new answer"),
    )
    _assert_version_changed_reply(
        mismatch_add,
        id_key="session_id",
        expected_id=sid_add,
        version_key="transcript_version",
        text_key="transcript_markdown",
    )
    assert "Brand new answer" in text_add
    assert text_add == _expected_current_transcript(main, sid_add)


def test_session_rename_and_group_move_mid_read_reject(load_main) -> None:
    main = load_main(transcript_max_lines=12, transcript_max_chars=350)
    main.store.create_session_group("Work", "#22c55e", "briefcase", group_id="work")

    sid_rename = "20261225-120000-rename-mid-read-111111"
    _seed_multi_chunk_session(main, sid_rename, exchange_count=6)
    text_rename, mismatch_rename, _ = _read_session_with_restart(
        main,
        sid_rename,
        mutate_after_chunk=1,
        mutate=lambda: main.store.set_session_title(sid_rename, "A much longer renamed session title for testing"),
    )
    _assert_version_changed_reply(
        mismatch_rename,
        id_key="session_id",
        expected_id=sid_rename,
        version_key="transcript_version",
        text_key="transcript_markdown",
    )
    assert "A much longer renamed session title for testing" in text_rename
    assert text_rename == _expected_current_transcript(main, sid_rename)

    sid_move = "20261225-120000-move-mid-read-222222"
    _seed_multi_chunk_session(main, sid_move, exchange_count=6)
    text_move, mismatch_move, _ = _read_session_with_restart(
        main,
        sid_move,
        mutate_after_chunk=1,
        mutate=lambda: main.store.set_session_group(sid_move, "work"),
    )
    _assert_version_changed_reply(
        mismatch_move,
        id_key="session_id",
        expected_id=sid_move,
        version_key="transcript_version",
        text_key="transcript_markdown",
    )
    assert "group_id: `work`" in text_move
    assert text_move == _expected_current_transcript(main, sid_move)


def test_session_display_timezone_change_mid_read_rejects(load_main) -> None:
    main = load_main(transcript_max_lines=12, transcript_max_chars=350)
    sid = "20261225-120000-tz-mid-read-abc123"
    _seed_multi_chunk_session(main, sid, exchange_count=6)

    text, mismatch, restarts = _read_session_with_restart(
        main,
        sid,
        mutate_after_chunk=1,
        mutate=lambda: main.store.set_app_setting(DISPLAY_TIMEZONE_SETTING_KEY, "Europe/Warsaw"),
    )

    assert restarts == 1
    _assert_version_changed_reply(
        mismatch,
        id_key="session_id",
        expected_id=sid,
        version_key="transcript_version",
        text_key="transcript_markdown",
    )
    assert "response_display_timezone: Europe/Warsaw" in text
    assert text == _expected_current_transcript(main, sid)


def test_transcript_shrinking_below_requested_chunk_returns_version_changed_not_range_error(load_main) -> None:
    main = load_main(transcript_max_lines=10, transcript_max_chars=300)
    sid = "20261225-120000-shrink-mid-read-abc123"
    ids = _seed_multi_chunk_session(main, sid, exchange_count=8)

    overview = _call_tool(main, "get_session_overview", {"session_id": sid})
    old_version = overview["transcript_version"]
    old_chunk_count = overview["transcript_chunk_count"]
    assert old_chunk_count >= 4

    for exchange_id in ids[1:]:
        main.store.delete_exchange(exchange_id, reason="shrink", actor="owner")

    after_overview = _call_tool(main, "get_session_overview", {"session_id": sid})
    assert after_overview["transcript_chunk_count"] < old_chunk_count

    # Requesting a chunk index beyond the new count with the old version must report version_changed.
    reply = _call_tool(
        main,
        "get_session_transcript_chunk",
        {
            "session_id": sid,
            "chunk_index": old_chunk_count,
            "expected_version": old_version,
        },
    )
    _assert_version_changed_reply(
        reply,
        id_key="session_id",
        expected_id=sid,
        version_key="transcript_version",
        text_key="transcript_markdown",
    )
    assert reply["transcript_version"] == after_overview["transcript_version"]
    assert reply["chunk_count"] == after_overview["transcript_chunk_count"]

    # Same out-of-range chunk with the CURRENT version is a normal range error.
    range_reply = _call_tool(
        main,
        "get_session_transcript_chunk",
        {
            "session_id": sid,
            "chunk_index": old_chunk_count,
            "expected_version": after_overview["transcript_version"],
        },
    )
    assert range_reply["ok"] is False
    assert "error_code" not in range_reply
    assert "chunk_index must be between 1 and" in range_reply["error"]


# ---------- Context mid-read mutations ----------


def test_context_limit_change_mid_read_rejects_and_restart_yields_full_text(load_main) -> None:
    main = load_main(transcript_max_lines=180, transcript_max_chars=1_000)
    ctx_id, _ = _seed_multi_chunk_context(main)

    before_first = _call_tool(main, "get_context", {"context_id": ctx_id, "chunk_index": 1})
    text, mismatch, restarts = _read_context_with_restart(
        main,
        ctx_id,
        mutate_after_chunk=1,
        mutate=lambda: main.store.set_app_setting("transcript.chunk_max_chars", "2400"),
    )
    after_first = _call_tool(main, "get_context", {"context_id": ctx_id, "chunk_index": 1})
    expected_md = assemble_context(main.store, ctx_id, public_base_url=main.settings.public_base_url).markdown

    assert restarts == 1
    _assert_version_changed_reply(
        mismatch,
        id_key="context_id",
        expected_id=ctx_id,
        version_key="context_version",
        text_key="context_markdown",
    )
    assert before_first["context_sha256"] == after_first["context_sha256"]
    assert before_first["context_version"] != after_first["context_version"]
    assert mismatch["context_version"] == after_first["context_version"]
    assert mismatch["chunk_count"] == after_first["chunk_count"]
    assert text == expected_md


def test_context_block_added_removed_reordered_and_refreshed_mid_read_reject(load_main) -> None:
    main = load_main(transcript_max_lines=10, transcript_max_chars=320)
    ctx_id, blocks = _seed_multi_chunk_context(main)
    redactor = build_redactor(main.store, public_base_url=main.settings.public_base_url)

    # 1. Block added
    extra_file = main.store.save_session_file(
        "20261225-120100-ctx-source-one-111111",
        "added-note.md",
        "# Added Note\n\n" + ("extra context line\n" * 12),
    )
    added_holder: dict[str, Any] = {}

    def add_block() -> None:
        added_holder["block"] = main.store.add_context_block(
            ctx_id,
            snapshot_file(main.store, extra_file.file_id, redactor=redactor),
        )

    text_added, mismatch_added, _ = _read_context_with_restart(
        main,
        ctx_id,
        mutate_after_chunk=1,
        mutate=add_block,
    )
    _assert_version_changed_reply(
        mismatch_added,
        id_key="context_id",
        expected_id=ctx_id,
        version_key="context_version",
        text_key="context_markdown",
    )
    assert "added-note.md" in text_added
    assert text_added == assemble_context(main.store, ctx_id, public_base_url=main.settings.public_base_url).markdown

    # 2. Block reordered
    text_reordered, mismatch_reordered, _ = _read_context_with_restart(
        main,
        ctx_id,
        mutate_after_chunk=1,
        mutate=lambda: main.store.move_context_block(blocks[1]["block_id"], context_id=ctx_id, position=0),
    )
    _assert_version_changed_reply(
        mismatch_reordered,
        id_key="context_id",
        expected_id=ctx_id,
        version_key="context_version",
        text_key="context_markdown",
    )
    assert text_reordered.index("Second source session") < text_reordered.index("First source session")
    assert text_reordered == assemble_context(main.store, ctx_id, public_base_url=main.settings.public_base_url).markdown

    # 3. Block refreshed
    def refresh_block() -> None:
        main.store.save_exchange(
            "20261225-120100-ctx-source-one-111111",
            "Gemini",
            "Fresh question after snapshot",
            "Fresh answer after snapshot",
        )
        fresh_redactor = build_redactor(main.store, public_base_url=main.settings.public_base_url)
        main.store.refresh_context_block(
            blocks[0]["block_id"],
            snapshot_session(main.store, "20261225-120100-ctx-source-one-111111", redactor=fresh_redactor),
        )

    text_refreshed, mismatch_refreshed, _ = _read_context_with_restart(
        main,
        ctx_id,
        mutate_after_chunk=1,
        mutate=refresh_block,
    )
    _assert_version_changed_reply(
        mismatch_refreshed,
        id_key="context_id",
        expected_id=ctx_id,
        version_key="context_version",
        text_key="context_markdown",
    )
    assert "Fresh answer after snapshot" in text_refreshed
    assert text_refreshed == assemble_context(main.store, ctx_id, public_base_url=main.settings.public_base_url).markdown

    # 4. Block removed
    text_removed, mismatch_removed, _ = _read_context_with_restart(
        main,
        ctx_id,
        mutate_after_chunk=1,
        mutate=lambda: main.store.delete_context_block(added_holder["block"]["block_id"]),
    )
    _assert_version_changed_reply(
        mismatch_removed,
        id_key="context_id",
        expected_id=ctx_id,
        version_key="context_version",
        text_key="context_markdown",
    )
    assert "added-note.md" not in text_removed
    assert text_removed == assemble_context(main.store, ctx_id, public_base_url=main.settings.public_base_url).markdown


def test_context_shrinking_below_requested_chunk_returns_version_changed_not_range_error(load_main) -> None:
    main = load_main(transcript_max_lines=8, transcript_max_chars=260)
    ctx_id, blocks = _seed_multi_chunk_context(main)

    first = _call_tool(main, "get_context", {"context_id": ctx_id, "chunk_index": 1})
    old_version = first["context_version"]
    old_count = first["chunk_count"]
    assert old_count >= 4

    main.store.delete_context_block(blocks[1]["block_id"])
    after = _call_tool(main, "get_context", {"context_id": ctx_id, "chunk_index": 1})
    assert after["chunk_count"] < old_count

    reply = _call_tool(
        main,
        "get_context",
        {"context_id": ctx_id, "chunk_index": old_count, "expected_version": old_version},
    )
    _assert_version_changed_reply(
        reply,
        id_key="context_id",
        expected_id=ctx_id,
        version_key="context_version",
        text_key="context_markdown",
    )
    assert reply["context_version"] == after["context_version"]
    assert reply["chunk_count"] == after["chunk_count"]


# ---------- Check order, blank/omitted expected_version, and tool schema ----------


def test_chunk_index_below_one_beats_version_mismatch_for_both_tools(load_main) -> None:
    main = load_main(transcript_max_lines=12, transcript_max_chars=350)
    sid = "20261225-120000-order-check-abc123"
    _seed_multi_chunk_session(main, sid, exchange_count=3)
    ctx_id, _ = _seed_multi_chunk_context(main)

    for bad_index in (0, -2):
        session_reply = _call_tool(
            main,
            "get_session_transcript_chunk",
            {"session_id": sid, "chunk_index": bad_index, "expected_version": "stale-version"},
        )
        assert session_reply["ok"] is False
        assert "error_code" not in session_reply
        assert "chunk_index must be between 1 and" in session_reply["error"]

        context_reply = _call_tool(
            main,
            "get_context",
            {"context_id": ctx_id, "chunk_index": bad_index, "expected_version": "stale-version"},
        )
        assert context_reply["ok"] is False
        assert "error_code" not in context_reply
        assert "chunk_index must be between 1 and" in context_reply["error"]


def test_blank_or_omitted_expected_version_preserves_legacy_behaviour(load_main) -> None:
    main = load_main(transcript_max_lines=12, transcript_max_chars=350)
    sid = "20261225-120000-legacy-compat-abc123"
    _seed_multi_chunk_session(main, sid, exchange_count=4)
    ctx_id, _ = _seed_multi_chunk_context(main)

    # Omitted, empty, and whitespace-only all work identically and include version.
    omitted_s = _call_tool(main, "get_session_transcript_chunk", {"session_id": sid, "chunk_index": 1})
    empty_s = _call_tool(main, "get_session_transcript_chunk", {"session_id": sid, "chunk_index": 1, "expected_version": ""})
    spaces_s = _call_tool(main, "get_session_transcript_chunk", {"session_id": sid, "chunk_index": 1, "expected_version": "   \t\n "})
    assert omitted_s == empty_s == spaces_s
    assert omitted_s["ok"] is True
    assert omitted_s["transcript_version"]

    # Mutating mid-read without expected_version still succeeds (unprotected legacy client).
    main.store.set_app_setting("transcript.chunk_max_chars", "2000")
    after_s = _call_tool(main, "get_session_transcript_chunk", {"session_id": sid, "chunk_index": 1})
    assert after_s["ok"] is True
    assert after_s["transcript_version"] != omitted_s["transcript_version"]

    # Same for get_context.
    omitted_c = _call_tool(main, "get_context", {"context_id": ctx_id, "chunk_index": 1})
    empty_c = _call_tool(main, "get_context", {"context_id": ctx_id, "chunk_index": 1, "expected_version": ""})
    spaces_c = _call_tool(main, "get_context", {"context_id": ctx_id, "chunk_index": 1, "expected_version": "   "})
    assert omitted_c == empty_c == spaces_c
    assert omitted_c["ok"] is True
    assert omitted_c["context_version"]


def test_expected_version_schema_is_optional_and_docs_explain_protocol(load_main) -> None:
    main = load_main()
    tools = _list_tools(main)

    for tool_name in ("get_session_transcript_chunk", "get_context"):
        tool = tools[tool_name]
        assert "expected_version" in tool.inputSchema["properties"]
        assert "expected_version" not in tool.inputSchema.get("required", [])
        description = (tool.description or "").lower()
        assert "expected_version" in description
        assert "version_changed" in description
        assert "two restarts" in description

    overview_desc = (tools["get_session_overview"].description or "").lower()
    assert "transcript_version" in overview_desc
    assert "expected_version" in overview_desc

    assert len(main.SERVER_INSTRUCTIONS) <= 512
    assert "expected_version" in main.SERVER_INSTRUCTIONS

    for doc_path in ("docs/model-instructions.md", "docs/project-prompt-template.md"):
        doc = Path(doc_path).read_text(encoding="utf-8")
        assert "`transcript_version`" in doc
        assert "`context_version`" in doc
        assert "`expected_version`" in doc
        assert "version_changed" in doc
        assert "two restarts" in doc.lower()
