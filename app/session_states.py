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

from typing import Any

DAY_SECONDS = 86_400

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


def default_settings() -> dict[str, Any]:
    return {
        "enabled": False,
        "expire_after_days": 30,
        "decide_within_days": 7,
        "paused_ask_again_days": 90,
        "group_ids": None,
    }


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
