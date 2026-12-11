"""Visual identity: three animated 'worlds' (blueprint landing, signal-board while working, calm light results),
the owner's portrait, rotating motivational lines (English), animated pipeline diagram and stage transitions.

Pure CSS/SVG - no JavaScript, no server cost. Everything honours prefers-reduced-motion.
Stages: "landing" (nothing generated yet), "working" (a generation is running), "results".
"""
from __future__ import annotations

import base64
import functools
import os

ASSETS = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "assets")

QUOTES = [
    "Small sessions beat long nights.",
    "Understand it once, recall it twice.",
    "Every question you solve now is one less surprise on exam day.",
    "Slow is smooth. Smooth is fast.",
    "Your future robots are built on today's homework.",
    "You don't need more time. You need a clearer plan.",
    "Mistakes found today can't cost you marks tomorrow.",
    "Consistency is the cheat code nobody can ban.",
]


@functools.lru_cache(maxsize=None)
def img(name: str) -> str:
    """Return a data: URI for an asset ('' if the file is missing, so the site still renders)."""
    p = os.path.join(ASSETS, name)
    if not os.path.exists(p):
        return ""
    with open(p, "rb") as f:
        return "data:image/jpeg;base64," + base64.b64encode(f.read()).decode()


# --------------------------------------------------------------------------- shared CSS
BASE = """
@import url('https://fonts.googleapis.com/css2?family=Sora:wght@500;700;800&family=IBM+Plex+Sans+Arabic:wght@400;600&display=swap');
:root{--ink:#0a1530;--cobalt:#1c3c8f;--trace:#53d8ec;--amber:#ffb340;--chalk:#e8f0ff;--paper:#eef3fb}
.stApp{background:var(--ink)}
header[data-testid=stHeader]{background:transparent}
[data-testid=stAppViewContainer],[data-testid=stSidebar],[data-testid=stHeader],[data-testid=stBottom]{position:relative;z-index:2}
.stApp::before,.stApp::after{content:"";position:fixed;inset:0;pointer-events:none;z-index:0}
[data-testid=stSidebar]{background:rgba(247,250,255,.93)!important;backdrop-filter:blur(14px)}
[data-testid=stAppViewContainer]{background:transparent!important}
[data-testid=stSidebar]{color-scheme:light}
[data-testid=stSidebar] [data-testid=stWidgetLabel] *,[data-testid=stSidebar] [data-testid=stCaptionContainer],
[data-testid=stSidebar] [data-testid=stCaptionContainer] *{color:var(--ink)!important}
.stMain h1,.stMain h2,.stMain h3,.sb-display{font-family:'Sora',system-ui,sans-serif!important;letter-spacing:-.02em}
[data-testid=stMainBlockContainer]{padding-top:2rem;max-width:1180px}
.sb-ar,.sb-rtl{font-family:'IBM Plex Sans Arabic','Noto Naskh Arabic',sans-serif}
@keyframes sb-in{from{opacity:0;transform:translateY(16px);filter:blur(7px)}to{opacity:1;transform:none;filter:none}}
@keyframes sb-tab{from{opacity:0;transform:translateX(10px)}to{opacity:1;transform:none}}
[data-baseweb=tab-panel]{animation:sb-tab .35s ease-out}
@media (prefers-reduced-motion:reduce){*,*::before,*::after{animation:none!important;transition:none!important}}
"""

DARK_TEXT = """
.stMain h1,.stMain h2,.stMain h3,.stMain h4,.stMain p,.stMain li,.stMain label,.stMain [data-testid=stMarkdownContainer],
.stMain [data-testid=stCaptionContainer],.stMain strong{color:var(--chalk)!important}
.stMain a{color:var(--trace)!important}
header[data-testid=stHeader] *{color:var(--chalk)!important}
.stMain [data-testid=stAlert]{background:rgba(255,255,255,.08)!important}
.stMain [data-testid=stExpander] details{background:rgba(255,255,255,.06)!important;border-color:rgba(255,255,255,.2)!important}
.stMain [data-testid=stExpander] summary,.stMain [data-testid=stExpander] summary *{background:transparent!important;color:var(--chalk)!important}
.stMain [data-testid=stForm]{border-color:rgba(255,255,255,.18)!important}
"""

LANDING_BG = """
.stApp::before{background:
  radial-gradient(900px 520px at 82% 8%,rgba(255,179,64,.22),transparent 60%),
  radial-gradient(1100px 700px at 8% 90%,rgba(28,60,143,.75),transparent 62%),
  linear-gradient(rgba(83,216,236,.07) 1px,transparent 1px) 0 0/56px 56px,
  linear-gradient(90deg,rgba(83,216,236,.07) 1px,transparent 1px) 0 0/56px 56px,
  linear-gradient(160deg,#0a1530,#0c2250 55%,#0a1530);
  animation:sb-grid 40s linear infinite}
@keyframes sb-grid{to{background-position:0 0,0 0,56px 56px,56px 56px,0 0}}
.stApp::after{opacity:.26;background:
  url("data:image/svg+xml,%3Csvg xmlns='http://www.w3.org/2000/svg' width='800' height='160' viewBox='0 0 800 160'%3E%3Cpath d='M0 80 Q100 10 200 80 T400 80 T600 80 T800 80' fill='none' stroke='%2353d8ec' stroke-width='2'/%3E%3C/svg%3E") 0 78%/800px 160px repeat-x,
  url("data:image/svg+xml,%3Csvg xmlns='http://www.w3.org/2000/svg' width='600' height='160' viewBox='0 0 600 160'%3E%3Cpath d='M0 80 Q75 30 150 80 T300 80 T450 80 T600 80' fill='none' stroke='%23ffb340' stroke-width='1.5'/%3E%3C/svg%3E") 0 86%/600px 160px repeat-x;
  animation:sb-wave 26s linear infinite}
@keyframes sb-wave{to{background-position:800px 78%,-600px 86%}}
"""

WORKING_BG = """
.stApp::before{background:
  radial-gradient(circle at 50% 120%,rgba(83,216,236,.28),transparent 55%),
  radial-gradient(rgba(130,150,255,.35) 1.4px,transparent 1.6px) 0 0/34px 34px,
  linear-gradient(200deg,#130a36,#0b2a4e 60%,#071a33);
  animation:sb-dots 14s linear infinite}
@keyframes sb-dots{to{background-position:0 0,34px 34px,0 0}}
.stApp::after{background:linear-gradient(180deg,transparent 0,rgba(83,216,236,.0) 42%,rgba(83,216,236,.22) 50%,rgba(83,216,236,0) 58%,transparent 100%);
  background-size:100% 220%;animation:sb-scan 4.5s ease-in-out infinite}
@keyframes sb-scan{0%{background-position:0 100%}100%{background-position:0 -20%}}
"""

RESULTS_BG = """
.stApp{background:var(--paper)}
.stApp::after{display:none}
.stApp::before{background:
  radial-gradient(700px 480px at 12% 0%,rgba(83,216,236,.28),transparent 60%),
  radial-gradient(800px 560px at 100% 30%,rgba(255,179,64,.20),transparent 60%),
  radial-gradient(900px 600px at 40% 110%,rgba(28,60,143,.14),transparent 60%);
  animation:sb-drift 30s ease-in-out infinite alternate}
@keyframes sb-drift{to{transform:translate3d(-2%,2%,0) scale(1.06)}}
[data-testid=stMainBlockContainer]{background:rgba(255,255,255,.80);backdrop-filter:blur(10px);border-radius:20px;
  margin-top:1rem;padding:2rem 2.2rem;box-shadow:0 1px 0 rgba(10,21,48,.06),0 24px 60px -30px rgba(10,21,48,.35)}
.sb-wipe{position:fixed;top:0;bottom:0;left:-40%;width:35%;z-index:50;pointer-events:none;
  background:linear-gradient(100deg,transparent,rgba(83,216,236,.45),rgba(255,179,64,.35),transparent);
  transform:skewX(-14deg);animation:sb-wipe 1.15s ease-in forwards}
@keyframes sb-wipe{to{left:130%}}
"""

COMPONENT_CSS = """
.sb-hero{display:grid;grid-template-columns:1.25fr .75fr;gap:2.4rem;align-items:center;margin:.5rem 0 1.4rem}
.sb-hero h1{font-size:clamp(2.1rem,4.6vw,3.7rem)!important;line-height:1.02;margin:0 0 .9rem!important}
.sb-hero .sub{font-size:1.1rem;max-width:34rem;opacity:.86;margin-bottom:1.2rem}
.sb-quote{position:relative;height:2.6rem;margin:.4rem 0 1.1rem;border-inline-start:3px solid var(--amber);padding-inline-start:.9rem}
.sb-quote span{position:absolute;inset:0;display:flex;align-items:center;opacity:0;font-family:'Sora',sans-serif;font-weight:500;
  font-size:1.05rem;color:var(--chalk);animation:sb-q 32s infinite}
@keyframes sb-q{0%{opacity:0;transform:translateY(8px)}2.5%,10%{opacity:1;transform:none}12.5%,100%{opacity:0;transform:translateY(-8px)}}
.sb-portrait{position:relative;justify-self:center;width:min(100%,330px);aspect-ratio:11/12}
.sb-portrait .ring{position:absolute;inset:-14px;border-radius:28px;border:1.5px dashed rgba(83,216,236,.65);animation:sb-spin-ring 24s linear infinite}
@keyframes sb-spin-ring{50%{border-color:rgba(255,179,64,.8);transform:rotate(1.2deg)}}
.sb-portrait img{position:absolute;inset:0;width:100%;height:100%;object-fit:cover;border-radius:22px;
  box-shadow:0 30px 70px -20px rgba(0,0,0,.65),0 0 0 4px rgba(255,255,255,.08)}
.sb-chip{position:absolute;padding:.35rem .7rem;border-radius:999px;font:700 .85rem 'Sora',sans-serif;color:var(--ink);
  background:var(--amber);box-shadow:0 8px 20px -8px rgba(0,0,0,.6);animation:sb-bob 5s ease-in-out infinite}
.sb-chip.b{background:var(--trace);animation-delay:-1.7s}.sb-chip.c{background:#fff;animation-delay:-3.1s}
@keyframes sb-bob{50%{transform:translateY(-10px)}}
.sb-flow{width:100%;max-width:560px;margin:.2rem 0 0}
.sb-flow text{font:600 12px 'Sora',sans-serif;fill:#e8f0ff}
.sb-flow .node{fill:rgba(255,255,255,.07);stroke:rgba(83,216,236,.7);stroke-width:1.4}
.sb-flow .lit{fill:rgba(255,179,64,.0);stroke:var(--amber);stroke-width:2;opacity:0;animation:sb-node 10s infinite}
@keyframes sb-node{0%{opacity:0}4%,16%{opacity:1}22%,100%{opacity:0}}
.sb-flow .wire{stroke:rgba(83,216,236,.8);stroke-width:2;stroke-dasharray:6 7;fill:none;animation:sb-dash 1.2s linear infinite}
@keyframes sb-dash{to{stroke-dashoffset:-26}}
.sb-glyphs{position:fixed;inset:0;z-index:1;pointer-events:none;overflow:hidden}
.sb-glyphs i{position:absolute;bottom:-12vh;font:600 clamp(1.4rem,3vw,2.8rem) 'Sora',sans-serif;color:rgba(232,240,255,.11);
  animation:sb-rise linear infinite}
@keyframes sb-rise{to{transform:translateY(-125vh) rotate(25deg)}}
.sb-card{position:relative;border-radius:18px;overflow:hidden;background:linear-gradient(160deg,#0a1530,#12307a);
  box-shadow:0 14px 34px -16px rgba(10,21,48,.7);margin:0 0 .9rem;padding-bottom:.7rem;isolation:isolate}
.sb-card::before{content:"";position:absolute;inset:0;z-index:-1;background:conic-gradient(from 0deg,transparent,rgba(83,216,236,.5),transparent 30%,rgba(255,179,64,.45),transparent 60%);
  animation:sb-orbit 9s linear infinite;filter:blur(18px);opacity:.55}
@keyframes sb-orbit{to{transform:rotate(360deg)}}
.sb-card .ph{height:150px;background-size:cover;background-position:50% 18%;-webkit-mask-image:linear-gradient(#000 62%,transparent);mask-image:linear-gradient(#000 62%,transparent)}
.sb-card .pulse{position:absolute;left:0;right:0;top:112px;width:100%;height:34px}
.sb-card .pulse path{fill:none;stroke:var(--trace);stroke-width:2.2;stroke-linejoin:round;stroke-dasharray:140 400;animation:sb-pulse 2.6s linear infinite;filter:drop-shadow(0 0 4px var(--trace))}
@keyframes sb-pulse{from{stroke-dashoffset:540}to{stroke-dashoffset:0}}
.sb-card .cap{padding:0 .9rem;margin-top:-.2rem;display:flex;flex-direction:column}
.sb-card .cap b{font-size:1.4rem;color:#fff}.sb-card .cap span{font-size:.82rem;color:#b9c9ef}
.sb-card .facts{display:flex;flex-wrap:wrap;gap:.35rem;padding:.55rem .9rem 0}
.sb-card .facts i{font-style:normal;font:600 .72rem 'Sora',sans-serif;padding:.18rem .55rem;border-radius:999px;background:rgba(255,255,255,.12);color:#e8f0ff;border:1px solid rgba(83,216,236,.35)}
.sb-brand{display:flex;align-items:center;gap:.7rem;margin-bottom:.3rem}
.sb-brand img{width:46px;height:46px;border-radius:50%;object-fit:cover;box-shadow:0 0 0 2px #fff,0 0 0 4px var(--cobalt)}
.sb-brand b{font:800 1.35rem 'Sora',sans-serif;color:#0a1530}
.sb-work{max-width:640px;margin:1.2rem auto 0;text-align:center}
.sb-work h2{margin-bottom:.4rem!important}
.sb-banner{display:flex;align-items:center;gap:.9rem;margin:-.4rem 0 1rem}
.sb-banner img{width:52px;height:52px;border-radius:50%;object-fit:cover;box-shadow:0 0 0 2px #fff,0 0 0 4px var(--amber)}
.sb-banner .t{font:800 1.25rem 'Sora',sans-serif;color:#0a1530}
.sb-banner .q{position:relative;height:1.4rem;flex:1;min-width:0}
.sb-banner .q span{position:absolute;inset:0;opacity:0;font-size:.95rem;color:#3a4b73;animation:sb-q 32s infinite;white-space:nowrap;overflow:hidden;text-overflow:ellipsis}
@media (max-width:820px){.sb-hero{grid-template-columns:1fr}.sb-portrait{width:62%}.sb-banner .q{display:none}}
"""


def _quotes(cls: str = "") -> str:
    n = len(QUOTES)
    return "".join(f'<span style="animation-delay:{i * 32 / n:.1f}s">{q}</span>' for i, q in enumerate(QUOTES))


def _glyphs() -> str:
    syms = ["∑", "∫", "π", "Δ", "λ", "√", "∞", "θ", "ω", "μ", "%", "{ }", "Σ", "Ω"]
    out = []
    for i, s in enumerate(syms):
        out.append(f'<i style="left:{(i * 7 + 3) % 96}%;animation-duration:{22 + (i * 5) % 17}s;animation-delay:-{(i * 3) % 19}s">{s}</i>')
    return '<div class="sb-glyphs" aria-hidden="true">' + "".join(out) + "</div>"


def _flow(active: bool = True) -> str:
    names = ["Upload", "Read", "Write", "Verify", "Study"]
    xs = [20 + i * 108 for i in range(5)]
    parts = ['<svg class="sb-flow" viewBox="0 0 560 84" role="img" aria-label="Upload, read, write, verify, study">']
    for i in range(4):
        parts.append(f'<path class="wire" d="M{xs[i] + 84} 42 H{xs[i + 1]}"/>')
    for i, (x, n) in enumerate(zip(xs, names)):
        parts.append(f'<rect class="node" x="{x}" y="22" width="84" height="40" rx="12"/>')
        if active:
            parts.append(f'<rect class="lit" x="{x}" y="22" width="84" height="40" rx="12" style="animation-delay:{i * 2}s"/>')
        parts.append(f'<text x="{x + 42}" y="47" text-anchor="middle">{n}</text>')
    parts.append("</svg>")
    return "".join(parts)


def css(stage: str) -> str:
    bg = {"landing": LANDING_BG, "working": WORKING_BG, "results": RESULTS_BG}[stage]
    dark = DARK_TEXT if stage != "results" else ""
    enter = f"[data-testid=stMainBlockContainer]{{animation:sb-in-{stage} .7s cubic-bezier(.2,.7,.2,1)}}" \
            "@keyframes sb-in-%s{from{opacity:0;transform:translateY(16px);filter:blur(7px)}to{opacity:1;transform:none;filter:none}}" % stage
    return f"<style>{BASE}{COMPONENT_CSS}{bg}{dark}{enter}</style>"


def backdrop(stage: str) -> str:
    """HTML for the stage: CSS + floating glyphs (+ the one-off light sweep when results appear)."""
    extra = '<div class="sb-wipe" aria-hidden="true"></div>' if stage == "results" else ""
    glyphs = _glyphs() if stage != "results" else ""
    return css(stage) + glyphs + extra


def brand() -> str:
    """Sidebar identity card: second portrait, animated pulse line, three quiet facts."""
    return f"""
<div class="sb-card">
  <div class="ph" style="background-image:url('{img("side.jpg")}')"></div>
  <svg class="pulse" viewBox="0 0 300 40" preserveAspectRatio="none" aria-hidden="true">
    <path d="M0 20 H60 L72 6 L88 34 L100 20 H150 L162 10 L176 30 L186 20 H300"/>
  </svg>
  <div class="cap"><b class="sb-display">StudyBot</b><span>Study smarter. Prove every answer.</span></div>
  <div class="facts"><i>Free</i><i>Verified</i><i>Voice</i><i>PDF · Word</i></div>
</div>"""


def hero() -> str:
    return f"""
<div class="sb-hero">
  <div>
    <h1 class="sb-display">Turn any lecture into exam practice you can trust.</h1>
    <div class="sub">Upload slides, notes, a PDF or a recording. Every question comes with a quote from your own file, and a second AI model re-solves it before you see it.</div>
    <div class="sb-quote" aria-live="off">{_quotes()}</div>
    {_flow()}
  </div>
  <div class="sb-portrait">
    <div class="ring"></div>
    <img src="{img("hero.jpg")}" alt="Saeed, the builder of StudyBot">
    <span class="sb-chip" style="top:-10px;right:-18px">∑ f(x)</span>
    <span class="sb-chip b" style="bottom:46px;left:-26px">MCQ ✓</span>
    <span class="sb-chip c" style="bottom:-12px;right:22px">Verified</span>
  </div>
</div>"""


def working_panel(title: str = "Building your study pack") -> str:
    return f"""
<div class="sb-work">
  <h2 class="sb-display">{title}</h2>
  {_flow()}
  <div class="sb-quote" style="text-align:start;margin-top:1.4rem">{_quotes()}</div>
</div>"""


def banner() -> str:
    return (f'<div class="sb-banner"><img src="{img("logo.jpg")}" alt=""><span class="t">Your study pack is ready</span>'
            f'<div class="q">{_quotes()}</div></div>')
