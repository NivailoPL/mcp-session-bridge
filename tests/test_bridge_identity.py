"""Shared model marks in web/bridge-identity.js, executed under Node."""

from __future__ import annotations

import json
from pathlib import Path

from tests.viewer_harness import requires_node, run_js

IDENTITY_PATH = Path(__file__).parents[1] / "web" / "bridge-identity.js"


def _identity_js(script: str) -> object:
    return run_js(
        f"""
global.window = {{}};
require({json.dumps(str(IDENTITY_PATH))});
const B = window.BridgeIdentity;
const sha = (text) => require("crypto").createHash("sha256").update(text).digest("hex").slice(0, 16);
{script}
""",
        dom=False,
    )


@requires_node
def test_voiceprint_from_name_hash_is_unchanged() -> None:
    # Fingerprints of voiceprintSvg(name) taken before it switched to a seed:
    # every name must still draw exactly the same bars.
    expected = {
        "Claude Opus 5.5": "77689157a53c6a8e",
        "ChatGPT 6.3": "82be554afdfc9c62",
        "Codex": "28013dddec2863e0",
        "Gemini": "c822d2ce9ceff258",
        "USER": "f5b41f8d65fc2c01",
        "": "5d5fbebef7dbacdd",
        "Astra": "5179cdcd633bd34b",
        "grok 5": "d6164edff49a346e",
    }
    result = _identity_js(
        f"""
const names = {json.dumps(list(expected))};
emit(Object.fromEntries(names.map((name) => [name, sha(B.voiceprintSvg(B.nameHash(name)))])));
"""
    )
    assert result == expected


@requires_node
def test_voiceprint_draws_from_a_stored_seed() -> None:
    result = _identity_js(
        """
emit({
  same: B.voiceprintSvg(42) === B.voiceprintSvg(42),
  differs: B.voiceprintSvg(42) !== B.voiceprintSvg(43),
  bars: (B.voiceprintSvg(4294967295).match(/<rect /g) || []).length,
});
"""
    )
    assert result == {"same": True, "differs": True, "bars": 7}


RESOLVE_CONFIG = {
    "v": 1,
    "user": {"seed": 7, "color": "#123456"},
    "families": [
        {"id": "claude", "name": "Claude", "color": "#f59e0b", "seed": 11, "keywords": ["claude"]},
        {"id": "openai", "name": "OpenAI", "color": "#10b981", "seed": 22, "keywords": ["gpt"]},
        {"id": "codex", "name": "Codex", "color": "#a78bfa", "seed": 33, "keywords": ["codex"]},
        {"id": "gemini", "name": "Gemini", "color": "#38bdf8", "seed": 44, "keywords": ["gemini"]},
    ],
    "assign": {
        "claude opus 5.5": "openai",  # moved by hand: beats the "claude" keyword
        "claude fable": "",  # moved to Unsorted by hand: beats the keyword too
        "gemini x": "gone",  # family deleted since: fall back to the keywords
    },
}


def _resolve(names: list[str], config: object = RESOLVE_CONFIG) -> dict:
    return _identity_js(
        f"""
B.setConfig({json.dumps(config)});
const out = {{}};
for (const name of {json.dumps(names)}) {{
  const r = B.resolveModel(name);
  out[name] = {{ label: r.label, color: r.color, seed: r.seed, family: r.familyId }};
}}
emit(out);
"""
    )


@requires_node
def test_resolve_by_keyword_takes_the_first_matching_family() -> None:
    result = _resolve(["Claude Sonnet", "GPT Codex", "codex-mini"])
    assert result["Claude Sonnet"] == {"label": "Claude Sonnet", "color": "#f59e0b", "seed": 11, "family": "claude"}
    assert result["GPT Codex"]["family"] == "openai"
    assert result["codex-mini"]["family"] == "codex"


@requires_node
def test_resolve_manual_move_beats_keywords_and_ignores_case_and_spacing() -> None:
    result = _resolve(["  CLAUDE   Opus 5.5 ", "Claude Fable", "Gemini X"])
    assert result["  CLAUDE   Opus 5.5 "] == {"label": "CLAUDE   Opus 5.5", "color": "#10b981", "seed": 22, "family": "openai"}
    assert result["Claude Fable"]["family"] is None
    assert result["Gemini X"]["family"] == "gemini"


@requires_node
def test_unsorted_and_unconfigured_names_look_like_before() -> None:
    names = ["Astra", "Claude Fable", "Claude Sonnet"]
    expected = _identity_js(
        f"""
emit(Object.fromEntries({json.dumps(names)}.map((n) => [n, {{ color: B.modelIdentity(n).color, seed: B.nameHash(n) }}])));
"""
    )
    configured = _resolve(names)
    unconfigured = _resolve(names, config=None)

    assert {k: configured["Astra"][k] for k in ("color", "seed")} == expected["Astra"]
    assert {k: configured["Claude Fable"][k] for k in ("color", "seed")} == expected["Claude Fable"]
    for name in names:
        assert {k: unconfigured[name][k] for k in ("color", "seed")} == expected[name]
        assert unconfigured[name]["family"] is None


@requires_node
def test_resolve_user_and_unknown_model() -> None:
    result = _resolve(["USER", "user", "Unknown model", ""])
    assert result["USER"] == {"label": "USER", "color": "#123456", "seed": 7, "family": "user"}
    assert result["user"]["family"] == "user"
    assert result["Unknown model"]["family"] is None
    assert result["Unknown model"]["color"] == "#8b8ff8"
    assert result[""]["label"] == "Model"


@requires_node
def test_set_config_clears_cached_answers() -> None:
    result = _identity_js(
        """
B.setConfig({ v: 1, user: { seed: 1, color: "#000000" }, families: [{ id: "a", name: "A", color: "#111111", seed: 5, keywords: [] }], assign: {} });
const before = B.resolveModel("Sol").familyId;
B.setConfig({ v: 1, user: { seed: 1, color: "#000000" }, families: [{ id: "a", name: "A", color: "#111111", seed: 5, keywords: [] }], assign: { sol: "a" } });
emit({ before, after: B.resolveModel("Sol").familyId });
"""
    )
    assert result == {"before": None, "after": "a"}


@requires_node
def test_model_identity_and_mark_follow_the_family_once_configured() -> None:
    result = _identity_js(
        f"""
const before = {{ color: B.modelIdentity("Claude Opus 5.5").color, mark: B.modelMarkHtml("Claude Opus 5.5") }};
B.setConfig({json.dumps(RESOLVE_CONFIG)});
emit({{
  before,
  beforeExpected: {{ color: B.modelIdentity("Claude Opus 5.5").color, mark: B.voiceprintSvg(B.nameHash("Claude Opus 5.5")) }},
  after: {{ color: B.modelIdentity("Claude Sonnet").color, label: B.modelIdentity("Claude Sonnet").label, mark: B.modelMarkHtml("Claude Sonnet") === B.voiceprintSvg(11) }},
  user: B.modelMarkHtml("USER") === B.voiceprintSvg(7),
  emptyKeepsOldMark: B.modelMarkHtml("") === B.voiceprintSvg(B.nameHash("Model")),
}});
"""
    )
    assert result["before"]["mark"] == result["beforeExpected"]["mark"]
    assert result["after"] == {"color": "#f59e0b", "label": "Claude Sonnet", "mark": True}
    assert result["user"] is True
    assert result["emptyKeepsOldMark"] is True
