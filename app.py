"""StudyBot - run with:  streamlit run app.py

Free for visitors: no API key needed. The server chains many free open-model providers and fails over
automatically when one hits its limit (see studybot/router.py).
"""
import hashlib
import hmac
import json
import os
import re
import threading
import time
import uuid
from pathlib import Path

import streamlit as st
import streamlit.components.v1 as components

from studybot import admin
from studybot import pipeline as P
from studybot import report as RP
from studybot import research
from studybot import theme
from studybot.audio import is_media, transcribe_media
from studybot.exporter import to_anki_csv, to_json, to_markdown
from studybot.llm import FatalLLMError
from studybot.pdf_reader import Section
from studybot.readers import SUPPORTED_EXT, read_any
from studybot.router import PROVIDERS, BusyError, build_router
from studybot.srs import Tracker

PIPE_VERSION = "4"            # bump when the pipeline changes so old cached packs are not reused
LETTERS = "ABCD"

st.set_page_config(page_title="StudyBot", page_icon="📚", layout="wide")
_stage = "working" if st.session_state.get("run") else ("results" if st.session_state.get("res") else "landing")
_stage = st.query_params.get("preview", _stage) if st.query_params.get("preview") in ("landing", "working") else _stage   # design preview
_admin = "admin" in st.query_params                      # owner dashboard (password protected)
if not _admin:
    st.markdown(theme.backdrop(_stage), unsafe_allow_html=True)


def cfg(name: str, default: str = "") -> str:
    """Setting from the environment, then from Streamlit secrets. Never sent to the browser."""
    v = os.getenv(name)
    if v:
        return v
    try:
        return str(st.secrets.get(name, default))
    except Exception:
        return default


def cfg_int(name: str, default: int) -> int:
    try:
        return int(cfg(name, str(default)))
    except ValueError:
        return default


DATA = Path(cfg("STUDYBOT_DATA", "."))
CACHE = DATA / ".cache"
CACHE.mkdir(parents=True, exist_ok=True)
APP_PASSWORD = cfg("APP_PASSWORD")                       # optional: leave empty for a fully open site
VISITOR_RUNS = cfg_int("VISITOR_DAILY_RUNS", 0)          # 0 = unlimited (default). Set a number to cap fresh generations per visitor per day
GLOBAL_RUNS = cfg_int("GLOBAL_DAILY_RUNS", 0)            # 0 = unlimited (default)
MAX_PAGES = cfg_int("MAX_PAGES", 400)
MAX_SECTIONS = cfg_int("MAX_SECTIONS", 25)
ASK_DAILY = cfg_int("ASK_DAILY", 0)                         # 0 = unlimited (default)
MAX_CONCURRENT = cfg_int("MAX_CONCURRENT_RUNS", 2000)    # generations at the same time (the router shares model calls fairly)
MAX_AUDIO_MIN = cfg_int("MAX_AUDIO_MIN", 90)             # minutes of audio/video transcribed per generation

_ENV_NAMES = ([v[1] for v in PROVIDERS.values()] + [f"{p.upper()}_{x}" for p in PROVIDERS for x in ("MODELS", "BASE_URL")]
              + ["PROVIDER_ORDER", "ALLOW_PAID_FALLBACK", "OPENAI_API_KEY",
                 "OPENAI_MODEL", "OPENAI_BASE_URL", "CUSTOM_PROVIDERS", "ENABLE_KEYLESS_PROVIDERS", "TAVILY_API_KEY", "BRAVE_API_KEY", "SEARCH_COUNTRY", "DISABLE_KEYLESS_WEB", "ROUTER_MAX_WAIT", "ROUTER_MAX_INFLIGHT"])


@st.cache_resource(ttl=6 * 3600)           # re-discover models every 6 h (model lists change)
def get_router():
    return build_router({n: cfg(n) for n in _ENV_NAMES if cfg(n)}, per_provider=cfg_int("MODELS_PER_PROVIDER", 6))


@st.cache_resource
def gate() -> threading.BoundedSemaphore:
    return threading.BoundedSemaphore(MAX_CONCURRENT)


@st.cache_resource
def active() -> dict:
    return {"n": 0, "who": set(), "lock": threading.Lock()}


def workers_for(n_active: int) -> int:
    """Fewer parallel calls per generation as more people generate at once, so everyone keeps moving."""
    return 8 if n_active <= 20 else 4 if n_active <= 100 else 2


_SECRET_LIKE = re.compile(r"(sk-[A-Za-z0-9_-]{6,}|nvapi-[A-Za-z0-9_-]{6,}|hf_[A-Za-z0-9]{6,}|gsk_[A-Za-z0-9]{6,}|AIza[A-Za-z0-9_-]{10,}|"
                          r"mstrl_[A-Za-z0-9_-]{6,}|Bearer\s+[A-Za-z0-9._-]{8,}|[A-Za-z0-9_-]{32,})")


def redact(msg) -> str:
    """Provider error text can echo (part of) an API key; never show or log it."""
    return _SECRET_LIKE.sub("[hidden]", str(msg))[:400]


@st.cache_resource
def tracker() -> Tracker:
    DATA.mkdir(parents=True, exist_ok=True)
    return Tracker(DATA / "studybot.db", cfg("DATABASE_URL"))


@st.cache_resource
def _cleanup_cache(days: int = 30) -> bool:
    cutoff = time.time() - days * 86400
    for f in CACHE.glob("*.json"):
        try:
            if f.stat().st_mtime < cutoff:
                f.unlink()
        except OSError:
            pass
    return True


@st.cache_data(show_spinner="Reading file…", max_entries=30)
def read_cached(name: str, raw: bytes, max_pages: int, use_vision: bool):
    vision = get_router().describe_image if use_vision else None
    return read_any(name, raw, max_pages, vision)


LANG_CHOICES = {"en": "English", "ar": "العربية الفصحى المبسطة (Arabic, simplified)",
                "ar_eg": "مصري مبسط + مصطلحات إنجليزي (Egyptian + English terms)"}
STYLE_CHOICES = {"text": "Plain text summary (simple, fast)",
                 "visual": "Structured: diagrams, tables and charts (AI-drawn from your file)"}
SPEECH_LANG = {"en": "en-US", "ar": "ar-SA", "ar_eg": "ar-EG"}


def rtl_css(lang: str) -> None:
    if lang in ("ar", "ar_eg"):
        st.markdown("<style>.stMarkdown, .stCaption, [data-testid='stExpander'] p, [data-testid='stAlert'] p, "
                    "[data-testid='stExpander'] li {unicode-bidi: plaintext; text-align: start;}</style>",
                    unsafe_allow_html=True)


def read_aloud(text: str, lang: str) -> None:
    """Free text-to-speech in the visitor's own browser (Web Speech API) - no server quota used."""
    payload = json.dumps(text[:6000]).replace("<", "\\u003c").replace("\u2028", " ").replace("\u2029", " ")
    html_doc = (f"""
<div style="font-family:sans-serif">
<button id=p style="padding:6px 14px;border-radius:6px;border:1px solid #4a6fa5;background:#4a6fa5;color:#fff;cursor:pointer">Read aloud</button>
<button id=s style="padding:6px 14px;border-radius:6px;border:1px solid #999;background:#fff;cursor:pointer">Stop</button>
<span id=m style="font-size:12px;color:#777;margin-inline-start:8px"></span></div>
<script>
const T={payload}, L={json.dumps(SPEECH_LANG.get(lang, "en-US"))}, m=document.getElementById('m');
const ss=window.speechSynthesis;
if(!ss){{m.textContent='Your browser has no speech support.';}}
document.getElementById('p').onclick=()=>{{
  if(!ss)return; ss.cancel();
  const u=new SpeechSynthesisUtterance(T); u.lang=L; u.rate=0.95;
  const v=ss.getVoices().find(v=>v.lang&&v.lang.toLowerCase().startsWith(L.slice(0,2)));
  if(v)u.voice=v; else if(L.startsWith('ar'))m.textContent='No Arabic voice installed on this device - it may read poorly.';
  ss.speak(u);}};
document.getElementById('s').onclick=()=>ss&&ss.cancel();
</script>""")
    if hasattr(st, "iframe"):                       # components.v1.html is being removed from Streamlit
        st.iframe(html_doc, height=60)
    else:
        components.html(html_doc, height=50)


def close_sidebar_on_phone():
    """On phones the sidebar covers the whole screen and stays open after Generate, hiding the progress
    and results. Close it once when work starts (no-op on wide screens)."""
    doc = """<script>
try{const w=window.parent; if(w.innerWidth<=820){
  const q=()=>w.document.querySelector('[data-testid=stSidebarCollapseButton] button, [data-testid=stSidebarHeader] button');
  let n=0; const t=setInterval(()=>{const b=q(); if(b){b.click(); clearInterval(t);} else if(++n>20) clearInterval(t);},150);}}catch(e){}
</script>"""
    if hasattr(st, "iframe"):
        st.iframe(doc, height=1)
    else:
        components.html(doc, height=1)


def visitor_id() -> str:
    """Best-effort visitor identity for fair-use limits (IP if available, else this browser session)."""
    try:
        fwd = st.context.headers.get("X-Forwarded-For", "")
        ip = fwd.split(",")[-1].strip() or getattr(st.context, "ip_address", None)
        if ip:
            return hashlib.sha256(ip.encode()).hexdigest()[:16]
    except Exception:
        pass
    return st.session_state["uid"]


def track(kind: str, detail: str = "") -> None:
    """Anonymous usage event for the owner dashboard (hashed visitor, random session id; never file content)."""
    try:
        tracker().log(visitor_id(), st.session_state.get("uid", ""), kind, detail)
    except Exception:
        pass


def dl_button(label: str, data, name: str, mime: str, kind: str, **kw) -> None:
    """download_button that also counts the download."""
    st.download_button(label, data, name, mime=mime, on_click=lambda: track("dl_" + kind), **kw)


def loc(s: dict) -> str:
    a, b = s["pages"]
    u = s.get("unit", "p.")
    return f"{u}{a}–{b}" if u.endswith(".") else f"{u} {a}–{b}"


_cleanup_cache()

# ------------------------------------------------------------------ optional access-code gate
if APP_PASSWORD and not st.session_state.get("authed"):
    st.title("StudyBot")
    code = st.text_input("Access code", type="password")
    if code:
        if hmac.compare_digest(code.encode(), APP_PASSWORD.encode()):
            st.session_state["authed"] = True
            st.rerun()
        else:
            st.error("Wrong access code.")
    st.stop()

# ------------------------------------------------------------------ sidebar
uid = st.session_state.setdefault("uid", uuid.uuid4().hex[:12])
router = get_router()
if _admin:
    admin.page(tracker(), router, cfg("ADMIN_PASSWORD"), visitor_id())
    st.stop()
if not st.session_state.get("_seen"):                  # one "visit" per browser session
    st.session_state["_seen"] = True
    try:
        _ua = st.context.headers.get("User-Agent", "")
    except Exception:
        _ua = ""
    track("visit", ("mobile" if re.search(r"Mobi|Android|iPhone|iPad", _ua) else "desktop"))
sections: list[Section] = []
with st.sidebar:
    st.markdown(theme.brand(), unsafe_allow_html=True)
    st.caption("Free · no sign-up · no API key")
    c1, c2, c3 = st.columns(3)
    n_mcq = c1.number_input("MCQ", 1, 12, 5, help="MCQs per section")
    n_open = c2.number_input("Open", 0, 4, 2, help="Open questions per section")
    n_tf = c3.number_input("T/F", 0, 4, 2, help="True/false per section")
    profile = st.text_input("Your name (optional)", help="Type the same name next time to keep your practice "
                            "progress. Empty = progress lasts only for this browser tab.").strip().lower()
    files = st.file_uploader("Study files (any type)", type=SUPPORTED_EXT, accept_multiple_files=True,
                             help="PDF, Word, PowerPoint, Excel/CSV, text/Markdown/HTML, images (OCR), a ZIP of these, "
                                  "or an audio/video lecture recording (it is transcribed when you press Generate).")
    mic = st.audio_input("Or record your voice / the lecture") if router.has_asr() else None
    exams = st.file_uploader("Past exams (optional – teaches the doctor's style)",
                             type=["pdf", "txt", "md", "docx"], accept_multiple_files=True)

    media: list[tuple[str, bytes]] = []
    for f in files or []:
        if is_media(f.name):
            if not router.has_asr():
                st.error(f"{f.name}: audio/video needs a speech-to-text key (Groq, Gemini or Hugging Face) on this server.")
            else:
                media.append((f.name, f.getvalue()))
                st.caption(f"{f.name} – will be transcribed when you press Generate")
            continue
        try:
            secs, info = read_cached(f.name, f.getvalue(), MAX_PAGES, router.has_vision())
        except ValueError as e:
            st.error(f"{f.name}: {e}")
            continue
        except Exception as e:
            st.error(f"{f.name}: could not read this file ({e})")
            continue
        sections += secs
        for n in info.get("notes", []):
            st.warning(n)
        if info["scanned_pages"]:
            st.warning(f"{f.name}: {info['scanned_pages']} scanned page(s)/image(s) read with OCR – check quality.")
        if info["empty_pages"] and info.get("kind") != "image":
            st.warning(f"{f.name}: {info['empty_pages']} page(s)/slide(s) had no readable text and were skipped.")
        if info["truncated"]:
            st.warning(f"{f.name}: only the first {MAX_PAGES} of {info['pages']} pages were read.")
        if not secs and info.get("kind") != "image":
            st.warning(f"{f.name}: nothing readable was found.")
    if mic is not None:
        media.append(("recording.wav", mic.getvalue()))
    n_sec = min(len(sections), MAX_SECTIONS)
    for i, s in enumerate(sections):
        s.index = i
    if sections:
        if len(sections) > n_sec:
            st.warning(f"Found {len(sections)} sections – this free site processes the first {n_sec}. "
                       f"Split the file to cover the rest.")
        st.caption(f"{n_sec} section(s) → about {3 * n_sec + 2} free model calls. Large files can take a few minutes.")
    ready = router.ready_count()
    go = st.button("Generate study pack", type="primary", width="stretch",
                   disabled=not ((sections or media) and router.backends))
    with st.expander("🤖 AI models status"):
        if not router.backends:
            st.error("No AI provider is available on this server.")
            for line in getattr(router, "report", []):
                st.caption("• " + line)
            st.caption("Site owner: check the keys in Settings → Secrets, then Reboot app.")
        else:
            st.caption(f"{ready} of {len(router.backends)} models ready. If one hits its free limit the next one takes over.")
            st.dataframe(router.status(), hide_index=True, width="stretch")
            for line in getattr(router, "report", []):
                st.caption("• " + line)
    st.caption("🔒 Your file is sent to third-party AI providers to be processed. Don't upload confidential material.")


def exam_text_from(uploads) -> str:
    out = []
    for f in uploads or []:
        try:
            secs, _ = read_cached(f.name, f.getvalue(), MAX_PAGES, False)
            out.append("\n".join(s.text for s in secs))
        except Exception:
            st.warning(f"Could not read past exam '{f.name}' – ignored.")
    return "\n\n".join(out)


@st.dialog("How do you want your study pack?")
def options_dialog():
    lang = st.radio("Language", list(LANG_CHOICES), format_func=LANG_CHOICES.get, index=0)
    style = st.radio("Summary style", list(STYLE_CHOICES), format_func=STYLE_CHOICES.get, index=0)
    out = st.multiselect("Deliver as", ["On screen", "PDF", "Word"], default=["On screen"],
                         help="On-screen always works; PDF and Word are made after generation in the Export tab.")
    st.caption("Technical terms stay in English in the Arabic options. Quotes from your file are never translated.")
    if st.button("Start", type="primary", width="stretch"):
        st.session_state["opts"] = {"lang": lang, "style": style, "out": out or ["On screen"]}
        st.session_state["run"] = True
        st.rerun()


def transcribe_all(bar) -> list[Section]:
    out: list[Section] = []
    budget = MAX_AUDIO_MIN
    for name, raw in media:
        if budget <= 0:
            st.warning(f"{name}: skipped - the {MAX_AUDIO_MIN}-minute audio limit per generation was reached.")
            continue
        bar.progress(0.02, text=f"Transcribing {name}…")
        secs, info = transcribe_media(lambda b: router.transcribe(b, "audio/mpeg", "chunk.mp3"), name, raw, budget,
                                      progress=lambda d, n, name=name: bar.progress(0.02 + 0.06 * d / n, text=f"Transcribing {name}: {d}/{n}"))
        budget -= info["pages"] * 10
        for n_ in info["notes"]:
            st.warning(n_)
        out += secs
    return out


def build() -> dict:
    opts = st.session_state.get("opts") or {"lang": "en", "style": "text", "out": ["On screen"]}
    lang, visual = opts["lang"], opts["style"] == "visual"
    exam_text = exam_text_from(exams)
    h = hashlib.sha256()
    for f in files:
        h.update(f.getvalue())
    for _, raw in media:
        h.update(raw)
    h.update(exam_text.encode())
    h.update(f"{PIPE_VERSION}|{n_mcq}|{n_open}|{n_tf}|{n_sec}|{lang}|{visual}|{len(media)}".encode())
    key = h.hexdigest()[:16]
    cached = CACHE / f"{key}.json"
    if cached.exists():
        try:
            res = json.loads(cached.read_text("utf-8"))
            st.toast("Loaded from cache")
            track("run_cached")
            return res | {"_key": key}
        except (OSError, ValueError):
            pass                                   # corrupt cache file: just regenerate
    who, T = visitor_id(), tracker()
    if VISITOR_RUNS and T.runs_today(who) >= VISITOR_RUNS:
        raise BusyError(f"You've used your {VISITOR_RUNS} free generations for today. Come back tomorrow "
                        f"(previously generated packs still load instantly).")
    if GLOBAL_RUNS and T.runs_today() >= GLOBAL_RUNS:
        raise BusyError("The site reached today's free capacity. Please come back tomorrow.")
    bar = st.progress(0.0, text="Starting…")
    act = active()
    with act["lock"]:
        if uid in act["who"]:                             # one generation at a time per browser session (not per IP: campuses share IPs)
            bar.empty()
            raise BusyError("You already have a study pack being generated. Wait for it to finish.")
        act["who"].add(uid)
        act["n"] += 1
        n_active = act["n"]
    g, waited = gate(), 0
    while not g.acquire(timeout=2):                       # only reached if MAX_CONCURRENT is set low
        waited += 2
        bar.progress(0.01, text=f"Busy right now – you're in the queue ({waited}s)…")
        if waited >= 600:
            with act["lock"]:
                act["who"].discard(uid); act["n"] -= 1
            bar.empty()
            raise BusyError("Many people are generating packs right now. Please try again in a couple of minutes.")
    T.add_run(who)
    track("run", f"{lang}/{'visual' if visual else 'plain'}/{'media' if media else 'docs'}")
    t0, ok = time.time(), False
    try:
        todo = sections[:n_sec]
        if media:
            todo = (todo + transcribe_all(bar))[:MAX_SECTIONS]
            for i, s in enumerate(todo):
                s.index = i
        if not todo:
            raise ValueError("No readable text was found in your files or recordings.")
        res = P.run(router, todo, lang=lang, n_mcq=n_mcq, n_open=n_open, n_tf=n_tf, exam_text=exam_text, workers=workers_for(n_active),
                    visual=visual, progress=lambda p, m: bar.progress(min(max(p, 0.1), 1.0), text=m))
        ok = True
    except Exception as e:
        track("run_fail", type(e).__name__)
        raise
    finally:
        g.release()
        with act["lock"]:
            act["who"].discard(uid); act["n"] -= 1
        bar.empty()
        if not ok:
            T.refund(who)                                 # a failed run must not cost the visitor a generation
    track("run_ok", f"{int(time.time() - t0)}s")
    cached.write_text(json.dumps(res, ensure_ascii=False), "utf-8")
    res["_key"] = key
    return res


def reset_exam(kp: str) -> None:
    for k in [k for k in st.session_state if k in (f"{kp}_quiz", f"{kp}_grade") or k.startswith(f"{kp}_pick")]:
        del st.session_state[k]


def ask_panel(kp: str, lang: str | None = None) -> None:
    """Explain something using the student's file plus Wikipedia / arXiv / OpenAlex; every link comes from a search API."""
    st.subheader("Ask a question")
    st.caption("Stuck on a term, a formula or a page? Ask here. The answer uses your uploaded file and the open web "
               "(Wikipedia, research papers) and links every source it used.")
    with st.form(f"{kp}_form", border=False):               # a form submits the typed text together with the click
        q = st.text_area("Your question", key=f"{kp}_q", max_chars=600, height=90,
                         placeholder="e.g. What is a membership function, and where does it come from?")
        lg = lang or st.radio("Answer language", list(LANG_CHOICES), format_func=LANG_CHOICES.get, key=f"{kp}_lang",
                              horizontal=True)
        sent = st.form_submit_button("Search and explain", type="primary")
    if sent and not q.strip():
        st.info("Type your question first.")
    elif sent and not router.backends:
        st.warning("No AI models are available right now. Please try again later.")
    elif sent:
        who, T = "ask:" + visitor_id(), tracker()
        if ASK_DAILY and T.runs_today(who) >= ASK_DAILY:
            st.warning(f"You've used today's {ASK_DAILY} questions. Come back tomorrow.")
        else:
            T.add_run(who)
            track("ask")
            try:
                with st.spinner("Reading your file and searching the web…"):
                    reset_exam(kp)
                    st.session_state[f"{kp}_out"] = research.answer(
                        router, q, sections, lg, {n: cfg(n) for n in ("TAVILY_API_KEY", "BRAVE_API_KEY", "SEARCH_COUNTRY", "DISABLE_KEYLESS_WEB") if cfg(n)})
            except BusyError as e:
                T.refund(who)
                st.warning(f"{e}")
            except Exception as e:
                T.refund(who)
                track("ask_fail", type(e).__name__)
                st.error(f"Could not answer: {redact(e)}")
    out = st.session_state.get(f"{kp}_out")
    if not out:
        return
    st.markdown(out["answer"])
    if not out["grounded"]:
        st.caption("No source supported this answer. Treat it with caution.")
    if out.get("diagram"):
        st.graphviz_chart(P.diagram_dot(out["diagram"]), width="stretch")
        st.caption(f"{out['diagram']['title']} – drawn from the explanation above, check it against the sources.")
    if out.get("qa"):
        st.markdown("**Understand it step by step**")
        for i, x in enumerate(out["qa"], 1):
            with st.expander(f"{i}. {x['question']}", expanded=i == 1):
                st.markdown(x["answer"])
    links = out["used"] + out["more"]
    if links:
        st.markdown("**Sources**")
        for x in links:
            t = x["title"].replace("[", "(").replace("]", ")")
            meta = " · ".join(v for v in (x.get("authors"), x.get("year"), x.get("venue"), x["kind"]) if v)
            st.markdown(f"{x['n']}. [{t}]({x['url']})  \n<small>{meta}</small>", unsafe_allow_html=False)
    if out["followups"]:
        st.caption("You could also ask: " + " · ".join(out["followups"]))

    # ---- optional exam on what was just explained
    st.divider()
    quiz, graded = st.session_state.get(f"{kp}_quiz"), st.session_state.get(f"{kp}_grade")
    if not quiz:
        st.markdown("**Want a short exam on this?** The questions come from the explanation and its sources, and each one "
                    "is checked against a quote before you see it.")
        if st.button("Give me an exam", key=f"{kp}_mkquiz"):
            try:
                with st.spinner("Writing and checking your questions…"):
                    qz = research.make_quiz(router, out, lg if not lang else lang, 5)
                if qz:
                    track("exam")
                    st.session_state[f"{kp}_quiz"] = qz
                    st.session_state.pop(f"{kp}_grade", None)
                    st.rerun()
                st.warning("Could not make questions that passed the checks. Try asking a more specific question.")
            except BusyError as e:
                st.warning(str(e))
            except Exception as e:
                st.error(f"Could not make the exam: {redact(e)}")
        return
    L = "ABCD"
    if graded is None:
        with st.form(f"{kp}_examform"):
            st.markdown(f"**Exam – {len(quiz)} questions**")
            picks = []
            for i, q in enumerate(quiz, 1):
                picks.append(st.radio(f"{i}. {q['question']}", range(len(q["options"])), index=None,
                                      format_func=lambda j, q=q: f"{L[j]}. {q['options'][j]['text']}", key=f"{kp}_pick{i}"))
            done = st.form_submit_button("Submit answers", type="primary")
        if done:
            st.session_state[f"{kp}_grade"] = research.grade(quiz, picks)
            track("exam_done")
            st.rerun()
        return
    st.markdown(f"### Your score: {graded['score']} / {graded['total']}")
    for i, r in enumerate(graded["rows"], 1):
        mine = f"{L[r['picked']]}. {r['options'][r['picked']]}" if r["picked"] is not None else "no answer"
        with st.expander(f"{i}. {'Correct' if r['correct'] else 'Wrong'} – {r['question']}", expanded=not r["correct"]):
            st.markdown(f"**Your answer:** {mine}")
            st.markdown(f"**Correct answer:** {L[r['answer_index']]}. {r['options'][r['answer_index']]}")
            if r["explanation"]:
                st.markdown(r["explanation"])
            if r["evidence"]:
                st.caption(f"From the text: \u201c{r['evidence']}\u201d")
    c1, c2 = st.columns(2)
    c1.download_button("Download my results", research.results_markdown(out.get("topic", "Topic"), graded),
                       "quiz_results.md", mime="text/markdown", key=f"{kp}_dl", on_click=lambda: track("dl_exam"))
    if c2.button("Try a new exam", key=f"{kp}_again"):
        reset_exam(kp)
        st.rerun()


if go:
    options_dialog()

if st.session_state.pop("run", False):
    panel = st.empty()
    panel.markdown(theme.working_panel(), unsafe_allow_html=True)
    close_sidebar_on_phone()
    try:
        res_new = build()
        panel.empty()
        st.session_state["res"] = res_new
        st.session_state["doc"] = f"{profile or uid}:{res_new['_key']}"
        tracker().load_questions(st.session_state["doc"], res_new["questions"])
        st.session_state.pop("batch", None)
        st.session_state.pop("graded", None)
        st.session_state["_closeside"] = True
        st.rerun()                                   # restart in the "results" world (new background + transition)
    except BusyError as e:
        st.warning(str(e))
    except FatalLLMError as e:
        st.error(f"Could not reach the AI models: {e}")
    except Exception as e:
        st.error(f"Failed: {type(e).__name__}: {redact(e)}")
    finally:
        panel.empty()

if st.session_state.pop("_closeside", False):
    close_sidebar_on_phone()

res = st.session_state.get("res")
if not res:
    if _stage == "landing":
        st.markdown(theme.hero(), unsafe_allow_html=True)
    elif _stage == "working":
        st.markdown(theme.working_panel(), unsafe_allow_html=True)
    st.markdown("""
**What you get**
- Layered summaries + cheat-sheet (formulas / definitions) + concept map
- MCQs, true/false and **expected exam questions with model answers**
- Every question carries a **verbatim quote from your file** (checked in code). MCQ and true/false are also re-solved
  blind by a *different* AI model and rejected if it disagrees
- Upload past exams → the app imitates the doctor's style and ranks topics by likelihood
- Practice mode with spaced repetition that targets your weak concepts
- Choose the language (English, simplified Arabic, or Egyptian + English terms), plain or diagram-rich summaries,
  and PDF / Word / on-screen delivery
- Upload a lecture **recording** or speak into the mic – it is transcribed, then summarised; the summary can be read aloud

**Works with:** PDF · Word · PowerPoint · Excel/CSV · text/Markdown/HTML · images (OCR) · audio/video · ZIP of these

Generated study material can contain mistakes. Check the quote under each question before relying on it.""")
    ask_panel("land")
    st.stop()

m = res["meta"]
rlang = m.get("lang", "en")
rtl_css(rlang)
st.markdown(theme.banner(), unsafe_allow_html=True)
k1, k2, k3, k4 = st.columns(4)
k1.metric("Sections", m["sections"]); k2.metric("Verified questions", m["accepted"])
k3.metric("Rejected by verifier", m["rejected"], help="Hallucinated, ambiguous or wrongly-keyed questions removed")
k4.metric("Exam style learned", "Yes" if m["had_exam_style"] else "No")
used = sorted({x for q in res["questions"] + res["rejected"] for x in (q.get("gen_model"), q.get("solver_model")) if x})
if used:
    st.caption("Models used: " + ", ".join(used))
if m.get("errors"):
    with st.expander(f"{len(m['errors'])} step(s) failed and were skipped"):
        for e in m["errors"]:
            st.markdown(f"- {e}")

tabs = st.tabs(["Summary", "Concept map", "Likely topics", "Expected questions",
                "Practice", "All MCQs", "Export", "Ask a question"])

with tabs[0]:
    st.subheader("Overview"); st.write(res["overall"]["overview"])
    spoken = " ".join([res["overall"]["overview"]] + res["overall"]["key_takeaways"])
    if spoken.strip():
        read_aloud(spoken, rlang)
    st.subheader("Must-remember")
    for t in res["overall"]["key_takeaways"]:
        st.markdown(f"- {t}")
    if res["overall"]["revision_order"]:
        st.caption("Suggested revision order: " + " → ".join(res["overall"]["revision_order"]))
    for s in res["sections"]:
        with st.expander(f"{s['title']}  ({loc(s)})"):
            st.markdown(f"**{s['summary_short']}**")
            for p in s["summary_points"]: st.markdown(f"- {p}")
            if s.get("diagram"):
                st.graphviz_chart(P.diagram_dot(s["diagram"]), width="stretch")
                st.caption(f"{s['diagram']['title']} – drawn by AI from your file, check it against the source.")
            if s.get("table"):
                tb = s["table"]
                st.markdown(f"**{tb['title']}**")
                st.table([dict(zip(tb["columns"], row)) for row in tb["rows"]])
            if s["common_mistakes"]:
                st.warning("Common mistakes:\n" + "\n".join(f"- {x}" for x in s["common_mistakes"]))
    st.subheader("Cheat sheet")
    a, b = st.columns(2)
    with a:
        st.markdown("**Formulas**")
        for f in res["cheat_sheet"]["formulas"]: st.markdown(f"**{f['term']}**"); st.code(f["formula"], language=None)
    with b:
        st.markdown("**Definitions**")
        for d in res["cheat_sheet"]["definitions"][:40]: st.markdown(f"- **{d['term']}**: {d['text']}")

with tabs[1]:
    st.graphviz_chart(res["graph_dot"], width="stretch")
    st.caption("Darker orange = more examinable.")

with tabs[2]:
    st.caption("Score = 45% importance + 25% coverage across the file + 30% frequency in past exams (if provided).")
    if m.get("visual") and res["topics"]:
        st.bar_chart({t["concept"]: t["score"] for t in res["topics"][:12]}, horizontal=True)
    for t in res["topics"][:25]:
        st.progress(min(1.0, t["score"]), text=f"{t['concept']} — {t['score']:.2f}"
                    + (f"  (exam signal {t['exam_signal']:.2f})" if res["meta"]["had_exam_style"] else ""))

with tabs[3]:
    if not res["expected"]:
        st.info("No open questions were generated/verified. Raise 'Open' in the sidebar and regenerate.")
    st.caption("Open questions are checked against your file with a quote only – read the model answer critically.")
    for i, q in enumerate(res["expected"], 1):
        with st.expander(f"Q{i}. {q['question']}   · {q['type']} · {q['bloom']} · likelihood {q['topic_score']:.2f}"):
            st.markdown("**Model answer**"); st.write(q.get("model_answer", ""))
            if q.get("marking_points"): st.markdown("**Marking points**\n" + "\n".join(f"- {x}" for x in q["marking_points"]))
            st.caption(f"Why it may come: {q.get('likelihood_reason', '')}")
            st.info(f"📖 Evidence from your file: “{q['evidence']}”")

with tabs[4]:
    doc = st.session_state["doc"]; T = tracker()
    cA, cB = st.columns([3, 1])
    if cB.button("🔄 New batch") or "batch" not in st.session_state:
        st.session_state["batch"] = T.next_batch(doc, 10); st.session_state.pop("graded", None)
    batch = st.session_state["batch"]
    if not batch:
        cA.success("Nothing due right now – come back later 🎉")
    graded = st.session_state.get("graded")
    with st.form("practice"):
        picks = {}
        for i, q in enumerate(batch, 1):
            st.markdown(f"**{i}. {q['question']}**")
            if q["type"] == "mcq":
                picks[q["id"]] = st.radio(f"q{i}", range(4), index=None, key=f"p{doc}{q['id']}", label_visibility="collapsed",
                                          format_func=lambda j, q=q: f"{LETTERS[j]}. {q['options'][j]['text']}")
            else:
                picks[q["id"]] = st.radio(f"q{i}", [True, False], index=None, key=f"p{doc}{q['id']}", label_visibility="collapsed")
            if graded and q["id"] in graded:
                ok, pick = graded[q["id"]]
                (st.success if ok else st.error)("Correct" if ok else "Wrong")
                if q["type"] == "mcq":
                    if not ok and pick is not None: st.caption(f"Why your pick is wrong: {q['options'][pick].get('why_wrong') or '—'}")
                    st.caption(f"Answer {LETTERS[q['answer_index']]} — {q['explanation']}")
                else:
                    st.caption(f"Answer {q.get('answer_bool')} — {q.get('explanation', '')}")
                st.caption(f"📖 “{q['evidence']}”")
        if st.form_submit_button("Submit answers") and batch:
            graded = dict(st.session_state.get("graded") or {})
            for q in batch:
                pick = picks.get(q["id"])
                if pick is None or q["id"] in graded: continue          # unanswered, or already counted
                ok = (pick == q["answer_index"]) if q["type"] == "mcq" else (pick == q.get("answer_bool"))
                graded[q["id"]] = (ok, pick if q["type"] == "mcq" else None); T.record(doc, q["id"], ok)
            st.session_state["graded"] = graded; st.rerun()
    weak = T.weak_concepts(doc)
    if weak:
        st.subheader("Your weakest concepts")
        for w in weak[:8]: st.progress(w["accuracy"], text=f"{w['concept']} — {w['accuracy']*100:.0f}% ({w['attempts']} tries)")

with tabs[5]:
    for i, q in enumerate([q for q in res["questions"] if q["type"] == "mcq"], 1):
        with st.expander(f"{i}. {q['question']}  · confidence {q['confidence']:.2f}"):
            for j, o in enumerate(q["options"]):
                st.markdown(("Correct answer: " if j == q["answer_index"] else "") + f"{LETTERS[j]}. {o['text']}")
            st.caption(q["explanation"]); st.info(f"📖 “{q['evidence']}”")
    with st.expander(f"🚫 Rejected by verifier ({len(res['rejected'])})"):
        for q in res["rejected"]: st.markdown(f"- {q['question']} — `{', '.join(q['flags'])}`")

@st.cache_data(show_spinner="Building your PDF…", max_entries=4)
def make_pdf(key: str, lang: str, _res: dict) -> bytes:
    return RP.to_pdf(_res, lang)


@st.cache_data(show_spinner="Building your Word file…", max_entries=4)
def make_docx(key: str, lang: str, _res: dict) -> bytes:
    return RP.to_docx(_res, lang)


with tabs[7]:
    ask_panel("res", rlang)

with tabs[6]:
    want = (st.session_state.get("opts") or {}).get("out", ["On screen"])
    c1_, c2_ = st.columns(2)
    for col, label, ext, mk, mime in ((c1_, "PDF", "pdf", make_pdf, "application/pdf"),
                                      (c2_, "Word", "docx", make_docx,
                                       "application/vnd.openxmlformats-officedocument.wordprocessingml.document")):
        with col:
            if label in want or st.session_state.get(f"want_{ext}"):
                try:
                    dl_button(f"{label} study pack", mk(res["_key"], rlang, res), f"study_pack.{ext}", mime, ext, type="primary")
                except Exception as e:
                    st.error(f"{label} export failed: {e}")
            elif st.button(f"Make {label} version"):
                st.session_state[f"want_{ext}"] = True
                st.rerun()
    dl_button("Printable web page (HTML)", RP.to_html(res, rlang), "study_pack.html", "text/html", "html")
    dl_button("Markdown revision pack", to_markdown(res), "study_pack.md", "text/markdown", "markdown")
    dl_button("Anki CSV (import into Anki)", to_anki_csv(res), "anki_cards.csv", "text/csv", "anki")
    dl_button("Raw JSON", to_json(res), "study_pack.json", "application/json", "json")
