import os, sys, time, tempfile
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
from studybot.srs import Tracker
from studybot import admin as A


def main():
    T = Tracker(os.path.join(tempfile.mkdtemp(), "t.db"))
    now = time.time()
    day = 86400
    T.log("v1", "s1", "visit", "mobile"); T.log("v1", "s1", "run", "en/plain/docs"); T.log("v1", "s1", "run_ok", "30s"); T.log("v1", "s1", "dl_pdf")
    T.log("v2", "s2", "visit", "desktop"); T.log("v2", "s2", "run_fail", "BusyError"); T.log("v2", "s2", "ask")
    T.db.execute("INSERT INTO events VALUES(?,?,?,?,?)", (now - 3 * day, "v3", "s3", "visit", "desktop")); T.db.commit()
    df = A.frame(T.events_since(now - 30 * day))
    m = A.metrics(df, now)
    assert m["visitors"] == 3 and m["sessions"] == 3 and m["ok"] == 1 and m["failed"] == 1 and m["success_rate"] == 50, m
    assert m["downloads"] == 1 and m["asks"] == 1 and m["online"] == 2 and m["week_visitors"] == 3 and m["today_visitors"] == 2, m
    g = A.growth(df)
    assert g["Total visitors"].iloc[-1] == 3 and g["Total visitors"].is_monotonic_increasing and g["Visitors"].sum() >= 3, g
    assert A.metrics(A.frame([]))["visitors"] == 0 and A.growth(A.frame([])).empty
    assert T.events_count() == 8
    # lockout after 5 wrong tries
    for _ in range(5):
        A._FAILS.setdefault("x", []).append(time.time())
    assert A._locked("x") and not A._locked("y")
    print("ADMIN TESTS PASSED")


if __name__ == "__main__":
    main()
