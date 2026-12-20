from __future__ import annotations

from typing import Any

import pytest

import json

from app.session_states import (
    ACTIVE,
    DAY_SECONDS,
    DONE,
    EXPIRED,
    EXPIRING,
    LEGACY_SETTINGS_KEY,
    PAUSED,
    SETTINGS_KEY,
    SessionStates,
    StateError,
    default_settings,
    is_read_only,
    read_settings,
    session_state,
    validate_settings,
)
from app.storage import Store

NOW = 1_800_000_000
DAY = DAY_SECONDS


def rule(**overrides: Any) -> dict[str, Any]:
    return {**default_settings(), "enabled": True, **overrides}


def state_of(settings: dict[str, Any] | None = None, *, days_ago: float, now: int = NOW, **kwargs: Any) -> dict[str, Any]:
    values = {
        "last_turn_at": int(now - days_ago * DAY),
        "pinned": False,
        "group_id": "work",
        "reopened_until": None,
        "stored_state": None,
        "state_set_at": None,
        **kwargs,
    }
    return session_state(settings or rule(), now=now, **values)


# ---------- the rule ----------

def test_undecided_session_goes_active_expiring_expired():
    assert state_of(days_ago=29)["state"] == ACTIVE
    assert state_of(days_ago=29)["changes_at"] == NOW + 1 * DAY

    expiring = state_of(days_ago=30)
    assert expiring["state"] == EXPIRING
    assert expiring["since"] == NOW
    assert expiring["changes_at"] == NOW + 7 * DAY

    expired = state_of(days_ago=37)
    assert expired["state"] == EXPIRED
    assert expired["since"] == NOW
    assert expired["changes_at"] is None


def test_windows_follow_the_settings():
    settings = rule(expire_after_days=7, decide_within_days=3)
    assert state_of(settings, days_ago=6.9)["state"] == ACTIVE
    assert state_of(settings, days_ago=8)["state"] == EXPIRING
    assert state_of(settings, days_ago=10)["state"] == EXPIRED


def test_keep_active_holds_from_the_click():
    clicked = NOW - 3 * DAY  # clicked on day 33 of silence
    held = state_of(days_ago=36, reopened_until=clicked + 30 * DAY)
    assert held["state"] == ACTIVE
    assert held["changes_at"] == clicked + 30 * DAY
    # once the extra month passes, it waits in the strip again
    assert state_of(days_ago=36, reopened_until=NOW - 1 * DAY)["state"] == EXPIRING


def test_paused_until_a_new_exchange_or_ask_again():
    paused = state_of(days_ago=40, stored_state=PAUSED, state_set_at=NOW - 7 * DAY)
    assert paused["state"] == PAUSED
    assert paused["since"] == NOW - 7 * DAY
    assert paused["changes_at"] == NOW + 83 * DAY

    # a new exchange after the decision makes it Active again
    assert state_of(days_ago=1, stored_state=PAUSED, state_set_at=NOW - 7 * DAY)["state"] == ACTIVE

    # 90 days later Bridge asks again, and without an answer it expires
    asked = state_of(days_ago=200, stored_state=PAUSED, state_set_at=NOW - 92 * DAY)
    assert asked["state"] == EXPIRING
    assert asked["since"] == NOW - 2 * DAY
    assert state_of(days_ago=200, stored_state=PAUSED, state_set_at=NOW - 100 * DAY)["state"] == EXPIRED

    # "never" keeps it paused for good
    never = rule(paused_ask_again_days=None)
    forever = state_of(never, days_ago=400, stored_state=PAUSED, state_set_at=NOW - 365 * DAY)
    assert forever == {"state": PAUSED, "since": NOW - 365 * DAY, "changes_at": None}


def test_done_stays_done():
    done = state_of(days_ago=300, stored_state=DONE, state_set_at=NOW - 250 * DAY)
    assert done == {"state": DONE, "since": NOW - 250 * DAY, "changes_at": None}


def test_off_scope_and_pins_keep_sessions_active():
    assert state_of(rule(enabled=False), days_ago=500)["state"] == ACTIVE
    assert state_of(rule(never_expire_group_ids=["work"]), days_ago=500)["state"] == ACTIVE
    assert state_of(rule(never_expire_group_ids=["other"]), days_ago=500)["state"] == EXPIRED
    assert state_of(days_ago=500, pinned=True)["state"] == ACTIVE


def test_read_only_means_done_or_expired():
    assert is_read_only({"state": DONE})
    assert is_read_only({"state": EXPIRED})
    for state in (ACTIVE, EXPIRING, PAUSED):
        assert not is_read_only({"state": state})


# ---------- storage ----------

def test_store_keeps_the_decision_without_touching_updated_at(tmp_path):
    store = Store(tmp_path / "bridge.sqlite3")
    store.create_session("s1", "Session one")
    before = store.get_session("s1").updated_at

    store.set_session_state("s1", PAUSED, now=NOW)
    activity = store.get_session_activity("s1")
    assert activity["state"] == PAUSED
    assert activity["state_set_at"] == NOW
    assert store.get_session("s1").updated_at == before

    store.set_session_state("s1", None)
    activity = store.get_session_activity("s1")
    assert activity["state"] is None
    assert activity["state_set_at"] is None


def test_store_refuses_unknown_states_and_sessions(tmp_path):
    store = Store(tmp_path / "bridge.sqlite3")
    store.create_session("s1", "Session one")
    with pytest.raises(ValueError):
        store.set_session_state("s1", "expired")
    with pytest.raises(ValueError):
        store.set_session_state("missing", DONE)


# ---------- settings ----------

def test_defaults_when_nothing_is_stored():
    assert read_settings(None) == default_settings()
    assert read_settings("not json") == default_settings()


def test_the_summaries_choices_carry_over_once():
    legacy = json.dumps({"enabled": True, "close_after_days": 14, "group_ids": ["work"], "skip_pinned": False, "card_color": "paper"})
    carried = read_settings(None, legacy)
    assert carried["enabled"] is True
    assert carried["expire_after_days"] == 14
    # Summaries listed groups that close; the new list is groups that never expire, so it starts empty
    assert carried["never_expire_group_ids"] == []
    assert "close_after_days" not in carried and "card_color" not in carried
    # once the new settings exist, the old ones are ignored
    assert read_settings(json.dumps({"enabled": False}), legacy)["enabled"] is False


def test_one_unreadable_stored_value_keeps_its_default_only():
    settings = read_settings(json.dumps({"expire_after_days": 45, "decide_within_days": 3}))
    assert settings["expire_after_days"] == 30
    assert settings["decide_within_days"] == 3


@pytest.mark.parametrize(
    "payload",
    [
        {},
        {"close_after_days": 30},
        {"expire_after_days": 45},
        {"expire_after_days": True},
        {"decide_within_days": "7"},
        {"paused_ask_again_days": 0},
        {"map_max_days": 365},
        {"active_chapters": 4},
        {"enabled": "yes"},
        {"never_expire_group_ids": "work"},
        {"never_expire_group_ids": [""]},
        {"never_expire_group_ids": None},
        {"note_model": True},
        {"note_model": "x" * 97},
        {"note_effort": "extreme"},
    ],
)
def test_settings_validation_refuses(payload):
    with pytest.raises(StateError) as error:
        validate_settings(payload, default_settings())
    assert error.value.code == "settings_invalid"


def test_settings_validation_accepts_every_choice():
    settings = validate_settings(
        {
            "enabled": True, "expire_after_days": 90, "decide_within_days": 14, "paused_ask_again_days": None,
            "map_active_limit": None, "map_paused_window": 30, "map_done_window": 30, "map_expired_window": 90,
            "map_max_days": 180, "active_chapters": None, "note_model": "  gpt-6-luna  ", "note_effort": "medium",
            "never_expire_group_ids": ["a", "a", "b"],
        },
        default_settings(),
    )
    assert settings["paused_ask_again_days"] is None
    assert settings["note_model"] == "gpt-6-luna"
    assert settings["never_expire_group_ids"] == ["a", "b"]


def test_first_save_retires_the_summaries_prototype(tmp_path):
    store = Store(tmp_path / "bridge.sqlite3")
    for session_id in ("s1", "s2"):
        store.create_session(session_id, session_id)
        store.queue_session_summary(session_id)
    store.set_app_setting(LEGACY_SETTINGS_KEY, json.dumps({"enabled": True, "close_after_days": 60}))
    states = SessionStates(store)
    assert states.settings()["expire_after_days"] == 60

    saved = states.save_settings({"decide_within_days": 3})
    assert saved["enabled"] is True and saved["expire_after_days"] == 60 and saved["decide_within_days"] == 3
    assert store.get_app_setting(LEGACY_SETTINGS_KEY) is None
    assert store.list_session_summaries() == {}
    assert json.loads(store.get_app_setting(SETTINGS_KEY))["decide_within_days"] == 3

    # a later save deletes nothing written since
    store.queue_session_summary("s1")
    states.save_settings({"map_enabled": False})
    assert set(store.list_session_summaries()) == {"s1"}


def test_admin_settings_payload_carries_session_states(admin_client):
    client, _csrf = admin_client()
    response = client.get("/admin/api/settings")
    assert response.status_code == 200, response.text
    block = response.json()["settings"]["session_states"]
    assert block["expire_after_days"] == 30
    assert block["choices"]["map_max_days"] == [30, 90, 180]


# ---------- notes for models ----------

import asyncio
import time

from app.codex_app_server import CodexUnavailableError
from app.session_states import (
    NOTE_INPUT_MAX_CHARS,
    compose_note_prompt,
    count_sentences,
    note_problem,
    render_note_input,
)

GOOD_PAUSED = "Rozmowa o zamykaniu wątków w Bridge'u. Stanęło na długości notek."
GOOD_DONE = "Wątek o ikonach modeli w Bridge'u. Powstała edycja rodzin w ustawieniach."
GOOD_EXPIRED = "Test podsumowań modelem Astra · koszt · limit 5h · Sol"


class FakeCodex:
    def __init__(self, outcomes: list[Any]):
        self.outcomes = list(outcomes)
        self.calls: list[dict[str, Any]] = []

    async def extract_structured(self, message: str, **kwargs: Any) -> dict[str, Any]:
        self.calls.append({"message": message, **kwargs})
        outcome = self.outcomes.pop(0)
        if isinstance(outcome, BaseException):
            raise outcome
        return {"note": outcome}


def build(tmp_path, codex: Any = None, **settings: Any) -> tuple[Store, SessionStates]:
    store = Store(tmp_path / "bridge.sqlite3")
    runtime = SessionStates(store, codex, fallback_model=lambda: "gpt-5.6-sol")
    store.set_app_setting(SETTINGS_KEY, json.dumps({**default_settings(), "enabled": True, **settings}))
    return store, runtime


def session_with_turns(store: Store, session_id: str, *, days_ago: float, turns: int = 2, group_id: str = "") -> None:
    store.create_session(session_id, f"Session {session_id}", group_id=group_id)
    for index in range(turns):
        store.save_exchange(session_id, "Claude", f"Question {index}", f"Answer {index}")
    stamp = int(time.time() - days_ago * DAY)
    with store._connect() as conn:
        conn.execute("UPDATE exchanges SET created_at = ?, assistant_created_at = ? WHERE session_id = ?", (stamp, stamp, session_id))
        conn.execute("UPDATE sessions SET created_at = ? WHERE session_id = ?", (stamp, session_id))


def drain(runtime: SessionStates) -> None:
    async def run() -> None:
        await runtime.tick()
        await runtime.wait()

    asyncio.run(run())


def test_sentence_count_ignores_abbreviations_and_decimals():
    assert count_sentences("Rozmowa dotyczy np. GPT i Claude. Stanęło na wersji 2.5.") == 2
    assert count_sentences("Bez kropki na końcu") == 1
    assert count_sentences("Jedno. Drugie. Trzecie.") == 3
    assert count_sentences("Is it done? Yes!") == 2


def test_note_shape_rules():
    assert note_problem("paused", GOOD_PAUSED) is None
    assert "characters" in note_problem("done", "a" * 241)
    assert "sentences" in note_problem("done", "Jedno. Drugie. Trzecie.")
    assert note_problem("expired", GOOD_EXPIRED) is None
    assert "·" in note_problem("expired", "Test podsumowań modelem Astra i jego koszt.")
    assert note_problem("paused", "   ") == "the note is empty"


def test_pause_writes_a_paused_note(tmp_path):
    codex = FakeCodex([GOOD_PAUSED])
    store, runtime = build(tmp_path, codex)
    session_with_turns(store, "s1", days_ago=31)
    store.set_session_state("s1", PAUSED)
    assert runtime.candidates() == [("s1", "paused")]

    drain(runtime)
    note = runtime.state_for("s1")["note"]
    assert note["kind"] == "paused" and note["content"] == GOOD_PAUSED and note["status"] == "done"
    assert runtime.candidates() == []
    assert "paused this conversation" in codex.calls[0]["message"]


def test_note_waiting_says_when_the_queue_will_write_it_by_itself(tmp_path):
    codex = FakeCodex([GOOD_DONE])
    store, runtime = build(tmp_path, codex)
    session_with_turns(store, "s1", days_ago=2)
    assert runtime.note_waiting("s1") is False  # active: no note

    store.set_session_state("s1", DONE)
    assert runtime.note_waiting("s1") is True
    store.set_token_features({"enabled": False})
    assert runtime.note_waiting("s1") is False  # Runs models off: nothing will start
    store.set_token_features({"enabled": True})

    drain(runtime)
    assert runtime.note_waiting("s1") is False  # written
    assert SessionStates(store, None, fallback_model=lambda: "x").note_waiting("s1") is False


def test_a_note_over_the_limit_is_retried_once_then_failed(tmp_path):
    codex = FakeCodex(["x" * 260, GOOD_DONE])
    store, runtime = build(tmp_path, codex)
    session_with_turns(store, "s1", days_ago=2)
    store.set_session_state("s1", DONE)
    drain(runtime)
    assert runtime.state_for("s1")["note"]["content"] == GOOD_DONE
    assert "rejected because the note has 260 characters" in codex.calls[1]["message"]

    codex.outcomes = ["y" * 260, "z" * 260]
    session_with_turns(store, "s2", days_ago=2)
    store.set_session_state("s2", DONE)
    drain(runtime)
    note = runtime.state_for("s2")["note"]
    assert note["status"] == "failed" and "Rejected twice" in note["error"]
    # a failed note waits for Rewrite
    assert runtime.candidates() == []


def test_changing_state_writes_a_note_of_the_new_kind(tmp_path):
    codex = FakeCodex([GOOD_PAUSED, GOOD_DONE])
    store, runtime = build(tmp_path, codex)
    session_with_turns(store, "s1", days_ago=31)
    store.set_session_state("s1", PAUSED)
    drain(runtime)
    store.set_session_state("s1", DONE)
    assert runtime.candidates() == [("s1", "done")]
    drain(runtime)
    note = runtime.state_for("s1")["note"]
    assert note["kind"] == "done" and note["content"] == GOOD_DONE


def test_time_expired_sessions_get_expired_notes_and_active_ones_none(tmp_path):
    codex = FakeCodex([GOOD_EXPIRED])
    store, runtime = build(tmp_path, codex)
    session_with_turns(store, "old", days_ago=40)
    session_with_turns(store, "waiting", days_ago=32)
    session_with_turns(store, "fresh", days_ago=1)
    assert runtime.candidates() == [("old", "expired")]
    drain(runtime)
    assert runtime.state_for("old")["note"]["kind"] == "expired"
    assert runtime.state_for("waiting")["note"] is None


def test_runs_models_off_sensitive_groups_and_unsaved_settings_write_nothing(tmp_path):
    codex = FakeCodex([GOOD_EXPIRED])
    store, runtime = build(tmp_path, codex)
    group = store.create_session_group("Deep", "#f472b6", "heart")
    store.update_session_group(group.group_id, is_sensitive=True)
    session_with_turns(store, "secret", days_ago=40, group_id=group.group_id)
    assert runtime.candidates() == []

    session_with_turns(store, "old", days_ago=40)
    store.set_token_features({"enabled": False})
    drain(runtime)
    assert codex.calls == []

    store.set_token_features({"enabled": True})
    store.delete_app_setting(SETTINGS_KEY)
    store.set_app_setting(LEGACY_SETTINGS_KEY, json.dumps({"enabled": True}))
    drain(runtime)
    assert codex.calls == []


def test_unavailable_codex_leaves_the_note_queued_and_restart_requeues(tmp_path):
    codex = FakeCodex([CodexUnavailableError("down")])
    store, runtime = build(tmp_path, codex)
    session_with_turns(store, "s1", days_ago=2)
    store.set_session_state("s1", DONE)
    drain(runtime)
    assert runtime.state_for("s1")["note"] is None or runtime.state_for("s1")["note"]["status"] == "queued"
    assert runtime.candidates() == [("s1", "done")]

    store.start_session_summary("s1", "gpt")
    runtime.recover()
    assert store.get_session_summary("s1")["status"] == "queued"


def test_note_input_is_bounded_and_carries_title_chapters_and_last_turns(tmp_path):
    store = Store(tmp_path / "bridge.sqlite3")
    store.create_session("long", "Long session")
    for index in range(40):
        store.save_exchange("long", "Claude", f"Question {index} " + "q" * 2000, f"Answer {index} " + "a" * 2000)
    ids = [exchange.exchange_id for exchange in store.list_exchanges("long")]
    store.create_strand("long", "Pierwszy rozdział", [[ids[0], ids[3]]])
    text = render_note_input("Long session", ["Pierwszy rozdział"], store.list_exchanges("long"))
    assert len(text) <= NOTE_INPUT_MAX_CHARS + 200
    assert text.startswith("Session title: Long session")
    assert "Chapters: Pierwszy rozdział" in text
    assert "Question 39" in text and "Question 0 " not in text
    assert "earlier turns left out" in text
    assert "Conversation:" in compose_note_prompt("done", text)


def test_a_hand_edit_is_kept_until_rewrite(tmp_path):
    codex = FakeCodex([GOOD_DONE, "Inny opis wątku o ikonach."])
    store, runtime = build(tmp_path, codex)
    session_with_turns(store, "s1", days_ago=2)
    store.set_session_state("s1", DONE)
    drain(runtime)
    runtime.edit("s1", "Moje własne zdanie o ikonach.")
    assert runtime.state_for("s1")["note"]["edited"] is True
    assert runtime.candidates() == []

    with pytest.raises(StateError):
        runtime.edit("s1", "z" * 241)

    async def rewrite() -> None:
        runtime.rewrite("s1")
        await runtime.wait()

    asyncio.run(rewrite())
    note = runtime.state_for("s1")["note"]
    assert note["content"] == "Inny opis wątku o ikonach." and note["edited"] is False


def test_active_sessions_have_no_note_to_edit_or_rewrite(tmp_path):
    store, runtime = build(tmp_path, FakeCodex([]))
    session_with_turns(store, "s1", days_ago=1)
    with pytest.raises(StateError) as error:
        runtime.edit("s1", "Coś")
    assert error.value.code == "no_note"


# ---------- Fill notes ----------

def saved_runtime(tmp_path, codex: Any) -> tuple[Store, SessionStates]:
    store = Store(tmp_path / "bridge.sqlite3")
    runtime = SessionStates(store, codex, fallback_model=lambda: "gpt-5.6-sol")
    return store, runtime


def test_switching_on_never_backfills_old_sessions_by_itself(tmp_path):
    codex = FakeCodex([GOOD_PAUSED])
    store, runtime = saved_runtime(tmp_path, codex)
    session_with_turns(store, "old", days_ago=60)
    session_with_turns(store, "later", days_ago=60)
    runtime.save_settings({"enabled": True})

    assert runtime.candidates() == []
    assert ("old", "expired") in runtime.candidates(everything=True)

    store.set_session_state("later", PAUSED)
    assert runtime.candidates() == [("later", "paused")]
    drain(runtime)
    assert [call["message"].count("paused this conversation") for call in codex.calls] == [1]
    assert runtime.state_for("old")["note"] is None


def test_fill_notes_estimates_then_writes_the_rest(tmp_path):
    codex = FakeCodex([GOOD_EXPIRED, GOOD_EXPIRED])
    store, runtime = saved_runtime(tmp_path, codex)
    session_with_turns(store, "a", days_ago=60, turns=3)
    session_with_turns(store, "b", days_ago=50)
    session_with_turns(store, "fresh", days_ago=1)
    runtime.save_settings({"enabled": True})

    estimate = runtime.fill_estimate()
    assert estimate["sessions"] == 2 and estimate["estimated_tokens"] > 0

    async def fill() -> dict[str, Any]:
        runtime.start_fill()
        await runtime.wait()
        return runtime.payload()["fill"]

    progress = asyncio.run(fill())
    assert progress == {"running": False, "written": 2, "failed": 0, "stopped": "done"}
    assert runtime.fill_estimate()["sessions"] == 0


def test_fill_notes_stops_on_a_busy_codex_and_needs_runs_models(tmp_path):
    codex = FakeCodex([GOOD_EXPIRED, CodexUnavailableError("busy")])
    store, runtime = saved_runtime(tmp_path, codex)
    for session_id in ("a", "b", "c"):
        session_with_turns(store, session_id, days_ago=60)
    runtime.save_settings({"enabled": True})

    async def fill() -> dict[str, Any]:
        runtime.start_fill()
        await runtime.wait()
        return runtime.payload()["fill"]

    progress = asyncio.run(fill())
    assert progress["written"] == 1 and progress["stopped"] == "codex_busy"
    assert runtime.fill_estimate()["sessions"] == 2

    store.set_token_features({"enabled": False})
    with pytest.raises(StateError) as error:
        runtime.start_fill()
    assert error.value.code == "runs_models_off"


def test_pause_stops_fill_notes_before_the_next_note(tmp_path):
    codex = FakeCodex([GOOD_EXPIRED])
    store, runtime = saved_runtime(tmp_path, codex)
    session_with_turns(store, "a", days_ago=60)
    runtime.save_settings({"enabled": True})

    async def fill() -> dict[str, Any]:
        runtime.start_fill()
        runtime.pause_fill()
        await runtime.wait()
        return runtime.payload()["fill"]

    progress = asyncio.run(fill())
    assert progress["stopped"] == "paused" and progress["written"] == 0
    assert codex.calls == []


# ---------- what models see ----------

def write_note(store: Store, session_id: str, kind: str, content: str) -> None:
    store.finish_session_summary(
        session_id, content, upto_exchange_id=store.list_exchanges(session_id)[-1].exchange_id,
        exchange_count=2, model="m", prompt_hash="h", estimated_tokens=10, kind=kind,
    )


def map_store(tmp_path, **settings: Any) -> tuple[Store, SessionStates]:
    store, runtime = build(tmp_path, None, **settings)
    return store, runtime


def test_map_lists_titles_notes_and_chapters_without_ids_or_sensitive_groups(tmp_path):
    store, runtime = map_store(tmp_path)
    work = store.create_session_group("Bridge", "#7a7df0", "code", description="Building MCP Session Bridge")
    deep = store.create_session_group("Deep Talks", "#f472b6", "heart")
    store.update_session_group(deep.group_id, is_sensitive=True)

    session_with_turns(store, "now-1", days_ago=2, turns=4, group_id=work.group_id)
    ids = [exchange.exchange_id for exchange in store.list_exchanges("now-1")]
    for index, title in enumerate(["Jeden", "Dwa", "Trzy", "Cztery"]):
        store.create_strand("now-1", title, [[ids[index], ids[index]]])
    session_with_turns(store, "shelf", days_ago=50, group_id=work.group_id)
    store.set_session_state("shelf", PAUSED)
    write_note(store, "shelf", "paused", GOOD_PAUSED)
    session_with_turns(store, "secret", days_ago=50, group_id=deep.group_id)
    store.set_session_state("secret", PAUSED)
    write_note(store, "secret", "paused", "Tajne. Bardzo.")

    result = runtime.bridge_map()
    text = json.dumps(result, ensure_ascii=False)
    assert result["available"] and result["days"] == 30
    assert "session_id" not in text
    for forbidden in ("Session secret", "Deep Talks", "Tajne"):
        assert forbidden not in text
    [group] = result["groups"]
    assert group["group"] == "Bridge" and group["group_purpose"] == "Building MCP Session Bridge"
    assert group["active"][0]["chapters"] == ["Dwa", "Trzy", "Cztery"]
    assert group["active"][0]["chapters_shown"] == "last 3 of 4"
    assert group["paused"][0]["note"] == GOOD_PAUSED
    assert result["left_out"]["sensitive_groups"] == "never listed"


def test_map_days_are_capped_and_windows_apply(tmp_path):
    store, runtime = map_store(tmp_path, map_max_days=90, map_done_window=14)
    session_with_turns(store, "old-active", days_ago=60)
    session_with_turns(store, "done-recent", days_ago=40)
    store.set_session_state("done-recent", DONE)
    write_note(store, "done-recent", "done", GOOD_DONE)
    session_with_turns(store, "done-old", days_ago=40)
    store.set_session_state("done-old", DONE, now=int(time.time()) - 20 * DAY)
    write_note(store, "done-old", "done", "Stary opis. Dawno zrobione.")

    default = runtime.bridge_map()
    assert default["days"] == 30
    assert "Stary opis" not in json.dumps(default, ensure_ascii=False)
    assert default["groups"][0]["done"][0]["note"] == GOOD_DONE

    wide = runtime.bridge_map(days=200)
    assert wide["days"] == 90 and wide["max_days"] == 90


def test_map_counts_unwritten_notes_and_can_be_switched_off(tmp_path):
    store, runtime = map_store(tmp_path)
    session_with_turns(store, "s1", days_ago=5)
    store.set_session_state("s1", DONE)
    result = runtime.bridge_map()
    assert result["groups"] == [] and result["left_out"]["notes_not_written_yet"] == 1

    runtime.save_settings({"map_enabled": False})
    off = runtime.bridge_map()
    assert off["available"] is False and "groups" not in off


def test_active_session_without_chapters_shows_its_title_alone(tmp_path):
    store, runtime = map_store(tmp_path)
    session_with_turns(store, "s1", days_ago=1)
    entry = runtime.bridge_map()["groups"][0]["active"][0]
    assert entry["title"] == "Session s1" and "chapters" not in entry


def test_models_cannot_add_to_done_or_expired_but_paused_turns_active(load_main):
    main = load_main()
    main.admin.states.save_settings({"enabled": True})
    session_with_turns(main.store, "done", days_ago=3)
    main.store.set_session_state("done", DONE)
    write_note(main.store, "done", "done", GOOD_DONE)
    session_with_turns(main.store, "old", days_ago=40)
    session_with_turns(main.store, "shelf", days_ago=40)
    main.store.set_session_state("shelf", PAUSED)

    with pytest.raises(ValueError, match="is Done"):
        main.save_exchange("done", "Claude", "More", "Answer")
    with pytest.raises(ValueError, match="is Expired"):
        main.save_exchange("old", "Claude", "More", "Answer")
    uploaded = main.upload_session_file("old", "note.md", "text")
    assert uploaded["ok"] is False

    overview = main.get_session_overview("done")
    assert overview["state"] == "Done" and overview["closed"] is True
    assert overview["note"]["content"] == GOOD_DONE
    assert main.get_session_transcript_chunk("done", 1)["ok"]

    assert main.save_exchange("shelf", "Claude", "Back to it", "Sure")["ok"]
    assert main.admin.states.state_for("shelf")["state"] == ACTIVE
    assert main.get_session_overview("shelf")["state"] == "Active"

    assert main.get_bridge_state()["available"] is True


# ---------- admin API ----------

def test_admin_state_note_settings_and_fill_routes(admin_client, load_main):
    main = load_main()
    client, csrf = admin_client(main)
    headers = {"X-CSRF-Token": csrf}
    saved = client.put("/admin/api/settings/session-states", json={"enabled": True}, headers=headers)
    assert saved.status_code == 200, saved.text
    assert saved.json()["settings"]["session_states"]["enabled"] is True
    assert client.put("/admin/api/settings/session-states", json={"expire_after_days": 45}, headers=headers).status_code == 400

    session_with_turns(main.store, "s1", days_ago=40)
    listed = {item["session_id"]: item for item in client.get("/admin/api/sessions").json()["sessions"]}
    assert listed["s1"]["state"]["state"] == EXPIRED and listed["s1"]["state"]["read_only"] is True
    assert "note" not in listed["s1"]["state"]

    paused = client.post("/admin/api/sessions/s1/state", json={"state": "paused"}, headers=headers)
    assert paused.status_code == 200 and paused.json()["state"]["state"] == PAUSED
    kept = client.post("/admin/api/sessions/s1/state", json={"state": "active"}, headers=headers)
    assert kept.json()["state"]["state"] == ACTIVE and kept.json()["state"]["read_only"] is False
    assert main.save_exchange("s1", "Claude", "More", "Answer")["ok"]

    assert client.post("/admin/api/sessions/s1/state", json={"state": "expired"}, headers=headers).status_code == 400
    assert client.post("/admin/api/sessions/missing/state", json={"state": "done"}, headers=headers).status_code == 404
    assert client.post("/admin/api/sessions/s1/state", json={"state": "done"}).status_code in (400, 403)

    client.post("/admin/api/sessions/s1/state", json={"state": "done"}, headers=headers)
    edited = client.put("/admin/api/sessions/s1/note", json={"content": GOOD_DONE}, headers=headers)
    assert edited.status_code == 200 and edited.json()["state"]["note"]["content"] == GOOD_DONE
    assert edited.json()["state"]["models_see_until"] is not None
    assert client.put("/admin/api/sessions/s1/note", json={"content": "x" * 241}, headers=headers).status_code == 400
    detail = client.get("/admin/api/sessions/s1").json()
    assert detail["state"]["note"]["edited"] is True
    assert detail["state"]["note_waiting"] is False  # the owner's wording stays

    fill = client.get("/admin/api/session-states/fill")
    assert fill.status_code == 200 and "estimate" in fill.json()

    for old in ("/admin/api/sessions/s1/reopen", "/admin/api/sessions/s1/summary/regenerate"):
        assert client.post(old, headers=headers).status_code in (404, 405)
    assert client.put("/admin/api/settings/summaries", json={}, headers=headers).status_code in (404, 405)
