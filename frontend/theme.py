"""ResearchIQ design tokens and CSS (dark research terminal).

All Streamlit-specific selectors (data-testid, st-key-* classes) live in this
file so a Streamlit upgrade only ever needs fixes here. The CSS is static and
authored by us; it is minified because Streamlit's markdown parser mishandles
blank lines. Avoid chained pseudo-classes such as `a:hover:active` in it: the
markdown layer reads `:word:` as an emoji shortcode (a test guards this).
"""

from __future__ import annotations

from string import Template

from frontend.globe import globe_data_uri

TOKENS = {
    "bg": "#0A0F1A",
    "surface": "#0F1623",
    "raised": "#141C2B",
    "border": "#1E2A3D",
    "border_strong": "#2A3A54",
    "border_hover": "#3A4F70",
    "text": "#E6EDF7",
    "body": "#D5DEEB",
    "text2": "#9AA8BD",
    "muted": "#7C8BA3",
    "accent": "#22D3EE",
    "accent_hover": "#67E8F9",
    "accent_press": "#06B6D4",
    "on_accent": "#04202A",
    "warn": "#F5A524",
    "err": "#F87171",
}

_FONTS = (
    "@import url('https://fonts.googleapis.com/css2?family=Inter:wght@400;500;600;700"
    "&family=JetBrains+Mono:wght@500&display=swap');"
)

_CSS = Template(r"""
:root{--bg:$bg;--surface:$surface;--raised:$raised;--border:$border;--border-strong:$border_strong;--border-hover:$border_hover;--text:$text;--body:$body;--text2:$text2;--muted:$muted;--accent:$accent;--accent-hover:$accent_hover;--accent-press:$accent_press;--on-accent:$on_accent;--warn:$warn;--err:$err;--accent-tint:rgba(34,211,238,.10);--accent-line:rgba(34,211,238,.35);--sans:Inter,system-ui,'Segoe UI',Roboto,'Helvetica Neue',Arial,sans-serif;--mono:'JetBrains Mono',ui-monospace,'Cascadia Code',Consolas,monospace}
html,body,.stApp{background:var(--bg)!important;color:var(--text)}
[data-testid="stAppViewContainer"],[data-testid="stMain"]{background:transparent!important}
.stApp,.stApp p,.stApp li,.stApp label,.stApp input,.stApp button,.stApp summary,.stApp dt,.stApp dd,[data-testid="stMarkdownContainer"]{font-family:var(--sans)}
header[data-testid="stHeader"]{background:transparent;height:0;min-height:0}
[data-testid="stToolbar"],[data-testid="stDecoration"],[data-testid="stStatusWidget"],[data-testid="stHeaderActionElements"],footer,#MainMenu{display:none!important}
[data-testid="stMainBlockContainer"],.block-container{max-width:1200px;padding:0 64px 72px!important;position:relative;z-index:1}
[data-testid="stElementContainer"]:has(style),[data-testid="stElementContainer"]:has(.riq-globe){position:absolute;height:0;width:0;margin:0}
:focus-visible{outline:2px solid var(--accent);outline-offset:2px}
.riq-top{display:flex;justify-content:space-between;align-items:center;height:64px}
.riq-wm{font:600 19px/1 var(--sans);letter-spacing:-.01em;color:var(--text)}
.riq-wm b{color:var(--accent);font-weight:600}
.riq-demo{font:500 11.5px/1 var(--mono);letter-spacing:.08em;text-transform:uppercase;color:var(--text2);border:1px solid var(--border);border-radius:999px;padding:6px 11px}
.riq-eyebrow{font:500 12px/16px var(--mono);letter-spacing:.08em;text-transform:uppercase;color:var(--accent);margin:0}
.stApp h1.riq-hero-h1{font:700 56px/60px var(--sans);letter-spacing:-.02em;color:var(--text);margin:20px 0 0;padding:0}
.stApp p.riq-hero-p{font:400 17px/1.6 var(--sans);color:var(--text2);max-width:560px;margin:24px 0 0}
.stApp h1.riq-h1{font:700 40px/46px var(--sans);letter-spacing:-.02em;color:var(--text);margin:14px 0 0;padding:0;text-wrap:balance}
.st-key-riq-hero{max-width:720px;padding-top:56px}
.riq-trust{display:flex;flex-wrap:wrap;font:400 12px/1.9 var(--mono);letter-spacing:.02em;color:var(--muted);margin-top:40px}
.riq-trust span+span::before{content:"│";margin:0 12px;color:var(--border-strong)}
[class*="st-key-riq-search"] [data-testid="stForm"]{border:0;padding:0;background:transparent}
[class*="st-key-riq-search"] [data-testid="stHorizontalBlock"]{gap:12px;align-items:stretch}
[class*="st-key-riq-search"] [data-baseweb="input"],[class*="st-key-riq-search"] [data-baseweb="base-input"]{background:var(--surface)!important;border-radius:10px}
[class*="st-key-riq-search"] [data-baseweb="input"]{border:1px solid var(--border-strong);transition:border-color .12s,box-shadow .12s}
[class*="st-key-riq-search"] [data-baseweb="input"]:hover{border-color:var(--border-hover)}
[class*="st-key-riq-search"] [data-baseweb="input"]:focus-within{border-color:var(--accent);box-shadow:0 0 0 3px var(--accent-line)}
[class*="st-key-riq-search"] input{color:var(--text);font:400 16px var(--sans);padding:0 20px}
[class*="st-key-riq-search"] input::placeholder{color:var(--muted);opacity:1}
[data-testid="InputInstructions"]{display:none}
[class*="st-key-riq-search"] [data-testid="stFormSubmitButton"] button{width:100%;background:var(--accent);color:var(--on-accent);border:0;border-radius:10px;transition:background .12s}
[class*="st-key-riq-search"] [data-testid="stFormSubmitButton"] button p{color:inherit;font:600 15px var(--sans)}
[class*="st-key-riq-search"] [data-testid="stFormSubmitButton"] button:hover{background:var(--accent-hover);color:var(--on-accent)}
[class*="st-key-riq-search"] [data-testid="stFormSubmitButton"] button:active{background:var(--accent-press);color:var(--on-accent)}
.st-key-riq-search-hero{margin-top:32px}
.st-key-riq-search-hero [data-baseweb="input"],.st-key-riq-search-hero input,.st-key-riq-search-hero [data-testid="stFormSubmitButton"] button{height:56px;min-height:56px}
.st-key-riq-search-compact [data-baseweb="input"],.st-key-riq-search-compact input,.st-key-riq-search-compact [data-testid="stFormSubmitButton"] button{height:44px;min-height:44px}
.st-key-riq-pills{margin-top:20px}
.st-key-riq-pills [data-testid^="stBaseButton-pills"]{background:transparent;color:var(--text2);border:1px solid var(--border-strong);border-radius:999px;min-height:44px;padding:0 16px;transition:border-color .12s,color .12s,background .12s}
.st-key-riq-pills [data-testid^="stBaseButton-pills"] p{font:400 13.5px var(--sans);color:inherit}
.st-key-riq-pills [data-testid^="stBaseButton-pills"]:hover{border-color:var(--accent);color:var(--accent);background:var(--accent-tint)}
.riq-notice{border:1px solid var(--border);border-left:3px solid var(--err);background:rgba(248,113,113,.08);border-radius:10px;padding:14px 16px;margin-top:16px}
.riq-notice-warn{border-left-color:var(--warn);background:rgba(245,165,36,.08)}
.riq-notice-info{border-left-color:var(--accent);background:var(--accent-tint)}
.riq-notice-msg{font:500 14.5px/1.5 var(--sans);color:var(--text)}
.riq-notice-hint{font:400 13.5px/1.5 var(--sans);color:var(--text2);margin-top:4px}
[data-testid="stSpinner"]{margin-top:16px;color:var(--text2)}
[data-testid="stSpinner"] p{color:var(--text2);font:400 14px var(--sans)}
.st-key-riq-download{display:flex;justify-content:flex-end}
[data-testid="stDownloadButton"] button{background:transparent;color:var(--accent);border:1px solid var(--accent-line);border-radius:10px;min-height:44px;padding:0 16px;transition:background .12s}
[data-testid="stDownloadButton"] button p{color:inherit;font:500 13.5px var(--sans)}
[data-testid="stDownloadButton"] button:hover{background:var(--accent-tint);border-color:var(--accent);color:var(--accent)}
.st-key-riq-report{margin-top:28px}
.st-key-riq-report [data-testid="stMarkdownContainer"] p,.st-key-riq-report [data-testid="stMarkdownContainer"] li{font:400 16.5px/1.75 var(--sans);color:var(--body)}
.st-key-riq-report [data-testid="stMarkdownContainer"] p,.st-key-riq-report [data-testid="stMarkdownContainer"] ul,.st-key-riq-report [data-testid="stMarkdownContainer"] ol{max-width:70ch}
.st-key-riq-report [data-testid="stMarkdownContainer"] li{margin-bottom:8px}
.st-key-riq-report [data-testid="stMarkdownContainer"] li::marker{color:var(--accent)}
.st-key-riq-report [data-testid="stMarkdownContainer"] strong{color:var(--text);font-weight:600}
.st-key-riq-report [data-testid="stMarkdownContainer"] h3,.st-key-riq-report [data-testid="stMarkdownContainer"] h4{font:600 17px/26px var(--sans);color:var(--text);margin:24px 0 8px;padding:0}
.st-key-riq-report [data-testid="stMarkdownContainer"] a{color:var(--accent);text-decoration:none}
.st-key-riq-report [data-testid="stMarkdownContainer"] code{font-family:var(--mono);font-size:.88em;background:var(--raised);border-radius:6px;padding:2px 6px;color:var(--text)}
.st-key-riq-report [data-testid="stMarkdownContainer"] blockquote{border-left:3px solid var(--border-strong);margin:12px 0;padding:2px 16px;color:var(--text2)}
.st-key-riq-report [data-testid="stMarkdownContainer"] table{border-collapse:collapse;display:block;overflow-x:auto}
.st-key-riq-report [data-testid="stMarkdownContainer"] th,.st-key-riq-report [data-testid="stMarkdownContainer"] td{border:1px solid var(--border);padding:8px 12px;font:400 14.5px/1.5 var(--sans)}
.st-key-riq-report [data-testid="stMarkdownContainer"] a[href^="#source-"]{display:inline-block;font:500 11.5px/18px var(--mono);color:var(--accent);background:var(--accent-tint);border:1px solid var(--accent-line);border-radius:6px;padding:0 6px;margin:0 2px;vertical-align:1px}
.st-key-riq-report [data-testid="stMarkdownContainer"] a[href^="#source-"]:hover{background:rgba(34,211,238,.2)}
.st-key-riq-summary{background:var(--surface);border:1px solid var(--border);border-left:3px solid var(--accent);border-radius:10px;padding:20px 24px}
.st-key-riq-summary [data-testid="stMarkdownContainer"] p{font-size:17.5px;line-height:1.7}
.stApp h2.riq-h2{display:flex;align-items:baseline;gap:12px;font:600 22px/30px var(--sans);color:var(--text);margin:34px 0 12px;padding:20px 0 0;border-top:1px solid var(--border)}
.riq-h2 span{font:500 13px/1 var(--mono);color:var(--accent)}
.riq-rail-head{display:flex;justify-content:space-between;align-items:baseline;margin:28px 0 14px}
.riq-rail-count{font:500 12px var(--mono);color:var(--muted)}
.riq-src{display:flex;gap:12px;background:var(--surface);border:1px solid var(--border);border-radius:10px;padding:14px 16px;margin:0 0 10px;scroll-margin-top:24px;transition:border-color .12s,background .12s}
.riq-src:hover{border-color:var(--border-strong);background:var(--raised)}
.riq-src:target{border-color:var(--accent)}
.riq-badge{flex:none;align-self:flex-start;font:500 11.5px/18px var(--mono);color:var(--accent);background:var(--accent-tint);border:1px solid var(--accent-line);border-radius:6px;padding:0 6px}
.riq-src-main{flex:1;min-width:0}
.riq-src-title{font:500 14.5px/1.4 var(--sans);color:var(--text);display:-webkit-box;-webkit-line-clamp:2;-webkit-box-orient:vertical;overflow:hidden;overflow-wrap:anywhere}
.riq-src-meta{display:flex;flex-wrap:wrap;gap:4px 10px;margin-top:5px;font:400 12px/1.4 var(--mono);color:var(--muted);overflow-wrap:anywhere}
.riq-ok{color:var(--accent)}
.stApp a.riq-open{align-self:center;white-space:nowrap;font:500 12.5px var(--sans);color:var(--accent);text-decoration:none;padding:10px 0}
.stApp a.riq-open:hover{color:var(--accent-hover)}
.riq-group{font:500 11.5px var(--mono);letter-spacing:.08em;text-transform:uppercase;color:var(--muted);margin:20px 0 10px}
.riq-fail{display:flex;align-items:center;gap:10px;padding:4px 2px;font:400 13px var(--sans);color:var(--text2)}
.riq-dot{width:8px;height:8px;border-radius:50%;background:var(--warn);flex:none}
.riq-fail-name{font:400 12.5px var(--mono);overflow-wrap:anywhere}
.riq-fail-tag{margin-left:auto;color:var(--warn);font-size:12px}
[data-testid="stExpander"]{border:1px solid var(--border);border-radius:10px;background:var(--surface);margin-top:12px}
[data-testid="stExpander"] details{border:0}
[data-testid="stExpander"] summary{min-height:48px;color:var(--text2)}
[data-testid="stExpander"] summary p{font:500 14px var(--sans);color:var(--text2)}
[data-testid="stExpander"] summary:hover p{color:var(--text)}
.riq-run{display:grid;grid-template-columns:auto 1fr;gap:6px 16px;margin:0;font:400 12.5px/1.6 var(--mono)}
.riq-run dt{color:var(--muted)}
.riq-run dd{margin:0;color:var(--text2);overflow-wrap:anywhere}
.riq-foot{font:400 12.5px/1.6 var(--sans);color:var(--muted);margin-top:36px;max-width:70ch}
@media (max-width:640px){
[data-testid="stMainBlockContainer"],.block-container{padding:0 20px 56px!important}
.st-key-riq-hero{padding-top:36px}
.stApp h1.riq-hero-h1{font-size:34px;line-height:40px}
.stApp p.riq-hero-p{font-size:16px;margin-top:16px}
.st-key-riq-search-hero{margin-top:24px}
.riq-trust{margin-top:28px}
.stApp h1.riq-h1{font-size:28px;line-height:34px}
.st-key-riq-download{justify-content:flex-start}
.st-key-riq-report{margin-top:20px}
.st-key-riq-summary{padding:16px 18px}
.stApp h2.riq-h2{font-size:20px;line-height:28px}
.riq-rail-head{margin-top:20px}
}
""")

_GLOBE = Template(r"""
.riq-globe{position:fixed;right:-110px;top:70px;width:760px;height:760px;background:url("$uri") center/contain no-repeat;pointer-events:none;z-index:-1}
@media (max-width:1100px){.riq-globe{right:-240px;opacity:.8}}
@media (max-width:640px){.riq-globe{right:auto;left:-90px;top:auto;bottom:-130px;width:560px;height:560px;opacity:.7}}
""")


def _minify(css: str) -> str:
    return "".join(line.strip() for line in css.splitlines() if line.strip())


def build_css() -> str:
    """The full static stylesheet (fonts first, as `@import` requires)."""
    return _FONTS + _minify(_CSS.substitute(TOKENS))


def globe_css() -> str:
    """Landing-only rule that places the abstract globe behind the content."""
    return _minify(_GLOBE.substitute(uri=globe_data_uri()))
