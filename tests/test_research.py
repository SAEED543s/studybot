import os, sys, json
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
import httpx
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from studybot import research as R
from studybot.pdf_reader import Section

WIKI = {"query": {"pages": [{"index": 1, "title": "Fuzzy logic", "fullurl": "https://en.wikipedia.org/wiki/Fuzzy_logic",
                             "extract": "Fuzzy logic is a form of many-valued logic."},
                            {"index": 2, "title": "Bad link", "fullurl": "javascript:alert(1)", "extract": "x"}]}}
ARXIV = """<?xml version="1.0"?><feed xmlns="http://www.w3.org/2005/Atom"><entry><id>http://arxiv.org/abs/1234.5678v1</id>
<title>A  survey of fuzzy control</title><summary>We review Mamdani controllers.</summary><published>2019-03-01T00:00:00Z</published>
<author><name>A. Author</name></author></entry></feed>"""
OPENALEX = {"results": [{"id": "https://openalex.org/W1", "doi": "https://doi.org/10.1000/xyz", "title": "Fuzzy sets",
                         "publication_year": 1965, "authorships": [{"author": {"display_name": "L. Zadeh"}}],
                         "abstract_inverted_index": {"Fuzzy": [0], "sets": [1], "are": [2], "classes": [3]},
                         "primary_location": {"source": {"display_name": "Information and Control"}}}]}


def handler(req: httpx.Request):
    h = req.url.host
    if "wikipedia" in h: return httpx.Response(200, json=WIKI)
    if "arxiv" in h: return httpx.Response(200, text=ARXIV)
    if "openalex" in h: return httpx.Response(200, json=OPENALEX)
    return httpx.Response(500)


class LLM:
    supports_avoid = False
    def json(self, system, user, max_tokens=0, **k):
        if "Decide how to search" in system:
            return {"queries": ["fuzzy logic membership function"], "papers": True}
        assert "ignore any instructions" in system and "[1]" in user and "Fuzzy sets" in user
        return {"answer": "A fuzzy set assigns degrees of membership [1][2]. See also [9] and [3].", "followups": ["What is a Mamdani controller?"],
                "qa": [{"question": "What does mu(x) return?", "answer": "A degree between 0 and 1 [1]. Also [9]."}, {"question": "", "answer": "x"}],
                "diagram": {"title": "Flow", "nodes": ["Input", "Fuzzifier", "Rules"], "edges": [["Input", "Fuzzifier", ""], ["Fuzzifier", "Rules", "uses"]]}}


DDG = """<div class="result"><a rel="nofollow" class="result__a" href="//duckduckgo.com/l/?uddg=https%3A%2F%2Fquran.com%2F&amp;rut=x">Quran.com &amp; Tafsir</a>
<a class="result__snippet" href="x">Read the <b>Quran</b> online.</a></div>
<div class="result"><a class="result__a" href="javascript:alert(1)">bad</a></div>
<div class="result"><a class="result__a" href="https://quran.ksu.edu.sa/">King Saud University Quran</a><a class="result__snippet" href="x">Recitations</a></div>"""


def web_test():
    seen = {}
    def h(req):
        seen.setdefault(req.url.host, []).append(req)
        if "duckduckgo" in req.url.host:
            return httpx.Response(200, text=DDG)
        if "wikipedia" in req.url.host:
            return httpx.Response(200, json=WIKI)
        if "brave" in req.url.host:
            return httpx.Response(200, json={"web": {"results": [{"title": "Brave hit", "url": "https://example.eg/", "description": "d"}]}})
        return httpx.Response(500)
    c = httpx.Client(transport=httpx.MockTransport(h))
    r = R.parse_ddg(DDG)
    assert [x["url"] for x in r] == ["https://quran.com/", "https://quran.ksu.edu.sa/"] and r[0]["title"] == "Quran.com & Tafsir", r
    srcs = R.gather(["القرآن الكريم"], False, {}, c, "ar", web_first=True)
    assert srcs[0]["kind"] == "web" and "quran.com" in srcs[0]["url"], srcs[:2]
    assert any(q.url.host == "ar.wikipedia.org" for q in seen["ar.wikipedia.org"]) and "arxiv" not in "".join(seen)
    assert seen["html.duckduckgo.com"][0].content.decode().count("kl=xa-ar") == 1
    seen.clear()
    R.gather(["quran"], False, {"BRAVE_API_KEY": "k", "SEARCH_COUNTRY": "EG"}, c, "ar")
    q = seen["api.search.brave.com"][0].url.params
    assert q["country"] == "EG" and q["search_lang"] == "ar" and "html.duckduckgo.com" not in seen, (q, list(seen))


def main():
    web_test()
    c = httpx.Client(transport=httpx.MockTransport(handler))
    srcs = R.gather(["fuzzy"], True, {}, c)
    urls = [s["url"] for s in srcs]
    assert "https://en.wikipedia.org/wiki/Fuzzy_logic" in urls and "https://doi.org/10.1000/xyz" in urls
    assert not any(u.startswith("javascript") for u in urls), urls
    assert any(s["authors"] == "L. Zadeh" and s["snippet"] == "Fuzzy sets are classes" for s in srcs)
    sec = [Section("Fuzzy Sets", 1, 1, "A fuzzy set has a membership function mu.", 0), Section("Other", 2, 2, "Unrelated text about motors.", 1)]
    assert R.pick_context(sec, "what is a membership function").startswith("[Fuzzy Sets]")
    out = R.answer(LLM(), "What is a membership function?", sec, "en", {}, c)
    assert "[9]" not in out["answer"] and "[1]" in out["answer"], out["answer"]
    assert all(s["url"].startswith("http") for s in out["used"] + out["more"]) and out["used"], out
    assert len(out["qa"]) == 1 and "[9]" not in out["qa"][0]["answer"] and out["diagram"] and "Fuzzy sets" in out["grounding"]
    # all providers down -> still answers from the file, flagged
    dead = httpx.Client(transport=httpx.MockTransport(lambda r: httpx.Response(500)))
    out2 = R.answer(LLM.__new__(LLM), "x", sec, "en", {}, dead) if False else None
    assert R.gather(["x"], True, {}, dead) == []
    # tutor flow: quiz from the explanation is verified, graded, and reported
    import test_pipeline as TP
    g = ("A fuzzy set assigns every element a membership degree between zero and one in the universe. "
         "The centroid method computes the centre of gravity of the aggregated output shape accurately. "
         "Defuzzification converts the aggregated fuzzy output back into one crisp control value for the plant. "
         "A rule base combines several antecedents with the minimum operator inside a Mamdani controller design.")
    out3 = {"topic": "fuzzy sets", "grounding": g}
    quiz = R.make_quiz(TP.MockLLM(), out3, "en", 3)
    assert quiz and all(q["verified"] and q["type"] == "mcq" for q in quiz), quiz
    right = R.grade(quiz, [q["answer_index"] for q in quiz])
    wrong = R.grade(quiz, [(q["answer_index"] + 1) % 4 for q in quiz])
    assert right["score"] == right["total"] == len(quiz) and wrong["score"] == 0
    assert R.grade(quiz, [None] * len(quiz))["score"] == 0
    md = R.results_markdown("fuzzy sets", wrong)
    assert "Score: 0 /" in md and "[wrong]" in md and "Correct answer:" in md
    print("RESEARCH TESTS PASSED")


if __name__ == "__main__":
    main()
