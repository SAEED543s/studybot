import os
import sys
import tempfile
import time

sys.path.insert(0, os.path.dirname(os.path.dirname(__file__)))
sys.path.insert(0, os.path.dirname(__file__))
from fake_providers import Fake  # noqa: E402

import test_pipeline as T  # noqa: E402
from studybot import pipeline as P  # noqa: E402
from studybot.llm import FatalLLMError, parse_json  # noqa: E402
from studybot.pdf_reader import read_pdf  # noqa: E402
from studybot.router import Backend, BusyError, RouterLLM, build_router  # noqa: E402

PROMPT_SYS = "You are a meticulous university teaching assistant. Work ONLY from the text provided.\nWrite in clear English."
PROMPT_USER = 'Section title: X\n\nTEXT:\n"""\nA fuzzy set is a set whose elements have degrees of membership between zero and one. Support is another thing entirely.\n"""\n'


def mk(servers, **kw):
    bs = [Backend("p%d" % i, "model-%d" % i, s.url, "k", **kw) for i, s in enumerate(servers)]
    return RouterLLM(bs, timeout=10, max_wait=kw.get("max_wait", 3) if False else 3)


def test_parse():
    assert parse_json('<think>x { y }</think>```json\n{"a": 1}\n```') == {"a": 1}
    assert parse_json('Here you go: {"a": [1, 2]} thanks') == {"a": [1, 2]}
    cut = '{"questions": [{"q": "one", "n": [1,2]}, {"q": "two"}, {"q": "thr'
    assert parse_json(cut) == {"questions": [{"q": "one", "n": [1, 2]}, {"q": "two"}]}, parse_json(cut)
    for bad in ("no json at all", "[1,2,3]"):
        try:
            parse_json(bad)
            raise SystemExit("should fail: " + bad)
        except ValueError:
            pass


def test_failover():
    limit, garbage, think, ok = Fake("limit"), Fake("garbage"), Fake("think"), Fake("ok")
    r = mk([limit, garbage, think, ok])
    d = r.json(PROMPT_SYS, PROMPT_USER)
    assert "summary_short" in d and r.last_backend == "p2/model-2", r.last_backend   # 'think' answer parsed, 'ok' unused
    st = {x["model"]: x for x in r.status()}
    assert st["p0/model-0"]["state"].startswith("cooling") and st["p1/model-1"]["bad_json"] == 1
    hits = limit.hits
    r.json(PROMPT_SYS, PROMPT_USER)
    assert limit.hits == hits, "a cooling model must not be hit again"
    print("failover OK ->", r.last_backend)


def test_required_keys():
    r = mk([Fake("trunc"), Fake("ok")])
    d = r.json(PROMPT_SYS, PROMPT_USER, required=("summary_short", "concepts", "common_mistakes"))
    assert r.last_backend == "p1/model-1" and "common_mistakes" in d, "truncated answer must move on to the next model"


def test_avoid_and_busy_and_auth():
    a, b = Fake("ok"), Fake("ok")
    r = mk([a, b])
    r.json(PROMPT_SYS, PROMPT_USER, avoid="p0/model-0")
    assert r.last_backend == "p1/model-1", "solver must prefer a different model"
    only = mk([Fake("ok")])
    only.json(PROMPT_SYS, PROMPT_USER, avoid="p0/model-0")
    assert only.last_backend == "p0/model-0", "falls back to same model when it is the only one"
    t = time.time()
    try:
        mk([Fake("daily"), Fake("down")]).json(PROMPT_SYS, PROMPT_USER)
        raise SystemExit("expected BusyError")
    except BusyError as e:
        print("busy OK:", str(e)[:60], f"({time.time() - t:.1f}s)")
    bad = mk([Fake("auth"), Fake("ok")])
    bad.json(PROMPT_SYS, PROMPT_USER)
    assert bad.status()[0]["state"].startswith("disabled") and bad.last_backend == "p1/model-1"
    only_auth = mk([Fake("auth")])
    try:
        only_auth.json(PROMPT_SYS, PROMPT_USER)
        raise SystemExit("expected BusyError")
    except BusyError:
        pass


def test_discovery_and_vision():
    models = [{"id": "whisper-large-v3"}, {"id": "llama-3.1-8b-instant", "context_length": 131072},
              {"id": "openai/gpt-oss-120b"}, {"id": "llama-guard-4"}, {"id": "qwen/qwen3-32b"},
              {"id": "meta/llama-3.3-70b-versatile"}, {"id": "tiny-model", "context_length": 4096}]
    g = Fake("ok", models)
    orm = Fake("ok", [{"id": "paid/model", "pricing": {"prompt": "0.5", "completion": "1"}},
                      {"id": "x/free-model:free", "pricing": {"prompt": "0", "completion": "0"}}])
    gem = Fake("ok", [{"id": "models/gemini-2.5-flash"}, {"id": "models/gemini-embedding-001"}])
    env = {"GROQ_API_KEY": "k", "GROQ_BASE_URL": g.url, "OPENROUTER_API_KEY": "k", "OPENROUTER_BASE_URL": orm.url,
           "GEMINI_API_KEY": "k", "GEMINI_BASE_URL": gem.url, "CEREBRAS_API_KEY": "k", "CEREBRAS_BASE_URL": "http://127.0.0.1:1/v1"}
    r = build_router(env, per_provider=3)
    names = [b.name for b in r.backends]
    print("discovered:", names)
    assert names[:3] == ["groq/openai/gpt-oss-120b", "groq/qwen/qwen3-32b", "groq/meta/llama-3.3-70b-versatile"], names
    assert not any(x in n for n in names for x in ("whisper", "guard", "tiny", "embedding", "paid/"))
    assert "openrouter/x/free-model:free" in names and "gemini/gemini-2.5-flash" in names
    assert not any(n.startswith("cerebras") for n in names), "unreachable provider must be skipped, not crash"
    assert r.has_vision() and "Bode plot" in r.describe_image(b"\x89PNG....")
    # a pinned model list skips discovery
    r2 = build_router({"GROQ_API_KEY": "k", "GROQ_BASE_URL": "http://127.0.0.1:1/v1", "GROQ_MODELS": "a,b"})
    assert [b.model for b in r2.backends] == ["a", "b"]
    # new providers: custom endpoint, keyless gating, fallback models when /models is missing
    cu = Fake("ok", [{"id": "acme-big"}])
    envx = {"CUSTOM_PROVIDERS": f"acme|{cu.url}|secret|acme-big;bad|notaurl|x", "COHERE_API_KEY": "k",
            "COHERE_BASE_URL": "http://127.0.0.1:1/v1", "ZHIPU_API_KEY": "k", "ZHIPU_BASE_URL": "http://127.0.0.1:1/v1"}
    rx = build_router(envx)
    nx = [b.name for b in rx.backends]
    assert "acme/acme-big" in nx and not any(n.startswith("bad") for n in nx), nx
    assert [n for n in nx if n.startswith("zhipu")] == ["zhipu/glm-4.7-flash", "zhipu/glm-4.5-flash"], nx
    assert not any(n.startswith(("llm7", "pollinations")) for n in nx), "keyless providers must be opt-in"
    _f = Fake("ok", [{"id": "deepseek-r1"}])
    ry = build_router({"ENABLE_KEYLESS_PROVIDERS": "1", "LLM7_BASE_URL": _f.url, "POLLINATIONS_BASE_URL": _f.url})
    assert any(b.provider == "llm7" for b in ry.backends) or ry.report, ry.report
    # paid fallback only when explicitly enabled
    assert not build_router({"OPENAI_API_KEY": "x", "OPENAI_MODEL": "m"}).backends
    assert build_router({"OPENAI_API_KEY": "x", "OPENAI_MODEL": "m", "ALLOW_PAID_FALLBACK": "1"}).backends[0].provider == "openai"


def test_full_pipeline_through_router():
    d = tempfile.mkdtemp()
    pdf = os.path.join(d, "t.pdf")
    T.make_pdf(pdf)
    secs, _ = read_pdf(open(pdf, "rb").read())
    limit, garbage, trunc, ok = Fake("limit"), Fake("garbage"), Fake("trunc"), Fake("ok")
    r = mk([limit, garbage, trunc, ok])
    res = P.run(r, secs, lang="en", n_mcq=5, n_open=1, n_tf=2, exam_text="Q1. Explain the centroid method.", workers=3)
    m = res["meta"]
    print("pipeline via router:", {k: m[k] for k in ("accepted", "rejected", "errors")})
    assert m["accepted"] >= 5 and not m["errors"], m
    assert all(q["verified"] for q in res["questions"])
    assert any(q.get("gen_model") for q in res["questions"])


if __name__ == "__main__":
    test_parse(); test_failover(); test_required_keys(); test_avoid_and_busy_and_auth(); test_discovery_and_vision(); test_full_pipeline_through_router()
    print("ROUTER TESTS PASSED")
