# Changelog

All notable changes to MCP Session Bridge will be documented in this file.

This project follows a lightweight changelog format inspired by Keep a Changelog.

## [Unreleased]

### Highlights

- Added Model icons to Settings › General. Model names are grouped into editable families (by keywords, or moved by hand), each with one icon you can re-roll with Generate, take back from Recent, or recolor. Every workspace draws a model with its family icon and still shows the exact name it signed with. Out of the box all Claude names share one icon, and Codex now joins ChatGPT (green instead of violet). A family (or you) can also use an uploaded PNG, JPG or WebP image, cropped to a square on the server; SVG is refused. Signed names can be dragged from one family onto another.
- Added a Contexts workspace: build a temporary context from any sessions and files in the bridge and hand it to a model by its `ctx_` ID (NIV-25).
- Added highlights and chapters inside the session view: mark the exact words that matter to you, and split a session into named exchange ranges by hand or with a Codex proposal you start yourself.
- Added Session states (replacing the closing and summaries prototype). A session with no new exchange for 7–90 days waits in an Expiring strip for a few days: Keep active, Pause (it moves to Pinned and Bridge asks again later) or Done. Without an answer it turns Expired; nothing has to be ticked off. Done and Expired sessions are read-only for models. Every session that leaves Active gets one note for models of at most 240 characters, written once by Codex from its title, chapters and last turns with a prompt per state; Fill notes writes notes for older sessions on demand, after an estimate. The new `get_bridge_state` MCP tool gives models a map of your work: titles with notes or the latest chapter titles, never session IDs, never sensitive groups. The few long summaries written by the prototype are removed.
- Added a Topics workspace: a picture of what you write about, across sessions. Find topics proposes topics from your chapters, every proposal is tested by sorting all chapters before you decide, and Sort new places new chapters. Nothing runs until you press it, and every step is kept in a journal readable in the admin and with `mcp-bridge topics`.

### New Features

- Added a library of every session and file as cards, with model voiceprints, group pictograms, file previews (Markdown, PDF, CSV, JSON, HTML, images) and token estimates.
- Added contexts as columns: drag cards in, reorder blocks, move them between contexts or copy them with Alt, rename, recolor, lock, delete, and undo a removed block.
- Each block is a snapshot taken when it was dropped; blocks whose source changed show Out of date and can be updated, and blocks whose source was deleted keep their text.
- Added a preview of the exact `context.md` a model receives, with every replaced identifier highlighted, plus copy and download.
- Added the `get_context` MCP tool, which returns a context in chunks sized like transcripts.
- Added two docks at the top of the transcript rail. Highlights: select text inside one turn and press Highlight; the quote is checked against the stored turn, kept even if the exchange is later edited, and listed in a panel that jumps back to it.
- Chapters: a panel lists named exchange ranges for the session. Add one by hand, or press Propose with Codex to send the whole session once and review the proposals; accept or discard each, and revert a whole Codex run in one step. Codex never runs on its own, and sessions in sensitive groups need an explicit confirmation.
- Added Settings › Codex with the App Server connection, OpenAI sign-in and the model, reasoning effort and prompt used for chapter proposals. Codex sign-in no longer depends on the experimental Graph switch.
- The transcript rail now stays at the top-left of the conversation instead of its vertical middle.
- Added a Uses tokens section to Settings with one switch for every feature that spends tokens; Chapters is the first, with its own switch, model, effort and prompt. When either switch is off, Bridge refuses Codex chapter runs.
- Settings › Codex now shows the sign-in code in its own card, with copy and a link to the OpenAI page.
- Each session now shows how far it is split into chapters: complete, new exchanges since the last split (+N), proposals to review, or hand-made only. The state appears next to the session in the list, as a progress bar under the Chapters dock, and as a status line in the panel.
- Update chapters sends only the new exchanges and the existing chapter titles to Codex; it proposes extensions of existing chapters or new ones, which you accept, discard or revert like any proposal. Redo starts over and keeps hand-made chapters.
- Hovering the Highlights or Chapters dock opens its panel for a quick jump and closes it when the pointer leaves; clicking pins it. Both panels can stay pinned, and the choice is remembered in the browser.
- Added a fast cyan spinner wherever Bridge waits on something it sent out: on the Chapters dock and in the panel while Codex works, and in Settings › Codex while sign-in waits for the code.
- Topics main view: topics by family with a 12-week activity bar and their session count, Unsorted last, and the selected topic as a session tree (group pictogram, the topics each session touches, chapters with a confidence bar and their second topic). An empty archive shows the same view with only Unsorted; a chapter opens in its session with the Chapters panel focused on it (`/admin/sessions?session=…&chapter=…`).
- Manage topics: Find topics reads Unsorted with the proposing model (Codex) and, on an empty map, proposes the whole first map; Refine topics proposes splits, carved-out topics and clearer descriptions, never merges. Each proposal and each hand edit is tested by sorting every chapter on the candidate map; the result says how many chapters land as intended, what is pulled in from other topics and how confidence and Unsorted change. Accepting makes it the active map version and keeps the tested sorting; rejected proposals are not proposed again. Versions can be restored; maps can be imported and exported as JSON.
- Sort new sends new or renamed chapters to the sorting model (Jev on OpenRouter) after a confirmation with the cost, with progress, Pause and Resume in the Topics bar. Only chapter titles, session titles and group names leave Bridge; sensitive groups are skipped unless Settings › Topics includes them.
- Topics › Graph shows topics as circles and chapters as dots pulled toward them, with second-topic links, sensitive rings and the strongest bridges between topics.
- `mcp-bridge topics status|versions|version|journal|run|proposals|export` reads the Topics data on the server without changing it.
- Every workspace (Sessions, Topics, Contexts) now has the same header: Search (⌘K), Settings and the owner name on the right. Search and Settings left the Sessions sidebar, and Log out lives in Settings › General as Sign out. On other workspaces Settings opens the same overlay in place; Search opens on Sessions until its redesign.
- Settings has a Topics tab under Uses tokens: the model for finding and refining topics, the sorting model and its OpenRouter key, sensitive groups, and when to suggest Find topics.
- Codex actions (sign-in, propose, update, redo) carry the OpenAI mark.
- Added automatic chapters. The large card in Settings › Chapters now switches a schedule on or off: every 3, 6 or 12 hours, every day at a set time, or on chosen weekdays, in the admin's timezone. Turning it on never fires at once.
- Added Fill now at the bottom of Settings › Chapters: a progress bar of split sessions, a token estimate (with how it is made), Start, and Pause. Pause lets the session Codex is working on finish and then stops; Resume continues where it stopped and retries sessions that hit a Codex error.
- Automatic runs and Fill now share one scope: chosen groups in order, an Include sensitive groups switch (off by default) and Accept proposals automatically (on by default; each run stays revertible per session).
- Group bars under What gets split end at the same point, and sensitive groups show the Bridge sensitive pictogram next to their name.
- A fill pauses itself after three Codex errors in a row, skips sessions too long for one run, and comes back paused, never running, after a Bridge restart. The last runs are listed under Fill now.
- Highlights are drawn in solid highlighter yellow so they stay readable on every transcript layout, and the highlight and chapter docks share one tinted card in the rail.
- Added Settings › Connectors: every harness you signed in over OAuth, with its address, the name it gave, when it connected and when it was last active. Disconnect ends its access at once.
- The connector sign-in page now has the Bridge look and logo and works as a consent screen: it shows where access will be sent, marks a first-time address, and labels the name a harness gives itself as unverified. On a phone the logo shrinks to a header so the form is in view.
- If the browser signed in to Bridge in the last 12 hours (admin login or an earlier connector sign-in), the connector page asks only Allow or Deny, without the password. Deny tells the harness access was refused.

### Fixes and Tuning

- A model that reads a long session or context in chunks no longer misses a part when something changes in between, such as a masked answer, an edit or the chunk limit. Bridge now tells it to start again. Refresh the connector and use the updated project prompt to get this; older clients keep working as before, without the protection.
- Database changes are now numbered, and each one is applied completely or not at all. Bridge checks at startup that no table, column, index or trigger is missing and names what is, instead of failing later. The trial migration before a deploy now also covers the search tables, and `mcp-bridge status` reports a database that does not match this Bridge. The schema version is now 3, so earlier versions no longer open an upgraded database; `mcp-bridge rollback` still restores both together.

### Removed

- Removed Lab and its experimental Graph workspace: the `/admin/lab` and `/admin/graph` pages, the `/admin/api/graph/*` API, the Graph background worker, Lab test runs, the Codex test chat (`/admin/api/codex/chat`) and the `BRIDGE_GRAPH_EXPERIMENTAL` switch. Codex App Server stays for chapters, topics and session titles. Existing `graph_*` tables are left untouched in old databases and are no longer created.

### Security

- Highlights and chapters are admin-only: they are never part of transcript chunks, contexts or any MCP response.
- Contexts are redacted when they are assembled: session IDs, context IDs and links into the bridge become numbered placeholders such as `[SESSION-1]`, so a model cannot follow a context back to its sources. The context name never reaches the model.
- Added an optional connection lock in Settings › Connectors, off by default and recommended. When it is on, a harness that receives access over the internet can sign in for the first time only while a connection window (10 minutes, 30 minutes or an hour) is open; harnesses on this computer and ones already connected are not affected. It stops a sign-in link someone else registered from working on your Bridge. Harnesses connected before this release stay connected.
- Owner sign-in (connector and admin) is limited to five wrong passwords per address in 15 minutes and 30 across all addresses per minute, and the password check no longer blocks the server while it runs.
- Client registration refuses plain `http` redirects except to this computer, fragments and script or file schemes, allows at most ten redirect URIs and shortens long client names. Registration and authorization are rate-limited per address, pending sign-ins are capped, and sign-in requests larger than 16 KB are refused.
- Expired sign-in requests, codes and tokens, and clients that registered but never signed in within a day, are removed every ten minutes.
- The Caddy site that setup writes now sends `Strict-Transport-Security` (one year, this host only) and `X-Content-Type-Options`, and hides the `Server` header. Existing installations keep their Caddy file; add the same `header` block by hand (see `deploy/Caddyfile.mcp-session-bridge`).
- The Topics graph loads d3 from Bridge (`vendor/d3`, 7.9.0, checked against the npm release) instead of cdnjs, so no admin page runs third-party code fetched at load time.
- Updated dependencies with published security fixes: Starlette 1.9.0, python-multipart 0.0.32, cryptography 50.0.2, pypdf 6.21.1, mcp 1.30.0, anyio 4.15.1, urllib3 2.8.0, PyJWT 2.15.1 and pydantic-settings 2.16.1. `pip-audit` reports no known vulnerabilities in the locked runtime dependencies.
- MCP now refuses a bearer token issued for any resource other than this Bridge (`validate_token_resource`).
- The PDF decompression limit uses pypdf's configuration API, so it keeps working after pypdf removes the old module setting.
- The sign-in pages cannot be framed by another site and send no referrer. One-click Allow uses its own cookie limited to `/oauth` and a token bound to that sign-in, and signing out of the admin ends it.

## [2026.10.1] - 2026-10-04

### Highlights

- Rebuilt the Sessions workspace with a clearer session header, a token breakdown by speaker, and one transcript toolbar.
- Replaced the old files dialog with a full-window browser and a separate viewer for previewing and editing attachments.
- Added searchable list and grid views, file previews, private group labels, and drag-and-drop uploads and moves.
- Kept token totals and speaker details hidden until a sensitive conversation is revealed.

### New Features

- Added Session and Group file tabs, search, sorting, type filters, list and grid layouts, and previews for Markdown, tables, source text, images, and PDFs.
- Added a file viewer with previous/next navigation, file details, labels, editing, download, and move/delete actions.
- Added Admin-only group labels, including bulk assignment and drag-and-drop tagging. Labels are excluded from MCP responses.
- Added multi-file drag-and-drop uploads and moves between session and group storage, with Undo that restores removed labels.

### Quality of Life

- Reorganized the session header around its group, title, and copyable session ID; added total and per-speaker token counts.
- Combined transcript modes into one segmented control and grouped transcript copy and HTML export in an Export menu.
- Added calendar-day dividers and an active-exchange position indicator to transcript navigation.
- Added a separate Files dock with session/group counts and the F shortcut, plus an upload-format help dialog.
- Made group creation and editing easier to find and enlarged the shared Sessions/Lab logo.

### Fixes and Tuning

- Fixed PDF cleanup for pdf.js 6 and added on-demand image thumbnails for the Admin file browser.
- Remove obsolete file-label assignments when files change scope or sessions change group, and remove group labels when their group is deleted.

### Security

- Redact token totals, speaker names, and per-speaker counts while a sensitive group remains covered.

### Included commits

- [`dc697a7`](https://github.com/NivailoPL/mcp-session-bridge/commit/dc697a709050652a8b965595e7a77eff28056be5) chore(release): start 2026.10.1 beta cycle
- [`dbec707`](https://github.com/NivailoPL/mcp-session-bridge/commit/dbec70737a3be13c1a2f37a778f9d5b8a8619fef) feat(admin): rebuild the files window as a browser and a viewer (NIV-23)
- [`6ada01e`](https://github.com/NivailoPL/mcp-session-bridge/commit/6ada01e5d54d04ada805b2b960f41e42113ceb38) feat(admin): give the session view a clear hierarchy
- [`612af59`](https://github.com/NivailoPL/mcp-session-bridge/commit/612af59e561cb27e790b3aa289fd5e4309df2735) fix(admin): cover the token meter in sensitive groups

[Compare changes: v2026.9.1...v2026.10.1](https://github.com/NivailoPL/mcp-session-bridge/compare/v2026.9.1...v2026.10.1)

## [2026.9.1] - 2026-09-28

### Highlights

- Added JPEG and PNG attachments to sessions through the Admin workspace, with read-only image access for connected models.
- Rebuilt Admin Settings into a consistent workspace and improved AI session renaming with a configurable word limit.
- Introduced Lab as the home for experiments, with Graph available there when its release gate is enabled.
- Hardened installation signing keys and improved recovery from expired Admin logins.
- Retired the unused context-packs feature while keeping the database schema compatible with existing installations.

### New Features

- Added Admin upload, preview, and storage for JPEG and PNG session images, plus `view_session_image` for model access.
- Added the Lab navigation and `/admin/lab` entry point; the old `/admin/graph` address remains available.

### Quality of Life

- Reorganized Settings into a consistent dialog with clearer status, grouped controls, contextual help, and per-tab unsaved changes.
- Added a 2–10 word limit for AI session titles and a condensation retry before trimming long replies.
- Redirected expired Admin sessions to sign-in and refreshed session state when the tab becomes active again.
- Kept the transcript header visible while scrolling long conversations.

### Reliability and Operations

- Updated the managed-installation, client-setup, command, and backup documentation; moved served frontend assets to `web/` and offline audit tools to `tools/`.
- Fixed saving the large tool-result format together with chunk limits.

### Security

- Reject unsafe installation signing keys before initialization or activation, while preserving existing valid keys without automatic rotation.
- Limited MCP image access to viewing images uploaded through Admin; removed model-facing image upload tools.

### Retired

- Removed the unused context-packs code and settings. Retained its database columns so schema version 2 and rollback remain compatible.

### Included commits

- [`41c2a35`](https://github.com/NivailoPL/mcp-session-bridge/commit/41c2a35a0dbd9b06611379864b9d03286ff65a13) Update development version metadata for 2026.9.1
- [`f384b65`](https://github.com/NivailoPL/mcp-session-bridge/commit/f384b653d5c600dd1cf8a2a998ec2ed58fa26795) fix(admin): keep transcript header visible (U1)
- [`7aed5f8`](https://github.com/NivailoPL/mcp-session-bridge/commit/7aed5f83b4e8e1ba97b5f63c1b1f10de72bf2140) Rewrite README around the Bridge value proposition
- [`a489179`](https://github.com/NivailoPL/mcp-session-bridge/commit/a4891797f3d52314a48f2df5b4ae759b5f89652f) refactor(layout): move served frontend into web/
- [`70f3b14`](https://github.com/NivailoPL/mcp-session-bridge/commit/70f3b149ed1cbedc873158a4ac44ad88126401ff) docs: drop the in-repo plan archive
- [`320ecbe`](https://github.com/NivailoPL/mcp-session-bridge/commit/320ecbea962b352925a9e81174774fb5883d44f0) docs: make the managed installation the documented entry point
- [`74af4b8`](https://github.com/NivailoPL/mcp-session-bridge/commit/74af4b8afc463c970bf32214f76159199f995be3) refactor(layout): collect the offline audit tooling in tools/
- [`cbff3c0`](https://github.com/NivailoPL/mcp-session-bridge/commit/cbff3c09e69520d28ba92ba2c9c709f6e0b6e67b) docs(changelog): record the layout cleanup under Unreleased
- [`3e2257e`](https://github.com/NivailoPL/mcp-session-bridge/commit/3e2257e0357807a9e675b116dce90b949604a52e) docs(brand): rewrite the brand package guide in English
- [`10f413c`](https://github.com/NivailoPL/mcp-session-bridge/commit/10f413c91a3239ea4484f02022355b323f6cac17) docs: correct three claims that no longer matched the code
- [`a8c27ab`](https://github.com/NivailoPL/mcp-session-bridge/commit/a8c27ab768bc4d9050a2b6c38e33f57bc7de9595) docs(changelog): note the documentation corrections
- [`2f3d102`](https://github.com/NivailoPL/mcp-session-bridge/commit/2f3d1023aab70006a94a07055a500d6001d938fe) refactor: remove the retired context-packs feature
- [`1ca94dd`](https://github.com/NivailoPL/mcp-session-bridge/commit/1ca94dd798b6eac1f38ac667d4208de552f72ca2) docs: document the CLI families that had no coverage
- [`eab66ac`](https://github.com/NivailoPL/mcp-session-bridge/commit/eab66ac178ed49801c2e46e62cc4b189aa1b0bf0) docs: document save_probe and read_probe
- [`ba7bb8b`](https://github.com/NivailoPL/mcp-session-bridge/commit/ba7bb8b02ea9b104a75dd98dc062c77a36f8a685) feat: support JPEG and PNG session attachments
- [`6b06a3a`](https://github.com/NivailoPL/mcp-session-bridge/commit/6b06a3a9ebf17060824da29f132b0f25a2309722) fix(security): reject unsafe installation signing keys
- [`539eaa1`](https://github.com/NivailoPL/mcp-session-bridge/commit/539eaa18cbd406c44689d7e1b6339005bd97f3ea) fix: make image attachments read-only through MCP
- [`b444966`](https://github.com/NivailoPL/mcp-session-bridge/commit/b444966c554883bc3f1f6356fe2902a6dd9650ae) feat(admin): rebuild Settings around one consistent layout (NIV-10)
- [`7e31df8`](https://github.com/NivailoPL/mcp-session-bridge/commit/7e31df807099a99350ba3ed1363375f6b7f9082d) feat(admin): add a Max words limit for AI rename titles
- [`40e5cf7`](https://github.com/NivailoPL/mcp-session-bridge/commit/40e5cf7f987aeb5c8cdd2162a47d77a010155b9f) fix(admin): make AI rename condense titles instead of cutting them
- [`a95c852`](https://github.com/NivailoPL/mcp-session-bridge/commit/a95c852f41619a10963a95b42856d4a5f826ce24) feat(admin): send expired logins to sign-in and refresh on tab return (NIV-19)
- [`e52be03`](https://github.com/NivailoPL/mcp-session-bridge/commit/e52be030a2104e26c1415b474f96b23a5ef1be4f) feat(admin): make Lab the experimental workspace (NIV-12)

[2026.9.1]: https://github.com/NivailoPL/mcp-session-bridge/compare/v2026.8.2...v2026.9.1

## [2026.8.2] - 2026-08-28

### Highlights

- Refined the Admin workspace with a denser, more consistent session list, safer sensitive-session handling, and clearer settings controls.
- Added complete server-side Markdown database exports through both `mcp-bridge export` and **Settings → Database**, including grouped sessions and stored attachments.
- Adopted stable `YYYY.M.N` CalVer releases while preserving managed updates from historical `0.x` installations.
- Added styled destructive confirmations and masked model placeholders across Admin and Graph surfaces.
- Added a disposable demo database workflow for previewing the Admin UI without touching real Bridge data.

### New Features

- Added `mcp-bridge export` for complete, group-organized Markdown conversation archives with original stored attachments and machine-readable output.
- Added **Settings → Database → Export Database (.md)** as a server-side trigger for the same managed export.
- Added styled confirmation dialogs for destructive Admin and Graph operations.
- Added `scripts/demo_ui.py` to rebuild and serve isolated sample sessions for local UI previews.

### Quality of Life

- Unified session-row density, action placement, settings layouts, and sensitive-conversation reveal behavior across the Admin workspace.
- Preserved spaces in manually assigned session titles and included the current session ID in response guidance.
- Added masked placeholders for configured model names and a visible development-version label during beta cycles.

### Reliability and Operations

- Hardened Markdown export coordination with cross-process locking, scalable archive generation, safer attachment names, and complete regression coverage.
- Kept the PDF worker sandbox best-effort on platforms that do not support every isolation primitive.
- Added end-to-end OAuth connector coverage plus shared Admin and viewer test infrastructure.
- Added canonical CalVer validation to the updater and release workflow, including lockfile freshness checks and the supported `0.5.0` to `2026.8.2` transition.

### Security

- Markdown archives remain in the private VPS data directory; the Admin API cannot select, list, read, or download export files.
- Sensitive conversations remain covered until explicitly revealed, including before row-level actions execute.

### Included commits

- [`7bdfacc`](https://github.com/NivailoPL/mcp-session-bridge/commit/7bdfaccf73f202bce6cde3c6ac1eb33f78628f75) refactor(admin): collapse the design vocabulary onto one token scale
- [`6c1f5d3`](https://github.com/NivailoPL/mcp-session-bridge/commit/6c1f5d3ff6dfd5a819a736aa6d25ec6ad18151d5) feat(admin): one row height and one rail in the session list
- [`027dda6`](https://github.com/NivailoPL/mcp-session-bridge/commit/027dda6492215edd2dc42fff54c7705ec26841ea) feat(admin): row actions become an icon cluster
- [`e687447`](https://github.com/NivailoPL/mcp-session-bridge/commit/e6874474cfd7e1ae1813f4c58ff8c102e542ecd1) feat(admin): findable session key, and a cover that keeps the panel usable
- [`5fb04ef`](https://github.com/NivailoPL/mcp-session-bridge/commit/5fb04efa4c9937978dfef7c2813b76e807707d14) fix(admin): air in the header, and a cover that survives a screenshot
- [`259c279`](https://github.com/NivailoPL/mcp-session-bridge/commit/259c2798f0acc65e1c280699078d21f213db2c9d) fix(admin): every row action reveals a covered group before it runs
- [`ef340ff`](https://github.com/NivailoPL/mcp-session-bridge/commit/ef340ffa89e35c84a7b5c9c8e9dc5fcceae33d41) fix(admin): the settings panel scrolls, not the whole dialog
- [`cf97b19`](https://github.com/NivailoPL/mcp-session-bridge/commit/cf97b190926803f616b7d7a379bcd57c9fa44dee) fix(admin): one control vocabulary and one grid family in settings
- [`bf0d3a2`](https://github.com/NivailoPL/mcp-session-bridge/commit/bf0d3a271dcf1bf89cf6a59937d3aea0abd90a6a) chore(release): mark 0.5.1 beta target
- [`5195924`](https://github.com/NivailoPL/mcp-session-bridge/commit/519592458b5ca977fef9e796681a9ff9df607215) fix(prompt): include session id in response header
- [`7454e2e`](https://github.com/NivailoPL/mcp-session-bridge/commit/7454e2e300dcff36b601bf77f2d369279e1b3ef2) fix(admin): restore sensitive conversation reveal
- [`bc495c8`](https://github.com/NivailoPL/mcp-session-bridge/commit/bc495c8fefda5b04b1c1dfe12cf33cb5bae2fd1f) Refine sensitive curtain hover styling
- [`c42ffa1`](https://github.com/NivailoPL/mcp-session-bridge/commit/c42ffa10e08b1b58f73b903dc1f3617a963f6989) feat(admin): show development version label
- [`d782c91`](https://github.com/NivailoPL/mcp-session-bridge/commit/d782c9167bcfda92a3012d923d6e7576dde13c8a) fix(pdf): keep the worker sandbox best-effort per platform
- [`c86f8ee`](https://github.com/NivailoPL/mcp-session-bridge/commit/c86f8eec89d864ed81a6bdf64b8745e53455e922) test(oauth): cover the connector handshake end to end
- [`825d02c`](https://github.com/NivailoPL/mcp-session-bridge/commit/825d02cc019a3cd79f07660d7ae36af877098c0c) test(admin): assert what the viewer does, not what its source says
- [`31ccc03`](https://github.com/NivailoPL/mcp-session-bridge/commit/31ccc0370aedaea6fce05539a1a4b08359353bc6) Merge pull request #5 from NivailoPL/chore/test-suite-health
- [`6c2a0d4`](https://github.com/NivailoPL/mcp-session-bridge/commit/6c2a0d438c3307900affdc3d0dc5a34331cf4adc) feat(export): add server-side Markdown archive CLI
- [`e2e2fab`](https://github.com/NivailoPL/mcp-session-bridge/commit/e2e2fab999567f26fe01a111998b138228e4feb5) feat(admin): trigger Markdown database exports on VPS
- [`a83ffc1`](https://github.com/NivailoPL/mcp-session-bridge/commit/a83ffc11d139215c561cd88fd0216e6d1504fa26) docs(export): harden and document VPS archives
- [`b7d28f9`](https://github.com/NivailoPL/mcp-session-bridge/commit/b7d28f98c2a1935a6e152e491e094b867915215d) refactor(export): simplify attachment filename sanitizing
- [`578a3d0`](https://github.com/NivailoPL/mcp-session-bridge/commit/578a3d01ba7a15db07b437a4f54074642cd2aa0f) fix(export): harden archive coordination and scale
- [`c98373e`](https://github.com/NivailoPL/mcp-session-bridge/commit/c98373e95e817ca12cd61cf52285e4f01330fb61) Merge pull request #6 from NivailoPL/codex/markdown-database-export
- [`5249dc0`](https://github.com/NivailoPL/mcp-session-bridge/commit/5249dc06aa6393632a2ea089f606d0a9aafca6f9) fix(admin): keep spaces in manual session titles
- [`0273522`](https://github.com/NivailoPL/mcp-session-bridge/commit/0273522ca36e893affa02c5d99f0b3280b3d18f4) chore(release): adopt CalVer versioning
- [`9a0c068`](https://github.com/NivailoPL/mcp-session-bridge/commit/9a0c068926e91f78a58ba74c1876cf6f43f586a6) feat(admin): style destructive confirmations
- [`526dc61`](https://github.com/NivailoPL/mcp-session-bridge/commit/526dc61beff1b3d766542ccf89896e012e00d321) feat(admin): show masked model placeholder
- [`d4ac54c`](https://github.com/NivailoPL/mcp-session-bridge/commit/d4ac54c4cc2b8802fd2b018173c80ac47521537d) Merge pull request #7 from NivailoPL/codex/niv-7-styled-confirmations
- [`ca57639`](https://github.com/NivailoPL/mcp-session-bridge/commit/ca57639bc92a963cf3e4fdbb8c380f4f0e2fc444) feat(demo): add demo database for admin UI previews
- [`676ca63`](https://github.com/NivailoPL/mcp-session-bridge/commit/676ca633a6b97c81abf4b301415685cdfea87462) test(version): support stable release metadata

[Compare changes: v0.5.0...v2026.8.2](https://github.com/NivailoPL/mcp-session-bridge/compare/v0.5.0...v2026.8.2)

## [0.5.0] - 2026-08-17

### Highlights

- The Sessions dashboard is easier to scan with compact rows, date separators, timestamps, and clearer selected-session context.
- Admin surfaces now share a complete project identity, icon set, and responsive Pearl Gradient navigation.
- Managed updates are safer: restart flows wait for Bridge health, and migrations run with code from the prepared release.
- Runtime status and release metadata now report database compatibility from the same schema source of truth.

### Quality of Life

- Redesigned the Sessions list around compact conversation rows, chronological date buckets, and selected-session metadata.
- Added a reusable brand asset pack plus consistent headers and navigation across desktop, tablet, and mobile layouts.

### Reliability and Operations

- Managed setup now waits for Bridge health after restarting the service.
- Prepared-release migrations now execute with the code and environment from the release being activated.
- Status output now distinguishes its response format version from the SQLite database schema version.
- Release manifests now derive their database schema from the runtime constant and verify the complete manifest shape in regression tests.

### Included commits

- [`d3ac68b`](https://github.com/NivailoPL/mcp-session-bridge/commit/d3ac68b9987d3fba9694c84351dcb62502d0262e) feat(codex): add isolated app-server adapter and admin API
- [`0d3c9a1`](https://github.com/NivailoPL/mcp-session-bridge/commit/0d3c9a1e0a1ab4e1681a9c96eea94692f852c0d3) feat(admin): add ephemeral Codex chat popup
- [`4712d86`](https://github.com/NivailoPL/mcp-session-bridge/commit/4712d86d96b814283a042d8bee5d32cb1561cbb3) feat(setup): manage pinned Codex sidecar lifecycle
- [`7ef34f5`](https://github.com/NivailoPL/mcp-session-bridge/commit/7ef34f5611de787ec6b5e78db836ae16bac69393) fix(review): harden Codex runtime lifecycle
- [`12d53bd`](https://github.com/NivailoPL/mcp-session-bridge/commit/12d53bd41ca0bebb5bfa8b99cd61697ffb5796bc) fix(codex): disable unsupported websocket compression
- [`9afbd95`](https://github.com/NivailoPL/mcp-session-bridge/commit/9afbd951936b7544d9da26df86f5fa8ac753cbfe) fix(setup): wait for Bridge health after restart
- [`9ed8d12`](https://github.com/NivailoPL/mcp-session-bridge/commit/9ed8d12e4f9aab9635d178d468121133325bf91b) fix(codex): allow Bridge socket-group traversal
- [`3d40e3b`](https://github.com/NivailoPL/mcp-session-bridge/commit/3d40e3bb68327f1497fd662b373f8089574235d3) fix(codex): restore shared socket directory mode
- [`a1393f3`](https://github.com/NivailoPL/mcp-session-bridge/commit/a1393f31f408be2124dff3a33d6c211965f944ab) fix(codex): stop sidecar cleanly
- [`f35714d`](https://github.com/NivailoPL/mcp-session-bridge/commit/f35714d081f14fbd0c791d6120a7347be64f4fe7) feat(admin): add project branding and icons
- [`b38bcc1`](https://github.com/NivailoPL/mcp-session-bridge/commit/b38bcc128f0d977600f0440c08116f68276901b1) feat(graph): add configurable extraction workspace
- [`2149d8d`](https://github.com/NivailoPL/mcp-session-bridge/commit/2149d8d254af6db892ce3c5719fa3fdf26adb954) fix(deploy): migrate with prepared release code
- [`55592d9`](https://github.com/NivailoPL/mcp-session-bridge/commit/55592d980facb52921caf5142446500828e8dbf4) fix(graph): make worker lifecycle process-safe
- [`1463a03`](https://github.com/NivailoPL/mcp-session-bridge/commit/1463a03441242ffa13629c5c66062496a6c93234) fix(graph): make extraction failures recoverable
- [`0195bc7`](https://github.com/NivailoPL/mcp-session-bridge/commit/0195bc7a20fa3584739a9ca26a7b0b7d6fc3b3bc) feat(graph): add destructive full rescan
- [`b28251c`](https://github.com/NivailoPL/mcp-session-bridge/commit/b28251c76b099cb391a5caef736a246045d25d5f) feat(graph): consolidate extraction workflow and Codex workspace
- [`73bc124`](https://github.com/NivailoPL/mcp-session-bridge/commit/73bc124fcaf3fc879174389c362d05544929282b) feat(admin): add Pearl Gradient workspace navigation
- [`6f950c8`](https://github.com/NivailoPL/mcp-session-bridge/commit/6f950c8b26275791a714754038f54ba07c7bce2f) feat(admin): add brand lockup to Sessions header
- [`c25d3cc`](https://github.com/NivailoPL/mcp-session-bridge/commit/c25d3cc2a2e57a0d7a3d6197a55ce46d35fc0620) Admin UI: visual polish for sessions and graph nav
- [`6ac0a30`](https://github.com/NivailoPL/mcp-session-bridge/commit/6ac0a30faeb427fa0dd324b62998ec87b9ed7747) Merge pull request #1 from NivailoPL/codex/admin-visual-polish
- [`73d014a`](https://github.com/NivailoPL/mcp-session-bridge/commit/73d014a9c082d2a8f0ebf9296e1471ce9775acbe) chore: remove graph, Codex, and branding
- [`c5a758d`](https://github.com/NivailoPL/mcp-session-bridge/commit/c5a758d471c9112009ed8080fd74f1140fee0eef) fix(storage): preserve schema v2 after graph removal
- [`7332cad`](https://github.com/NivailoPL/mcp-session-bridge/commit/7332cad556543901eef42aacfe8f620ca7e1347b) restore(admin): recover Graph workspace and branding
- [`c1d0fc4`](https://github.com/NivailoPL/mcp-session-bridge/commit/c1d0fc461388952544ba5d721bc9dbbedfab089c) fix(status): distinguish format version from database schema
- [`ed3de92`](https://github.com/NivailoPL/mcp-session-bridge/commit/ed3de92777f4f6cca29bd163bb1c8792443ee08f) feat(admin): redesign session list
- [`5751a5b`](https://github.com/NivailoPL/mcp-session-bridge/commit/5751a5b6027a69cfc612c1cb9ded252758761258) Merge pull request #2 from NivailoPL/codex/session-list-redesign
- [`54cbecb`](https://github.com/NivailoPL/mcp-session-bridge/commit/54cbecb33f1e2c9b64d5c0807dae657cf30b811c) fix(release): keep manifest schema in sync
- [`610d3ae`](https://github.com/NivailoPL/mcp-session-bridge/commit/610d3ae9ab045807c1173cf76a2dbe7038e2c1a9) feat(admin): gate experimental graph workspace
- [`57f7880`](https://github.com/NivailoPL/mcp-session-bridge/commit/57f78809cd97003e91f06e66556c53b9e39802de) Merge pull request #3 from NivailoPL/codex/disable-graph-release

[Compare changes: v0.4.1...v0.5.0](https://github.com/NivailoPL/mcp-session-bridge/compare/v0.4.1...v0.5.0)

## [0.4.0] - 2026-08-09

### Highlights

- Managed installations gained a resumable setup dashboard plus status, diagnostics, update, rollback, and recovery operations.
- Owners can tune large MCP tool-result compatibility and restart Bridge safely from the authenticated admin settings.
- Session reads are now unlisted by default, and file access is explicitly scoped to a supplied session.
- Stable updates verify release digests, preflight migrations, back up SQLite, health-check activation, and roll back failures.

### New Features

- Added an advanced Settings control for large MCP tool results. Optimized mode is the default and returns transcript chunks, output probes, and downloaded file contents once; Maximum compatibility restores the SDK's duplicated text and structured representations.
- Added an authenticated, CSRF-protected **Restart Bridge** action backed by a fixed systemd helper unit. The panel tracks configured versus active output mode and reminds owners to refresh tool lists in every harness after restart.
- Added a resumable, section-based `mcp-bridge setup` dashboard for managed Linux VPS installations, including legacy detection, selective configuration, staged preparation, and an explicit final activation.
- Added Indygo terminal branding for interactive headings with automatic non-TTY suppression plus `NO_COLOR` and `--no-color` support.
- Added `mcp-bridge status`, `doctor`, `logs`, `version`, `update`, and `rollback` operations with versioned machine-readable reports.
- Added **Settings → Status** with live health signals, cached diagnostics, update availability, and notification dots on both Settings entry points.

### Reliability and Operations

- Output probe runs now record their active tool-result mode, and chunk recommendations compare only runs made in the currently active mode.
- Database schema changes now use recorded migrations; managed services refuse implicit startup migrations.
- Stable updates verify GitHub release digests, preflight migrations on a copy, back up live SQLite, verify activation, and automatically restore the previous release and database on failure.
- Managed setup reports unresolved public DNS as `WAITING` while keeping the local service installed.
- Setup preparation no longer replaces live systemd or Caddy files. Activation stops the old service only for the final SQLite copy, explicitly restarts and health-checks the managed service, adopts an existing Caddy site without duplication, and restores the previous service configuration on failure.

### Breaking Changes

- Removed the public MCP `list_sessions` tool. Continuing an existing conversation now requires an explicitly supplied `session_id`; clients without one must ask the user or create a new session.
- `list_session_files` now requires `session_id`. `download_session_file` now requires both `session_id` and `file_id`, and both tools expose only files belonging to that session or its current group.
- MCP clients must refresh or reconnect after deployment to load the updated tool schemas, and project prompts should be updated before the next handoff.

### Security

- Missing and session-inaccessible file IDs now return the same generic error to avoid revealing whether another file exists.
- Documented that unlisted sessions reduce accidental discovery but are not per-project access control; a client that knows a valid session ID retains access.

## [0.3.0] - 2026-07-14

### Highlights

- The admin dashboard now has one coherent file workspace for uploading, moving, reading, editing, and deleting session and group context without leaving the active conversation.
- Owners can search their complete context locally with BM25 or opt into private, group-scoped Hybrid retrieval backed by OpenAI embeddings and optional Cohere reranking.
- Search configuration, provider credentials, index lifecycle, privacy boundaries, processing estimates, and build status now live in one dedicated Settings experience.

### New Features

- Replaced the admin page's top file strip and nested detail overlay with one always-available file workspace opened from the conversation rail.
- Added explicit admin uploads, OS drag-and-drop, and session/group drag-and-drop moves while preserving each file's identity.
- Added text and Markdown editing with stale-write protection, plus a clearly warned permanent-delete flow.
- Added an admin-only context search overlay with local BM25 and optional Hybrid vector search.
- Added General, Search, and API tabs to the settings overlay, including encrypted OpenAI and Cohere credentials.
- Added configurable conversation/session-file/group-file ingestion, token chunking, overlap, candidate limits, and refresh thresholds.
- Added cancellable, generation-safe vector index builds with explicit group consent for external processing and a separate local-only result lane.
- Added optional Cohere reranking after BM25 and vector candidates are combined with reciprocal-rank fusion.
- Added local rebuild estimates for document count, chunk count, embedding tokens, overlap overhead, and model-specific OpenAI cost.

### Quality of Life

- File formats now have prominent labels, and the workspace remains usable with the keyboard, file picker, or touch-sized controls when a session has no messages yet.
- Admin and MCP read surfaces now reconcile against the same current file manifest after owner uploads, moves, edits, or deletes.
- Search moved from the old inline field into a dedicated overlay with Basic and Hybrid modes, cancellable requests, source metadata, highlighted snippets, and a focused result detail view.
- Vector index controls now use a dedicated action bar with contextual Build, Rebuild, Stop, and Delete states, animated progress, completion time, and a clear ready indicator.
- Settings, Files, Search, and group overlays can be dismissed by clicking their backdrop; the file workspace still protects unsaved drafts before closing.

### Reliability and Operations

- Vector rebuilds run on the server independently of the Settings window and atomically promote a completed generation, keeping the previous index available if a rebuild is stopped or fails.
- Source revisions track conversation and file changes, while configurable message and maximum-wait thresholds control when automatic rebuilds are scheduled.
- Provider failures are retried, Cohere failures fall back to Hybrid ordering with a warning, and interrupted builds preserve the last usable generation.

### Security

- Admin file mutations require an authenticated owner session and CSRF protection, enforce bounded UTF-8 text uploads, and do not expose new MCP mutation tools.
- Unselected groups never enter embedding or reranking provider payloads; Basic search remains entirely local and RAG is disabled by default.
- Search remains an admin-only capability in this release; no context-search tools are exposed to connected models.

## [0.2.0] - 2026-07-07

### Highlights

- The admin room got a serious upgrade: sessions can now be grouped, filtered, renamed, inspected, and backed by reusable text files without leaving the dashboard.
- Models now have a faster continuity check with `get_last_speaker`, so a returning assistant can avoid replaying the whole transcript when it already saved the latest turn.
- Durable notes have been consolidated around session and group files, turning summaries, plans, and reusable context into one cleaner inventory system.

### New Features

- Added configurable bridge display timezones for admin and MCP responses, including ready-to-show response timestamps from `save_exchange`.
- Added session groups, plus session-level and group-level uploaded text files for reusable context.
- Added admin visibility for uploaded files, including file lists and file detail views.
- Added `get_last_speaker` to report the most recent saved model turn for same-chat continuity checks.
- Added manual session title editing in the admin API.
- Added optional AI-powered session renaming from the first user message, with encrypted API key storage and configurable model selection.
- Added estimated token counts for each exchange and total token counts on session detail responses.

### Quality of Life

- Session lists now sort by the latest real conversation turn instead of admin metadata updates, keeping active conversations where users expect them.
- The model prompt template now documents the fast `get_last_speaker` path and the full transcript fetch fallback more consistently.
- The project prompt template was condensed to stay friendlier to ChatGPT-sized setup windows.
- Summary, plan, note, and reusable-context guidance now points models to `upload_session_file` and `upload_group_file`.

### Fixes and Tuning

- OAuth authorization now accepts public resource and issuer aliases while preserving the canonical MCP resource internally.
- Public docs no longer describe summaries as a separate storage system when uploaded text files are the durable context path.
- Deployment and setup docs no longer require `BRIDGE_SUMMARIES_DIR`.

### Retired

- Removed the older Markdown-only `save_session_summary` and `list_session_summaries` tools in favor of the more general session/group file workflow.
- Removed the filesystem-backed `SessionSummaryStore` now that durable notes live through uploaded text files.

## [0.1.0] - 2026-06-01

### Added

- Remote MCP server using FastMCP and streamable HTTP.
- OAuth authorization-code + PKCE flow with dynamic client registration.
- SQLite-backed sessions and full user/model exchange storage.
- Chunked transcript reads through `get_session_overview` and `get_session_transcript_chunk`.
- Session and group text file storage for reusable context.
- MCP server-level instructions for the core model workflow.
- Offline transcript viewer export flow.
- Authenticated admin UI for transcript correction.
- Local demo script and sample artifacts.
- Public installation, client setup, model instruction, deployment, security, limitations, and operations docs.

### Changed

- Renamed public project identity to MCP Session Bridge.
- Reworked public docs and examples in English.
- Moved private deployment-specific configuration into `.env`.

### Security

- Added security notes and private-reporting guidance.
- Kept secrets, databases, summaries, and generated viewer exports out of git by default.
