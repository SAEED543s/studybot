"""Structure-aware PDF reading: headings -> sections -> size-limited chunks.

Uses pdfplumber (font sizes give us real headings). Falls back to page-based
sections for slide decks / PDFs without a clear heading hierarchy, and to OCR
for scanned pages when pytesseract is installed.
"""
from __future__ import annotations

import io
import re
import shutil
from collections import Counter
from dataclasses import dataclass, field
from functools import lru_cache

import pdfplumber

MAX_CHARS = 6000          # max characters sent to the LLM per chunk
MIN_PAGE_CHARS = 40       # below this a page is treated as scanned
GROUP_TARGET = 4000       # slide decks / headingless PDFs: pages are grouped up to ~this many chars


@dataclass
class Section:
    title: str
    page_start: int
    page_end: int
    text: str
    index: int = 0
    unit: str = "p."          # how locations are shown: p. / slide / sheet / part

    def to_dict(self) -> dict:
        return self.__dict__.copy()


@lru_cache(maxsize=1)
def ocr_available() -> bool:
    if not shutil.which("tesseract"):
        return False
    try:
        import pytesseract  # noqa: F401
        return True
    except Exception:
        return False


def _ocr_page(page) -> str:
    if not ocr_available():          # don't waste time rendering the page if OCR can't run
        return ""
    try:
        import pytesseract
        img = page.to_image(resolution=200).original
        return pytesseract.image_to_string(img, lang="eng+ara")
    except Exception:
        try:
            import pytesseract
            img = page.to_image(resolution=200).original
            return pytesseract.image_to_string(img)
        except Exception:
            return ""


def _page_lines(page) -> list[dict]:
    """Group words into lines with their dominant font size / boldness."""
    words = page.extract_words(extra_attrs=["size", "fontname"], keep_blank_chars=False,
                               use_text_flow=False)
    lines: list[dict] = []
    for w in sorted(words, key=lambda w: (round(w["top"] / 3), w["x0"])):
        if lines and abs(lines[-1]["top"] - w["top"]) < 3:
            ln = lines[-1]
            ln["words"].append(w["text"])
            ln["sizes"].append(w["size"])
            ln["bold"].append("bold" in w["fontname"].lower() or "black" in w["fontname"].lower())
        else:
            lines.append({"top": w["top"], "words": [w["text"]], "sizes": [w["size"]],
                          "bold": ["bold" in w["fontname"].lower() or "black" in w["fontname"].lower()]})
    out = []
    for ln in lines:
        out.append({
            "text": " ".join(ln["words"]).strip(),
            "size": sum(ln["sizes"]) / len(ln["sizes"]),
            "bold": sum(ln["bold"]) >= max(1, len(ln["bold"]) * 0.6),
        })
    return out


def _clean(text: str) -> str:
    text = re.sub(r"[ \t]+", " ", text)
    text = re.sub(r"\n{3,}", "\n\n", text)
    return text.strip()


def group_units(units: list[tuple[int, str]], unit: str = "p.") -> list[Section]:
    """Group consecutive (location, text) units (pages, slides, sheets...) up to ~GROUP_TARGET chars each."""
    groups: list[list[tuple[int, str]]] = []
    cur: list[tuple[int, str]] = []
    chars = 0
    for loc, t in units:
        if not t.strip():
            continue
        if cur and chars + len(t) > GROUP_TARGET:
            groups.append(cur)
            cur, chars = [], 0
        cur.append((loc, t))
        chars += len(t)
    if cur:
        groups.append(cur)
    out = []
    for g in groups:
        first = next((ln.strip() for ln in g[0][1].splitlines() if ln.strip()), f"{unit} {g[0][0]}")
        out.append(Section(first[:80], g[0][0], g[-1][0], "\n".join(t for _, t in g), unit=unit))
    return out


def split_oversize(sections: list[Section]) -> list[Section]:
    """Clean text and split sections longer than MAX_CHARS on line boundaries; renumber."""
    final: list[Section] = []
    for s in sections:
        s.text = _clean(s.text)
        if len(s.text) <= MAX_CHARS:
            final.append(s)
            continue
        buf, part = "", 1
        for p in s.text.split("\n"):
            if len(buf) + len(p) > MAX_CHARS and buf:
                final.append(Section(f"{s.title} (part {part})", s.page_start, s.page_end, buf.strip(), unit=s.unit))
                buf, part = "", part + 1
            buf += p + "\n"
        if buf.strip():
            final.append(Section(f"{s.title} (part {part})" if part > 1 else s.title,
                                 s.page_start, s.page_end, buf.strip(), unit=s.unit))
    for i, s in enumerate(final):
        s.index = i
    return final


def read_pdf(data: bytes, max_pages: int | None = None) -> tuple[list[Section], dict]:
    """Return (sections, info). info has page count, scanned/empty pages, method used."""
    pages_lines: list[list[dict]] = []
    scanned = empty = 0
    total_pages = 0
    with pdfplumber.open(io.BytesIO(data)) as pdf:
        total_pages = len(pdf.pages)
        for page in pdf.pages[:max_pages]:
            lines = _page_lines(page)
            if sum(len(l["text"]) for l in lines) < MIN_PAGE_CHARS:
                ocr = _ocr_page(page)
                if ocr.strip():
                    scanned += 1
                    lines = [{"text": t.strip(), "size": 0.0, "bold": False}
                             for t in ocr.splitlines() if t.strip()]
                elif not lines:
                    empty += 1            # image-only page and no OCR available: content is lost
            pages_lines.append(lines)
            try:
                page.flush_cache()        # keep memory flat on big decks
            except Exception:
                pass

    sizes = Counter()
    for lines in pages_lines:
        for l in lines:
            if l["size"]:
                sizes[round(l["size"], 1)] += len(l["text"])
    body = sizes.most_common(1)[0][0] if sizes else 0.0

    def is_heading(l: dict) -> bool:
        t = l["text"]
        if not body or not (3 <= len(t) <= 90) or t.endswith((".", ",", ";")):
            return False
        return l["size"] >= body * 1.18 or (l["bold"] and l["size"] >= body and len(t.split()) <= 10)

    sections: list[Section] = []
    cur: Section | None = None
    heading_count = 0
    for pno, lines in enumerate(pages_lines, start=1):
        for l in lines:
            if is_heading(l):
                heading_count += 1
                if cur and len(cur.text.strip()) > 80:
                    sections.append(cur)
                    cur = Section(l["text"], pno, pno, "")
                elif cur:                     # tiny section: merge heading into it
                    cur.title += " / " + l["text"]
                else:
                    cur = Section(l["text"], pno, pno, "")
            else:
                if cur is None:
                    cur = Section("Introduction", pno, pno, "")
                cur.text += l["text"] + "\n"
                cur.page_end = pno
    if cur and cur.text.strip():
        sections.append(cur)

    method = "headings"
    # Fallback: no usable hierarchy (slides, scans) -> group pages
    if heading_count < 2 or len(sections) < 2:
        method = "pages"
        sections = []
        sections = group_units([(pno, "\n".join(l["text"] for l in ls))
                                for pno, ls in enumerate(pages_lines, start=1)])

    final = split_oversize(sections)
    info = {"pages": total_pages, "pages_read": len(pages_lines), "scanned_pages": scanned,
            "empty_pages": empty, "truncated": bool(max_pages and total_pages > max_pages),
            "method": method, "sections": len(final), "chars": sum(len(s.text) for s in final)}
    return final, info
