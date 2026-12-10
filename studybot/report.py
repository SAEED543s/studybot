"""Printable study pack: HTML -> PDF (WeasyPrint, correct Arabic shaping + RTL) and Word (python-docx, RTL aware).

Everything shown comes from the verified result dict. Diagrams are drawn by Graphviz from sanitised JSON and are
labelled as AI-drawn from the uploaded material.
"""
from __future__ import annotations

import html
import io
import shutil
import subprocess

from .pipeline import diagram_dot, graph_dot

LETTERS = "ABCD"
T = {
    "en": {"title": "Study Pack", "overview": "Overview", "take": "Key takeaways", "secs": "Section summaries",
           "mist": "Common mistakes", "map": "Concept map", "cheat": "Cheat sheet", "formulas": "Formulas",
           "defs": "Definitions", "topics": "Likely topics (ranked)", "exp": "Expected questions",
           "ans": "Model answer", "marks": "Marking points", "mcq": "Multiple-choice questions",
           "tf": "True / False", "true": "True", "false": "False", "ai": "Drawn by AI from your file - check against the source.",
           "unit": {"page": "p.", "slide": "slide ", "sheet": "sheet ", "min": "min "}, "chart": "Topic importance",
           "sec": "Section"},
    "ar": {"title": "حزمة المذاكرة", "overview": "نظرة عامة", "take": "أهم النقاط", "secs": "ملخصات الأقسام",
           "mist": "أخطاء شائعة", "map": "خريطة المفاهيم", "cheat": "ورقة المراجعة السريعة", "formulas": "القوانين",
           "defs": "التعريفات", "topics": "الموضوعات المتوقعة (مرتبة)", "exp": "الأسئلة المتوقعة",
           "ans": "الإجابة النموذجية", "marks": "نقاط التصحيح", "mcq": "أسئلة الاختيار من متعدد",
           "tf": "صح / خطأ", "true": "صح", "false": "خطأ", "ai": "رسم بالذكاء الاصطناعي من ملفك - راجعه مع المصدر.",
           "unit": {"page": "ص ", "slide": "شريحة ", "sheet": "ورقة ", "min": "دقيقة "}, "chart": "أهمية الموضوعات",
           "sec": "قسم"},
}
T["ar_eg"] = {**T["ar"], "title": "ملزمة المذاكرة", "take": "أهم حاجات تركز عليها", "mist": "غلطات بتتكرر",
              "cheat": "ورقة المراجعة السريعة", "exp": "الأسئلة اللي متوقع تيجي", "tf": "صح ولا غلط"}


def _t(lang: str) -> dict:
    return T.get(lang, T["en"])


def is_rtl(lang: str) -> bool:
    return lang in ("ar", "ar_eg")


def _loc(s: dict, tr: dict) -> str:
    a, b = s["pages"]
    u = tr["unit"].get(s.get("unit", "page"), "")
    return f"{u}{a}" if a == b else f"{u}{a}-{b}"


def dot_to_svg(dot: str) -> str | None:
    if not shutil.which("dot"):
        return None
    try:
        r = subprocess.run(["dot", "-Tsvg"], input=dot.encode(), capture_output=True, timeout=30)
        out = r.stdout.decode("utf-8", "replace")
        return out[out.index("<svg"):] if r.returncode == 0 and "<svg" in out else None
    except Exception:
        return None


def dot_to_png(dot: str) -> bytes | None:
    if not shutil.which("dot"):
        return None
    try:
        r = subprocess.run(["dot", "-Tpng", "-Gdpi=150"], input=dot.encode(), capture_output=True, timeout=30)
        return r.stdout if r.returncode == 0 and r.stdout[:4] == b"\x89PNG" else None
    except Exception:
        return None


def bars_svg(topics: list[dict], rtl: bool = False) -> str:
    """Topic-importance bar chart as plain SVG (no plotting dependency)."""
    rows = topics[:10]
    if not rows:
        return ""
    h = 26 * len(rows) + 10
    out = [f'<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 620 {h}" width="100%" font-family="DejaVu Sans, sans-serif" font-size="12">']
    for i, t in enumerate(rows):
        y = 5 + i * 26
        w = max(2, int(300 * float(t["score"])))
        out.append(f'<text x="205" y="{y + 15}" text-anchor="end" fill="#222">{html.escape(t["concept"][:32])}</text>')
        out.append(f'<rect x="212" y="{y + 2}" width="{w}" height="18" rx="3" fill="#4a6fa5"/>')
        out.append(f'<text x="{218 + w}" y="{y + 15}" fill="#222">{float(t["score"]):.2f}</text>')
    return "".join(out) + "</svg>"


def _e(x) -> str:
    return html.escape(str(x))


def to_html(r: dict, lang: str = "en") -> str:
    tr, rtl = _t(lang), is_rtl(lang)
    o = r["overall"]
    h = [f'<!doctype html><html lang="{"ar" if rtl else "en"}" dir="{"rtl" if rtl else "ltr"}"><head><meta charset="utf-8">'
         f'<title>{_e(tr["title"])}</title><style>{CSS}</style></head><body>',
         f'<h1>{_e(tr["title"])}</h1>']
    if o.get("overview"):
        h.append(f'<h2>{_e(tr["overview"])}</h2><p>{_e(o["overview"])}</p>')
    if o.get("key_takeaways"):
        h.append(f'<h2>{_e(tr["take"])}</h2><ul>' + "".join(f"<li>{_e(x)}</li>" for x in o["key_takeaways"]) + "</ul>")
    h.append(f'<h2>{_e(tr["secs"])}</h2>')
    for s in r["sections"]:
        h.append(f'<h3>{_e(s["title"])} <span class="loc">({_e(_loc(s, tr))})</span></h3><p>{_e(s["summary_short"])}</p>')
        if s["summary_points"]:
            h.append("<ul>" + "".join(f"<li>{_e(p)}</li>" for p in s["summary_points"]) + "</ul>")
        if s.get("diagram"):
            svg = dot_to_svg(diagram_dot(s["diagram"]))
            if svg:
                h.append(f'<figure>{svg}<figcaption>{_e(s["diagram"]["title"])} - {_e(tr["ai"])}</figcaption></figure>')
        if s.get("table"):
            tb = s["table"]
            h.append(f'<table><caption>{_e(tb["title"])} - {_e(tr["ai"])}</caption><tr>'
                     + "".join(f"<th>{_e(c)}</th>" for c in tb["columns"]) + "</tr>"
                     + "".join("<tr>" + "".join(f"<td>{_e(c)}</td>" for c in row) + "</tr>" for row in tb["rows"]) + "</table>")
        if s["common_mistakes"]:
            h.append(f'<p><b>{_e(tr["mist"])}</b></p><ul>' + "".join(f"<li>{_e(m)}</li>" for m in s["common_mistakes"]) + "</ul>")
    svg = dot_to_svg(r.get("graph_dot") or graph_dot(r["concepts"]))
    if svg and r["concepts"]:
        h.append(f'<h2>{_e(tr["map"])}</h2><figure class="wide">{svg}</figure>')
    cs = r["cheat_sheet"]
    h.append(f'<h2>{_e(tr["cheat"])}</h2>')
    if cs["formulas"]:
        h.append(f'<h3>{_e(tr["formulas"])}</h3><ul>' + "".join(
            f'<li><b>{_e(f["term"])}</b>: <code dir="ltr">{_e(f["formula"])}</code></li>' for f in cs["formulas"]) + "</ul>")
    if cs["definitions"]:
        h.append(f'<h3>{_e(tr["defs"])}</h3><ul>' + "".join(
            f'<li><b>{_e(d["term"])}</b>: {_e(d["text"])}</li>' for d in cs["definitions"]) + "</ul>")
    if r["topics"]:
        h.append(f'<h2>{_e(tr["topics"])}</h2><div dir="ltr">{bars_svg(r["topics"])}</div>')
    if r["expected"]:
        h.append(f'<h2>{_e(tr["exp"])}</h2>')
        for i, q in enumerate(r["expected"], 1):
            h.append(f'<div class="q"><p><b>{i}. {_e(q["question"])}</b></p><p><i>{_e(tr["ans"])}:</i> {_e(q.get("model_answer", ""))}</p>')
            if q.get("marking_points"):
                h.append(f'<p><i>{_e(tr["marks"])}:</i> {_e("; ".join(q["marking_points"]))}</p>')
            h.append("</div>")
    mcq = [q for q in r["questions"] if q["type"] == "mcq"]
    if mcq:
        h.append(f'<h2>{_e(tr["mcq"])}</h2>')
        for i, q in enumerate(mcq, 1):
            h.append(f'<div class="q"><p><b>{i}. {_e(q["question"])}</b></p><ol type="A">'
                     + "".join(f'<li>{_e(op["text"])}</li>' for op in q["options"]) + "</ol>"
                     f'<p class="a">{LETTERS[q["answer_index"]]} - {_e(q["explanation"])}</p></div>')
    tf = [q for q in r["questions"] if q["type"] == "true_false"]
    if tf:
        h.append(f'<h2>{_e(tr["tf"])}</h2>')
        for i, q in enumerate(tf, 1):
            h.append(f'<div class="q"><p><b>{i}. {_e(q["question"])}</b></p><p class="a">'
                     f'{_e(tr["true"] if q.get("answer_bool") else tr["false"])} - {_e(q.get("explanation", ""))}</p></div>')
    return "".join(h) + "</body></html>"


CSS = """
@page { size: A4; margin: 18mm 16mm; @bottom-center { content: counter(page); font-size: 9pt; color: #777; } }
body { font-family: "Noto Naskh Arabic", "Noto Sans Arabic", "DejaVu Sans", Arial, sans-serif; font-size: 11pt; line-height: 1.55; color: #1b1b1b; }
h1 { font-size: 22pt; color: #23406e; border-bottom: 2px solid #4a6fa5; padding-bottom: 4pt; }
h2 { font-size: 15pt; color: #23406e; margin-top: 18pt; page-break-after: avoid; }
h3 { font-size: 12pt; margin-top: 12pt; page-break-after: avoid; }
.loc { color: #777; font-weight: normal; font-size: 9pt; }
figure { margin: 8pt 0; text-align: center; page-break-inside: avoid; } figure svg { max-width: 100%; height: auto; }
figcaption, caption { font-size: 8.5pt; color: #777; }
table { border-collapse: collapse; width: 100%; margin: 8pt 0; page-break-inside: avoid; }
th, td { border: 1px solid #b8c4d6; padding: 4pt 6pt; text-align: start; } th { background: #e8f0fe; }
.q { page-break-inside: avoid; margin: 8pt 0; padding: 6pt 8pt; border-inline-start: 3px solid #4a6fa5; background: #f6f8fb; }
.a { color: #2d6a4f; } code { font-family: "DejaVu Sans Mono", monospace; background: #eee; padding: 0 3pt; }
"""


def to_pdf(r: dict, lang: str = "en") -> bytes:
    """Raises RuntimeError with a friendly message when WeasyPrint/Pango is not installed."""
    try:
        from weasyprint import HTML
    except Exception as e:                                       # ImportError or missing Pango/GObject libs (OSError)
        raise RuntimeError("PDF export is not available on this server (WeasyPrint/Pango missing). "
                           "Use the Word or HTML download instead.") from e
    return HTML(string=to_html(r, lang)).write_pdf()


# ----------------------------------------------------------------------------- Word
def _rtl_par(p) -> None:
    from docx.oxml import OxmlElement
    from docx.oxml.ns import qn
    ppr = p._p.get_or_add_pPr()
    ppr.append(OxmlElement("w:bidi"))
    for run in p.runs:
        rpr = run._r.get_or_add_rPr()
        rpr.append(OxmlElement("w:rtl"))
        rf = rpr.find(qn("w:rFonts"))
        if rf is None:
            rf = OxmlElement("w:rFonts")
            rpr.insert(0, rf)
        for a in ("w:cs", "w:ascii", "w:hAnsi"):
            rf.set(qn(a), "Arial")
    from docx.enum.text import WD_ALIGN_PARAGRAPH
    p.alignment = WD_ALIGN_PARAGRAPH.RIGHT


def to_docx(r: dict, lang: str = "en") -> bytes:
    from docx import Document
    from docx.shared import Inches
    tr, rtl = _t(lang), is_rtl(lang)
    doc = Document()

    def para(text="", style=None, bold=False):
        p = doc.add_paragraph(style=style)
        if text:
            run = p.add_run(str(text))
            run.bold = bold
        if rtl:
            _rtl_par(p)
        return p

    def head(text, level):
        h = doc.add_heading(str(text), level)
        if rtl:
            _rtl_par(h)

    def picture(png: bytes | None, caption: str):
        if png:
            doc.add_picture(io.BytesIO(png), width=Inches(6))
            para(caption)

    o = r["overall"]
    head(tr["title"], 0)
    if o.get("overview"):
        head(tr["overview"], 1)
        para(o["overview"])
    if o.get("key_takeaways"):
        head(tr["take"], 1)
        for x in o["key_takeaways"]:
            para(x, "List Bullet")
    head(tr["secs"], 1)
    for s in r["sections"]:
        head(f'{s["title"]} ({_loc(s, tr)})', 2)
        para(s["summary_short"])
        for p_ in s["summary_points"]:
            para(p_, "List Bullet")
        if s.get("diagram"):
            picture(dot_to_png(diagram_dot(s["diagram"])), f'{s["diagram"]["title"]} - {tr["ai"]}')
        if s.get("table"):
            tb = s["table"]
            para(f'{tb["title"]} - {tr["ai"]}')
            t = doc.add_table(rows=1, cols=len(tb["columns"]))
            t.style = "Table Grid"
            for i, c in enumerate(tb["columns"]):
                t.rows[0].cells[i].text = c
            for row in tb["rows"]:
                cells = t.add_row().cells
                for i, c in enumerate(row):
                    cells[i].text = c
            if rtl:
                from docx.oxml import OxmlElement
                t._tbl.tblPr.append(OxmlElement("w:bidiVisual"))
                for row in t.rows:
                    for cell in row.cells:
                        for p_ in cell.paragraphs:
                            _rtl_par(p_)
        if s["common_mistakes"]:
            para(tr["mist"], bold=True)
            for m in s["common_mistakes"]:
                para(m, "List Bullet")
    if r["concepts"]:
        head(tr["map"], 1)
        picture(dot_to_png(r.get("graph_dot") or graph_dot(r["concepts"])), "")
    cs = r["cheat_sheet"]
    head(tr["cheat"], 1)
    if cs["formulas"]:
        head(tr["formulas"], 2)
        for f in cs["formulas"]:
            para(f'{f["term"]}: {f["formula"]}', "List Bullet")
    if cs["definitions"]:
        head(tr["defs"], 2)
        for d in cs["definitions"]:
            para(f'{d["term"]}: {d["text"]}', "List Bullet")
    if r["topics"]:
        head(tr["topics"], 1)
        for i, t_ in enumerate(r["topics"][:15], 1):
            para(f'{i}. {t_["concept"]} - {float(t_["score"]):.2f}')
    if r["expected"]:
        head(tr["exp"], 1)
        for i, q in enumerate(r["expected"], 1):
            para(f'{i}. {q["question"]}', bold=True)
            para(f'{tr["ans"]}: {q.get("model_answer", "")}')
            if q.get("marking_points"):
                para(f'{tr["marks"]}: ' + "; ".join(q["marking_points"]))
    mcq = [q for q in r["questions"] if q["type"] == "mcq"]
    if mcq:
        head(tr["mcq"], 1)
        for i, q in enumerate(mcq, 1):
            para(f'{i}. {q["question"]}', bold=True)
            for j, op in enumerate(q["options"]):
                para(f'{LETTERS[j]}. {op["text"]}')
            para(f'{LETTERS[q["answer_index"]]} - {q["explanation"]}')
    tf = [q for q in r["questions"] if q["type"] == "true_false"]
    if tf:
        head(tr["tf"], 1)
        for i, q in enumerate(tf, 1):
            para(f'{i}. {q["question"]}', bold=True)
            para(f'{tr["true"] if q.get("answer_bool") else tr["false"]} - {q.get("explanation", "")}')
    buf = io.BytesIO()
    doc.save(buf)
    return buf.getvalue()
