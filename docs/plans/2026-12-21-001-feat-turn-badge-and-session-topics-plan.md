# Turn badge and session topics in the session header

Date: 2026-12-21 · Branch: `release/2026.12.1-beta`
Mockup: canvas "Licznik tur i Tematy w widoku sesji" (variants A and T1).

## Goal

Two small additions to the session header in the admin viewer:

- **A, turn meter**: `84 / TURNS` in a card of its own, left of the token
  meter and in its style. Same number as the session list
  (`exchange_count × 2`; excluded exchanges are not counted). Variant D (a
  framed badge right after the title) shipped first and was replaced on
  2026-12-21: the title reads best alone.
- **T1, topic breadcrumb**: the group label line becomes
  `GROUP › ● MAIN TOPIC`. The group stays; the topic is added after it.
  Clicking the topic opens a small list of every topic in this session with
  its chapters and turns. How many more there are is not shown up front
  (cleaner header, changed 2026-12-21).

The session list is out of scope; its "N turns" stays as it is.

## Why the topic needs a summary

Topics belong to chapters, not sessions. One session can have zero, one or
several topics, plus chapters still in Unsorted. The header shows one main
topic; the full list is one click away on its name.

## Backend

- `TopicStore.session_topic_turns(session_id)`: accepted chapters of one
  session with the ids of their non-deleted exchanges, and whether the
  session's group is sensitive.
- `GET /admin/api/topics/sessions/{session_id}` returns
  `{state, main_key, topics: [{key, name, color, chapters, turns}], unsorted_chapters}`.
  A turn shared by two chapters of the same topic counts once.
- `state` values and what the header shows:

| state | header |
|---|---|
| `off` (Topics switched off) | group only, as today |
| `excluded` (sensitive group, sensitive chapters not sent) | group only |
| `no_chapters` | `GROUP › No chapters yet` (muted) |
| `unsorted` (chapters exist, none in a real topic) | group only |
| `ok` | `GROUP › ● Topic` (click: the list) |
| request failed | `GROUP › Topics didn't load` (the rest of the header still works) |

- Main topic rule: `main_topic_key()` in `app/admin_topics.py`.

## Frontend (`web/admin-viewer.html`)

- `#turnMeter` before `#tokenMeter` in `.session-hero`, rendered with the
  token meter; hidden with no turns, a blank placeholder while the thread is
  guarded.
- `#sessionTopicCrumb` after `#sessionGroupLabel`: separator, then the topic
  name as a button with a popover (Esc and click outside close it).
- Loaded per selected session; a stale answer for a session that is no
  longer selected is dropped. Hidden while the thread is guarded.

## Tests

- API: states `no_chapters`, `unsorted`, `ok` with counts and main topic,
  `off`, unknown session 404, login required.

## Rollout

Commit on `release/2026.12.1-beta`, then deploy on the user's word
(DB backup first).
