import io, os, sys
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
from studybot import pipeline as P
from studybot import report as R


def fake_result(ar=False):
    t = (lambda en, a: a if ar else en)
    dia = P.clean_diagram({"title": t("Flow", "مخطط التدفق"), "nodes": ["Input", "Fuzzifier", "Rules", "Output"],
                           "edges": [["Input", "Fuzzifier", t("goes to", "يدخل")], ["Fuzzifier", "Rules", ""], ["Rules", "Output", "x"], ["Bad", "Input", ""]]})
    tab = P.clean_table({"title": t("Compare", "مقارنة"), "columns": ["A", "B"], "rows": [["1", "2"], ["only one"]]})
    assert dia and len(dia["edges"]) == 3 and tab and len(tab["rows"]) == 1
    sec = {"index": 0, "title": t("Fuzzy Sets", "المجموعات الضبابية"), "pages": [1, 2], "unit": "page",
           "summary_short": t("Short summary.", "ملخص قصير للمجموعات الضبابية."), "summary_points": [t("Point <b>1</b> & more", "نقطة أولى مع Fuzzy set")],
           "common_mistakes": [t("Mixing up", "الخلط")], "concepts": [], "diagram": dia, "table": tab}
    concepts = [{"name": "Fuzzy set", "definition": t("def", "تعريف"), "formula": "mu(x)=1/(1+x^2)", "importance": 5, "related": ["Rules"], "sections": [0], "mentions": 1}]
    return {"overall": {"overview": t("Overview text", "نظرة عامة على المحاضرة"), "key_takeaways": [t("a", "أ")], "revision_order": []},
            "sections": [sec], "concepts": concepts, "graph_dot": P.graph_dot(concepts),
            "cheat_sheet": P.cheat_sheet(concepts), "topics": [{"concept": "Fuzzy set", "score": 0.9, "exam_signal": 1.0}],
            "expected": [{"type": "short", "question": t("Explain?", "اشرح؟"), "model_answer": t("Because", "لأن"), "marking_points": ["x"]}],
            "questions": [{"type": "mcq", "question": t("Q?", "سؤال؟"), "options": [{"text": f"o{i}"} for i in range(4)], "answer_index": 2, "explanation": "e"},
                          {"type": "true_false", "question": t("TF", "صح؟"), "answer_bool": False, "explanation": "e"}]}


def main():
    assert P.clean_diagram({"nodes": ["a"], "edges": []}) is None and P.clean_table("x") is None
    assert '"a\\"b"' == P._dq('a"b')
    for lang in ("en", "ar", "ar_eg"):
        r = fake_result(lang != "en")
        h = R.to_html(r, lang)
        assert ("&lt;b&gt;" in h or lang != "en") and ("dir=\"rtl\"" in h) == (lang != "en")
        pdf = R.to_pdf(r, lang)
        assert pdf[:4] == b"%PDF" and len(pdf) > 5000, lang
        dx = R.to_docx(r, lang)
        from docx import Document
        d = Document(io.BytesIO(dx))
        assert len(d.paragraphs) > 10 and len(d.tables) == 1 and len(d.inline_shapes) >= 2, (lang, len(d.inline_shapes))
        if lang != "en":
            assert any("المجموعات" in p.text for p in d.paragraphs)
            assert "<w:bidi/>" in d.paragraphs[2]._p.xml or "w:bidi" in d.paragraphs[2]._p.xml
        open(f"/tmp/claude-0/-home-claude/76047730-203d-5566-9a70-3203e24e6b1c/scratchpad/pack_{lang}.pdf", "wb").write(pdf)
    print("REPORT TESTS PASSED")


if __name__ == "__main__":
    main()
