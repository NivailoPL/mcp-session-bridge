---
title: Session states and notes for models - Plan
type: feat
date: 2026-12-19
artifact_contract: ce-unified-plan/v1
artifact_readiness: implementation-ready
product_contract_source: conversation
execution: code
---

# Session states and notes for models - Plan

## Goal Capsule

- **Objective:** Replace the Summaries prototype (sessions close on a timer, then get a long Markdown summary for the owner) with **session states**. A quiet session asks the owner for a state: Active, Paused or Done. When nobody answers, it turns **Expired** on its own. Every session that leaves Active gets one short **note for models**. A new MCP tool, `get_bridge_state`, gives models a map of the owner's work (titles plus notes or chapters, no session IDs).
- **Authority:** this plan, then repo conventions: additive storage without a `SCHEMA_VERSION` bump, the admin CSRF guard (`_require_admin_mutation`), terse UI with help behind "?", function-named buttons with the model as a badge, and the existing Codex queue patterns.
- **Stop conditions:** ask before bumping `SCHEMA_VERSION` or adding a table; before changing `save_exchange` beyond the closed-session message; before listing session IDs or sensitive groups anywhere a model can read them; before rewording the README promise "Nothing is summarised".
- **Execution profile:** Python test-first in `tests/`; viewer JavaScript through `tests/viewer_harness.py`; UI checked in the demo admin (`scripts/demo_ui.py`), then in Firefox and Chrome on Mac and Windows.
- **Tail ownership:** commits land directly on `release/2026.12.1-beta`. Work goes in three phases; after each one, a short report and a wait for the owner's go-ahead.
- **Mockup:** https://claude.ai/artifact/G3Js5xshhGJpGqmecx5tji (Sessions with the Expiring strip, what a model sees, the list after three months, Settings › Session states, strip colours, phone).

## Progress

- 2026-12-19: plan written after the owner accepted the mockup.
- 2026-12-19: phase 1 implemented (U1–U4) in `app/session_states.py`. Deviation: `app/session_summaries.py` stays in place until U7, so the running app keeps working between phases; it now ignores note rows (rows with a `kind`). Handoff: the note queue runs only once Session states has been saved, and the first save retires the Summaries settings, so the two never run together. Notes for states that began before that first save (`session_states.notes_from`) are left to Fill notes, so switching on never back-fills by itself. Fill notes respects Runs models, like Fill now for chapters. Sentence counting ignores common Polish and English abbreviations and decimals.
- 2026-12-19: phase 2 implemented (U5, U6). Deviation: `SERVER_INSTRUCTIONS` is capped at 512 characters by a publication test and already uses 506, so "when to call" lives in the `get_bridge_state` tool description instead. Paused sessions are always listed (a deliberate shelf, not hidden by `days`); Done and Expired use the smaller of their window and `days`. A new exchange clears a stored Paused decision explicitly. README's "Nothing is summarised" is untouched, waiting for the owner's wording.
- 2026-12-19: README line agreed and changed to "Your threads stay whole: notes are extra, never a replacement. Nothing leaves your server."
- 2026-12-19: phase 3 implemented (U7, U8, U10, U11). U9 (folding old sessions by month) dropped for now at the owner's request: old sessions stay dimmed in the list; revisit if the list gets too long. `app/session_summaries.py` and its tests are removed; carried-over Summaries settings drive states directly, and the automatic note queue still waits for the first save. The Expiring strip sends a choice after a 5-second Undo window instead of asking the server to undo, and sends a waiting choice on `pagehide`. State controls (chip and Change state) sit on their own line under the session title, because next to it they squeezed long titles. The demo database (`scripts/demo_ui.py`) now seeds Session states with 7-day windows. Checked in the demo admin in the built-in browser (Chromium); Firefox and Windows still to check by the owner.
- 2026-12-20: the group scope is inverted at the owner's request: `group_ids` (groups that expire) became `never_expire_group_ids` (groups whose sessions never expire, empty by default), so a new group expires like the rest. Settings read "Sessions in these groups will never expire:". The Summaries group list is not carried over, since it meant the opposite.

---

## Product Contract

### Summary

Today `app/session_summaries.py` closes a session once it has had no new exchange for N days. A closed session is read-only for models, and Codex writes a long Markdown summary of it for the owner. The owner was never convinced by the summaries. He likes the closing, though, and wants two things from it: old sessions visibly tidied away, and a light picture of his work for models.

After this change, a session is in one of four states. **Active** is today's normal session. **Paused** is a shelf of things to come back to; it sits in Pinned. **Done** means the session served its purpose. **Expired** is set by Bridge when nobody decides. The owner never picks "abandoned" himself. The long summaries go away. Each session gets one note for models of at most 240 characters, written once when it leaves Active, with a prompt that fits how it left.

### Decisions already made (2026-12-19 conversation)

- **No pressure.** The Expiring strip is an offer, not a chore. Expired is the fallback, so the owner never has to come in and tick sessions off. This rule covers the copy, the colour and, later, notifications.
- Three choices for the owner (Keep active, Pause, Done); Expired is automatic and recorded as "nobody decided".
- The strip shows only sessions that expired in the last 7 days. Older undecided sessions turn Expired silently, so switching the feature on floods nothing.
- Paused lands in Pinned. Bridge asks again after a longer time (90 days by default).
- Done and Expired are read-only for models. Paused stays writable, and a new exchange makes it Active again.
- Notes are written for a model that knows nothing about the thread. They name the subject first, then the problem and the outcome. The owner's reference note (231 characters): "Rozmowa dotyczy legalnego pozyskiwania soundtracków dla Radia Kraków, gdy szef każe brać je z Chomikuj lub Spotify. Mimo umów z ZAiKS-em modele AI odradzają piractwo i radzą oprzeć obieg na fonotece, promo oraz zakupach na fakturę."
- Note shapes: **Paused** gives the starting problem, where the talk stopped and what is open. **Done** says what the talk was about and where it got to. **Expired** is a short label plus keywords, without full sentences. All of them are at most 240 characters; Paused and Done have at most two sentences.
- Active sessions have no note; models see their latest chapter titles (3 by default).
- `get_bridge_state` lists titles and notes, never transcripts or session IDs. Sensitive groups are never listed and never sent to a model for a note. The model calls the tool when it judges it useful; the server instructions say the tool exists.
- Models may look back up to 30, 90 or 180 days (owner's setting). The tool reads 30 days unless the model asks for more.
- The strip is fuchsia. Amber already means warnings, sensitive sessions and the Exp. tag; coral read as "you must deal with this".
- The Pause button carries the pin icon; the Done button carries the blue Done check.
- The two or three long summaries already written are deleted, for consistency.
- Back-filling notes for old sessions is a separate button with an estimate, like Fill now for chapters. The owner pays for it.

### Requirements

- **R1** A session's state is Active, Expiring (Active past its window, waiting in the strip), Paused, Done or Expired. The owner can set Active, Paused or Done at any time; only Bridge sets Expired.
- **R2** A session expires `expire_after_days` (7/14/30/60/90, default 30) after its last exchange. It waits in the strip for `decide_within_days` (3/7/14, default 7), then turns Expired with "nobody decided" recorded.
- **R3** Keep active holds the session open for another `expire_after_days`, counted from the click.
- **R4** Paused shows in the Pinned tray. After `paused_ask_again_days` (60/90/never, default 90) it waits in the strip again.
- **R5** A new exchange in a Paused session makes it Active. Done and Expired refuse `save_exchange` and file uploads with a message naming the state.
- **R6** A session gets one note when it leaves Active, using the prompt for the state it entered. A later change between Paused and Done writes a new note. A move back to Active keeps the old note until the next exit, marked as outdated.
- **R7** Notes are at most 240 characters. Paused and Done notes have at most two sentences; an Expired note is a label plus keywords joined by " · ". Notes are in the session's language.
- **R8** Notes wait while Runs models is off. A failed note waits for Rewrite. Sensitive groups get no note.
- **R9** The owner can edit a note by hand and ask for a rewrite.
- **R10** Fill notes writes the missing notes for non-Active sessions in batches, after showing how many sessions and roughly how many tokens. It stops when Codex is busy or out of plan, and continues on the next press.
- **R11** `get_bridge_state(days)` returns, per group (name and the owner's group description): Active sessions with their latest chapter titles, then Paused, Done and Expired sessions with notes, inside the windows set in Settings. It returns no session IDs and no sensitive groups. It says what it left out.
- **R12** The server instructions name `get_bridge_state` and when to call it. The docs that promise "sessions are unlisted" describe the map honestly.
- **R13** The session list shows the strip and the states as in the mockup. Old Expired sessions, and Done sessions older than 30 days, fold into one row per month.
- **R14** The session view shows the state chip, a Change state menu, and a "What models see" card with the note or the chapter titles.
- **R15** Settings › Session states replaces Settings › Summaries.

### Scope Boundaries

- Notes are for models; there is no long summary for the owner.
- Notes do not feed Contexts.
- No iOS app and no push notifications. The strip decision stays one choice of three buttons so it can later map onto notification actions.
- Prompts are fixed in code for now; an editable prompt box can come later.

### Deferred to Follow-Up Work

- Phone notifications for expiring sessions (see the mockup's phone board).
- Editable per-state prompts in Settings.
- Using the state history as a signal (which sessions end Done or Expired, by model, group or length).

---

## Planning Contract

### Key Technical Decisions

- **KTD1 Evolve the summaries module instead of adding a parallel one.** `app/session_summaries.py` already has the timer, the read-only rule, the Codex queue with failure limits, restart recovery and the Runs models gate. It becomes `app/session_states.py`; the old Markdown prompt, the length target and the card colour are removed. `tests/test_session_summaries.py` becomes `tests/test_session_states.py`.
- **KTD2 Store the owner's decision, derive everything else.** Additive columns on `sessions` through `_ensure_column`, the same way `reopened_until` was added: `state` (`paused` | `done` | null) and `state_set_at`. `reopened_until` stays and holds Keep active. Expiring and Expired are derived from the last exchange, `reopened_until`, the stored decision and the settings. Expired therefore needs no write, and "nobody decided" is simply the absence of a decision.
- **KTD3 Notes reuse the `session_summaries` table.** It gets one additive column, `kind` (`paused` | `done` | `expired`). Its existing rows are deleted once, when the new settings are first saved (decision: two or three summaries, deleted for consistency). No new table, no schema bump.
- **KTD4 A note's input is bounded.** The session title, its accepted chapter titles and its last few exchanges, capped well under the transcript budget the old code used. A one-line note does not need the whole transcript; this keeps back-filling affordable inside the Codex plan window.
- **KTD5 The 240-character limit is enforced, not hoped for.** The old code kept whatever length came back. The writer checks length and shape (sentence count, or " · " keywords for Expired). It retries once with the reason; a second miss fails the note and waits for Rewrite. Probes already retry label format mistakes the same way.
- **KTD6 `get_bridge_state` is a map without keys.** No IDs means a model, including one steered by a pasted page, can see what the owner works on but cannot open a transcript without asking. The `days` argument defaults to 30 and is capped by `map_max_days`, so the default call stays small (about 100 entries over half a year would be on the order of 10k tokens).
- **KTD7 One colour token.** The fuchsia becomes a CSS variable (for example `--expiring`) next to `--warn` and `--accent`, so dimming it later is a one-line change.

### High-Level Technical Design

State of one session (owner actions in quotes, Bridge transitions plain):

```mermaid
stateDiagram-v2
    [*] --> Active
    Active --> Expiring: no exchange for expire_after_days
    Expiring --> Active: "Keep active" (reopened_until)
    Expiring --> Paused: "Pause"
    Expiring --> Done: "Done"
    Expiring --> Expired: decide_within_days passed
    Active --> Paused: "Pause" (Change state)
    Active --> Done: "Done" (Change state)
    Paused --> Active: new exchange or "Active"
    Paused --> Expiring: paused_ask_again_days passed
    Paused --> Done: "Done"
    Done --> Active: "Active" (Change state)
    Done --> Paused: "Pause"
    Expired --> Active: "Active"
    Expired --> Paused: "Pause"
    Expired --> Done: "Done"
```

Notes follow the exits from Active:

```mermaid
flowchart LR
    exit["Session leaves Active<br/>(click, or Expired derived)"] --> queue[note queued with kind]
    queue --> gate{Runs models on<br/>and group not sensitive?}
    gate -- no --> wait[waits]
    gate -- yes --> write[Codex writes from title,<br/>chapters, last turns]
    write --> check{≤240 chars,<br/>right shape?}
    check -- yes --> store[note stored]
    check -- no, first try --> write
    check -- no, second try --> failed[failed, waits for Rewrite]
```

---

## Implementation Units

### Phase 1: states and notes (no UI)

### U1. Session states in storage and the state rule

**Goal:** Replace the closing rule with the five-state rule and store the owner's decision.
**Requirements:** R1, R2, R3, R4, R5
**Dependencies:** none
**Files:** `app/session_states.py` (renamed from `app/session_summaries.py`), `app/storage.py`, `tests/test_session_states.py` (renamed from `tests/test_session_summaries.py`)
**Approach:** Add `state` and `state_set_at` to `sessions` with `_ensure_column`; extend `_ACTIVITY_SQL` and `_activity_from_row`. `close_state` becomes a pure `session_state(settings, activity, now)` returning the state, when it began, and when it next changes. A stored `paused` loses to a later exchange. Read-only means Done or Expired. Sensitive sessions get states like any other. Manually pinned sessions never expire, as today with skip-pinned on; Paused is a state, not a pin, and has its own ask-again rule.
**Patterns to follow:** `close_state` and its tests; `set_session_reopened_until` (housekeeping that leaves `updated_at` alone).
**Test scenarios:**
- A session with its last exchange 29 days ago is Active; at 30 days it is Expiring; at 37 days, with no decision, it is Expired (defaults).
- Keep active at day 33 makes it Active until day 63, measured from the click.
- Pause at day 33 makes it Paused; a new exchange on day 40 makes it Active, and the stored state is ignored.
- Paused for 90 days returns to Expiring; with `never`, it stays Paused.
- Done and Expired are read-only; Active, Expiring and Paused are not.
- Feature off: every session is Active, and nothing is read-only.
- A session outside the chosen groups is always Active.
- A manually pinned session stays Active however old its last exchange is; a Paused session in the Pinned tray still asks again after 90 days.
- `state_set_at` changes on a decision, `updated_at` does not.
**Verification:** the rule tests pass, and the old closing tests are rewritten, not deleted.

### U2. Settings › Session states (backend) and removing the old summaries

**Goal:** New settings shape, old summaries deleted once.
**Requirements:** R2, R4, R11, R15, decision on old summaries
**Dependencies:** U1
**Files:** `app/session_states.py`, `app/admin.py`, `app/storage.py`, `tests/test_session_states.py`
**Approach:** New key `session_states.settings` with `enabled`, `expire_after_days`, `decide_within_days`, `paused_ask_again_days`, `group_ids`, `map_enabled`, `map_active_limit` (5/10/all), `map_paused_window`, `map_done_window`, `map_expired_window`, `map_max_days` (30/90/180), `active_chapters` (3/5/all), `note_model`, `note_effort`. The first read imports `enabled`, `close_after_days` and `group_ids` from `summaries.settings`. The first save deletes the old `session_summaries` rows and the old key. Validation mirrors `validate_settings`.
**Test scenarios:**
- Defaults when nothing is stored; the import carries over the old enabled flag and day count.
- Unknown keys, out-of-range choices and a boolean where a number belongs are refused with `settings_invalid`.
- The first save removes the old summaries and old key; a second save removes nothing.
- The admin settings payload exposes the new block and no longer exposes `summaries`.
**Verification:** an old database opens, shows the imported values, and has no summary rows after a save.

### U3. The note writer

**Goal:** One note per exit from Active, per R6–R8.
**Requirements:** R6, R7, R8, R9
**Dependencies:** U1, U2
**Files:** `app/session_states.py`, `app/storage.py`, `tests/test_session_states.py`
**Approach:** Add the `kind` column to `session_summaries`. Three prompts (Paused, Done, Expired) share a base: write for a reader who knows nothing, name the subject first, use the session's language, no internal names without a gloss. Paused and Done share a two-sentence skeleton (what and why, then where it stopped or got to); Expired asks for a label and keywords. Input per KTD4. Length and shape checks with one retry per KTD5. The queue sees states, not closes: it takes non-Active sessions whose note is missing, failed-and-rewritten, of the wrong kind, or behind a newer exchange. A hand-edited note is kept until Rewrite. The token estimate stays text-length based.
**Patterns to follow:** `SessionSummaries._drain`, `_write`, `CodexNotReady` handling, `recover`; `strands` for chapter titles.
**Test scenarios:**
- Pause queues a `paused` note; Codex returns two sentences under 240 characters, and it is stored with its kind.
- An answer of 260 characters is retried once with the reason; a second 260-character answer fails the note.
- A Paused note with three sentences fails the shape check; an Expired note without " · " fails it.
- Changing Paused to Done queues a `done` note that replaces the old one.
- A session turning Expired by time is picked up by the next tick with kind `expired`.
- Runs models off: nothing is written. A sensitive group: nothing is queued.
- Codex unavailable: the note stays queued, and a restart requeues a running note.
- The prompt contains the title, chapter titles and last turns, not the whole transcript, and stays under the input cap for a long session.
- A hand edit is kept by the queue; Rewrite replaces it.
**Verification:** with a fake Codex, the full Expiring → Paused → Done → Active cycle produces the expected notes.

### U4. Fill notes (back-filling)

**Goal:** Write missing notes for old sessions on demand.
**Requirements:** R10
**Dependencies:** U3
**Files:** `app/session_states.py`, `app/admin.py`, `tests/test_session_states.py`
**Approach:** An estimate endpoint returns the session count and estimated tokens for missing notes, sensitive groups excluded, in the same shape as the chapters Fill now estimate. Start runs the queue in fill mode until done, Codex busy or the failure limit; progress lives in the payload; Pause stops it. Old sessions are Expired, so most get Expired notes; the owner can mark important ones Done or Paused first.
**Patterns to follow:** `ChapterAutomation` estimate, start and pause.
**Test scenarios:**
- The estimate counts only non-Active, non-sensitive sessions without a current note.
- Start writes notes in order; a busy Codex stops it and leaves the rest for the next press.
- Pause stops after the note in flight.
- Fill notes does not run on its own when the feature is switched on.
**Verification:** in the demo admin, the estimate matches the number of notes written.

### Phase 2: the model side

### U5. MCP: `get_bridge_state`, the overview and the read-only message

**Goal:** Models get the map, and closed sessions explain themselves per state.
**Requirements:** R5, R11, R12
**Dependencies:** U1, U3
**Files:** `app/main.py`, `app/session_states.py`, `tests/test_session_states.py`, `tests/test_sessions.py`
**Approach:** New tool `get_bridge_state(days: int = 30)`, clamped to `map_max_days`, empty with a note when `map_enabled` is off. Grouped by group in sort order, with the group description. Active: latest `active_chapters` chapter titles, limited by `map_active_limit`; Paused, Done and Expired: notes inside their windows. The header says what was left out (sensitive groups, sessions past the window, notes not written yet). No session IDs anywhere in the result. `_closed_overview` reports the state and the note. `save_exchange` and the upload tools refuse Done and Expired sessions, naming the state. `SERVER_INSTRUCTIONS` gains one sentence naming the tool and when to call it; wording starts from the mockup's sentence.
**Test scenarios:**
- The result contains no session IDs and nothing from a sensitive group, including when the sensitive session is Paused.
- `days=200` with a 90-day cap returns 90 days and says so.
- An Active session shows its last three chapter titles; one without chapters shows its title alone.
- A note not yet written is counted in "left out", not shown empty.
- Map off: the tool answers with an empty map and a reason.
- `save_exchange` on Done and Expired is refused with the state named; on Paused it is saved and the session becomes Active.
- The overview of a Done session carries the note marked as written by a model.
**Verification:** a demo MCP call returns a map that matches the mockup's shape.

### U6. Docs and the "unlisted" promise

**Goal:** The docs say what models can and cannot see.
**Requirements:** R12
**Dependencies:** U5
**Files:** `docs/security.md`, `docs/limitations.md`, `docs/model-instructions.md`, `docs/project-prompt-template.md`, `README.md`, `CHANGELOG.md`
**Approach:** Session IDs stay unlisted; `get_bridge_state` gives titles and notes without IDs, can be switched off, and never includes sensitive groups. The README line "Nothing is summarised" conflicts with notes. Propose wording to the owner before changing it (stop condition).
**Test expectation:** none -- documentation only.
**Verification:** every doc that says "never enumerate" also describes the map.

### Phase 3: the owner's side

### U7. Admin API for states and notes

**Goal:** Endpoints the UI needs, replacing Reopen and Regenerate.
**Requirements:** R1, R3, R9, R10, R15
**Dependencies:** U1–U4
**Files:** `app/admin.py`, `app/main.py`, `tests/test_session_states.py`
**Approach:** `POST /admin/api/sessions/{id}/state` with `active`, `paused` or `done` (Active sets `reopened_until` and clears the stored state); `PUT` for a note edit and `POST` for Rewrite; Fill notes estimate, start and pause; the settings update. Session list and session payloads carry a compact `state` block (state, since, until, note status, decided or not). All mutations go through `_require_admin_mutation`. The old reopen, regenerate and summary-settings routes are removed.
**Test scenarios:**
- Each state change returns the new state block, and an unknown state is refused.
- Setting Active on an Expired session makes it writable for models again.
- A request without the CSRF header is refused.
- The session list payload stays small: no note text, only its status.
**Verification:** the admin client tests cover every route; the old routes return 404.

### U8. Session list: the Expiring strip and states

**Goal:** The list from the mockup's main board.
**Requirements:** R1, R4, R13, no-pressure rule
**Dependencies:** U7
**Files:** `web/admin-viewer.html`, `tests/viewer_harness.py` and its viewer tests
**Approach:** The strip sits above Pinned: at most the sessions that expired within `decide_within_days`, in the `--expiring` colour, with Keep active, Pause (pin icon) and Done (blue check). A click is optimistic: the card leaves at once, an Undo line replaces it, and a refused request puts the card back with a message. Sensitive cards keep the redacted title and the shield. The footer copy invites rather than urges. Paused rows join the Pinned tray with the pause glyph and "asks again in N d". Done rows get the blue check and the tinted title; Expired rows are dimmed to 50% and grey. The meta line keeps today's "Group · N turns" for Active; every other state replaces the group name with the state word and keeps the turn count ("Done · 24 turns", "Expired · 12 turns", "Paused · 9 turns · asks again in 58 d"), with no extra explanation. The strip disappears when empty.
**Patterns to follow:** the Pinned tray (`renderSessions`, `.session-pinned`), `sessionMetaLine`, `sessionRowIsCovered`.
**Test scenarios:**
- Three expiring sessions render three cards; one decided leaves two cards and an Undo line.
- Undo restores the card and the previous state.
- A failed state change restores the card and shows the error.
- A sensitive expiring session shows no title text anywhere in the strip.
- A Paused session renders in Pinned with the pause glyph; Done shows the check; Expired renders dimmed.
- No expiring sessions: no strip in the DOM.
**Verification:** matches the mockup in the demo admin, in Firefox and Chrome.

### U9. Folding old sessions

**Goal:** The "with" side of the mockup's three-months board.
**Requirements:** R13
**Dependencies:** U8
**Files:** `web/admin-viewer.html`, viewer tests
**Approach:** In each month older than the current one, Expired sessions fold into one row ("23 expired"). Done sessions older than 30 days fold into the same row ("1 done · 3 expired"). One click unfolds a month for the visit. Search still finds folded sessions.
**Test scenarios:**
- A month with three Expired sessions and one recent Done renders the Done row plus one fold row "3 expired".
- Clicking the fold row shows the four sessions; reloading folds them again.
- A folded session opened from search is selected and its month unfolds.
**Verification:** with the demo data, the list is visibly shorter than the "without" version.

### U10. Session view: state chip, Change state, "What models see"

**Goal:** The mockup's stage.
**Requirements:** R9, R14
**Dependencies:** U7
**Files:** `web/admin-viewer.html`, viewer tests
**Approach:** The CLOSED chip becomes a state chip (ACTIVE dot, PAUSED bars, DONE check, EXPIRED). Change state offers Active, Paused and Done with no confirm dialog; a change is undoable from the status line. The summary card and dock become "What models see": the note with Edit and Rewrite, or the latest chapter titles for Active, plus a line about how long models see it. The Reopen button and its confirmation are removed.
**Test scenarios:**
- A Done session shows the DONE chip and its note; Change state → Paused updates chip, card and list row together.
- Edit saves a note; an edit over 240 characters is refused with the limit shown.
- Rewrite shows the note as being written, then the new text.
- An Active session shows chapter titles and no Edit or Rewrite.
**Verification:** one change is reflected in the chip, the card and the list without a reload.

### U11. Settings › Session states (UI)

**Goal:** The mockup's settings board.
**Requirements:** R10, R15
**Dependencies:** U7
**Files:** `web/admin-viewer.html`, viewer tests
**Approach:** Replace the Summaries tab, keeping the Exp. tag. Groups: Expiry (expire after, decide within, Paused ask again after, groups), Map for models (switch, Active limit, Paused and Done windows, maximum look-back, chapters per Active session, the locked sensitive row), Notes (writer model as a function label with model badge, Fill notes with its estimate and progress). Each control has a short label; explanations go behind "?".
**Test scenarios:**
- Saving a changed window sends only known keys and shows the saved state.
- Fill notes shows the estimate before starting and progress while running; Pause stops it.
- The Summaries tab no longer exists.
**Verification:** matches the mockup's settings board in the demo admin.

---

## Verification Contract

- `tests/test_session_states.py` covers the rule, settings import and deletion, the note writer, Fill notes, the API and the MCP tool; `tests/test_sessions.py` covers read-only behaviour.
- Viewer tests cover the strip, Undo, folding, the state chip and the card.
- The demo admin (`scripts/demo_ui.py`) shows every mockup board, checked in Firefox and Chrome on Mac and Windows; Firefox gets a scroll check of a long list with dimmed rows.
- A real Codex run writes a note of each kind on a copy of production data before Fill notes is offered to the owner.

## Definition of Done

- U1–U11 are implemented with their test scenarios passing, and the old summaries code, routes and UI are gone.
- `get_bridge_state` returns no session IDs and nothing from sensitive groups, verified by tests.
- The docs describe the map honestly, and the README wording is agreed with the owner.
- The owner has seen each phase in the demo admin and said to continue.

---

## Risks

- **Prompt quality.** Notes that read like commit messages fail the owner's main test. Mitigation: try the three prompts on real sessions in U3 and show the owner samples before Fill notes runs at scale.
- **Plan window cost.** Fill notes over every old session uses the Codex Plus 5-hour window (chapter splitting of 113 sessions took about 38 points). Mitigation: bounded input (KTD4), batches, and a visible estimate.
- **Prompt injection through the map.** A steered model can call `get_bridge_state`. Mitigation: no IDs, no transcripts, no sensitive groups, a switch in Settings, and notes labelled as model-written data.
- **Derived Expired.** A settings change (for example 30 → 14 days) can turn many sessions Expired at once and queue many notes. Mitigation: those notes wait for the normal queue limits; consider showing the count before saving such a change (decide in U11).

## Open Questions (deferred to implementation)

- How "latest chapters" are ordered: by the last exchange each chapter covers, or by strand order.
- Exact phrasing of the three prompts and of the server instructions sentence (samples go to the owner in U3 and U5).
- The default `map_expired_window` (Expired notes are listed; how far back by default is chosen in U5 from the size of real maps).

## Sources

- Conversation of 2026-12-19 and the mockup canvas above.
- `app/session_summaries.py`, `app/main.py` (`SERVER_INSTRUCTIONS`, `_closed_overview`, `save_exchange`), `app/admin.py` (summary routes), `app/anchor_store.py` (`list_strands`), `app/chapter_automation.py` (estimate and batches).
- `docs/security.md` (Unlisted Sessions), `docs/limitations.md`, `README.md`.
