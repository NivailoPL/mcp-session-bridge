from __future__ import annotations

import json
import shutil
import subprocess
from pathlib import Path

import pytest

HARNESS = r"""
class Element {
  constructor(tag) {
    this.tag = tag;
    this.children = [];
    this.textContent = "";
    this.attributes = {};
    this.listeners = {};
    this.className = "";
    this.classList = {
      values: new Set(),
      add: (...names) => names.forEach((name) => this.classList.values.add(name)),
      toggle: (name, force) => {
        const next = force === undefined ? !this.classList.values.has(name) : force;
        if (next) this.classList.values.add(name);
        else this.classList.values.delete(name);
        return next;
      },
      contains: (name) => this.classList.values.has(name),
    };
    this.style = { setProperty() {} };
  }
  set innerHTML(html) { this.children = [new Element("svg")]; this.html = html; }
  get firstElementChild() { return this.children[0]; }
  append(...nodes) { this.children.push(...nodes); }
  prepend(...nodes) { this.children.unshift(...nodes); }
  replaceChildren(...nodes) { this.children = [...nodes]; }
  setAttribute(name, value) { this.attributes[name] = String(value); }
  addEventListener(name, handler) { this.listeners[name] = handler; }
  querySelector() { return null; }
}
global.document = { createElement: (tag) => new Element(tag), createTextNode: (text) => { const n = new Element("#text"); n.textContent = text; return n; } };
const timers = [];
global.window = { setTimeout: (fn) => { timers.push(fn); return timers.length; }, clearTimeout: () => {} };
function textOf(node) { return (node.textContent || "") + node.children.map(textOf).join(""); }
function div(className, text) { const node = new Element("div"); node.className = className; if (text !== undefined) node.textContent = text; return node; }
function spanCls(className, text) { const node = new Element("span"); node.className = className; if (text !== undefined) node.textContent = text; return node; }
function button(label, onClick, kind) { const node = new Element("button"); node.textContent = label; node.className = kind; node.listeners.click = onClick; return node; }
function emptyRow(text) { return div("empty", text); }
function svgNode() { return spanCls("group-icon"); }
function actionIcon() { return spanCls("action-icon"); }
function renderSessionActions() { return spanCls("session-actions", "actions"); }
function renderSessionRenameForm() { return div("session-rename"); }
function sessionChapterGlyph() { return null; }
function sensitiveIconSvg() { return "<svg></svg>"; }
function closedCheckSvg() { return "<svg class='closed-check'></svg>"; }
function redactedSessionTitle() { return div("session-title-redacted"); }
function sessionRowIsCovered(session, group) { return Boolean(group?.is_sensitive); }
function setStatus() {}
function renderStateCard() {}
function runFileContinuation(_kind, continuation) { continuation(); }
function loadSession() {}
const apiCalls = [];
async function api(path, options) { apiCalls.push({ path, body: options.body }); return { state: { state: JSON.parse(options.body).state } }; }
function filteredSessions() { return state.sessions; }
function sessionGroup(session) { return session.group; }
function hasClass(node, className) {
  return node.classList.contains(className) || String(node.className).split(" ").includes(className) || node.children.some((child) => hasClass(child, className));
}
function find(node, className) {
  if (String(node.className).split(" ").includes(className)) return node;
  for (const child of node.children) { const hit = find(child, className); if (hit) return hit; }
  return null;
}
const now = Math.floor(Date.now() / 1000);
const iso = (days) => new Date(Date.now() - days * 86400000).toISOString();
const work = { name: "Bridge", color: "#7a7df0", icon_key: "code", is_sensitive: false };
const deep = { name: "Deep Talks", color: "#f472b6", icon_key: "heart", is_sensitive: true };
const s = (id, title, group, days, st) => ({ session_id: id, title, group_id: group.name, group, exchange_count: 3, last_turn_at_iso: iso(days), state: st });
const state = {
  displayTimezone: "UTC",
  sessions: [
    s("fresh", "Fresh one", work, 1, { state: "active" }),
    s("xray", "Harness X-ray", work, 31, { state: "expiring", since: now - 86400, changes_at: now + 6 * 86400 }),
    s("secret", "Very private title", deep, 33, { state: "expiring", since: now - 3 * 86400, changes_at: now + 4 * 86400 }),
    s("shelf", "Codex relay", work, 50, { state: "paused", since: now - 10 * 86400, changes_at: now + 80 * 86400 }),
    s("done", "Model icons", work, 40, { state: "done", since: now - 5 * 86400 }),
    s("old", "Strands v1", work, 60, { state: "expired", since: now - 20 * 86400 }),
  ],
  selectedSessionId: "",
  activeGroupId: "all",
  revealedSensitiveSessionLists: new Set(),
  fileOperationPending: false,
  manualRenameSessionId: "",
  stripPending: new Map(),
  stripLast: null,
};
const dom = { sessionList: new Element("nav"), fileWorkspaceDialog: { open: false } };
"""

RUN = r"""
const out = {};
renderSessions();
let strip = dom.sessionList.children.find((node) => node.className === "session-strip");
out.stripText = textOf(strip);
out.cards = strip.children.filter((node) => node.className === "strip-card").length;
const tray = dom.sessionList.children.find((node) => node.className === "session-pinned");
out.trayText = textOf(tray);
const rows = dom.sessionList.children.filter((node) => hasClass(node, "session-button") && node.tag === "article");
out.rowText = rows.map(textOf);
out.expiredClass = rows.find((row) => textOf(row).includes("Strands v1")).classList.contains("is-expired");
out.doneClass = rows.find((row) => textOf(row).includes("Model icons")).classList.contains("is-done");

const firstCard = strip.children.find((node) => node.className === "strip-card");
const choices = find(firstCard, "strip-choices");
choices.children[1].listeners.click();
strip = dom.sessionList.children.find((node) => node.className === "session-strip");
out.afterPause = { cards: strip.children.filter((node) => node.className === "strip-card").length, text: textOf(strip), api: apiCalls.length };
out.pausedInTray = textOf(dom.sessionList.children.find((node) => node.className === "session-pinned")).includes("Harness X-ray");

undoStripChoice();
strip = dom.sessionList.children.find((node) => node.className === "session-strip");
out.afterUndo = { cards: strip.children.filter((node) => node.className === "strip-card").length, undoShown: textOf(strip).includes("Undo") };

choices.children[2].listeners.click();
timers[timers.length - 1]();
await new Promise((resolve) => setTimeout(resolve, 0));
out.committed = apiCalls.map((call) => [call.path, JSON.parse(call.body).state]);
process.stdout.write(JSON.stringify(out));
"""


@pytest.mark.skipif(shutil.which("node") is None, reason="Node.js is required for the viewer test")
def test_expiring_strip_states_and_undo() -> None:
    viewer = Path("web/admin-viewer.html").read_text(encoding="utf-8")
    date_helpers = viewer[viewer.index("const SESSION_DATE_GROUPS"):viewer.index("function sessionCompactTitle")]
    list_helpers = viewer[viewer.index("function sessionCompactTitle"):viewer.index("function sessionGroupChip")]
    render = viewer[viewer.index("function renderSessions"):viewer.index("function chip(text, warn)")]
    script = HARNESS + date_helpers + list_helpers + render + "(async () => {" + RUN + "})();"
    completed = subprocess.run([shutil.which("node"), "-e", script], check=True, capture_output=True, text=True)
    out = json.loads(completed.stdout)

    assert out["cards"] == 2
    assert "Expiring · 2" in out["stripText"]
    assert "Very private title" not in out["stripText"]
    assert "Keep active" in out["stripText"] and "Pause" in out["stripText"] and "Done" in out["stripText"]
    assert "Paused · 6 turns · asks again in 80 d" in out["trayText"]
    assert any("Done · 6 turns" in text for text in out["rowText"])
    assert any("Expired · 6 turns" in text for text in out["rowText"])
    assert any("Bridge · 6 turns" in text for text in out["rowText"])
    assert any("Expiring in 6 d · 6 turns" in text for text in out["rowText"])
    assert out["expiredClass"] is True and out["doneClass"] is True
    assert "nobody decided" not in " ".join(out["rowText"])

    assert out["afterPause"]["cards"] == 1
    assert "Paused · Harness X-ray" in out["afterPause"]["text"] and "Undo" in out["afterPause"]["text"]
    assert out["afterPause"]["api"] == 0
    assert out["pausedInTray"] is True

    assert out["afterUndo"] == {"cards": 2, "undoShown": False}
    assert out["committed"] == [["/admin/api/sessions/xray/state", "done"]]
