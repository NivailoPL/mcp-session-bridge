from __future__ import annotations

from typing import Any

import pytest

from app.session_states import (
    ACTIVE,
    DAY_SECONDS,
    DONE,
    EXPIRED,
    EXPIRING,
    PAUSED,
    default_settings,
    is_read_only,
    session_state,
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
