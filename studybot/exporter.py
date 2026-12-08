"""Exports: Markdown revision pack, Anki-importable CSV, raw JSON."""
from __future__ import annotations

import csv
import html
import io
import json

LETTERS = "ABCD"


def to_markdown(r: dict) -> str:
    o = r["overall"]
    md = ["# Study Pack", "", "## Overview", o["overview"], "", "## Key takeaways"]
    md += [f"- {t}" for t in o["key_takeaways"]]
    md += ["", "## Section summaries"]
    for s in r["sections"]:
        md += [f"### {s['title']} (p.{s['pages'][0]}-{s['pages'][1]})", s["summary_short"], ""]
        md += [f"- {p}" for p in s["summary_points"]]
        if s["common_mistakes"]:
            md += ["", "**Common mistakes:**"] + [f"- {m}" for m in s["common_mistakes"]]
        md.append("")
    md += ["## Cheat sheet", "### Formulas"] + [f"- **{f['term']}**: `{f['formula']}`" for f in r["cheat_sheet"]["formulas"]]
    md += ["", "### Definitions"] + [f"- **{d['term']}**: {d['text']}" for d in r["cheat_sheet"]["definitions"]]
    md += ["", "## Likely topics (ranked)"] + [f"{i+1}. {t['concept']} — {t['score']:.2f}" for i, t in enumerate(r["topics"][:15])]
    md += ["", "## Expected questions"]
    for i, q in enumerate(r["expected"], 1):
        md += [f"**Q{i}. {q['question']}**", f"*Model answer:* {q.get('model_answer', '')}",
               "*Marking points:* " + "; ".join(q.get("marking_points", [])), ""]
    md += ["## MCQs"]
    for i, q in enumerate([q for q in r["questions"] if q["type"] == "mcq"], 1):
        md.append(f"**{i}. {q['question']}**")
        md += [f"   {LETTERS[j]}. {o_['text']}" for j, o_ in enumerate(q["options"])]
        md += [f"   → **{LETTERS[q['answer_index']]}** — {q['explanation']}", ""]
    tf = [q for q in r["questions"] if q["type"] == "true_false"]
    if tf:
        md += ["## True / False"]
        for i, q in enumerate(tf, 1):
            md += [f"**{i}. {q['question']}** → **{q.get('answer_bool')}** — {q.get('explanation', '')}", ""]
    return "\n".join(md)


def _h(s) -> str:
    """Anki cards are HTML: escape '<' '>' '&' (math!) and keep line breaks."""
    return html.escape(str(s)).replace("\n", "<br>")


def to_anki_csv(r: dict) -> str:
    buf = io.StringIO()
    w = csv.writer(buf)
    for q in r["questions"]:
        if q["type"] == "mcq":
            front = _h(q["question"]) + "<br>" + "<br>".join(f"{LETTERS[i]}. {_h(o['text'])}" for i, o in enumerate(q["options"]))
            back = f"{LETTERS[q['answer_index']]}. {_h(q['options'][q['answer_index']]['text'])}<br>{_h(q['explanation'])}"
        elif q["type"] == "true_false":
            front, back = "True or False: " + _h(q["question"]), f"{q.get('answer_bool')}<br>{_h(q.get('explanation', ''))}"
        else:
            front, back = _h(q["question"]), _h(q.get("model_answer", ""))
        w.writerow([front, back, q.get("concept", "")])
    return buf.getvalue()


def to_json(r: dict) -> str:
    return json.dumps(r, ensure_ascii=False, indent=2)
