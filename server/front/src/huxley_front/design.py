"""The look the front's own pages share with the app and the site.

Same tokens as `clients/pwa/src/styles/index.css` and `web/app/global.css`:
the coral field with its radial light, grain and vignette, cream ink,
Instrument Serif for titles and numbers, Inter Tight for text, small
uppercase labels, pill buttons. No script here: the People page runs
none, and the join page adds its own two lines.
"""

from __future__ import annotations

from html import escape

# The app's own families and weights (clients/pwa/index.html).
FONT_CSS = (
    "https://fonts.googleapis.com/css2?family=Instrument+Serif:ital@0;1"
    "&family=Inter+Tight:wght@300;400;500;600&family=JetBrains+Mono:wght@400;500&display=swap"
)
# What a CSP needs to let those fonts in.
FONT_CSP = (
    "style-src 'unsafe-inline' https://fonts.googleapis.com; font-src https://fonts.gstatic.com"
)
# The status bar on iOS, as the app's.
THEME_COLOR = "#E94B2C"

CSS = """
:root {
  color-scheme: dark;
  --hux-bg: oklch(0.67 0.18 29);
  --hux-fg: oklch(0.985 0.005 50);
  --hux-fg-dim: color-mix(in oklab, var(--hux-fg) 68%, transparent);
  --hux-fg-line: color-mix(in oklab, var(--hux-fg) 24%, transparent);
  --hux-fg-faint: color-mix(in oklab, var(--hux-fg) 10%, transparent);
  --hux-deep: color-mix(in oklab, var(--hux-bg) 82%, black);
  --hux-serif: "Instrument Serif", Georgia, serif;
  --hux-sans: "Inter Tight", system-ui, -apple-system, sans-serif;
  --hux-mono: "JetBrains Mono", "SF Mono", monospace;
  --hux-radial: radial-gradient(ellipse at 50% 30%,
    color-mix(in oklab, var(--hux-fg) 5%, var(--hux-bg)) 0%, var(--hux-bg) 55%,
    color-mix(in oklab, var(--hux-bg) 88%, black) 100%);
}
@view-transition { navigation: auto; }
::view-transition-old(root), ::view-transition-new(root) { animation-duration: 220ms; }
* { box-sizing: border-box; }
html { min-height: calc(100% + env(safe-area-inset-top)); background: var(--hux-radial);
  background-attachment: fixed; -webkit-text-size-adjust: 100%; }
body { margin: 0; min-height: 100dvh; color: var(--hux-fg); font-family: var(--hux-sans);
  font-size: 15px; line-height: 1.5; -webkit-font-smoothing: antialiased;
  -webkit-tap-highlight-color: transparent; }
body::before { content: ""; position: fixed; inset: 0; pointer-events: none; opacity: .06;
  mix-blend-mode: overlay; z-index: 0;
  background-image: url("data:image/svg+xml;utf8,<svg xmlns='http://www.w3.org/2000/svg' width='160' height='160'><filter id='n'><feTurbulence type='fractalNoise' baseFrequency='0.9' numOctaves='2' stitchTiles='stitch'/><feColorMatrix values='0 0 0 0 1  0 0 0 0 1  0 0 0 0 1  0 0 0 0.55 0'/></filter><rect width='100%25' height='100%25' filter='url(%23n)'/></svg>"); }
body::after { content: ""; position: fixed; inset: 0; pointer-events: none; z-index: 0;
  background:
    radial-gradient(ellipse at 50% 110%, color-mix(in oklab, var(--hux-fg) 12%, transparent) 0%, transparent 45%),
    radial-gradient(ellipse at 50% 50%, transparent 60%, color-mix(in oklab, black 35%, transparent) 100%); }
main { position: relative; z-index: 1; width: 100%; max-width: 440px; margin: 0 auto;
  padding: max(28px, env(safe-area-inset-top)) max(24px, env(safe-area-inset-right))
    max(40px, env(safe-area-inset-bottom)) max(24px, env(safe-area-inset-left));
  display: flex; flex-direction: column; gap: 18px;
  animation: hux-fade-up 600ms cubic-bezier(.22, .9, .27, 1); }
main.center { min-height: 100dvh; justify-content: center; }
@keyframes hux-fade-up { from { opacity: 0; transform: translateY(10px); } }
@media (prefers-reduced-motion: reduce) { main, .ring { animation: none !important; } }

.wordmark { font-family: var(--hux-serif); font-style: italic; font-size: 30px;
  letter-spacing: -.015em; line-height: 1; }
.top { display: flex; align-items: center; justify-content: space-between; gap: 12px; }
.title { font-family: var(--hux-serif); font-weight: 400; font-size: clamp(34px, 9vw, 52px);
  line-height: 1.05; letter-spacing: -.01em; margin: 0; text-wrap: balance; }
.lede { font-family: var(--hux-serif); font-style: italic; font-size: 22px; line-height: 1.3;
  margin: 0; text-wrap: balance; }
p { margin: 0; }
.dim { color: var(--hux-fg-dim); }
.small { font-size: 13px; }
.eyebrow { font-size: 11px; letter-spacing: .14em; text-transform: uppercase;
  color: var(--hux-fg-dim); font-weight: 500; }
h2.eyebrow { margin: 10px 0 -6px; }
a { color: var(--hux-fg); text-underline-offset: 3px; text-decoration-color: var(--hux-fg-line); }

.ring { width: 64px; height: 64px; border-radius: 50%; border: 2.5px solid var(--hux-fg);
  box-shadow: 0 0 28px color-mix(in oklab, var(--hux-fg) 30%, transparent),
    inset 0 0 18px color-mix(in oklab, var(--hux-fg) 18%, transparent);
  animation: hux-breathe 4.8s ease-in-out infinite; }
@keyframes hux-breathe { 50% { transform: scale(1.07); opacity: .85; } }

.btn { -webkit-appearance: none; appearance: none; display: inline-flex; align-items: center;
  justify-content: center; gap: 8px; align-self: flex-start; background: var(--hux-fg);
  color: var(--hux-bg); border: 1px solid var(--hux-fg); border-radius: 999px;
  padding: 12px 26px; font: 600 13px/1 var(--hux-sans); letter-spacing: .08em;
  text-transform: uppercase; text-decoration: none; cursor: pointer;
  transition: transform 160ms ease, background 200ms ease, opacity 200ms ease; }
.btn:active { transform: scale(.97); }
.btn:disabled { opacity: .5; cursor: default; }
.btn.ghost { background: transparent; color: var(--hux-fg); border-color: var(--hux-fg-line);
  font-weight: 500; }
.btn.ghost:active { background: var(--hux-fg-faint); }
.btn.wide { align-self: stretch; padding: 15px 26px; }
.btn.danger { background: transparent; color: var(--hux-fg); border-color: var(--hux-fg); }

label { display: block; }
.field { display: flex; flex-direction: column; gap: 8px; }
input, textarea { width: 100%; min-width: 0; background: var(--hux-fg-faint); color: var(--hux-fg);
  border: 1px solid var(--hux-fg-line); border-radius: 12px; padding: 12px 14px;
  font-family: var(--hux-sans); font-size: 16px; line-height: 1.35; outline: none;
  transition: border-color 160ms ease, background 160ms ease; }
input::placeholder, textarea::placeholder { color: var(--hux-fg-dim); }
input:focus, textarea:focus { border-color: var(--hux-fg); background: color-mix(in oklab, var(--hux-fg) 14%, transparent); }
textarea { resize: vertical; -webkit-user-select: text; user-select: text; }
.money { position: relative; }
.money input { padding-left: 28px; font-variant-numeric: tabular-nums; }
.money::before { content: "$"; position: absolute; left: 14px; top: 50%; translate: 0 -50%;
  color: var(--hux-fg-dim); pointer-events: none; }

.card { border: 1px solid var(--hux-fg-line); background: var(--hux-fg-faint); border-radius: 18px;
  padding: 16px; display: flex; flex-direction: column; gap: 12px; }
.tip { border: 1px solid var(--hux-fg-line); background: var(--hux-fg-faint); border-radius: 12px;
  padding: 10px 12px; font-size: 13px; }
.error { border: 1px solid var(--hux-fg); background: color-mix(in oklab, black 18%, transparent);
  border-radius: 12px; padding: 10px 12px; font-size: 14px; }
.chip { display: inline-flex; align-items: center; gap: 8px; white-space: nowrap;
  border: 1px solid var(--hux-fg-line); border-radius: 999px; padding: 7px 14px 7px 12px;
  font-size: 12px; letter-spacing: .04em; color: var(--hux-fg); text-decoration: none; }
:focus-visible { outline: 2px solid var(--hux-fg); outline-offset: 3px; }
input:focus-visible, textarea:focus-visible { outline: none; }
.btn:hover:not(:disabled), .chip:hover { border-color: var(--hux-fg); }
.btn.ghost:hover:not(:disabled), .chip:hover { background: var(--hux-fg-faint); }
.dot { width: 7px; height: 7px; border-radius: 50%; background: var(--hux-fg);
  box-shadow: 0 0 10px var(--hux-fg); flex: 0 0 auto; }
.dot.hollow { background: transparent; border: 1px solid var(--hux-fg); box-shadow: none; }
.dot.off { background: var(--hux-fg-dim); box-shadow: none; }
"""


def page(
    title: str,
    body: str,
    *,
    head: str = "",
    css: str = "",
    main_class: str = "",
) -> str:
    """A whole page in the house style. `body` is trusted HTML (escape
    anything a person typed before it gets here)."""
    klass = f' class="{main_class}"' if main_class else ""
    return (
        "<!doctype html><html lang=en><head><meta charset=utf-8>"
        '<meta name=viewport content="width=device-width,initial-scale=1,viewport-fit=cover">'
        '<meta name=robots content="noindex">'
        f'<meta name=theme-color content="{THEME_COLOR}">'
        '<link rel=preconnect href="https://fonts.googleapis.com">'
        '<link rel=preconnect href="https://fonts.gstatic.com" crossorigin>'
        f'<link rel=stylesheet href="{FONT_CSS}">'
        f"<title>{escape(title)}</title>{head}<style>{CSS}{css}</style></head>"
        f"<body><main{klass}>{body}</main></body></html>"
    )
