"""One look for every page that asks for the owner password.

The admin login and the OAuth connector sign-in share this shell: the Span Stage
brand panel on the left, a recessed form panel on the right. Callers pass the
right-hand panel as HTML they have already escaped.
"""

from __future__ import annotations

import html

from starlette.responses import HTMLResponse

from app.model_icons import name_hash
from app.settings import ROOT

LOCKUP_PATH = ROOT / "brand" / "svg" / "lockup-horizontal-dark.svg"
FALLBACK_WORDMARK = '<span class="fallback-wordmark"><span>MCP</span> Session Bridge</span>'
# The page carries no script; framing is refused so a sign-in cannot be overlaid.
LOGIN_PAGE_CSP = (
    "default-src 'none'; style-src 'unsafe-inline' https://fonts.googleapis.com; "
    "font-src https://fonts.gstatic.com; img-src data:; base-uri 'none'; frame-ancestors 'none'"
)
ARROW_ICON = (
    '<svg viewBox="0 0 16 16" fill="none" aria-hidden="true"><path d="M3 8h9m-4-4 4 4-4 4" '
    'stroke="currentColor" stroke-width="1.6" stroke-linecap="round" stroke-linejoin="round"/></svg>'
)
LOCK_ICON = (
    '<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.9" '
    'stroke-linecap="round" stroke-linejoin="round" aria-hidden="true">'
    '<rect x="4" y="10" width="16" height="11" rx="2"/>'
    '<path d="M8 10V7a4 4 0 0 1 8 0v3M12 14v3"/></svg>'
)
SHIELD_ICON = (
    '<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.9" '
    'stroke-linecap="round" stroke-linejoin="round" aria-hidden="true">'
    '<path d="M12 22s8-4 8-10V5l-8-3-8 3v7c0 6 8 10 8 10z"/></svg>'
)
WARN_ICON = (
    '<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" '
    'stroke-linecap="round" stroke-linejoin="round" aria-hidden="true">'
    '<path d="M12 9v4m0 4h.01"/>'
    '<path d="M10.3 3.9 1.8 18.2A2 2 0 0 0 3.5 21h17a2 2 0 0 0 1.7-2.8L13.7 3.9a2 2 0 0 0-3.4 0z"/></svg>'
)

# Deterministic 7-bar voiceprint envelopes matching web/bridge-identity.js.
_VOICE_ENVELOPES: tuple[tuple[float, ...], ...] = (
    (0.35, 0.6, 0.85, 1.0, 0.72, 0.5, 0.3),
    (0.25, 0.36, 0.5, 0.64, 0.78, 0.9, 1.0),
    (1.0, 0.9, 0.78, 0.64, 0.5, 0.36, 0.25),
    (0.3, 0.85, 0.45, 1.0, 0.4, 0.8, 0.3),
    (0.95, 0.65, 0.4, 0.28, 0.42, 0.7, 1.0),
    (0.75, 0.35, 0.9, 0.45, 0.85, 0.3, 0.65),
)

_SHOWCASE_MODELS: tuple[tuple[str, str, int], ...] = (
    ("Claude", "#f59e0b", 31),
    ("Codex", "#a78bfa", 27),
    ("GPT", "#10b981", 20),
    ("Gemini", "#38bdf8", 14),
    ("Grok", "#e879f9", 8),
)


def _voiceprint_svg(name: str) -> str:
    h = name_hash(name)
    env = _VOICE_ENVELOPES[h % len(_VOICE_ENVELOPES)]
    accent = (h >> 3) % len(env)
    bars: list[str] = []
    for i, base in enumerate(env):
        n = ((h >> (i * 4)) & 15) / 15
        noise = 1.0 + (n - 0.5) * 0.2
        height = max(4.5, min(21.0, base * noise * 21.0))
        y = 12.0 - height / 2.0
        x = 1.2 + i * 3.2
        opacity = "1" if i == accent else "0.62"
        bars.append(
            f'<rect x="{x:.2f}" y="{y:.2f}" width="2.2" height="{height:.2f}" '
            f'rx="1.1" fill-opacity="{opacity}"/>'
        )
    return '<svg viewBox="0 0 24 24" fill="currentColor" aria-hidden="true">' + "".join(bars) + "</svg>"


def _span_strip_html() -> str:
    segments = [("#6366f1", 18), *((color, share) for _, color, share in _SHOWCASE_MODELS)]
    bar = "".join(
        f'<span style="flex:{share} 1 0;background:{color}"></span>'
        for color, share in segments
    )
    tiles = "".join(
        f'<span class="voice-tile" style="--m:{color}">'
        f'<span class="voice-mark">{_voiceprint_svg(name)}</span>'
        f"<span>{html.escape(name)}</span></span>"
        for name, color, _ in _SHOWCASE_MODELS
    )
    return (
        f'<div class="span-bar" aria-hidden="true">{bar}</div>'
        f'<div class="voice-row" aria-hidden="true">{tiles}</div>'
    )


_SPAN_STRIP_HTML = _span_strip_html()


def brand_lockup_svg() -> str:
    try:
        return LOCKUP_PATH.read_text(encoding="utf-8")
    except OSError:
        return FALLBACK_WORDMARK


def alert_html(message: str | None) -> str:
    if not message:
        return ""
    return (
        '<div class="login-alert" role="alert">'
        f"{WARN_ICON}"
        f"<span>{html.escape(message)}</span>"
        "</div>"
    )


def render_login_page(
    *,
    page_title: str,
    visual_eyebrow: str,
    visual_title: str,
    visual_title_accent: str | None = None,
    visual_copy: str,
    meta_label: str,
    meta_text: str,
    panel_html: str,
    status_code: int = 200,
    headers: dict[str, str] | None = None,
    compact_on_mobile: bool = False,
) -> HTMLResponse:
    # On a phone a task page (connector consent) shows the logo as a header so the form is in view.
    shell_class = "login-shell is-task" if compact_on_mobile else "login-shell"
    title_html = html.escape(visual_title)
    if visual_title_accent:
        title_html += f'<br><span class="pearl-text">{html.escape(visual_title_accent)}</span>'
    body = f"""<!doctype html>
<html lang="en">
<head>
  <meta charset="utf-8">
  <meta name="viewport" content="width=device-width, initial-scale=1">
  <meta name="referrer" content="no-referrer">
  <title>{html.escape(page_title)}</title>
  <link rel="preconnect" href="https://fonts.googleapis.com">
  <link rel="preconnect" href="https://fonts.gstatic.com" crossorigin>
  <link href="https://fonts.googleapis.com/css2?family=Manrope:wght@400;500;600;700;800&family=Geist+Mono:wght@400;500&display=swap" rel="stylesheet">
  <style>{LOGIN_PAGE_STYLE}</style>
</head>
<body>
  <main class="{shell_class}">
    <section class="login-visual" aria-label="MCP Session Bridge">
      <div class="login-deck-lines" aria-hidden="true"></div>
      <div class="visual-top">
        <div class="login-logo">{brand_lockup_svg()}</div>
        <div class="visual-hero">
          <p class="eyebrow">{html.escape(visual_eyebrow)}</p>
          <h1>{title_html}</h1>
          <p class="visual-copy">{html.escape(visual_copy)}</p>
        </div>
      </div>
      <div class="visual-bottom">
        {_SPAN_STRIP_HTML}
        <div class="visual-meta mono"><strong>{html.escape(meta_label)}</strong><span>{html.escape(meta_text)}</span></div>
      </div>
    </section>
    <section class="login-form-panel" aria-labelledby="login-title">
      <div class="login-form-wrap">
{panel_html}
      </div>
    </section>
  </main>
</body>
</html>"""
    return HTMLResponse(
        body,
        status_code=status_code,
        headers={
            "Cache-Control": "no-store",
            "Pragma": "no-cache",
            "X-Frame-Options": "DENY",
            "Content-Security-Policy": LOGIN_PAGE_CSP,
            "X-Content-Type-Options": "nosniff",
            **(headers or {}),
        },
    )


LOGIN_PAGE_STYLE = """
    :root {
      color-scheme: dark;
      --chrome: #0a0c10;
      --stage: #11131a;
      --stage-deep: #0d0f14;
      --text: #e6e8f0;
      --text-2: #b6bccb;
      --muted: #8e93a8;
      --faint: #6d7386;
      --stroke: rgba(255, 255, 255, .085);
      --stroke-soft: rgba(255, 255, 255, .055);
      --stroke-strong: rgba(255, 255, 255, .15);
      --accent: #5457e5;
      --accent-hover: #6467ed;
      --accent-text: #a5a8f6;
      --accent-soft: rgba(99, 102, 241, .14);
      --danger: #fb7185;
      --danger-soft: rgba(251, 113, 133, .12);
      --ok: #34d399;
      --warn: #fbbf24;
    }
    * { box-sizing: border-box; }
    html, body { min-height: 100%; margin: 0; }
    body {
      min-height: 100vh;
      display: grid;
      place-items: center;
      padding: 1.5rem;
      overflow-x: hidden;
      background:
        radial-gradient(48rem 30rem at 14% 0%, rgba(99, 102, 241, .12), transparent 68%),
        var(--chrome);
      color: var(--text);
      font-family: Manrope, ui-sans-serif, system-ui, -apple-system, "Segoe UI", sans-serif;
      -webkit-font-smoothing: antialiased;
    }
    button, input { font: inherit; color: inherit; }
    button:focus-visible, input:focus-visible, a:focus-visible { outline: 2px solid var(--accent-hover); outline-offset: 3px; }
    .login-shell {
      position: relative;
      z-index: 1;
      display: grid;
      grid-template-columns: minmax(0, 1.12fr) minmax(20rem, .88fr);
      width: min(100%, 64rem);
      min-height: min(37rem, calc(100vh - 3rem));
      overflow: hidden;
      border: 1px solid var(--stroke);
      border-radius: 22px;
      background: var(--stage);
      box-shadow: 0 34px 80px -24px rgba(0, 0, 0, .78), inset 0 1px 0 rgba(255, 255, 255, .05);
    }
    .login-visual {
      position: relative;
      display: flex;
      flex-direction: column;
      justify-content: space-between;
      min-width: 0;
      padding: clamp(2.2rem, 4.5vw, 3.25rem) clamp(2.2rem, 4.8vw, 3.4rem) clamp(2rem, 4vw, 2.75rem);
      overflow: hidden;
      border-right: 1px solid var(--stroke-soft);
      background:
        radial-gradient(28rem 20rem at 8% 4%, rgba(108, 92, 242, .11), transparent 72%),
        linear-gradient(180deg, rgba(255, 255, 255, .02), transparent 45%);
    }
    .login-deck-lines {
      position: absolute;
      left: 0;
      right: 0;
      bottom: 0;
      height: 7.5rem;
      pointer-events: none;
      opacity: .42;
      background: repeating-linear-gradient(
        90deg,
        transparent 0,
        transparent 31px,
        rgba(165, 168, 246, .06) 31px,
        rgba(165, 168, 246, .06) 32px
      );
      mask-image: linear-gradient(to top, rgba(0, 0, 0, .9), transparent 100%);
      -webkit-mask-image: linear-gradient(to top, rgba(0, 0, 0, .9), transparent 100%);
    }
    .visual-top { position: relative; z-index: 1; }
    .login-logo { width: min(100%, 16.5rem); margin-bottom: clamp(2.5rem, 6vh, 3.5rem); }
    .login-logo svg { display: block; width: 100%; height: auto; }
    .fallback-wordmark { display: block; color: var(--text); font-size: 1.5rem; font-weight: 700; letter-spacing: -.04em; }
    .fallback-wordmark span { margin-right: .45rem; color: var(--accent-text); font-family: "Geist Mono", ui-monospace, monospace; font-size: .78em; letter-spacing: .12em; }
    .eyebrow { margin: 0 0 .7rem; color: var(--accent-text); font-family: "Geist Mono", ui-monospace, monospace; font-size: .68rem; font-weight: 500; letter-spacing: .16em; text-transform: uppercase; }
    h1, h2 { letter-spacing: -.046em; }
    h1 { max-width: 28rem; margin: 0 0 1.1rem; font-size: clamp(2.15rem, 4.2vw, 2.9rem); font-weight: 800; line-height: 1.04; }
    .pearl-text {
      background: linear-gradient(170deg, #ffffff 0%, #eef0ff 38%, #b7bbf5 72%, #7c7ff0 100%);
      -webkit-background-clip: text;
      background-clip: text;
      color: transparent;
      filter: drop-shadow(0 0 18px rgba(124, 127, 240, .28));
    }
    .visual-copy { max-width: 26rem; margin: 0; color: var(--muted); font-size: .96rem; line-height: 1.65; }
    .visual-bottom { position: relative; z-index: 1; display: grid; gap: .9rem; margin-top: 2.75rem; padding-top: 1.35rem; border-top: 1px solid var(--stroke-soft); }
    .span-bar { display: flex; gap: 3px; height: 4px; width: 100%; }
    .span-bar > span { display: block; height: 100%; border-radius: 2px; }
    .voice-row { display: flex; flex-wrap: wrap; gap: .44rem; }
    .voice-tile {
      display: inline-flex;
      align-items: center;
      gap: .44rem;
      padding: .3rem .56rem .3rem .38rem;
      border-radius: 9px;
      border: 1px solid var(--stroke);
      border-color: color-mix(in oklab, var(--m) 28%, rgba(255, 255, 255, .06));
      background: #12141c;
      background: color-mix(in oklab, var(--m) 8%, #12141c);
      color: var(--text-2);
      font-size: .75rem;
      font-weight: 600;
      line-height: 1;
    }
    .voice-mark { width: 1rem; height: 1rem; flex: 0 0 auto; color: var(--m); }
    .voice-mark svg { display: block; width: 100%; height: 100%; }
    .mono { font-family: "Geist Mono", ui-monospace, SFMono-Regular, Menlo, monospace; font-feature-settings: "ss01"; }
    .visual-meta { display: flex; flex-wrap: wrap; align-items: center; justify-content: space-between; gap: .35rem .75rem; color: var(--faint); font-size: .68rem; letter-spacing: .12em; text-transform: uppercase; }
    .visual-meta strong { color: var(--accent-text); font-weight: 500; }
    .login-form-panel { display: grid; place-items: center; padding: clamp(2rem, 4.5vw, 3rem); background: var(--stage-deep); }
    .login-form-wrap { width: min(100%, 21rem); }
    .form-header { margin-bottom: 1.55rem; }
    .form-header h2 { margin: 0 0 .45rem; font-size: clamp(1.55rem, 2.6vw, 1.8rem); font-weight: 700; line-height: 1.08; letter-spacing: -.04em; }
    .form-header p:last-child { margin: 0; color: var(--muted); font-size: .88rem; line-height: 1.55; }
    .login-alert { display: flex; align-items: flex-start; gap: .6rem; margin: 0 0 1.15rem; padding: .7rem .82rem; border: 1px solid rgba(251, 113, 133, .28); border-radius: 10px; background: var(--danger-soft); color: #fecdd3; font-size: .82rem; line-height: 1.45; }
    .login-alert svg { width: .95rem; height: .95rem; flex: 0 0 auto; margin-top: .14rem; color: var(--danger); }
    .login-form { display: grid; gap: .95rem; }
    .field { display: grid; gap: .42rem; }
    label { color: var(--text-2); font-size: .78rem; font-weight: 600; letter-spacing: .01em; }
    input { width: 100%; min-height: 2.75rem; padding: .68rem .82rem; border: 1px solid var(--stroke); border-radius: 10px; background: rgba(0, 0, 0, .32); font-size: .88rem; transition: border-color .15s ease, box-shadow .15s ease, background .15s ease; }
    input::placeholder { color: var(--faint); }
    input:hover { border-color: rgba(255, 255, 255, .16); }
    input:focus { outline: none; border-color: var(--accent); background: rgba(0, 0, 0, .45); box-shadow: 0 0 0 3px var(--accent-soft); }
    input:-webkit-autofill,
    input:-webkit-autofill:hover,
    input:-webkit-autofill:focus,
    input:-webkit-autofill:active {
      -webkit-text-fill-color: var(--text);
      caret-color: var(--text);
      background-color: #1d1e27 !important;
      -webkit-box-shadow: 0 0 0 1000px #1d1e27 inset;
      box-shadow: 0 0 0 1000px #1d1e27 inset;
      border-color: rgba(165, 168, 246, .36);
      transition: background-color 9999s ease-out 0s;
    }
    input:-moz-autofill {
      -webkit-text-fill-color: var(--text);
      caret-color: var(--text);
      background-color: #1d1e27 !important;
      -webkit-box-shadow: 0 0 0 1000px #1d1e27 inset;
      box-shadow: 0 0 0 1000px #1d1e27 inset;
      border-color: rgba(165, 168, 246, .36);
      transition: background-color 9999s ease-out 0s;
    }
    input:autofill {
      -webkit-text-fill-color: var(--text);
      caret-color: var(--text);
      background-color: #1d1e27 !important;
      -webkit-box-shadow: 0 0 0 1000px #1d1e27 inset;
      box-shadow: 0 0 0 1000px #1d1e27 inset;
      border-color: rgba(165, 168, 246, .36);
      transition: background-color 9999s ease-out 0s;
    }
    input:-webkit-autofill:focus {
      outline: 2px solid var(--accent);
      outline-offset: 2px;
    }
    input:-moz-autofill:focus {
      outline: 2px solid var(--accent);
      outline-offset: 2px;
    }
    input:autofill:focus {
      outline: 2px solid var(--accent);
      outline-offset: 2px;
    }
    .login-submit { display: flex; align-items: center; justify-content: space-between; width: 100%; min-height: 2.9rem; margin-top: .25rem; padding: .7rem .95rem .7rem 1rem; border: 1px solid rgba(165, 168, 246, .24); border-radius: 10px; background: var(--accent); color: #fff; font-size: .88rem; font-weight: 700; text-decoration: none; cursor: pointer; box-shadow: 0 10px 24px -10px rgba(84, 87, 229, .55), inset 0 1px 0 rgba(255, 255, 255, .16); transition: background .15s ease, transform .15s ease, box-shadow .15s ease; }
    .login-submit:hover { background: var(--accent-hover); box-shadow: 0 14px 28px -10px rgba(99, 102, 241, .65), inset 0 1px 0 rgba(255, 255, 255, .2); transform: translateY(-1px); }
    .login-submit:active { transform: translateY(0); }
    .login-submit svg { width: 1rem; height: 1rem; }
    .login-secondary { display: flex; align-items: center; justify-content: center; width: 100%; min-height: 2.65rem; padding: .6rem 1rem; border: 1px solid var(--stroke); border-radius: 10px; background: transparent; color: var(--text-2); font-size: .84rem; font-weight: 600; text-decoration: none; cursor: pointer; transition: border-color .15s ease, background .15s ease, color .15s ease; }
    .login-secondary:hover { border-color: var(--stroke-strong); background: rgba(255, 255, 255, .04); color: var(--text); }
    .login-actions { display: grid; gap: .62rem; }
    .login-footer { display: flex; align-items: center; gap: .5rem; margin: 1.4rem 0 0; color: var(--faint); font-size: .74rem; line-height: 1.45; }
    .login-footer svg { width: .88rem; height: .88rem; flex: 0 0 auto; color: var(--ok); }
    .login-footer.is-warn svg { color: var(--warn); }
    .consent { display: grid; gap: .5rem; margin: 0 0 1.2rem; padding: .85rem .92rem; border: 1px solid var(--stroke); border-radius: 12px; background: rgba(0, 0, 0, .28); }
    .consent-label { color: var(--faint); font-family: "Geist Mono", ui-monospace, monospace; font-size: .64rem; letter-spacing: .14em; text-transform: uppercase; }
    .consent-host { display: flex; flex-wrap: wrap; align-items: center; gap: .45rem .55rem; }
    .consent-host strong { overflow-wrap: anywhere; font-family: "Geist Mono", ui-monospace, SFMono-Regular, Menlo, monospace; font-size: .96rem; font-weight: 500; letter-spacing: -.01em; }
    .consent-badge { display: inline-flex; align-items: center; gap: .32rem; padding: .15rem .5rem; border: 1px solid var(--stroke); border-radius: 999px; color: var(--muted); font-size: .68rem; font-weight: 700; letter-spacing: .02em; white-space: nowrap; }
    .consent-badge::before { content: ""; width: .35rem; height: .35rem; border-radius: 2px; background: currentColor; }
    .consent-badge[data-tone="new"] { color: var(--warn); border-color: rgba(251, 191, 36, .3); background: rgba(251, 191, 36, .1); }
    .consent-badge[data-tone="known"] { color: var(--ok); border-color: rgba(52, 211, 153, .28); background: rgba(52, 211, 153, .1); }
    .consent-badge[data-tone="local"] { color: var(--accent-text); border-color: rgba(165, 168, 246, .3); background: var(--accent-soft); }
    .consent-name { margin: 0; color: var(--muted); font-size: .78rem; line-height: 1.48; overflow-wrap: anywhere; }
    .login-note { margin: 0 0 1.25rem; color: var(--muted); font-size: .85rem; line-height: 1.58; }
    .login-note strong { color: var(--text); font-weight: 600; }
    @media (max-width: 760px) {
      body { padding: .8rem; }
      .login-shell { grid-template-columns: 1fr; min-height: auto; border-radius: 18px; }
      .login-visual { padding: 1.65rem 1.5rem 1.5rem; border-right: 0; border-bottom: 1px solid var(--stroke-soft); }
      .login-logo { width: min(100%, 13rem); margin-bottom: 1.65rem; }
      h1 { font-size: clamp(1.9rem, 9vw, 2.4rem); margin-bottom: .75rem; }
      .visual-copy { font-size: .88rem; }
      .visual-bottom { margin-top: 1.6rem; padding-top: 1rem; }
      .login-form-panel { padding: 1.65rem 1.5rem 1.8rem; }
    }
    @media (max-width: 760px) {
      .login-shell.is-task .login-visual { padding: 1.15rem 1.5rem; }
      .login-shell.is-task .login-logo { width: min(100%, 11.5rem); margin-bottom: 0; }
      .login-shell.is-task .visual-hero,
      .login-shell.is-task .visual-bottom,
      .login-shell.is-task .login-deck-lines { display: none; }
    }
    @media (max-width: 390px) {
      .login-visual, .login-form-panel { padding: 1.35rem 1.25rem; }
      .login-shell.is-task .login-visual { padding: 1rem 1.25rem; }
    }
    @media (prefers-reduced-motion: reduce) {
      .login-submit, .login-secondary, input { transition: none; }
      .login-submit:hover { transform: none; }
    }
"""
