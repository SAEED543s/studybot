import json, re, sys, tempfile, os
sys.path.insert(0, os.path.dirname(os.path.dirname(__file__)))
from reportlab.lib.pagesizes import A4
from reportlab.pdfgen import canvas

from studybot.pdf_reader import read_pdf
from studybot import pipeline as P
from studybot.srs import Tracker
from studybot.exporter import to_markdown, to_anki_csv

DOC = {
 "Fuzzy Sets": ["A fuzzy set is a set whose elements have degrees of membership between zero and one.",
                "The membership function maps each element of the universe of discourse to a value in the interval [0,1].",
                "A crisp set allows only full membership or no membership at all, unlike a fuzzy set.",
                "The support of a fuzzy set contains every element whose membership degree is greater than zero."],
 "Mamdani Model": ["The Mamdani model uses fuzzy sets in both the antecedent and the consequent of each rule.",
                   "Defuzzification converts the aggregated output fuzzy set into a single crisp number.",
                   "The centroid method computes the centre of gravity of the aggregated output membership function.",
                   "Fuzzification maps crisp input values to degrees of membership in the input fuzzy sets."],
}

def make_pdf(path):
    c = canvas.Canvas(path, pagesize=A4)
    y = 800
    for title, lines in DOC.items():
        c.setFont("Helvetica-Bold", 20); c.drawString(50, y, title); y -= 35
        c.setFont("Helvetica", 11)
        for ln in lines * 3:
            c.drawString(50, y, ln); y -= 16
        y -= 25
        if y < 200: c.showPage(); y = 800
    c.save()

class MockLLM:
    """Deterministic fake model; deliberately emits one hallucinated and one wrong-key question."""
    calls = 0
    def json(self, system, user, max_tokens=0):
        self.calls += 1
        if "analyse past university exams" in system:
            return {"type_mix": {"mcq": .5, "short": .5}, "difficulty": "medium", "avg_question_words": 14,
                    "style_notes": ["asks to define then compare"], "recurring_topics": ["centroid method"]}
        if "teaching assistant" in system:
            text = user.split('"""')[1]
            sents = [s.strip() for s in re.split(r"(?<=\.)\s+", text) if len(s.split()) > 6]
            uniq = list(dict.fromkeys(sents))
            concepts = []
            for s in uniq[:4]:
                m = re.match(r"(?:The |A )?([A-Za-z ]+?) (?:is|uses|converts|computes|maps|allows|contains)", s)
                if m: concepts.append({"name": m.group(1), "definition": s, "formula": "", "importance": 4, "related": ["Defuzzification"]})
            return {"summary_short": uniq[0], "summary_points": uniq[:5], "concepts": concepts, "common_mistakes": ["confusing crisp and fuzzy"]}
        if "overviews" in system:
            return {"overview": "Fuzzy logic overview.", "key_takeaways": ["a", "b"], "revision_order": ["Fuzzy Sets"]}
        if "senior examiner" in system:
            text = user.split('"""')[1]
            sents = list(dict.fromkeys(s.strip() for s in re.split(r"(?<=\.)\s+", text) if len(s.split()) > 8))
            qs = []
            for i, s in enumerate(sents[:3]):
                qs.append({"type": "mcq", "bloom": "understand", "concept": "Fuzzy set", "question": "According to the lecture, which statement about " + " ".join(s.split()[:9]) + " is correct?",
                           "options": [{"text": s, "why_wrong": ""}] + [{"text": f"Wrong option {j} for {i}", "why_wrong": "mistake"} for j in range(3)],
                           "answer_index": 0, "explanation": "Per text.", "evidence": s})
            qs.append({"type": "mcq", "bloom": "apply", "concept": "Fuzzy set", "question": "Hallucinated question about " + sents[0].split()[1] + " " + sents[0].split()[2] + " ?",
                       "options": [{"text": "x1", "why_wrong": ""}, {"text": "x2", "why_wrong": ""}, {"text": "x3", "why_wrong": ""}, {"text": "x4", "why_wrong": ""}],
                       "answer_index": 1, "explanation": "n/a", "evidence": "Quantum entanglement powers every fuzzy controller in submarines"})
            qs.append({"type": "mcq", "bloom": "apply", "concept": "Fuzzy set", "question": "Which option best matches the wording " + " ".join(sents[0].split()[3:8]) + " here?",
                       "options": [{"text": sents[0], "why_wrong": ""}] + [{"text": f"Other {j}", "why_wrong": ""} for j in range(3)],
                       "answer_index": 2, "explanation": "bad key", "evidence": sents[0]})
            qs.append({"type": "true_false", "bloom": "remember", "concept": "Fuzzy set", "question": sents[1],
                       "answer_bool": True, "explanation": "stated in text", "evidence": sents[1]})
            qs.append({"type": "true_false", "bloom": "remember", "concept": "Fuzzy set", "question": "NOT: " + sents[2],
                       "answer_bool": True, "explanation": "bad key", "evidence": sents[2]})
            qs.append({"type": "short", "bloom": "understand", "concept": "Centroid method", "question": "Explain the centroid method.",
                       "model_answer": sents[-1], "marking_points": ["centre of gravity"], "likelihood_reason": "core", "evidence": sents[-1]})
            return {"questions": qs}
        if "student solving an exam" in system:
            text = user.split('"""')[1]
            res = []
            for m in re.finditer(r"\[(\w+)\] (.*?)\n((?:  \d\. .*\n?)+)", user.split("QUESTIONS:")[1]):
                opts = re.findall(r"  (\d)\. (.*)", m.group(3))
                best = max(opts, key=lambda o: len(set(o[1].lower().split()) & set(text.lower().split())) / (len(o[1].split()) or 1))
                res.append({"id": m.group(1), "choice": int(best[0]), "also_defensible": [], "answerable_from_text": True})
            for m in re.finditer(r"\[(\w+)\] TRUE/FALSE: (.*)", user.split("QUESTIONS:")[1]):
                stmt = m.group(2).strip()
                res.append({"id": m.group(1), "choice": not stmt.startswith("NOT:"), "answerable_from_text": True})
            return {"results": res}
        if "Decide how to search" in system:
            return {"queries": ["membership function"], "papers": False}
        if "patient, precise tutor" in system:
            return {"answer": "A fuzzy set assigns every element a membership degree between zero and one in the universe of discourse.",
                    "qa": [{"question": "What is a membership degree?", "answer": "A number between zero and one."},
                           {"question": "Why use the centroid method?", "answer": "It computes the centre of gravity of the output shape."}],
                    "diagram": {"title": "Fuzzy flow", "nodes": ["Input", "Fuzzifier", "Rules", "Defuzzifier"],
                                "edges": [["Input", "Fuzzifier", ""], ["Fuzzifier", "Rules", "feeds"], ["Rules", "Defuzzifier", "output"]]},
                    "followups": ["What is a Mamdani controller?"]}
        raise AssertionError("unknown prompt")

def test_all():
    d = tempfile.mkdtemp(); pdf = os.path.join(d, "t.pdf"); make_pdf(pdf)
    secs, info = read_pdf(open(pdf, "rb").read())
    print("READER:", info, [s.title for s in secs])
    assert info["method"] == "headings" and [s.title for s in secs] == ["Fuzzy Sets", "Mamdani Model"]

    llm = MockLLM()
    r = P.run(llm, secs, lang="en", n_mcq=5, n_open=1, n_tf=2, exam_text="Q1. Explain the centroid method.\n\nQ2. Define a fuzzy set.", workers=2)
    print("META:", r["meta"])
    assert r["meta"]["rejected"] >= 6, "hallucinated + wrong-key questions must be rejected (x2 sections)"
    reasons = {f for q in r["rejected"] for f in q["flags"]}
    print("REJECT REASONS:", reasons)
    assert "evidence_not_found_in_pdf" in reasons and "solver_disagrees" in reasons
    assert all(q["verified"] and q["confidence"] > 0.9 for q in r["questions"])
    assert all(len({o["text"] for o in q["options"]}) == 4 for q in r["questions"] if q["type"] == "mcq")
    pos = {q["answer_index"] for q in r["questions"] if q["type"] == "mcq"}
    print("ANSWER POSITIONS USED:", pos); assert len(pos) > 1, "options should be shuffled"
    print("TOP TOPICS:", [(t["concept"], t["score"], t["exam_signal"]) for t in r["topics"][:3]])
    assert r["topics"][0]["score"] >= r["topics"][-1]["score"]
    assert "digraph" in r["graph_dot"]

    t = Tracker(os.path.join(d, "x.db")); t.load_questions("doc", r["questions"])
    batch = t.next_batch("doc", 3); assert len(batch) == 3
    t.record("doc", batch[0]["id"], False); t.record("doc", batch[1]["id"], True)
    print("WEAK:", t.weak_concepts("doc"))
    again = [q["id"] for q in t.next_batch("doc", 50)]
    assert batch[1]["id"] not in again, "correct card should be pushed to the future"
    md = to_markdown(r); assert "Expected questions" in md and len(to_anki_csv(r).splitlines()) == len(r["questions"])
    print("ALL TESTS PASSED")

def test_extras():
    from studybot.llm import FatalLLMError
    # exam splitting works with single-newline questions (was broken)
    exam = "Q1. Explain the centroid method.\nQ2. Define a fuzzy set.\n3) What is support?"
    import re as _re
    assert len([p for p in _re.split(P.EXAM_SPLIT, exam, flags=_re.I) if p.strip()]) == 3
    # graph escaping
    dot = P.graph_dot([{"name": 'Say "hi" \\ x', "importance": 5, "related": []}])
    assert '\\"hi\\"' in dot
    # slide-style PDF (no headings) -> grouped by size, not 2 pages each
    d = tempfile.mkdtemp(); pdf = os.path.join(d, "slides.pdf")
    c = canvas.Canvas(pdf, pagesize=A4)
    for i in range(12):
        c.setFont("Helvetica", 12)
        for k in range(6): c.drawString(50, 780 - 20 * k, f"Slide {i} point {k} about sensors and actuators in mechatronic systems")
        c.showPage()
    c.save()
    secs, info = read_pdf(open(pdf, "rb").read())
    print("SLIDES:", info["method"], len(secs)); assert info["method"] == "pages" and len(secs) < 6
    _, info2 = read_pdf(open(pdf, "rb").read(), max_pages=5); assert info2["truncated"] and info2["pages_read"] == 5

    class FailSome(MockLLM):
        def json(self, system, user, max_tokens=0):
            if "senior examiner" in system and "Mamdani" in user: raise RuntimeError("boom")
            return super().json(system, user, max_tokens)
    d2 = tempfile.mkdtemp(); pdf2 = os.path.join(d2, "t.pdf"); make_pdf(pdf2)
    secs2, _ = read_pdf(open(pdf2, "rb").read())
    r = P.run(FailSome(), secs2, lang="en", workers=2)
    assert r["meta"]["errors"] and r["questions"], "one failing section must not kill the run"

    class Fatal(MockLLM):
        def json(self, *a, **k): raise FatalLLMError("bad key")
    try:
        P.run(Fatal(), secs2, lang="en", workers=2); raise SystemExit("fatal error should propagate")
    except FatalLLMError: pass

    t = Tracker(os.path.join(d, "y.db"))
    t.load_questions("d", [{"id": "a", "type": "short", "question": "x"}, {"id": "b", "type": "mcq", "question": "y"}])
    assert [q["id"] for q in t.next_batch("d")] == ["b"], "open questions must not enter practice"
    print("EXTRAS PASSED")

if __name__ == "__main__":
    test_all(); test_extras()
