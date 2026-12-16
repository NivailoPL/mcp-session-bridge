---
title: Model icon families - Plan
type: feat
date: 2026-12-16
artifact_contract: ce-unified-plan/v1
artifact_readiness: implementation-ready
product_contract_source: conversation
execution: code
---

# Model icon families - Plan

## Goal Capsule

- **Objective:** Let the owner decide how each model looks across the admin. Model names (which models sign themselves, not always consistently) are grouped into editable **families**. Each family has one icon: a generated voiceprint the owner can re-roll until they like it, or later an uploaded image. The section lives in Settings › General.
- **Authority:** this plan, then repo conventions (additive storage in `app_settings` without a `SCHEMA_VERSION` bump, admin CSRF guard via `_require_admin_mutation`, terse UI with help behind "?", one source of shared marks in `web/bridge-identity.js`).
- **Stop conditions:** ask before bumping `SCHEMA_VERSION` or adding a table, changing any MCP tool or `save_exchange`, touching `tools/session-viewer.html`, or accepting SVG uploads.
- **Execution profile:** Python test-first in `tests/`; viewer JavaScript tested through Node (`tests/viewer_harness.py`); UI checked in the demo admin (`scripts/demo_ui.py`), then in Firefox and Chrome.
- **Tail ownership:** commits land directly on `release/2026.12.1-beta`.
- **Mockup:** https://claude.ai/artifact/WpqpM5rtMrjXkXVrYACQPz (Settings › General, generator "without / with" Recent, session view).

## Progress

- 2026-12-16: plan written after the mockup was accepted.
- 2026-12-16: phase 1 implemented. `admin-viewer.html` loads `bridge-identity.js` and takes all shared marks from `window.BridgeIdentity` (inline copies of model marks, group and file pictograms removed). `voiceprintSvg(seed)`; `nameHash` and `GROUP_ICON_SVG_ATTRS` are exported. Tests: `tests/test_bridge_identity.py` pins the SVG fingerprints taken before the change; the copy-drift test now asserts there is no second copy; the startup-order test runs the real shared file. Checked in the demo admin: Sessions and Contexts render all avatars, no console errors.
- 2026-12-16: phase 2 implemented. `app/model_icons.py`: `default_config` (today's keyword list, Codex merged into ChatGPT, seeds = `name_hash(family name)`), `validate_config` (K5 limits; `bool` is not accepted as a seed), `load_config` (defaults when nothing or something unreadable is stored, never writes), `save_config`. `name_hash` hashes UTF-16 code units so it matches the browser's `nameHash` for every name. `bridge-identity.js`: `normalizeName`, `setConfig`, `resolveModel` with `findFamily` (manual move → `""` forces Unsorted → a move to a deleted family falls through to keywords → first keyword match). Cache keyed by the raw label, so two spellings keep their own label. No caller uses `resolveModel` yet (phase 3), so nothing changes on screen.
- 2026-12-16: phases 3 and 4 implemented together. `Store.list_model_names`, `GET/PUT /admin/api/model-icons`, `model_icons` in `/admin/api/me`. `modelIdentity` is family-aware once `setConfig` ran (today's keyword logic kept as `keywordIdentity`), avatars draw `modelMarkSvg(name)`; Sessions and Contexts call `setConfig` after `/me`, and Contexts redraws through `onBridgeSettingsChanged` (icon saves dispatch `change` on the dialog so the embedded Settings reports it). Settings › General › Model icons per the mockup: one row open at a time, Generate + Recent (6, per visit), colour swatches, name and keywords saved on change, a warning for keywords under 3 characters, "Move to" select with RULE / MOVED / NO RULE tags, New family, Delete family with confirmation. Saves are optimistic and queued; a refused save restores the last accepted config and shows "Not saved". Offline demo keeps the config in memory. Checked in the demo admin at desktop width and 375 px, including the embedded Settings from Contexts. Deviation: name and keyword fields save on change (blur/Enter) instead of a 400 ms debounce, so the row is never redrawn under the cursor.

- 2026-12-16: stage 2 implemented. Upload: `POST /admin/api/model-icons/image` (base64 JSON, CSRF) runs the isolated image worker in a new `--icon 128` mode (JPEG, PNG or WebP in; centre-cropped 128 px PNG out, transparency kept; SVG and junk refused with 422). The PNG is stored in `app_settings` as `model_icons.image.<sha256>` and served by `GET /admin/api/model-icons/image/<id>` (admin only, `image/png`, `nosniff`, immutable cache). `image` is optional on You and on each family; `save_config` refuses ids that were never uploaded and drops unreferenced images older than one hour (so an upload whose config save is still queued is never lost). Views draw `modelMarkHtml(name)` (image, else voiceprint). Settings: Upload / Replace / Remove image; Generate and Remove put the image into Recent so it can be brought back. Drag and drop: signed names drag onto any family row or Unsorted (not You); the row lights up; it writes the same `assign` entry as Move to. Checked in the demo admin with a WebP upload and a drag of Codex onto Gemini.
---

## Product Contract

### Summary

Today `modelIdentity(name)` in `web/bridge-identity.js` picks a colour from a hard-coded keyword list (`claude` → amber, `gpt` → green, `codex` → violet, …) and `voiceprintSvg(name)` draws bars from a hash of the full name. So families already exist, but only in code. "Claude Opus 5.5" and "Claude Fable 5.2" share a colour and get different bars, and nobody can change either.

After this change, the keyword list becomes editable data. A family has a name, a colour, a voiceprint seed and keywords. Every name a model signed with lands in a family by rule, or by a manual move that beats the rule. Unmatched names stay **Unsorted** and keep today's look.

### Decisions already made (2026-12-16 conversation)

- **Rule plus exceptions.** A family matches names containing any of its keywords. A name moved by hand stays where it was put, even if the rules change later. Nothing matches → Unsorted.
- **One icon per family, the signed name next to it.** Session views keep showing the exact `model_name` of each reply, coloured with the family colour. An uploaded company logo must never hide which model spoke.
- **Random but kept.** "Generate" rolls a new seed and colour. The last 6 rolls stay in a "Recent" strip while Settings is open; one click brings one back (coyote time). Only the current seed and colour are saved: no "Save" button.
- **No scanning hook.** Detected names come from `SELECT model_name … GROUP BY model_name` over stored exchanges. `save_exchange` is not touched.
- **Unsorted gets no stored icon.** Its names are drawn as today (keyword colour fallback + name-hash bars), so nothing is written for names nobody looked at.
- **`Unknown model`** (the fallback when a model sends no name) never joins a family.
- **Placement:** a new "Model icons" group in Settings › General (the other tabs are crowded, General is nearly empty).
- **Uploads:** PNG, JPG or WebP only, never SVG (script inside SVG would run in the admin). Stage 2.

### Requirements (stage 1)

- **R1.** Settings › General shows a "Model icons" group: a pinned "You" row, one row per family, Unsorted last, "+ New family" at the bottom. The header shows counts ("5 families · 14 names · 2 unsorted").
- **R2.** A row shows the icon, the family name and its first names ("Claude Opus 5.5, Claude Fable 5.2 +1"). Expanding it (one at a time) shows: large icon, Generate, Recent strip, colour swatches, family name, keywords, and the names with reply count, a RULE / MOVED tag and a "Move to" select.
- **R3.** Every change is saved at once (typing is debounced) and shown at once. A failed save puts the previous value back and says so.
- **R4.** Sessions, Contexts and Topics draw each model with its family icon and colour, and keep the signed name as the label.
- **R5.** The "You" icon is generated the same way and replaces today's fixed USER mark.
- **R6.** With nothing saved, the families match today's keyword list, with ChatGPT and Codex merged into one family.
- **R7.** Closing Settings opened from Contexts or Topics refreshes that page when icons changed.

### Non-goals

- No drag and drop and no uploads in stage 1 (see Stage 2).
- No change to what models see or to any MCP tool.
- No icons in Markdown exports or in `tools/session-viewer.html`.
- No automatic family suggestions from an LLM.

---

## Key Technical Decisions

### K1. One source of icon code

`web/admin-viewer.html` keeps its own copy of `modelIdentity`, `nameHash` and `voiceprintSvg` (around line 3646, marked "keep the two in step"). Phase 1 makes it load `/admin/assets/bridge-identity.js`, like Contexts and Topics already do, and deletes the copy. Otherwise the two would drift as soon as families exist.

`voiceprintSvg` gets a seed instead of a name: `voiceprintSvg(seed)`. Callers that still pass a name use `nameHash(name)`.

### K2. Stored config (one `app_settings` row)

Key `model_icons`, value JSON:

```json
{
  "v": 1,
  "user": {"seed": 1150237541, "color": "#6366f1"},
  "families": [
    {"id": "claude", "name": "Claude", "color": "#f59e0b", "seed": 2246822519, "keywords": ["claude"]},
    {"id": "chatgpt", "name": "ChatGPT", "color": "#10b981", "seed": 3735928561, "keywords": ["chatgpt", "gpt", "openai", "codex"]}
  ],
  "assign": {"sol": "chatgpt", "astra": ""}
}
```

- `assign` keys are **normalized names**: lower case, trimmed, inner whitespace collapsed. `""` means "moved to Unsorted by hand" (beats a matching rule).
- Family order is rule order: the first family whose keyword matches wins.
- No row saved → server returns the defaults from R6 (built in Python from the same list `modelIdentity` uses today). Nothing is written until the owner changes something.

### K3. Resolution is one pure function

`BridgeIdentity.resolveModel(name)` in `bridge-identity.js` returns `{label, color, seed, familyId}`:

1. empty or `Unknown model` → neutral mark, no family;
2. the caller's `USER` speaker → `config.user`;
3. `assign[normalized]` exists → that family (or Unsorted for `""`);
4. first family with a keyword contained in the normalized name → that family;
5. otherwise Unsorted: today's keyword colour fallback and `nameHash(name)` as seed.

`label` is always the raw signed name (R4). Results are cached per name and the cache is cleared by `BridgeIdentity.setConfig(config)`. `modelIdentity(name)` stays as a thin wrapper, so the 10 existing call sites in `admin-viewer.html` and `contexts-viewer.js` keep working.

### K4. Delivery to the viewers

`/admin/api/me` already loads on every workspace. It gains `model_icons` (the config from K2, a few KB at most). Each viewer calls `BridgeIdentity.setConfig(me.model_icons)` before its first render.

The embedded-Settings path already sends `bridge-settings-closed` with a `changed` flag, but that flag comes from `change` events only. Icon saves (Generate, Recent, swatches) must set it too, so Contexts and Topics reload their data on close (R7).

### K5. Admin API

- `GET /admin/api/model-icons` → `{config, names: [{name, replies, last_at}]}`. Names come from one grouped query over exchanges, `Unknown model` excluded.
- `PUT /admin/api/model-icons` → saves the whole config (it is small; whole-object saves are simpler than patches). Guarded by `_require_admin_mutation`. Validation:
  - at most 50 families, ids `[a-z0-9_-]{1,40}`, unique;
  - family name 1–40 chars, at most 20 keywords of 1–40 chars each;
  - colour `^#[0-9a-f]{6}$`, seed an integer `0 … 2^32−1`;
  - `assign`: at most 2 000 entries, keys ≤ 120 chars, values an existing family id or `""`;
  - body capped by the existing request limits.

### K6. Settings UI (as in the mockup)

- Optimistic: the view changes first, the PUT follows. Typing in name and keyword fields is debounced (~400 ms). On error: restore the last saved config and show a notice in the group.
- Recent is client state only, per family, at most 6, cleared when Settings closes.
- "+ New family" adds a family before Unsorted with a random seed, the next palette colour, no keywords, and opens it. Deleting a family (small "Delete family" link in its panel) sends its manual names to Unsorted; its rule-matched names fall through to the next matching family.
- Help text behind "?" in the group header, not in the rows.

### K7. Demo admin

`demoApi` in `admin-viewer.html` (around line 12795) and `scripts/demo_ui.py` get the two endpoints and `model_icons` in `/admin/api/me`, with sample names that include an Unsorted one.

---

## Phases

### Phase 1 · One icon source (no visible change)

- `admin-viewer.html` loads `bridge-identity.js`, its inline copies are removed (model marks, group pictograms, file-kind pictograms).
- `voiceprintSvg(seed)`; callers pass `nameHash(name)`.
- Tests: the Node harness can load `bridge-identity.js`; one test proves identical SVG output before and after for a few names.

### Phase 2 · Config and resolution (test-first)

- Python: default config builder, normalization, validation, `get`/`put` through `app_settings`.
- JS: `setConfig`, `resolveModel`, cache; tests for each step of K3, including manual move beats rule, `""` beats rule, `Unknown model`, first-match order.

### Phase 3 · API and viewers

- K5 endpoints, `model_icons` in `/admin/api/me`.
- Sessions, Contexts and Topics call `setConfig` and render through `resolveModel`. The USER mark uses `config.user`.
- Embedded Settings marks `changed` on icon saves (K4).

### Phase 4 · Settings UI

- The "Model icons" group per the mockup and K6, in `admin-viewer.html` next to Account and Display.
- Demo admin data (K7).

### Phase 5 · Check

- Demo admin at desktop width and 375 px.
- Firefox and Chrome on Mac, then PC: re-rolling quickly must not lag (Firefox is where it usually shows).
- A real session with Claude, ChatGPT and Codex replies: one icon per family, three different labels.

---

## Stage 2 (after stage 1 ships)

- **Upload:** "Upload image" per family (and You). PNG/JPG/WebP, max 512 KB, re-encoded server-side to a 128 px square WebP through the existing image pipeline (`app/image_files.py` / `image_worker.py`). Stored by content hash; the family gets `"image": "<hash>"` and an image beats the voiceprint. "Remove image" goes back to the voiceprint. Served from an admin-only route with a strict `Content-Type`.
- **Drag and drop:** drag a name from one family panel (or Unsorted) onto another family row. It writes the same `assign` entry as "Move to", so no new storage.

---

## Risks

- **Shapes change for everyone.** Today every name has its own bars; after phase 3 a whole family shares one. Expected, but visible: worth a line in the changelog. Codex also turns from violet to the ChatGPT green.
- **The copy-drift test.** `test_shared_identity_marks_match_the_sessions_page` (`tests/test_contexts_api.py`) asserts that `admin-viewer.html` and `bridge-identity.js` hold identical copies of `modelIdentity`, the voiceprint envelopes, `GROUP_ICON_PATHS` and `FILE_KINDS`. Phase 1 removes all four copies from the HTML (group and file pictograms too, since the script is loaded anyway) and replaces the test with one asserting the HTML loads `bridge-identity.js` and defines none of them.
- **Keyword too short.** A keyword like `o` or `ai` would swallow everything. The UI warns under 3 characters; the server accepts it (the owner decides).
- **Stale icons in other tabs.** A second browser tab keeps the old config until reload. Acceptable: the embedded-Settings refresh covers the common case.
