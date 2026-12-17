import os, sys
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
from studybot.safety import scrub, scrub_text, safe_url
from studybot import admin as A


def main():
    ok = frozenset({"https://en.wikipedia.org/wiki/Fuzzy_logic"})
    # data-leak image and raw HTML are removed
    t = scrub_text("Answer ![x](https://evil.example/?d=SECRET) done <img src=x onerror=alert(1)> <script>x</script>")
    assert "evil" not in t and "<" not in t and "SECRET" not in t, t
    # links survive only when they came from a real search result
    t = scrub_text("See [Wikipedia](https://en.wikipedia.org/wiki/Fuzzy_logic) or [click](https://evil.example/login).", ok)
    assert "](https://en.wikipedia.org" in t and "evil" not in t and "click" in t, t
    assert "[link removed]" in scrub_text("go to https://evil.example/x now", ok, bare=True)
    assert "https://evil.example/x" in scrub_text("go to https://evil.example/x now")            # study packs keep URLs from the lecture
    assert "evil" not in scrub_text("[ref]: https://evil.example\ntext")
    # nested structures, internal dot source untouched
    d = scrub({"a": ["![i](http://e/x)ok", {"b": "<b>x</b>"}], "graph_dot": "digraph { a -> b }", "n": 3})
    assert d["a"][0] == "ok" and d["a"][1]["b"] == "x" and d["graph_dot"].startswith("digraph") and d["n"] == 3, d
    # URL cannot break out of a markdown link
    u = safe_url("http://a.example/)[Official](http://evil.example")
    assert u and ")" not in u and "[" not in u, u
    assert safe_url("javascript:alert(1)") == "" and safe_url("http://a b") == "" and safe_url("ftp://x") == ""
    # admin card escapes text
    assert "<script>" not in A.card("<script>", 1, "<b>")
    print("SAFETY TESTS PASSED")


if __name__ == "__main__":
    main()
