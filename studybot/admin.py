"""Owner dashboard: visitors, growth, generations, downloads and site health. Open `<app url>/?admin=1`.

Only anonymous data is stored (a hash of the network address, a random per-browser-session id, an event name).
Protected by the ADMIN_PASSWORD secret; without it the page stays locked."""
from __future__ import annotations

import hmac
import html
import math
import time
from collections import Counter

import altair as alt
import pandas as pd
import streamlit as st

TZ = "Africa/Cairo"
_STARTED = time.time()
_FAILS: dict[str, list[float]] = {}


def _locked(who: str) -> bool:
    now = time.time()
    _FAILS[who] = [t for t in _FAILS.get(who, []) if now - t < 900]
    return len(_FAILS[who]) >= 5


def login(password: str, who: str) -> bool:
    """True when the visitor is (or just became) the owner. 5 wrong tries lock the page for 15 minutes."""
    if st.session_state.get("_admin_ok"):
        return True
    st.title("StudyBot owner dashboard")
    if not password:
        st.info("Set `ADMIN_PASSWORD` in the app secrets to unlock this page.")
        return False
    if len(password) < 10:
        st.error("`ADMIN_PASSWORD` is too short. Use at least 10 characters (a long phrase is best).")
        return False
    if _locked(who):
        st.error("Too many wrong attempts. Try again in 15 minutes.")
        return False
    with st.form("admin_login"):
        pw = st.text_input("Password", type="password")
        if st.form_submit_button("Open dashboard"):
            if hmac.compare_digest(pw.encode(), password.encode()):
                st.session_state["_admin_ok"] = True
                st.rerun()
            _FAILS.setdefault(who, []).append(time.time())
            time.sleep(1)
            st.error("Wrong password.")
    return False


def frame(rows: list[tuple]) -> pd.DataFrame:
    df = pd.DataFrame(rows, columns=["ts", "who", "sid", "kind", "detail"])
    if df.empty:
        return df.assign(t=pd.Series(dtype="datetime64[ns, UTC]"), day=pd.Series(dtype=str), hour=pd.Series(dtype=int))
    df["t"] = pd.to_datetime(df["ts"], unit="s", utc=True).dt.tz_convert(TZ)
    df["day"] = df["t"].dt.strftime("%Y-%m-%d")
    df["hour"] = df["t"].dt.hour
    return df


def metrics(df: pd.DataFrame, now: float | None = None) -> dict:
    """All numbers the dashboard shows (pure function: easy to test)."""
    now = now or time.time()
    today = pd.Timestamp(now, unit="s", tz="UTC").tz_convert(TZ).strftime("%Y-%m-%d")
    out = {"visitors": 0, "sessions": 0, "today_visitors": 0, "week_visitors": 0, "online": 0, "runs": 0, "ok": 0, "failed": 0,
           "asks": 0, "exams": 0, "downloads": 0, "success_rate": None}
    if df.empty:
        return out
    vis = df[df.kind == "visit"]
    out["visitors"] = df["who"].nunique()
    out["sessions"] = len(vis)
    out["today_visitors"] = df[df.day == today]["who"].nunique()
    out["week_visitors"] = df[df.ts >= now - 7 * 86400]["who"].nunique()
    out["online"] = df[df.ts >= now - 300]["sid"].nunique()
    out["ok"] = int(df.kind.isin(["run_ok", "run_cached"]).sum())
    out["failed"] = int((df.kind == "run_fail").sum())
    out["runs"] = out["ok"] + out["failed"]
    out["asks"] = int((df.kind == "ask").sum())
    out["exams"] = int((df.kind == "exam").sum())
    out["downloads"] = int(df.kind.str.startswith("dl_").sum())
    out["success_rate"] = round(100 * out["ok"] / out["runs"]) if out["runs"] else None
    return out


def growth(df: pd.DataFrame) -> pd.DataFrame:
    """Daily unique visitors, sessions and the cumulative number of distinct visitors ever seen (the growth curve)."""
    if df.empty:
        return pd.DataFrame(columns=["Visitors", "Sessions", "Total visitors"])
    first = df.groupby("who")["day"].min().value_counts().sort_index()
    days = pd.date_range(df.day.min(), df.day.max()).strftime("%Y-%m-%d")
    g = pd.DataFrame(index=days)
    g["Visitors"] = df.groupby("day")["who"].nunique()
    g["Sessions"] = df[df.kind == "visit"].groupby("day").size()
    g["Total visitors"] = first.reindex(days).fillna(0).cumsum()
    return g.fillna(0).astype(int)


# ------------------------------------------------------------------ dark look
BG, CARD, EDGE, TEXT, MUTED = "#0a0f1e", "#121a30", "#223055", "#e6ecff", "#8fa0c8"
CY, VI, AM, RO, GR, BL = "#22d3ee", "#8b5cf6", "#fbbf24", "#fb7185", "#34d399", "#60a5fa"
PALETTE = [CY, VI, AM, RO, GR, BL]

CSS = f"""<style>
.stApp,[data-testid=stAppViewContainer],[data-testid=stMain]{{background:radial-gradient(1200px 600px at 10% -10%,#16224a 0,{BG} 55%)!important;color:{TEXT}}}
[data-testid=stHeader]{{background:transparent!important}}
.stApp h1,.stApp h2,.stApp h3,.stApp p,.stApp label,.stApp span,.stApp li{{color:{TEXT}}}
.stApp [data-testid=stCaptionContainer] *,.stApp small{{color:{MUTED}!important}}
.adm-title{{font-size:2rem;font-weight:800;letter-spacing:-.02em;margin:.2rem 0 .1rem}}
.adm-sub{{color:{MUTED};margin-bottom:1rem}}
.adm-h{{font-size:1.05rem;font-weight:700;margin:1.6rem 0 .4rem;color:{TEXT}}}
.kpi{{background:{CARD};border:1px solid {EDGE};border-radius:16px;padding:16px 18px;position:relative;overflow:hidden;height:100%}}
.kpi:before{{content:"";position:absolute;left:0;top:0;bottom:0;width:4px;background:var(--c,{CY})}}
.kpi .l{{color:{MUTED};font-size:.82rem}}
.kpi .v{{font-size:2.1rem;font-weight:800;line-height:1.15;color:{TEXT};text-shadow:0 0 18px var(--c,{CY})55}}
.kpi .s{{color:{MUTED};font-size:.75rem}}
.live{{display:inline-block;width:9px;height:9px;border-radius:50%;background:{GR};margin-right:6px;box-shadow:0 0 0 0 {GR};animation:pl 1.6s infinite}}
@keyframes pl{{70%{{box-shadow:0 0 0 9px #34d39900}}100%{{box-shadow:0 0 0 0 #34d39900}}}}
@media(prefers-reduced-motion:reduce){{.live{{animation:none}}}}
.panel{{background:{CARD};border:1px solid {EDGE};border-radius:16px;padding:12px 14px}}
table.adm{{width:100%;border-collapse:collapse;font-size:.85rem}}
table.adm th{{text-align:left;color:{MUTED};font-weight:600;padding:6px 8px;border-bottom:1px solid {EDGE}}}
table.adm td{{padding:6px 8px;border-bottom:1px solid #1a2547;color:{TEXT}}}
[data-testid=stRadio] label p{{color:{TEXT}!important}}
[data-testid=stForm]{{background:{CARD};border:1px solid {EDGE};border-radius:16px}}
.stApp input{{color:{TEXT}!important;background:#0e1730!important}}
[data-testid=stDownloadButton] button{{background:#16264d!important;border:1px solid #2b3d73!important;color:{TEXT}!important}}
[data-testid=stDownloadButton] button *{{color:{TEXT}!important}}
[data-testid=stExpander]{{background:{CARD};border:1px solid {EDGE};border-radius:14px}}
[data-testid=stExpander] summary,[data-testid=stExpander] summary *{{color:{TEXT}!important}}
.stApp [data-testid=stAlert]{{border-radius:12px;background:#241c0c!important;border:1px solid #6b5316}}
.stApp [data-testid=stAlert] *{{color:#fcd98a!important}}
</style>"""


def _style(ch: alt.TopLevelMixin) -> alt.TopLevelMixin:
    return (ch.configure(background="transparent")
            .configure_view(strokeWidth=0)
            .configure_axis(labelColor=MUTED, titleColor=MUTED, gridColor="#1b2749", domainColor="#1b2749", tickColor="#1b2749")
            .configure_legend(labelColor=TEXT, titleColor=MUTED, orient="bottom", symbolType="circle"))


def show(ch, **kw) -> None:
    st.altair_chart(_style(ch), theme=None, **kw)


def card(label: str, value, sub: str = "", color: str = CY) -> str:
    return f'<div class="kpi" style="--c:{color}"><div class="l">{html.escape(str(label))}</div><div class="v">{value}</div><div class="s">{html.escape(str(sub))}&nbsp;</div></div>'


def heading(t: str) -> None:
    st.markdown(f'<div class="adm-h">{t}</div>', unsafe_allow_html=True)


def table(df: pd.DataFrame) -> None:
    st.markdown(f'<div class="panel">{df.to_html(index=False, classes="adm", border=0, escape=True)}</div>', unsafe_allow_html=True)


def donut(series: pd.Series, total_label: str | None = None, size: int = 230) -> alt.LayerChart:
    d = pd.DataFrame({"label": series.index.astype(str), "value": series.values})
    d["pct"] = (100 * d["value"] / max(d["value"].sum(), 1)).round().astype(int)
    arc = alt.Chart(d).mark_arc(innerRadius=int(size * .30), outerRadius=int(size * .44), stroke=CARD, strokeWidth=3, cornerRadius=4).encode(
        theta=alt.Theta("value:Q", stack=True),
        color=alt.Color("label:N", scale=alt.Scale(domain=list(d["label"]), range=PALETTE[:len(d)] if len(d) <= len(PALETTE) else PALETTE), legend=None),
        tooltip=["label", "value", alt.Tooltip("pct:Q", title="%")])
    mid = alt.Chart(pd.DataFrame({"t": [total_label if total_label is not None else str(int(d["value"].sum()))]})).mark_text(
        size=26, fontWeight="bold", color=TEXT, align="center", baseline="middle").encode(text="t:N", x=alt.value(size / 2), y=alt.value(size / 2))
    return alt.layer(arc, mid).properties(width=size, height=size)


def legend_html(series: pd.Series) -> str:
    tot = max(int(series.sum()), 1)
    rows = "".join(f'<div style="display:flex;align-items:center;gap:8px;margin:3px 0;font-size:.82rem;color:{TEXT}">'
                   f'<span style="width:10px;height:10px;border-radius:50%;background:{PALETTE[i % len(PALETTE)]};flex:none"></span>'
                   f'<span style="flex:1">{html.escape(str(lab))}</span><span style="color:{MUTED}">{int(v)} &middot; {round(100 * v / tot)}%</span></div>'
                   for i, (lab, v) in enumerate(series.items()))
    return f'<div style="max-width:330px">{rows}</div>'


def ring(pct: float, color: str = GR, size: int = 200) -> alt.LayerChart:
    d = pd.DataFrame({"k": ["v", "rest"], "value": [pct, 100 - pct]})
    arc = alt.Chart(d).mark_arc(innerRadius=int(size * .34), outerRadius=int(size * .46), cornerRadius=8, stroke=CARD).encode(
        theta=alt.Theta("value:Q", stack=True), order=alt.Order("k:N", sort="descending"),
        color=alt.Color("k:N", scale=alt.Scale(domain=["v", "rest"], range=[color, "#1b2749"]), legend=None))
    mid = alt.Chart(pd.DataFrame({"t": [f"{int(pct)}%"]})).mark_text(size=30, fontWeight="bold", color=TEXT, baseline="middle").encode(
        text="t:N", x=alt.value(size / 2), y=alt.value(size / 2))
    return alt.layer(arc, mid).properties(width=size, height=size)


def curve(d: pd.DataFrame, cols: list[str], colors: list[str], fill: bool = True, h: int = 260) -> alt.Chart:
    """Smooth curve(s) over days with optional gradient area under the first one."""
    x = alt.X("day:O", title=None, axis=alt.Axis(labelAngle=-40, labelOverlap="greedy"))
    long = d.reset_index(names="day").melt("day", cols, var_name="series", value_name="n")
    col = alt.Color("series:N", scale=alt.Scale(domain=cols, range=colors), legend=alt.Legend(title=None) if len(cols) > 1 else None)
    base = alt.Chart(long).encode(x=x, y=alt.Y("n:Q", title=None), color=col, tooltip=["day", "series", "n"])
    layers = [base.mark_line(interpolate="monotone", strokeWidth=3), base.mark_point(filled=True, size=55)]
    if fill:
        g = alt.Gradient(gradient="linear", stops=[alt.GradientStop(color=colors[0] + "88", offset=0), alt.GradientStop(color=colors[0] + "00", offset=1)],
                         x1=1, x2=1, y1=0, y2=1)
        layers.insert(0, alt.Chart(long[long.series == cols[0]]).mark_area(interpolate="monotone", color=g).encode(x=x, y="n:Q"))
    return alt.layer(*layers).properties(height=h)


def clock(df: pd.DataFrame, size: int = 300) -> alt.Chart:
    """24 wedges (one per hour, 00:00 at the top); a longer wedge means more visits in that hour."""
    hrs = df[df.kind == "visit"].groupby("hour").size().reindex(range(24), fill_value=0)
    d = pd.DataFrame({"hour": [f"{h:02d}:00" for h in hrs.index], "n": hrs.values, "a0": [h for h in hrs.index], "a1": [h + 1 for h in hrs.index]})
    ang = alt.Scale(domain=[0, 24], range=[0, 2 * math.pi])
    return alt.Chart(d).mark_arc(innerRadius=24, stroke=CARD, strokeWidth=2, cornerRadius=3).encode(
        theta=alt.Theta("a0:Q", scale=ang, stack=False), theta2=alt.Theta2("a1:Q"),
        radius=alt.Radius("n:Q", scale=alt.Scale(type="sqrt", zero=True, rangeMin=26, rangeMax=size / 2 - 8), stack=False),
        color=alt.Color("n:Q", scale=alt.Scale(range=["#24366d", CY]), legend=None), tooltip=["hour", "n"]).properties(width=size, height=size)


def _nice(code: str) -> str:
    lang, style, src = (code.split("/") + ["", "", ""])[:3]
    return " / ".join([{"en": "English", "ar": "Arabic", "ar_eg": "Egyptian"}.get(lang, lang), {"visual": "diagrams", "plain": "plain"}.get(style, style),
                       {"media": "audio/video", "docs": "documents"}.get(src, src)])


def page(T, router, password: str, who: str) -> None:
    st.markdown(CSS, unsafe_allow_html=True)
    if not login(password, who):
        return
    st.markdown('<div class="adm-title">StudyBot dashboard</div><div class="adm-sub">Visitors, growth, usage and site health. Times are Cairo time.</div>',
                unsafe_allow_html=True)
    days = st.radio("Period", [1, 7, 30, 90, 365], index=2, horizontal=True, format_func=lambda d: "Today" if d == 1 else f"Last {d} days",
                    label_visibility="collapsed")
    df = frame(T.events_since(time.time() - days * 86400))
    m = metrics(df)
    if T.backend != "postgres":
        st.warning("Statistics are stored on this server's disk. Free hosts erase it when the app restarts or redeploys. "
                   "Add `DATABASE_URL` (a free Supabase database) in Secrets to keep them forever.")
    rate = m["success_rate"]
    cards = [("Unique visitors", m["visitors"], f'{m["sessions"]} visits', CY), ("Visitors today", m["today_visitors"], f'{m["week_visitors"]} in 7 days', VI),
             ("Online now", f'<span class="live"></span>{m["online"]}', "last 5 minutes", GR), ("Files downloaded", m["downloads"], "PDF, Word and more", AM),
             ("Study packs made", m["ok"], "cached ones included", CY), ("Failed runs", m["failed"], "see causes below", RO),
             ("Questions asked", m["asks"], "Ask panel", VI), ("Exams taken", m["exams"], "from the Ask panel", BL)]
    for row in (cards[:4], cards[4:]):
        for col, c in zip(st.columns(4), row):
            col.markdown(card(*c), unsafe_allow_html=True)
        st.write("")
    if df.empty:
        st.info("No visits recorded in this period yet.")
    else:
        gr = growth(df)
        chart = curve
        heading("Growth: total visitors so far")
        show(chart(gr, ["Total visitors"], [CY]), use_container_width=True)
        l, r = st.columns([3, 1])
        with l:
            heading("Visitors and visits per day")
            show(curve(gr, ["Visitors", "Sessions"], [VI, AM], fill=True, h=240), use_container_width=True)
        with r:
            heading("Success rate")
            if rate is None:
                st.caption("No study packs yet.")
            else:
                show(ring(rate, GR if rate >= 90 else AM if rate >= 70 else RO), use_container_width=False)
        heading("Study packs per day")
        runs = pd.DataFrame({"Made": df[df.kind.isin(["run_ok", "run_cached"])].groupby("day").size(),
                             "Failed": df[df.kind == "run_fail"].groupby("day").size()}).fillna(0).astype(int)
        long = runs.reset_index(names="day").melt("day", var_name="series", value_name="n")
        show(alt.Chart(long).mark_bar(cornerRadiusTopLeft=5, cornerRadiusTopRight=5).encode(
            x=alt.X("day:O", title=None, axis=alt.Axis(labelAngle=-40, labelOverlap="greedy")), y=alt.Y("n:Q", title=None),
            color=alt.Color("series:N", scale=alt.Scale(domain=["Made", "Failed"], range=[GR, RO]), legend=alt.Legend(title=None)),
            tooltip=["day", "series", "n"]).properties(height=220), use_container_width=True)
        c1, c2, c3 = st.columns(3)
        dl = df[df.kind.str.startswith("dl_")].kind.str[3:].value_counts()
        dev = df[df.kind == "visit"].detail.str.split("|").str[0].value_counts()
        mix = pd.Series(Counter(_nice(x) for x in df[df.kind == "run"].detail if x)).sort_values(ascending=False).head(6)
        for col, title, ser in ((c1, "Downloads by type", dl), (c2, "Devices", dev), (c3, "What people choose", mix)):
            with col:
                heading(title)
                if len(ser):
                    show(donut(ser), use_container_width=False)
                    st.markdown(legend_html(ser), unsafe_allow_html=True)
                else:
                    st.caption("No data yet.")
        heading("Busy hours (24-hour clock, Cairo time)")
        show(clock(df), use_container_width=False)
        st.caption("Each wedge is one hour, 00:00 at the top going clockwise. Longer and brighter means more visits.")
        fails = df[df.kind.isin(["run_fail", "ask_fail"])].groupby(["kind", "detail"]).size().reset_index(name="count")
        if len(fails):
            heading("Failures by cause")
            table(fails.sort_values("count", ascending=False))
        with st.expander("Latest events"):
            last = df.tail(100).iloc[::-1][["t", "kind", "detail", "who"]].copy()
            last["t"] = last["t"].dt.strftime("%Y-%m-%d %H:%M:%S"); last["who"] = last["who"].str[:6]
            table(last)
        st.download_button("Download events (CSV)", df[["ts", "who", "sid", "kind", "detail"]].to_csv(index=False), "studybot_events.csv", mime="text/csv")
    heading("Site health")
    byp = Counter(b.provider for b in router.backends)
    x, y, z = st.columns(3)
    x.markdown(card("Models ready", len(router.backends), f"{len(byp)} providers", GR if router.backends else RO), unsafe_allow_html=True)
    y.markdown(card("Server uptime", f"{round((time.time() - _STARTED) / 3600, 1)} h", "since the last restart", CY), unsafe_allow_html=True)
    z.markdown(card("Database", T.backend.split(" ")[0], f"{T.events_count()} events stored", VI), unsafe_allow_html=True)
    if byp:
        st.write("")
        ser = pd.Series(byp).sort_values(ascending=False)
        show(donut(ser, total_label=str(len(router.backends))), use_container_width=False)
        st.markdown(legend_html(ser), unsafe_allow_html=True)
    else:
        st.error("No AI models are connected. Add provider keys in Secrets.")
    with st.expander("Provider report"):
        st.text("\n".join(map(str, getattr(router, "report", []))))
