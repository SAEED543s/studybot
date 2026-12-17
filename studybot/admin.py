"""Owner dashboard: visitors, growth, generations, downloads and site health. Open `<app url>/?admin=1`.

Only anonymous data is stored (a hash of the network address, a random per-browser-session id, an event name).
Protected by the ADMIN_PASSWORD secret; without it the page stays locked."""
from __future__ import annotations

import hmac
import time
from collections import Counter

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


def page(T, router, password: str, who: str) -> None:
    if not login(password, who):
        return
    st.title("StudyBot owner dashboard")
    days = st.radio("Period", [1, 7, 30, 90, 365], index=2, horizontal=True, format_func=lambda d: "Today" if d == 1 else f"Last {d} days")
    df = frame(T.events_since(time.time() - days * 86400))
    m = metrics(df)
    if T.backend != "postgres":
        st.warning("Statistics are stored on this server's disk. Free hosts erase it when the app restarts or redeploys. "
                   "Add `DATABASE_URL` (a free Supabase database) in Secrets to keep them forever.")
    a, b, c, d = st.columns(4)
    a.metric("Unique visitors", m["visitors"]); b.metric("Visits (sessions)", m["sessions"])
    c.metric("Visitors today", m["today_visitors"]); d.metric("Online now", m["online"])
    e, f, g_, h = st.columns(4)
    e.metric("Study packs made", m["ok"], help="Includes packs served from cache")
    f.metric("Failed runs", m["failed"])
    g_.metric("Success rate", "-" if m["success_rate"] is None else f'{m["success_rate"]}%')
    h.metric("Files downloaded", m["downloads"])
    i, j, k, _ = st.columns(4)
    i.metric("Questions asked", m["asks"]); j.metric("Exams taken", m["exams"]); k.metric("Visitors last 7 days", m["week_visitors"])
    if df.empty:
        st.info("No visits recorded in this period yet.")
    else:
        gr = growth(df)
        st.subheader("Growth")
        chart = st.line_chart if len(gr) >= 3 else st.bar_chart        # a line needs at least a few days to show
        chart(gr[["Total visitors"]])
        st.subheader("Visitors per day")
        chart(gr[["Visitors", "Sessions"]])
        st.subheader("Study packs per day")
        runs = pd.DataFrame({"Made": df[df.kind.isin(["run_ok", "run_cached"])].groupby("day").size(),
                             "Failed": df[df.kind == "run_fail"].groupby("day").size()}).fillna(0).astype(int)
        st.bar_chart(runs)
        c1, c2 = st.columns(2)
        with c1:
            st.subheader("Downloads by type")
            dl = df[df.kind.str.startswith("dl_")].kind.str[3:].value_counts()
            st.bar_chart(dl) if len(dl) else st.caption("No downloads yet.")
            st.subheader("Devices")
            dev = df[df.kind == "visit"].detail.str.split("|").str[0].value_counts()
            st.bar_chart(dev) if len(dev) else st.caption("No data.")
        with c2:
            st.subheader("Busy hours (Cairo time)")
            st.bar_chart(df[df.kind == "visit"].groupby("hour").size().reindex(range(24), fill_value=0))
            st.subheader("What people choose")
            ch = Counter(x for x in df[df.kind == "run"].detail if x)
            st.dataframe(pd.DataFrame(ch.most_common(10), columns=["language / style / input", "runs"]), hide_index=True, use_container_width=True)
        fails = df[df.kind.isin(["run_fail", "ask_fail"])].groupby(["kind", "detail"]).size().reset_index(name="count")
        if len(fails):
            st.subheader("Failures by cause")
            st.dataframe(fails.sort_values("count", ascending=False), hide_index=True, use_container_width=True)
        with st.expander("Latest events"):
            last = df.tail(100).iloc[::-1][["t", "kind", "detail", "who"]].copy()
            last["t"] = last["t"].dt.strftime("%Y-%m-%d %H:%M:%S"); last["who"] = last["who"].str[:6]
            st.dataframe(last, hide_index=True, use_container_width=True)
        st.download_button("Download events (CSV)", df[["ts", "who", "sid", "kind", "detail"]].to_csv(index=False), "studybot_events.csv", mime="text/csv")
    st.subheader("Site health")
    byp = Counter(b.provider for b in router.backends)
    x, y, z = st.columns(3)
    x.metric("Models ready", len(router.backends)); y.metric("Providers", len(byp))
    z.metric("Server uptime (hours)", round((time.time() - _STARTED) / 3600, 1))
    st.caption(f"Database: {T.backend} · events stored: {T.events_count()}")
    if byp:
        st.bar_chart(pd.Series(byp, name="models"))
    else:
        st.error("No AI models are connected. Add provider keys in Secrets.")
    with st.expander("Provider report"):
        st.text("\n".join(map(str, getattr(router, "report", []))))
