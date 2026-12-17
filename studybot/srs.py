"""Spaced repetition (SM-2) + per-concept weakness tracking, stored in SQLite."""
from __future__ import annotations

import json
import re
import sqlite3
import threading
import time
from pathlib import Path

DAY = 86400
PRACTICE_TYPES = ("mcq", "true_false")


def pg_sql(sql: str) -> str:
    """Translate this module's SQLite-flavoured statements to PostgreSQL."""
    sql = sql.replace("%", "%%").replace("?", "%s")       # literal % (LIKE) must be doubled for psycopg
    m = re.match(r"\s*INSERT OR IGNORE INTO (.*)$", sql, re.S)
    return f"INSERT INTO {m.group(1).rstrip()} ON CONFLICT DO NOTHING" if m else sql


class _PG:
    """Minimal sqlite3-like wrapper over one psycopg connection (Supabase / any Postgres), reconnecting on failure."""

    def __init__(self, url: str):
        self.url, self.conn = url, None
        self._connect()

    def _connect(self):
        import psycopg
        self.conn = psycopg.connect(self.url, connect_timeout=10, prepare_threshold=None)   # None: pooler-safe

    def execute(self, sql: str, args: tuple = ()):
        for attempt in (0, 1):
            try:
                cur = self.conn.cursor()
                cur.execute(pg_sql(sql), args)
                return cur
            except Exception:
                try:
                    self.conn.rollback()
                except Exception:
                    pass
                if attempt:
                    raise
                if getattr(self.conn, "closed", False):
                    self._connect()

    def commit(self):
        self.conn.commit()


SCHEMA = [
    """CREATE TABLE IF NOT EXISTS cards(doc TEXT, qid TEXT, concept TEXT, data TEXT, ease REAL DEFAULT 2.5,
       "interval" REAL DEFAULT 0, reps INTEGER DEFAULT 0, due REAL DEFAULT 0, PRIMARY KEY(doc, qid))""",
    """CREATE TABLE IF NOT EXISTS stats(doc TEXT, concept TEXT, attempts INTEGER DEFAULT 0, correct INTEGER DEFAULT 0,
       PRIMARY KEY(doc, concept))""",
    """CREATE TABLE IF NOT EXISTS usage(day TEXT, who TEXT, runs INTEGER DEFAULT 0, PRIMARY KEY(day, who))""",
    """CREATE TABLE IF NOT EXISTS events(ts DOUBLE PRECISION, who TEXT, sid TEXT, kind TEXT, detail TEXT)""",
    """CREATE INDEX IF NOT EXISTS events_ts ON events(ts)""",
]


class Tracker:
    """SQLite by default (file on the server - lost when a free host redeploys). Set DATABASE_URL to a Postgres
    connection string (e.g. a free Supabase project) to keep progress and usage forever; if it cannot connect we fall
    back to SQLite and say so in `self.backend`."""

    def __init__(self, path: str | Path = "studybot.db", database_url: str = ""):
        self.lock = threading.RLock()          # one shared connection, many Streamlit sessions
        self.backend = "sqlite"
        self.db = None
        if database_url:
            try:
                self.db = _PG(database_url)
                self.backend = "postgres"
            except Exception as e:             # driver missing / wrong URL / project paused
                self.backend = f"sqlite (DATABASE_URL failed: {type(e).__name__})"
        if self.db is None:
            self.db = sqlite3.connect(str(path), check_same_thread=False)
        with self.lock:
            for stmt in SCHEMA:
                self.db.execute(stmt)
            self.db.commit()

    # -- analytics (owner dashboard): anonymous events only - hashed visitor, random session id, no file content -----
    def log(self, who: str, sid: str, kind: str, detail: str = "") -> None:
        try:
            with self.lock:
                self.db.execute("INSERT INTO events(ts, who, sid, kind, detail) VALUES(?,?,?,?,?)",
                                (time.time(), who, sid, kind, detail[:80]))
                self.db.commit()
        except Exception:                      # statistics must never break the app
            pass

    def events_since(self, ts: float) -> list[tuple]:
        with self.lock:
            return list(self.db.execute("SELECT ts, who, sid, kind, detail FROM events WHERE ts>=? ORDER BY ts", (ts,)).fetchall())

    def events_count(self) -> int:
        with self.lock:
            return self.db.execute("SELECT COUNT(*) FROM events").fetchone()[0]

    # -- fair-use guard: free model quota is shared by every visitor ---------------------------
    def runs_today(self, who: str | None = None) -> int:
        day = time.strftime("%Y-%m-%d", time.gmtime())
        with self.lock:
            if who is None:
                r = self.db.execute("SELECT COALESCE(SUM(runs),0) FROM usage WHERE day=? AND who NOT LIKE 'ask:%'", (day,)).fetchone()
            else:
                r = self.db.execute("SELECT runs FROM usage WHERE day=? AND who=?", (day, who)).fetchone()
        return r[0] if r else 0

    def add_run(self, who: str) -> None:
        day = time.strftime("%Y-%m-%d", time.gmtime())
        with self.lock:
            self.db.execute("INSERT OR IGNORE INTO usage(day, who) VALUES(?,?)", (day, who))
            self.db.execute("UPDATE usage SET runs=runs+1 WHERE day=? AND who=?", (day, who))
            self.db.commit()

    def refund(self, who: str) -> None:
        day = time.strftime("%Y-%m-%d", time.gmtime())
        with self.lock:
            self.db.execute("UPDATE usage SET runs=runs-1 WHERE day=? AND who=? AND runs>0", (day, who))
            self.db.commit()

    # -- cards ------------------------------------------------------------------------------
    def load_questions(self, doc: str, questions: list[dict]) -> None:
        with self.lock:
            for q in questions:
                if q.get("type") not in PRACTICE_TYPES:       # open questions can't be auto-graded
                    continue
                self.db.execute("INSERT OR IGNORE INTO cards(doc,qid,concept,data) VALUES(?,?,?,?)",
                                (doc, q["id"], str(q.get("concept", "")), json.dumps(q, ensure_ascii=False)))
            self.db.commit()

    def record(self, doc: str, qid: str, correct: bool, confident: bool = True) -> None:
        """SM-2 update. quality: 5 correct+confident, 4 correct+unsure, 1 wrong."""
        quality = (5 if confident else 4) if correct else 1
        with self.lock:
            row = self.db.execute("SELECT ease, \"interval\", reps, concept FROM cards WHERE doc=? AND qid=?",
                                  (doc, qid)).fetchone()
            if not row:
                return
            ease, interval, reps, concept = row
            if quality < 3:
                reps, interval = 0, 10 / 1440          # see it again in 10 minutes
            else:
                reps += 1
                interval = 1 if reps == 1 else 3 if reps == 2 else interval * ease
            ease = max(1.3, ease + 0.1 - (5 - quality) * (0.08 + (5 - quality) * 0.02))
            self.db.execute("UPDATE cards SET ease=?, \"interval\"=?, reps=?, due=? WHERE doc=? AND qid=?",
                            (ease, interval, reps, time.time() + interval * DAY, doc, qid))
            self.db.execute("INSERT OR IGNORE INTO stats(doc,concept) VALUES(?,?)", (doc, concept))
            self.db.execute("UPDATE stats SET attempts=attempts+1, correct=correct+? WHERE doc=? AND concept=?",
                            (int(correct), doc, concept))
            self.db.commit()

    def weak_concepts(self, doc: str, min_attempts: int = 1) -> list[dict]:
        with self.lock:
            rows = self.db.execute("SELECT concept, attempts, correct FROM stats WHERE doc=? AND attempts>=?",
                                   (doc, min_attempts)).fetchall()
        # Laplace-smoothed accuracy so 1/1 doesn't look like mastery
        out = [{"concept": c, "attempts": a, "accuracy": round((k + 1) / (a + 2), 3)} for c, a, k in rows]
        return sorted(out, key=lambda r: r["accuracy"])

    def next_batch(self, doc: str, n: int = 10) -> list[dict]:
        """Due cards first (most overdue), then cards from the weakest concepts, then unseen."""
        now = time.time()
        with self.lock:
            rows = self.db.execute("SELECT data, due, reps, concept FROM cards WHERE doc=?", (doc,)).fetchall()
        acc = {w["concept"]: w["accuracy"] for w in self.weak_concepts(doc)}

        def key(r):
            data, due, reps, concept = r
            overdue = due <= now and reps > 0
            return (0 if overdue else 1 if reps == 0 else 2, acc.get(concept, 0.5), due)
        rows.sort(key=key)
        batch = []
        for r in rows:
            if r[1] <= now:
                q = json.loads(r[0])
                if q.get("type") in PRACTICE_TYPES:
                    batch.append(q)
                    if len(batch) >= n:
                        break
        return batch
