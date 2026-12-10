"""Load / resilience check: many visitors generating at once while providers rate-limit, drop and return garbage."""
import os, sys, time, tempfile, threading
from concurrent.futures import ThreadPoolExecutor
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from fake_providers import Fake
import test_pipeline as T
from studybot import pipeline as P
from studybot.pdf_reader import read_pdf
from studybot.router import build_router

VISITORS = int(os.environ.get("VISITORS", 20))


def main():
    f = os.path.join(tempfile.mkdtemp(), "t.pdf"); T.make_pdf(f)
    secs, _ = read_pdf(open(f, "rb").read())
    m = [{"id": "m-a"}, {"id": "m-b"}, {"id": "m-c"}]
    farm = {"groq": Fake("limit", m), "cerebras": Fake("down", m), "mistral": Fake("garbage", m),
            "gemini": Fake("ok", [{"id": "models/gemini-2.5-flash"}, {"id": "models/gemini-2.5-pro"}]),
            "openrouter": Fake("ok", [{"id": "x/free-a:free", "pricing": {"prompt": "0", "completion": "0"}},
                                      {"id": "y/free-b:free", "pricing": {"prompt": "0", "completion": "0"}}])}
    env = {}
    for k, v in farm.items():
        env[k.upper() + "_API_KEY"] = "k"; env[k.upper() + "_BASE_URL"] = v.url
    router = build_router(env | {"ROUTER_MAX_INFLIGHT": "64"}, per_provider=3)
    gate = threading.BoundedSemaphore(int(os.environ.get("GATE", 100000)))
    lat, bad = [], []

    def visitor(i):
        t0 = time.time()
        with gate:
            try:
                r = P.run(router, secs, lang="en", n_mcq=3, n_open=1, n_tf=1, workers=8, seed=i)
                if not r["questions"]:
                    bad.append((i, "no questions", r["meta"]["errors"][:2]))
            except Exception as e:
                bad.append((i, type(e).__name__, str(e)[:100]))
        lat.append(time.time() - t0)

    t0 = time.time()
    with ThreadPoolExecutor(VISITORS) as ex:
        list(ex.map(visitor, range(VISITORS)))
    lat.sort()
    print(f"{VISITORS} visitors, total {time.time() - t0:.1f}s, median {lat[len(lat) // 2]:.1f}s, p95 {lat[int(len(lat) * .95) - 1]:.1f}s, failures {len(bad)}")
    assert not bad, bad[:3]
    print("LOAD TEST PASSED")


if __name__ == "__main__":
    main()
