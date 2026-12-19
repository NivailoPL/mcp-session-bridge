"""Session states: Active, Expiring, Paused, Done and Expired.

A session that has had no new exchange for a while asks the owner for a state.
The owner picks Keep active, Pause or Done; when nobody answers within the
decision window, the session turns Expired on its own. Only the owner's
decision is stored (``sessions.state``: "paused" or "done"); Expiring and
Expired are derived from the last exchange, so "nobody decided" is simply the
absence of a decision and a settings change needs no migration.

Done and Expired are read-only for models. Paused stays writable, and a new
exchange after the decision makes the session Active again. Manually pinned
sessions never expire. This replaces the closing rule in app.session_summaries.
"""

from __future__ import annotations

import json
from typing import TYPE_CHECKING, Any

from app.strands import STRAND_EFFORTS

if TYPE_CHECKING:
    from app.storage import Store

DAY_SECONDS = 86_400
SETTINGS_KEY = "session_states.settings"
# The Summaries prototype this replaces; read once to carry its choices over, removed on first save.
LEGACY_SETTINGS_KEY = "summaries.settings"

ACTIVE = "active"
EXPIRING = "expiring"
PAUSED = "paused"
DONE = "done"
EXPIRED = "expired"
READ_ONLY_STATES = frozenset({DONE, EXPIRED})

EXPIRE_AFTER_DAYS_CHOICES = (7, 14, 30, 60, 90)
DECIDE_WITHIN_DAYS_CHOICES = (3, 7, 14)
# None means a paused session is never asked about again.
PAUSED_ASK_AGAIN_DAYS_CHOICES = (60, 90, None)
# What get_bridge_state lists. None means no limit.
MAP_ACTIVE_LIMIT_CHOICES = (5, 10, None)
MAP_PAUSED_WINDOW_CHOICES = (None, 30, 90)
MAP_DONE_WINDOW_CHOICES = (7, 14, 30)
MAP_EXPIRED_WINDOW_CHOICES = (7, 14, 30, 90)
MAP_MAX_DAYS_CHOICES = (30, 90, 180)
ACTIVE_CHAPTERS_CHOICES = (3, 5, None)
NOTE_MODEL_MAX_CHARS = 96

CHOICES: dict[str, tuple[Any, ...]] = {
    "expire_after_days": EXPIRE_AFTER_DAYS_CHOICES,
    "decide_within_days": DECIDE_WITHIN_DAYS_CHOICES,
    "paused_ask_again_days": PAUSED_ASK_AGAIN_DAYS_CHOICES,
    "map_active_limit": MAP_ACTIVE_LIMIT_CHOICES,
    "map_paused_window": MAP_PAUSED_WINDOW_CHOICES,
    "map_done_window": MAP_DONE_WINDOW_CHOICES,
    "map_expired_window": MAP_EXPIRED_WINDOW_CHOICES,
    "map_max_days": MAP_MAX_DAYS_CHOICES,
    "active_chapters": ACTIVE_CHAPTERS_CHOICES,
}


class StateError(ValueError):
    def __init__(self, message: str, *, code: str):
        super().__init__(message)
        self.code = code


def default_settings() -> dict[str, Any]:
    return {
        "enabled": False,
        "expire_after_days": 30,
        "decide_within_days": 7,
        "paused_ask_again_days": 90,
        "group_ids": None,
        "map_enabled": True,
        "map_active_limit": 10,
        "map_paused_window": None,
        "map_done_window": 14,
        "map_expired_window": 30,
        "map_max_days": 90,
        "active_chapters": 3,
        "note_model": "",
        "note_effort": "low",
    }


def _loads(raw: str | None) -> dict[str, Any] | None:
    if not raw:
        return None
    try:
        value = json.loads(raw)
    except ValueError:
        return None
    return value if isinstance(value, dict) else None


def read_settings(raw: str | None, legacy_raw: str | None = None) -> dict[str, Any]:
    """Stored settings over the defaults; with none stored, the old Summaries choices carry over."""
    settings = default_settings()
    stored = _loads(raw)
    if stored is not None:
        values = {key: stored[key] for key in settings if key in stored}
    else:
        legacy = _loads(legacy_raw) or {}
        values = {
            key: legacy[old] for key, old in
            (("enabled", "enabled"), ("expire_after_days", "close_after_days"), ("group_ids", "group_ids"))
            if old in legacy
        }
    # One value at a time, so a single unreadable value keeps its default instead of losing the rest.
    for key, value in values.items():
        try:
            settings = validate_settings({key: value}, settings)
        except StateError:
            pass
    return settings


def _is_choice(value: Any, choices: tuple[Any, ...]) -> bool:
    # bool is an int in Python; True must not pass for 1.
    return not isinstance(value, bool) and value in choices


def validate_settings(payload: Any, current: dict[str, Any]) -> dict[str, Any]:
    if not isinstance(payload, dict) or not payload or not set(payload) <= set(default_settings()):
        raise StateError("Send only known session-state settings.", code="settings_invalid")
    result = dict(current)
    for key in ("enabled", "map_enabled"):
        if key in payload:
            if not isinstance(payload[key], bool):
                raise StateError(f"{key} must be true or false.", code="settings_invalid")
            result[key] = payload[key]
    for key, choices in CHOICES.items():
        if key in payload:
            if not _is_choice(payload[key], choices):
                shown = ", ".join("none" if choice is None else str(choice) for choice in choices)
                raise StateError(f"{key} must be one of {shown}.", code="settings_invalid")
            result[key] = payload[key]
    if "group_ids" in payload:
        group_ids = payload["group_ids"]
        if group_ids is not None and (
            not isinstance(group_ids, list) or not all(isinstance(item, str) and item for item in group_ids)
        ):
            raise StateError("group_ids must be a list of group IDs or null for all groups.", code="settings_invalid")
        result["group_ids"] = list(dict.fromkeys(group_ids)) if group_ids is not None else None
    if "note_model" in payload:
        model = payload["note_model"]
        if not isinstance(model, str) or len(model.strip()) > NOTE_MODEL_MAX_CHARS:
            raise StateError(f"note_model must be text of {NOTE_MODEL_MAX_CHARS} characters or fewer.", code="settings_invalid")
        result["note_model"] = model.strip()
    if "note_effort" in payload:
        if payload["note_effort"] not in STRAND_EFFORTS:
            raise StateError("note_effort is not a known reasoning effort.", code="settings_invalid")
        result["note_effort"] = payload["note_effort"]
    return result


def _timeline(waiting_from: int, settings: dict[str, Any], now: int) -> dict[str, Any]:
    """Where an undecided session stands, given the moment it started waiting for a decision.

    ``waiting_from`` is when the session left Active: its expiry, or the moment a
    paused session is asked about again. Returns the same shape as
    ``session_state``: ``state`` (ACTIVE, EXPIRING or EXPIRED), ``since`` (when that
    state began, or None for ACTIVE) and ``changes_at`` (when it will next change
    on its own, or None when it never will).
    """
    if now < waiting_from:
        return {"state": ACTIVE, "since": None, "changes_at": waiting_from}
    decide_until = waiting_from + settings["decide_within_days"] * DAY_SECONDS
    if now < decide_until:
        return {"state": EXPIRING, "since": waiting_from, "changes_at": decide_until}
    return {"state": EXPIRED, "since": decide_until, "changes_at": None}


def session_state(
    settings: dict[str, Any],
    *,
    last_turn_at: int,
    pinned: bool,
    group_id: str,
    reopened_until: int | None,
    stored_state: str | None,
    state_set_at: int | None,
    now: int,
) -> dict[str, Any]:
    """The session's state now, when it began, and when it next changes on its own."""
    active = {"state": ACTIVE, "since": None, "changes_at": None}
    if not settings["enabled"]:
        return active
    if settings["group_ids"] is not None and group_id not in settings["group_ids"]:
        return active
    if pinned:
        return active

    decided_at = int(state_set_at or 0)
    # A new exchange after the decision outranks it: the owner came back to the session.
    decision = stored_state if stored_state and int(last_turn_at) <= decided_at else None

    if decision == DONE:
        return {"state": DONE, "since": decided_at, "changes_at": None}
    if decision == PAUSED:
        ask_again = settings["paused_ask_again_days"]
        if ask_again is None:
            return {"state": PAUSED, "since": decided_at, "changes_at": None}
        asked_at = decided_at + ask_again * DAY_SECONDS
        if now < asked_at:
            return {"state": PAUSED, "since": decided_at, "changes_at": asked_at}
        return _timeline(asked_at, settings, now)

    # No decision: Keep active (reopened_until) pushes the expiry later, never earlier.
    expires_at = max(int(last_turn_at) + settings["expire_after_days"] * DAY_SECONDS, int(reopened_until or 0))
    return _timeline(expires_at, settings, now)


def is_read_only(state: dict[str, Any]) -> bool:
    return state["state"] in READ_ONLY_STATES


class SessionStates:
    """Settings and, later, the note queue for session states."""

    def __init__(self, store: Store):
        self.store = store

    def settings(self) -> dict[str, Any]:
        return read_settings(self.store.get_app_setting(SETTINGS_KEY), self.store.get_app_setting(LEGACY_SETTINGS_KEY))

    def save_settings(self, payload: Any) -> dict[str, Any]:
        settings = validate_settings(payload, self.settings())
        self.store.set_app_setting(SETTINGS_KEY, json.dumps(settings, ensure_ascii=False))
        # The first save retires the Summaries prototype: its settings and its few long summaries.
        if self.store.get_app_setting(LEGACY_SETTINGS_KEY) is not None:
            self.store.delete_app_setting(LEGACY_SETTINGS_KEY)
            self.store.delete_all_session_summaries()
        return settings

    def payload(self) -> dict[str, Any]:
        return {
            **self.settings(),
            "choices": {key: list(choices) for key, choices in CHOICES.items()},
        }
