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
    assert state_of(rule(group_ids=["other"]), days_ago=500)["state"] == ACTIVE
    assert state_of(rule(group_ids=["work"]), days_ago=500)["state"] == EXPIRED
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
    assert carried["group_ids"] == ["work"]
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
        {"group_ids": "work"},
        {"group_ids": [""]},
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
            "group_ids": ["a", "a", "b"],
        },
        default_settings(),
    )
    assert settings["paused_ask_again_days"] is None
    assert settings["note_model"] == "gpt-6-luna"
    assert settings["group_ids"] == ["a", "b"]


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
