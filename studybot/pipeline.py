"""Core pipeline:

  sections -> analyze (summary + concepts) -> concept graph -> question generation
           -> VERIFICATION (evidence quote check + blind solver + ambiguity check)
           -> exam-style profile + topic scoring -> expected questions

Design rule: nothing is shown to the student unless it is backed by a verbatim
quote from the PDF *and* an independent solver reaches the same answer.
"""
from __future__ import annotations

import hashlib
import random
import re
from concurrent.futures import ThreadPoolExecutor, as_completed
from typing import Callable

from .llm import LLM, FatalLLMError
from .safety import scrub
from .pdf_reader import Section

Progress = Callable[[float, str], None]

# splits past-exam text into one chunk per question: blank lines, or lines starting "Q1." / "2)" / "Question 3:"
EXAM_SPLIT = r"\n\s*\n|\n(?=\s*(?:q(?:uestion)?\s*\d+|\d+)\s*[.):\-])"

_KEEP = ("Keep every technical term, symbol, formula, unit and acronym exactly in English (you may add a short "
         "explanation after it). Any quotation copied from the source text ('evidence') MUST stay verbatim in the "
         "source's own language - never translate it. JSON keys stay in English.")
LANGS = {
    "en": "Write in clear, simple English.",
    "ar": "Write all explanations, summaries, questions and answer options in Modern Standard Arabic (simple, clear "
          "Fusha, suitable for university students). " + _KEEP,
    "ar_eg": "Write all explanations, summaries, questions and answer options in simple, friendly Egyptian Arabic "
             "(Egyptian colloquial, the way a friendly tutor explains to a student in Cairo). " + _KEEP,
}
LANG_NAMES = {"en": "English", "ar": "Arabic (MSA)", "ar_eg": "Arabic (Egyptian)"}
BLOOM = ["remember", "understand", "apply", "analyze"]


# ----------------------------------------------------------------------------- helpers
def _norm(s: str) -> list[str]:
    return re.findall(r"[\w\u0600-\u06FF]+", s.lower())


def evidence_score(quote: str, source: str) -> float:
    """Fraction of the quote's word-bigrams that occur in the source (1.0 = verbatim)."""
    q, s = _norm(quote), _norm(source)
    if len(q) < 3:
        return 0.0
    qb = {tuple(q[i:i + 2]) for i in range(len(q) - 1)}
    sb = {tuple(s[i:i + 2]) for i in range(len(s) - 1)}
    return len(qb & sb) / len(qb)


def jaccard(a: str, b: str) -> float:
    x, y = set(_norm(a)), set(_norm(b))
    return len(x & y) / len(x | y) if x | y else 0.0


def qid(text: str) -> str:
    return hashlib.md5(text.strip().lower().encode(), usedforsecurity=False).hexdigest()[:10]


def _as_list(x) -> list:
    return x if isinstance(x, list) else []


def _clip(n, lo, hi, default):
    try:
        return max(lo, min(hi, int(n)))
    except (TypeError, ValueError):
        return default


def ask(llm: LLM, system: str, user: str, max_tokens: int, required: tuple = (), **kw) -> dict:
    """Call the model. Routers also get `required` (answers missing these keys are treated as truncated/invalid and
    retried on the next model) and `avoid` (prefer a different model than the one that wrote the questions)."""
    if getattr(llm, "supports_avoid", False):
        return llm.json(system, user, max_tokens, required=required, **kw)
    return llm.json(system, user, max_tokens)


# ----------------------------------------------------------------------------- 1. analysis
ANALYZE_SYS = """You are a meticulous university teaching assistant. Work ONLY from the text provided.
Never add facts that are not in the text. {lang}"""

ANALYZE_USER = """Section title: {title}

TEXT:
\"\"\"
{text}
\"\"\"

Return JSON:
{{
 "summary_short": "one sentence",
 "summary_points": ["5-8 concise bullet points covering everything exam-relevant"],
 "concepts": [
   {{"name": "term as written in the text (English)", "definition": "1-2 sentences",
     "formula": "formula or empty string", "importance": 1-5,
     "related": ["names of other concepts in this text it depends on / contrasts with"]}}
 ],
 "common_mistakes": ["typical student misunderstandings about this material"]{visual_fields}
}}
Importance 5 = definitely examinable (definitions, laws, formulas, procedures, comparisons)."""


VISUAL_FIELDS = """,
 "diagram": {{"title": "what the diagram shows", "nodes": ["3-10 short labels, each a thing named in the text"],
   "edges": [["from label", "to label", "short relation, e.g. causes / is part of / leads to"]]}} or null if the text has no process/structure worth drawing,
 "table": {{"title": "what is compared", "columns": ["first column header", "..."], "rows": [["cell", "..."]]}} or null if the text compares nothing"""


def _txt(x, n=60) -> str:
    return re.sub(r"\s+", " ", str(x)).strip()[:n]


def clean_diagram(d) -> dict | None:
    """Model output is untrusted: keep only well-formed, bounded nodes/edges whose endpoints exist."""
    if not isinstance(d, dict):
        return None
    nodes = []
    for n in _as_list(d.get("nodes"))[:12]:
        t = _txt(n if not isinstance(n, dict) else n.get("label", ""), 40)
        if t and t not in nodes:
            nodes.append(t)
    edges = []
    for e in _as_list(d.get("edges"))[:20]:
        if isinstance(e, (list, tuple)) and len(e) >= 2:
            a, b = _txt(e[0], 40), _txt(e[1], 40)
            if a in nodes and b in nodes and a != b:
                edges.append([a, b, _txt(e[2], 30) if len(e) > 2 else ""])
    if len(nodes) < 3 or not edges:
        return None
    return {"title": _txt(d.get("title", ""), 80), "nodes": nodes, "edges": edges}


def clean_table(t) -> dict | None:
    if not isinstance(t, dict):
        return None
    cols = [_txt(c, 40) for c in _as_list(t.get("columns"))[:6]]
    if len(cols) < 2 or not all(cols):
        return None
    rows = []
    for r in _as_list(t.get("rows"))[:12]:
        if isinstance(r, (list, tuple)):
            cells = [_txt(c, 120) for c in r[:len(cols)]]
            if len(cells) == len(cols) and any(cells):
                rows.append(cells)
    return {"title": _txt(t.get("title", ""), 80), "columns": cols, "rows": rows} if rows else None


def diagram_dot(d: dict) -> str:
    lines = ["digraph G {", 'rankdir=LR; bgcolor="transparent"; node [shape=box, style="rounded,filled", fillcolor="#e8f0fe", '
             'color="#4a6fa5", fontname="DejaVu Sans"]; edge [color="#7d8fb3", fontcolor="#7d8fb3", fontname="DejaVu Sans", fontsize=10];']
    for n in d["nodes"]:
        lines.append(f"{_dq(n)};")
    for a, b, r in d["edges"]:
        lines.append(f'{_dq(a)} -> {_dq(b)}' + (f' [label={_dq(r)}]' if r else "") + ";")
    return "\n".join(lines + ["}"])


def analyze_section(llm: LLM, sec: Section, lang: str, visual: bool = False) -> dict:
    d = ask(llm, ANALYZE_SYS.format(lang=LANGS[lang]),
            ANALYZE_USER.format(title=sec.title, text=sec.text, visual_fields=VISUAL_FIELDS if visual else ""),
            4500 if visual else 3500, ("summary_short", "concepts"))
    concepts = []
    for c in _as_list(d.get("concepts")):
        if isinstance(c, dict) and c.get("name"):
            concepts.append({
                "name": str(c["name"]).strip(), "definition": str(c.get("definition", "")).strip(),
                "formula": str(c.get("formula", "") or "").strip(),
                "importance": _clip(c.get("importance"), 1, 5, 3),
                "related": [str(r).strip() for r in _as_list(c.get("related"))],
                "section": sec.index})
    return {"index": sec.index, "title": sec.title, "pages": [sec.page_start, sec.page_end], "unit": sec.unit,
            "summary_short": str(d.get("summary_short", "")),
            "summary_points": [str(p) for p in _as_list(d.get("summary_points"))],
            "common_mistakes": [str(p) for p in _as_list(d.get("common_mistakes"))],
            "concepts": concepts,
            "diagram": clean_diagram(d.get("diagram")) if visual else None,
            "table": clean_table(d.get("table")) if visual else None}


def merge_concepts(per_section: list[dict]) -> list[dict]:
    merged: dict[str, dict] = {}
    for sec in per_section:
        for c in sec["concepts"]:
            key = " ".join(_norm(c["name"]))
            if not key:
                continue
            m = merged.setdefault(key, {**c, "sections": [], "mentions": 0, "related": []})
            m["sections"] = sorted(set(m["sections"] + [c["section"]]))
            m["mentions"] += 1
            m["importance"] = max(m["importance"], c["importance"])
            if len(c["definition"]) > len(m["definition"]):
                m["definition"] = c["definition"]
            m["formula"] = m["formula"] or c["formula"]
            m["related"] = sorted(set(m["related"]) | set(c["related"]))
    for m in merged.values():
        m.pop("section", None)
    return sorted(merged.values(), key=lambda c: (-c["importance"], c["name"].lower()))


def _dq(s: str) -> str:
    """Quote a string for Graphviz DOT (escape backslashes and quotes, flatten newlines)."""
    return '"' + str(s).replace("\\", "\\\\").replace('"', '\\"').replace("\n", " ") + '"'


def graph_dot(concepts: list[dict], max_nodes: int = 45) -> str:
    top = concepts[:max_nodes]
    names = {" ".join(_norm(c["name"])): c["name"] for c in top}
    lines = ["digraph G {", 'rankdir=LR; node [shape=box, style="rounded,filled", fontname="Helvetica"];']
    shade = {5: "#f4a261", 4: "#f6c177", 3: "#e9edc9", 2: "#e5e5e5", 1: "#f5f5f5"}
    for c in top:
        lines.append(f'{_dq(c["name"])} [fillcolor="{shade.get(c["importance"], "#eeeeee")}"];')
    seen = set()
    for c in top:
        for r in c["related"]:
            k = " ".join(_norm(r))
            if k in names and names[k] != c["name"] and (c["name"], names[k]) not in seen:
                seen.add((c["name"], names[k]))
                lines.append(f'{_dq(c["name"])} -> {_dq(names[k])};')
    lines.append("}")
    return "\n".join(lines)


OVERALL_SYS = "You write exam-revision overviews. Use only the provided section summaries. {lang}"
OVERALL_USER = """Section summaries:
{items}

Return JSON: {{"overview": "a 6-10 sentence summary of the whole document",
"key_takeaways": ["8-12 must-remember points"],
"revision_order": ["section titles in the best order to revise, hardest/most important first"]}}"""


def overall_summary(llm: LLM, per_section: list[dict], lang: str) -> dict:
    items = "\n".join(f"- {s['title']}: {s['summary_short']}" for s in per_section)
    d = ask(llm, OVERALL_SYS.format(lang=LANGS[lang]), OVERALL_USER.format(items=items), 2000, ("overview",))
    return {"overview": str(d.get("overview", "")),
            "key_takeaways": [str(x) for x in _as_list(d.get("key_takeaways"))],
            "revision_order": [str(x) for x in _as_list(d.get("revision_order"))]}


def cheat_sheet(concepts: list[dict]) -> dict:
    return {
        "definitions": [{"term": c["name"], "text": c["definition"]} for c in concepts if c["definition"]][:60],
        "formulas": [{"term": c["name"], "formula": c["formula"]} for c in concepts if c["formula"]],
    }


# ----------------------------------------------------------------------------- 2. exam style + topic scoring
EXAM_SYS = "You analyse past university exams to learn the instructor's style. {lang}"
EXAM_USER = """PAST EXAM TEXT:
\"\"\"
{text}
\"\"\"
Return JSON: {{
 "type_mix": {{"mcq": 0-1, "true_false": 0-1, "short": 0-1, "essay": 0-1, "calculation": 0-1}},
 "difficulty": "easy|medium|hard",
 "avg_question_words": number,
 "style_notes": ["how the instructor phrases questions, typical verbs, e.g. 'define', 'compare', 'calculate'"],
 "recurring_topics": ["topics/terms that appear repeatedly"]
}}"""


def analyze_exams(llm: LLM, exam_text: str, lang: str) -> dict:
    d = ask(llm, EXAM_SYS.format(lang=LANGS[lang]), EXAM_USER.format(text=exam_text[:14000]), 1500, ("type_mix",))
    return {"type_mix": d.get("type_mix") or {}, "difficulty": str(d.get("difficulty", "medium")),
            "avg_question_words": d.get("avg_question_words", 0),
            "style_notes": [str(x) for x in _as_list(d.get("style_notes"))],
            "recurring_topics": [str(x) for x in _as_list(d.get("recurring_topics"))]}


def score_topics(concepts: list[dict], exam_text: str = "", exam_profile: dict | None = None) -> list[dict]:
    """Transparent score in [0,1]:  0.45*importance + 0.25*coverage + 0.30*exam signal.
    exam signal = share of past-exam paragraphs mentioning the concept (+ LLM recurring-topic hit)."""
    paras = [p for p in re.split(EXAM_SPLIT, exam_text, flags=re.I) if p.strip()] if exam_text else []
    para_tokens = [set(_norm(p)) for p in paras]
    recurring = " ".join((exam_profile or {}).get("recurring_topics", [])).lower()
    max_m = max((c["mentions"] for c in concepts), default=1)
    out = []
    for c in concepts:
        toks = set(_norm(c["name"]))
        hit = sum(1 for pt in para_tokens if toks and len(toks & pt) / len(toks) >= 0.6) / len(para_tokens) if para_tokens else 0.0
        exam_sig = min(1.0, hit * 4) if para_tokens else 0.0
        if c["name"].lower() in recurring:
            exam_sig = min(1.0, exam_sig + 0.4)
        cov = (len(c["sections"]) / max(1, max(len(x["sections"]) for x in concepts))) * 0.5 + (c["mentions"] / max_m) * 0.5
        w_exam = 0.30 if para_tokens else 0.0
        score = 0.45 * (c["importance"] / 5) + 0.25 * cov + w_exam * exam_sig
        score /= (0.45 + 0.25 + w_exam)
        out.append({"concept": c["name"], "score": round(score, 3), "importance": c["importance"],
                    "exam_signal": round(exam_sig, 2), "sections": c["sections"]})
    return sorted(out, key=lambda x: -x["score"])


# ----------------------------------------------------------------------------- 3. question generation
GEN_SYS = """You are a senior examiner. You write questions ONLY from the supplied text.
Every question MUST include "evidence": a VERBATIM quote (8-40 words, copied exactly, in the source language)
from the text that proves the correct answer. If the text cannot support a question, do not write it.
{lang}"""

GEN_USER = """Section: {title}
Key concepts: {concepts}
Typical student mistakes: {mistakes}
{style}
TEXT:
\"\"\"
{text}
\"\"\"

Write {n_mcq} MCQs, {n_open} open questions (mix of short-answer, compare/explain, and calculation where the text has formulas)
and {n_tf} true/false.
Bloom mix target: remember 30%, understand 30%, apply 25%, analyze 15%.

MCQ rules: exactly 4 options, exactly ONE defensible correct option, distractors must come from realistic
mistakes (use the typical mistakes above, near-miss values, swapped terms) - never silly or "all of the above".
Return JSON:
{{"questions": [
 {{"type": "mcq", "bloom": "remember|understand|apply|analyze", "concept": "concept name",
   "question": "...", "options": [{{"text": "...", "why_wrong": "why a student might pick it / why it's wrong (empty for correct)"}}, x4],
   "answer_index": 0-3, "explanation": "why correct", "evidence": "verbatim quote"}},
 {{"type": "short|essay|calculation", "bloom": "...", "concept": "...", "question": "...",
   "model_answer": "complete model answer", "marking_points": ["..."], "likelihood_reason": "why an examiner would ask this",
   "evidence": "verbatim quote"}},
 {{"type": "true_false", "bloom": "...", "concept": "...", "question": "statement", "answer_bool": true,
   "explanation": "...", "evidence": "verbatim quote"}}
]}}"""


def _style_block(profile: dict | None) -> str:
    if not profile:
        return ""
    return ("INSTRUCTOR STYLE (imitate it): difficulty=%s; type mix=%s; notes=%s\n" %
            (profile.get("difficulty"), profile.get("type_mix"), "; ".join(profile.get("style_notes", []))))


def generate_for_section(llm: LLM, sec: Section, analysis: dict, lang: str, n_mcq: int, n_open: int,
                         n_tf: int, profile: dict | None, rng: random.Random) -> list[dict]:
    # short sections get fewer questions, otherwise the model pads with weak / invented ones
    ratio = min(1.0, len(sec.text) / 2500)
    n_mcq, n_open, n_tf = max(1, round(n_mcq * ratio)), round(n_open * ratio), round(n_tf * ratio)
    d = ask(llm, GEN_SYS.format(lang=LANGS[lang]),
            GEN_USER.format(title=sec.title, concepts=", ".join(c["name"] for c in analysis["concepts"][:20]),
                            mistakes="; ".join(analysis["common_mistakes"][:6]), style=_style_block(profile),
                            text=sec.text, n_mcq=n_mcq, n_open=n_open, n_tf=n_tf), 7000, ("questions",))
    gen_model = getattr(llm, "last_backend", None)
    out = []
    for q in _as_list(d.get("questions")):
        if not isinstance(q, dict) or not q.get("question") or not q.get("evidence"):
            continue
        q = dict(q)
        q["section"] = sec.index
        q["bloom"] = q.get("bloom") if q.get("bloom") in BLOOM else "understand"
        if q.get("type") == "mcq":
            opts = [o for o in _as_list(q.get("options")) if isinstance(o, dict) and o.get("text")]
            ai = q.get("answer_index")
            if len(opts) != 4 or not isinstance(ai, int) or not 0 <= ai < 4:
                continue
            if len({o["text"].strip().lower() for o in opts}) < 4:      # duplicate options
                continue
            correct = opts[ai]
            rng.shuffle(opts)                                            # kill position bias
            q["options"] = opts
            q["answer_index"] = opts.index(correct)
        elif q.get("type") == "true_false":
            ab = q.get("answer_bool")
            if isinstance(ab, str) and ab.strip().lower() in ("true", "false"):
                ab = ab.strip().lower() == "true"
            if not isinstance(ab, bool):
                continue
            q["answer_bool"] = ab
        elif q.get("type") not in ("short", "essay", "calculation"):
            continue
        q["id"] = qid(q["question"])
        q["gen_model"] = gen_model
        out.append(q)
    return out


# ----------------------------------------------------------------------------- 4. verification
SOLVE_SYS = """You are a student solving an exam using ONLY the supplied text. You do not know any answer key.
For each MCQ pick the single best option. For each TRUE/FALSE statement decide whether it is true according to the text.
Also report whether any OTHER MCQ option is also defensible and whether the text actually allows answering."""
SOLVE_USER = """TEXT:
\"\"\"
{text}
\"\"\"

QUESTIONS:
{qs}

Return JSON: {{"results": [{{"id": "...", "choice": 0-3 for an MCQ, or true/false for a TRUE/FALSE statement,
"also_defensible": [indices of other acceptable MCQ options, usually empty],
"answerable_from_text": true|false}}]}}"""


def _choice(r: dict | None):
    """Normalise the solver's answer: ints stay ints (never bool), '2' -> 2, 'true' -> True."""
    c = (r or {}).get("choice")
    if isinstance(c, str):
        s = c.strip().lower()
        c = int(s) if s.isdigit() else True if s == "true" else False if s == "false" else None
    return c


def verify_section(llm: LLM, sec: Section, questions: list[dict], min_evidence: float = 0.8) -> list[dict]:
    """Evidence check for every question; a blind solver call for MCQ and true/false.
    Open questions only get the evidence check (q['checks'] says exactly what was verified)."""
    checkable = [q for q in questions if q["type"] in ("mcq", "true_false")]
    solved: dict[str, dict] = {}
    gen = solver = None
    if checkable:
        block = "\n".join(
            (f'[{q["id"]}] {q["question"]}\n' + "\n".join(f"  {i}. {o['text']}" for i, o in enumerate(q["options"])))
            if q["type"] == "mcq" else f'[{q["id"]}] TRUE/FALSE: {q["question"]}'
            for q in checkable)
        gen = next((q.get("gen_model") for q in questions if q.get("gen_model")), None)
        d = ask(llm, SOLVE_SYS, SOLVE_USER.format(text=sec.text, qs=block), 3000, ("results",), avoid=gen)
        solver = getattr(llm, "last_backend", None)
        solved = {str(r.get("id")): r for r in _as_list(d.get("results")) if isinstance(r, dict)}
    for q in questions:
        ev = evidence_score(q["evidence"], sec.text)
        flags, checks = [], ["evidence"]
        if ev < min_evidence:
            flags.append("evidence_not_found_in_pdf")
        conf = 0.5 * ev
        if q["type"] in ("mcq", "true_false"):
            r = solved.get(q["id"])
            c = _choice(r)
            if q["type"] == "mcq":
                agree = isinstance(c, int) and not isinstance(c, bool) and c == q["answer_index"]
                ambiguous = bool(r) and bool(_as_list(r.get("also_defensible")))
            else:
                agree = isinstance(c, bool) and c == q["answer_bool"]
                ambiguous = False
            answerable = bool(r) and r.get("answerable_from_text", True) is not False
            if not agree:
                flags.append("solver_disagrees")
            if ambiguous:
                flags.append("multiple_defensible_answers")
            if not answerable:
                flags.append("not_answerable_from_text")
            conf += 0.35 * agree + 0.15 * (not ambiguous)
            checks.append("blind_solver" if not (gen and solver and gen != solver) else "blind_solver_other_model")
            q["solver_model"] = solver
        else:
            conf += 0.5                                   # open questions: evidence is the only check
        q["confidence"] = round(conf, 3)
        q["checks"] = checks
        q["flags"] = flags
        q["verified"] = not flags
    return questions


def dedupe(questions: list[dict], thr: float = 0.7) -> list[dict]:
    kept: list[dict] = []
    for q in sorted(questions, key=lambda x: -x.get("confidence", 0)):
        if all(jaccard(q["question"], k["question"]) < thr for k in kept):
            kept.append(q)
    return kept


# ----------------------------------------------------------------------------- 5. orchestration
def run(llm: LLM, sections: list[Section], *, lang: str = "en", n_mcq: int = 6, n_open: int = 2,
        n_tf: int = 2, exam_text: str = "", progress: Progress | None = None, workers: int = 8,
        seed: int = 7, visual: bool = False) -> dict:
    prog = progress or (lambda p, m: None)
    rng = random.Random(seed)
    total = len(sections)

    errors: list[str] = []

    def safe(label: str, fn, default):
        """One failed call must not throw away the whole (paid-for) run. Fatal errors still abort."""
        try:
            return fn()
        except FatalLLMError:
            raise
        except Exception as e:
            errors.append(f"{label}: {e}")
            return default

    def empty_analysis(s: Section) -> dict:
        return {"index": s.index, "title": s.title, "pages": [s.page_start, s.page_end], "summary_short": "",
                "summary_points": [], "common_mistakes": [], "concepts": [], "failed": True}

    exam_profile = None
    if exam_text.strip():
        prog(0.02, "Learning the instructor's exam style…")
        exam_profile = safe("exam style analysis", lambda: analyze_exams(llm, exam_text, lang), None)

    prog(0.05, "Analysing sections and generating verified questions…")

    def job(i: int) -> tuple[dict, list[dict]]:
        """One section end to end (analyse -> generate -> verify), so a fast model never waits for a slow section."""
        sec = sections[i]
        an = safe(f"analysis of '{sec.title}'", lambda: analyze_section(llm, sec, lang, visual), empty_analysis(sec))

        def work() -> list[dict]:
            qs = generate_for_section(llm, sec, an, lang, n_mcq, n_open, n_tf, exam_profile, random.Random(seed + i))
            return verify_section(llm, sec, qs)       # if verification fails nothing is shown (fail closed)
        return an, safe(f"questions for '{sec.title}'", work, [])

    analyses: list[dict] = [empty_analysis(s) for s in sections]
    per_q: list[list[dict]] = [[] for _ in sections]
    ex = ThreadPoolExecutor(max(1, min(workers, total or 1)))
    try:
        futs = {ex.submit(job, i): i for i in range(total)}
        for k, f in enumerate(as_completed(futs)):
            i = futs[f]
            analyses[i], per_q[i] = f.result()          # FatalLLMError propagates and aborts the run
            prog(0.05 + 0.85 * (k + 1) / total, f"Finished section {k + 1}/{total}")
    finally:
        ex.shutdown(wait=False, cancel_futures=True)
    all_q: list[dict] = [q for qs in per_q for q in qs]
    concepts = merge_concepts(analyses)
    prog(0.92, "Writing the overall summary…")
    overall = safe("overall summary", lambda: overall_summary(llm, analyses, lang),
                   {"overview": "", "key_takeaways": [], "revision_order": []})

    topics = score_topics(concepts, exam_text, exam_profile)
    tscore = {t["concept"].lower(): t["score"] for t in topics}
    all_q = dedupe(all_q)
    for q in all_q:
        q["topic_score"] = tscore.get(str(q.get("concept", "")).lower(), 0.0)
    accepted = [q for q in all_q if q["verified"]]
    rejected = [q for q in all_q if not q["verified"]]
    accepted.sort(key=lambda q: (-q["topic_score"], -q["confidence"]))
    if total and not all_q and not concepts:
        raise RuntimeError("Nothing could be generated. First error: " + (errors[0] if errors else "unknown"))
    prog(1.0, "Done")
    return scrub({
        "meta": {"sections": total, "lang": lang, "llm_calls": getattr(llm, "calls", None),
                 "generated": len(all_q), "accepted": len(accepted), "rejected": len(rejected),
                 "had_exam_style": bool(exam_profile), "visual": visual, "errors": errors},
        "overall": overall, "sections": analyses, "concepts": concepts, "graph_dot": graph_dot(concepts),
        "cheat_sheet": cheat_sheet(concepts), "topics": topics, "exam_profile": exam_profile,
        "questions": accepted, "rejected": rejected,
        "expected": [q for q in accepted if q["type"] in ("short", "essay", "calculation")][:25],
    })
