---
title: Transcript read versions and numbered schema migrations - Plan
type: fix
date: 2026-12-25
artifact_readiness: accepted by the owner on 2026-12-25
execution: code
---

# Transcript read versions and numbered schema migrations - Plan

## Goal

Two independent fixes with one idea behind them: a label must change when the thing it describes changes.

- **A. Transcript reads.** A model that reads a long session in chunks either gets one consistent version, or is told to start again. Never a silent gap.
- **B. Database schema.** Every schema change gets a number, and Bridge refuses to start on a database that lacks something the code needs.

Base: `release/2026.12.1-beta`, commit `f0b1f77`.

## Evidence

All on synthetic data, at `f0b1f77`.

**A.** `get_session_transcript_chunk` renders and splits the whole session again on every call (`app/session_package.py`). 40 exchanges, about 225,000 characters:

| Change while a model is reading | Result |
|---|---|
| None | Complete |
| Chunk limit 12,000 → 24,000 after chunk 1 | About 12,000 characters skipped; `transcript_sha256` identical |
| 3 earlier answers masked after chunk 4 | 2 whole exchanges skipped; the hash changed, but no instruction tells models to compare it |
| New exchange saved after chunk 4 | No exchange skipped; a few characters repeated |

`get_context` splits the same way, so it is exposed to the same problem. One render and split took about 1 ms (without the database read), so **caching is out of scope**.

**B.** `SCHEMA_VERSION` has been 2 since 2026-08-10 (`b38bcc1`). Since that commit, 17 tables were added, 8 `graph_*` tables were dropped from the code, and tables that already existed gained 30 columns (25 in `Store`, 5 in search).

- A database from `b38bcc1` plus only `exchanges.request_id` and its index passes the startup check, then fails on first use: `no such column: s.title_source`.
- `migrate_database` only creates a `Store`. The search tables, including the mask clean-up, are changed by `SearchService.__init__` when the service starts. The trial migration on a database copy during a deploy therefore never covers them.
- Two processes migrating the same August database at once: 6 of 24 runs failed with `duplicate column name`.
- An upgrade interrupted between adding `clients.approved_at` and filling it leaves the value empty for good, so clients that were connected lose their approval.
- `mcp-bridge migrate --db PATH` makes no backup first.
- Not bumping the number was deliberate: additive columns are ignored by older code, and the check requires an exact match, so a bump locks older code out. This plan **changes that convention**.

Production is safe today, because every deploy backs up and migrates. This work protects future changes, manual restores and imports.

## Scope

**Out of scope:** transcript caching, stored transcript snapshots, code-only rollback, down-migrations, Alembic or any other new dependency, splitting `Store`, any UI change.

**Stop and ask the owner before:** changing `save_exchange`, making the version argument required, deleting or rewriting user data in a migration, or adding a dependency, script or service.

---

## Part A: transcript read versions

### Decisions

- **A1. The version is computed, not stored.** `transcript_version` is a short hash of the rendered text, `max_lines`, `max_chars` and a constant for the splitting algorithm. `context_version` does the same for contexts. `transcript_sha256` keeps its meaning.
- **A2. The argument is optional.** `get_session_transcript_chunk` and `get_context` accept `expected_version: str = ""`. Without it, everything works as today, so older clients keep working but stay unprotected.
- **A3. A mismatch returns no text.** The reply is `ok: false`, `error_code: "version_changed"`, `error`, the `session_id` or `context_id`, the current `transcript_version` or `context_version`, `chunk_count` and `restart_from_chunk: 1`. The `error` text says: discard the chunks you hold and read again from chunk 1; after two restarts, tell the user the source is being changed. Checks run in this order: `chunk_index` below 1, version, `chunk_index` above the count. A shorter transcript therefore does not hide behind a range error.
- **A4. Restart instead of serving the old version.** Keeping old snapshots would also keep serving an answer the owner has just masked.
- **A5. False alarms are accepted.** A rename, including automatic naming, or a move to another group changes the header and forces a new read. The header is part of the text, so a longer title really does move chunk boundaries; leaving it out of the hash would bring silent gaps back.

### Work

- **A-U1.** Versions in `render_session_overview`, `render_session_transcript_chunk` and `context_chunk`, with one shared helper in `app/session_package.py`.
- **A-U2.** The optional argument and the mismatch reply in both tools in `app/main.py`.
- **A-U3.** Instructions: tool descriptions, `docs/model-instructions.md`, `docs/project-prompt-template.md`. `SERVER_INSTRUCTIONS` is capped at 512 characters by a test, and uses 496, so the full rule goes into the tool descriptions, plus a mention of `expected_version` in `SERVER_INSTRUCTIONS` if it fits after a small trim.

### Tests

- Limit changed mid-read, for sessions and contexts: rejected, and a restart yields the full text.
- Masking, editing, deleting and adding an exchange mid-read: rejected. The masked text is not in the reply.
- Transcript shrinks below the requested chunk: `version_changed`, not a range error.
- Display timezone changed mid-read; a context block added, removed, reordered or refreshed mid-read: rejected.
- `chunk_index=0` with an old version is a range error; blank `expected_version` counts as none; the argument is not `required` in either tool schema.
- No argument: same behaviour as today. Unchanged session: same version on every call.

---

## Part B: numbered schema migrations

### Decisions

- **B1. Version 3 is the baseline.** It is today's idempotent `_init_schema` plus the search schema. It brings any version 1 or 2 database to the current shape, including the two starting rows in `search_source_revision` and `search_index_state`, then is frozen.
- **B2. Every later change is a numbered step**, from 4 up, additive or not. No step edits an earlier one.
- **B3. Every step is atomic, the baseline included.** One `BEGIN IMMEDIATE` transaction holds the step and its row in `schema_migrations`, and the current number is read inside it. No `executescript`, which commits on its own, and no nested `BEGIN`/`COMMIT` (now in `_allow_topic_context_blocks` and `_install_mask_guard`). The migration connection waits up to 30 seconds for a lock. Checked: all 96 current schema objects can be created in one transaction and rolled back to none, search tables included.
- **B4. Startup checks number and structure.** The expected structure comes from running the same migrations on an in-memory database, so there is no second list to maintain. The rule is "everything expected is present", never "identical":
  - compared: table names, column names (no types, defaults or `NOT NULL`), trigger names, and named indexes by table, columns, uniqueness, partial flag and normalized `WHERE`;
  - ignored: `sqlite_*` and the internal `search_documents_fts_*` tables, which belong to SQLite and may differ between its versions;
  - allowed: anything extra. Databases from August still hold 8 `graph_*` tables, which stay untouched.
  - Missing items stop the start, and the message lists them.
- **B5. A newer database is refused** by both startup and `migrate`, with a message that says the database is newer than this Bridge.
- **B6. Search changes move into the migrations.** `SearchService` never creates or changes tables, in any mode. Its reset of an interrupted index build stays.
- **B7. No silent repair.** If the number is current but something is missing, `migrate` reports it and points to a backup. This is stricter than today, when `migrate` restores a dropped index.

### Work

- **B-U1.** `app/search_schema.py` for the search tables, triggers and mask clean-up, with no import of `app.storage`, to avoid an import cycle.
- **B-U2.** `app/schema_migrations.py`: the ordered steps, the runner, the structure check. `Store` and `bridge_cli/migrations.py` both use it.
- **B-U3.** Startup check in `Store._require_current_schema`; `_init_schema` removed from `SearchService`.
- **B-U4.** `migrate_database` runs the structure check at the end. A deploy then fails on the copy, while the old version is still running.
- **B-U5.** Review every reader of the number: Markdown export (requires an exact match) and release manifest. `status` currently passes any number; it should report a mismatch. `inspect` must keep accepting older databases, because import checks the source before migrating it.
- **B-U6.** Update the tests that pin version 2 (`test_save_exchange_idempotency`, `test_contexts`, `test_highlights`, `test_bridge_cli`, `test_admin`) and `docs/operations.md`. Upgrade tests in `test_connectors`, `test_context_topics`, `test_search` and `test_sessions` damage a current database and expect a repair on reopening. They must start from a real older database instead, and keep checking the same data.

### Tests

- An August database (structure from `b38bcc1`, synthetic rows) migrates to 3 with all rows kept, including the search tables and the mask clean-up. It includes leftover `graph_*` tables, `sqlite_stat1` and a nullable `exchanges.assistant_created_at`, and then starts in production mode.
- Each required column, table, index and trigger removed in turn: startup refuses and names it.
- A failure in the middle of the baseline or of step 4 leaves neither its changes nor its row. Interrupting the `approved_at` step and running again keeps connected clients approved.
- After `migrate_database` alone, `SearchService` works and changes no schema.
- A newer database is refused by startup, `migrate`, `inspect` and export. Importing a version 2 database still works.
- Running `migrate` twice changes nothing. Two processes migrating from version 2 at once both succeed and apply each step once.
- **Convention guard:** a fingerprint of the fresh schema is stored per version. Changing the schema without a new number fails the test.

### What this does to rollback

`mcp-bridge rollback` keeps working, because it restores the old code and the old database together. Old code started on a version 3 database refuses to start. A manual `deploy --allow-downgrade` to a version 2 commit would stop the service briefly, fail and restore itself; from version 3 on, the trial on the copy catches this first. Newer conversations are still lost on rollback: only code-only rollback would change that, and it stays for later.

---

## Order and split

| | Part A | Part B |
|---|---|---|
| Implements | Gemini | Claude |
| Reviews | Claude | Gemini |
| Main files | `session_package.py`, `contexts.py`, `main.py`, model docs | `storage.py`, `search.py`, two new modules, `bridge_cli/`, `operations.md` |

1. Separate worktrees from the same commit. The parts share no main file.
2. Cross-review, fixes, full test suite on each branch.
3. Merge A, then B, into `release/2026.12.1-beta`. Full suite again.
4. Trial migration on a **copy** of the production database, comparing row counts.
5. Push and deploy only on the owner's word. Afterwards, refresh the connectors so that clients see the new argument, and paste the updated project prompt where it is used.

Each numbered item ends with a short report and a wait for the owner.

## Review log

- 2026-12-25, Gemini Neon High: accept with changes. Adopted after checking: atomic baseline (B3), explicit comparison rules (B4), no table changes in `SearchService` (B6), `error_code`, restart limit and check order (A3), `status` mismatch, extra tests, corrected counts.
- 2026-12-25, Part B implemented by Claude, waiting for Gemini's review. Two deviations. Tests that cut down a current database mark it as version 2 instead of starting from the August fixture: between August and December columns were added without a number, so such version 2 databases really existed. Creating one new database from several processes at once also failed on the switch to WAL, which ignores SQLite's lock timeout; the runner now waits for it.
- 2026-12-25, Gemini Neon High on Part B: accept with changes. All reproduced with a failing test first, then fixed. Steps now run with foreign keys off and are undone if they leave new orphans; before, a later step that rebuilt `sessions` would have deleted its exchanges. Migration connections are closed at once, so no `-wal` file owned by root stays behind. `database verify` agrees with startup. The check also compares index order and collation, accepts quotes in names, and leaves a refused file untouched. Left as is: the check does not compare trigger bodies.
- 2026-12-25, Part A implemented by Gemini Neon High, reviewed by Claude: accepted. 60 of 60 reads with random changes in between ended complete. One fix: the project prompt told models to stop on any chunk error, including `version_changed`.
- 2026-12-25, both parts merged into `release/2026.12.1-beta` on the owner's word.
