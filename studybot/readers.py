"""Read (almost) any study file into Sections.

PDF, Word (.docx), PowerPoint (.pptx), Excel (.xlsx) / CSV, text / Markdown / HTML / JSON, images (OCR, plus an
optional vision model for diagrams), and ZIP archives of those. Everything ends up as the same `Section` objects, so
the rest of the pipeline (verification, questions, SRS...) is format-agnostic.
Audio/video are handled by audio.py (speech-to-text). Not supported (clear message): legacy .doc/.ppt/.xls, encrypted files.
"""
from __future__ import annotations

import csv
import io
import json
import re
import zipfile
from html.parser import HTMLParser
from pathlib import PurePosixPath
from typing import Callable

from .audio import MEDIA_EXT
from .pdf_reader import Section, group_units, ocr_available, read_pdf, split_oversize

IMAGE_EXT = {"png", "jpg", "jpeg", "webp", "bmp", "tif", "tiff", "gif"}
TEXT_EXT = {"txt", "md", "markdown", "rst", "log", "csv", "tsv", "json", "html", "htm"}
OFFICE_EXT = {"docx", "pptx", "xlsx"}
SUPPORTED_EXT = sorted({"pdf", "zip"} | IMAGE_EXT | TEXT_EXT | OFFICE_EXT | MEDIA_EXT)
DOC_EXT = sorted(set(SUPPORTED_EXT) - MEDIA_EXT)       # everything the document reader handles (audio/video go through audio.py)
LEGACY = {"doc": "docx", "ppt": "pptx", "xls": "xlsx", "rtf": "docx", "odt": "docx", "odp": "pptx", "ods": "xlsx"}

MAX_ZIP_MEMBERS = 40
MAX_UNCOMPRESSED = 300 * 1024 * 1024      # zip-bomb guard
MAX_ROWS, MAX_COLS = 400, 30
MAX_PICTURES = 20                          # OCR at most this many pictures embedded in one pptx/docx

Vision = Callable[[bytes, str], str]


def _ext(name: str) -> str:
    return name.rsplit(".", 1)[-1].lower() if "." in name else ""


def _info(kind: str, sections: list[Section], **kw) -> dict:
    d = {"kind": kind, "pages": kw.pop("pages", len(sections)), "pages_read": kw.pop("pages_read", len(sections)),
         "scanned_pages": 0, "empty_pages": 0, "truncated": False, "method": kind, "sections": len(sections),
         "chars": sum(len(s.text) for s in sections), "notes": []}
    d.update(kw)
    return d


def _check_zip(data: bytes) -> zipfile.ZipFile:
    try:
        z = zipfile.ZipFile(io.BytesIO(data))
    except zipfile.BadZipFile as e:
        raise ValueError("This file is corrupted or not a valid archive/Office document.") from e
    if sum(i.file_size for i in z.infolist()) > MAX_UNCOMPRESSED:
        raise ValueError("File expands to an unreasonable size (possible zip bomb) - rejected.")
    return z


def _ocr_image_bytes(blob: bytes) -> str:
    if not ocr_available():
        return ""
    try:
        import pytesseract
        from PIL import Image
        Image.MAX_IMAGE_PIXELS = 40_000_000          # decompression-bomb guard (error above 2x this)
        img = Image.open(io.BytesIO(blob))
        img.load()
        if img.mode not in ("RGB", "L"):
            img = img.convert("RGB")
        try:
            return pytesseract.image_to_string(img, lang="eng")
        except Exception:
            return pytesseract.image_to_string(img)
    except Exception:
        return ""


def _mime(blob: bytes) -> str:
    if blob[:3] == b"\xff\xd8\xff":
        return "image/jpeg"
    if blob[:4] == b"RIFF":
        return "image/webp"
    if blob[:3] == b"GIF":
        return "image/gif"
    return "image/png"


def _picture_text(blob: bytes, vision: Vision | None) -> str:
    """Text of an image: OCR first; a vision model (if configured) adds diagram/formula descriptions."""
    out = _ocr_image_bytes(blob).strip()
    if vision:
        try:
            v = vision(blob, _mime(blob)).strip()
            if v:
                out = (out + "\n[Image description] " + v).strip() if out and v not in out else (out or v)
        except Exception:
            pass
    return out


# ------------------------------------------------------------------------------------------------ formats
def _read_image(name: str, data: bytes, vision: Vision | None) -> tuple[list[Section], dict]:
    text = _picture_text(data, vision)
    if len(text.strip()) < 20:
        info = _info("image", [], pages=1, pages_read=1, empty_pages=1)
        info["notes"].append(f"{name}: no readable text found in this image"
                             + ("" if ocr_available() else " (OCR is not installed on this server)") + ".")
        return [], info
    secs = split_oversize([Section(name.rsplit(".", 1)[0][:80], 1, 1, text, unit="image")])
    return secs, _info("image", secs, pages=1, pages_read=1, scanned_pages=1)


def _read_docx(data: bytes, vision: Vision | None) -> tuple[list[Section], dict]:
    import docx
    _check_zip(data)
    d = docx.Document(io.BytesIO(data))
    blocks: list[tuple[str | None, str]] = []          # (heading or None, text)
    for item in d.iter_inner_content():
        if item.__class__.__name__ == "Paragraph":
            t = item.text.strip()
            if not t:
                continue
            st = (item.style.name or "").lower() if item.style is not None else ""
            blocks.append((t if st.startswith("heading") or st == "title" else None, t))
        else:                                           # table
            rows = [" | ".join(c.text.strip().replace("\n", " ") for c in r.cells) for r in item.rows]
            blocks.append((None, "\n".join(rows)))
    n_pics, pic_notes = 0, []
    for rel in d.part.rels.values():                    # embedded pictures
        if "image" in rel.reltype and n_pics < MAX_PICTURES:
            n_pics += 1
            t = _picture_text(rel.target_part.blob, vision)
            if len(t) > 20:
                blocks.append((None, "[Picture] " + t))
    heads = sum(1 for h, _ in blocks if h)
    if heads >= 2:
        secs: list[Section] = []
        cur = Section("Introduction", 1, 1, "", unit="part")
        for h, t in blocks:
            if h:
                if len(cur.text.strip()) > 80:
                    secs.append(cur)
                    cur = Section(h, len(secs) + 1, len(secs) + 1, "", unit="part")
                else:
                    cur.title = h if cur.title == "Introduction" else cur.title + " / " + h
            else:
                cur.text += t + "\n"
        if cur.text.strip():
            secs.append(cur)
        for i, s in enumerate(secs, 1):
            s.page_start = s.page_end = i
        method = "headings"
    else:
        secs = group_units([(i, t) for i, (_, t) in enumerate(blocks, 1)], "part")
        for i, s in enumerate(secs, 1):
            s.page_start = s.page_end = i
        method = "paragraphs"
    secs = split_oversize(secs)
    return secs, _info("docx", secs, method=method, notes=pic_notes)


def _shape_texts(shape, vision, pics: list[int], out: list[str]) -> None:
    from pptx.enum.shapes import MSO_SHAPE_TYPE
    if shape.shape_type == MSO_SHAPE_TYPE.GROUP:
        for s in shape.shapes:
            _shape_texts(s, vision, pics, out)
        return
    if getattr(shape, "has_text_frame", False) and shape.text_frame.text.strip():
        out.append(shape.text_frame.text.strip())
    if getattr(shape, "has_table", False) and shape.has_table:
        for r in shape.table.rows:
            out.append(" | ".join(c.text.strip().replace("\n", " ") for c in r.cells))
    if shape.shape_type == MSO_SHAPE_TYPE.PICTURE and pics[0] < MAX_PICTURES:
        pics[0] += 1
        t = _picture_text(shape.image.blob, vision)
        if len(t) > 20:
            out.append("[Picture] " + t)


def _read_pptx(data: bytes, vision: Vision | None) -> tuple[list[Section], dict]:
    from pptx import Presentation
    _check_zip(data)
    prs = Presentation(io.BytesIO(data))
    units, pics, empty = [], [0], 0
    for i, slide in enumerate(prs.slides, 1):
        parts: list[str] = []
        for sh in slide.shapes:
            _shape_texts(sh, vision, pics, parts)
        if slide.has_notes_slide and slide.notes_slide.notes_text_frame is not None:
            n = slide.notes_slide.notes_text_frame.text.strip()
            if n:
                parts.append("[Speaker notes] " + n)
        text = "\n".join(parts)
        if text.strip():
            units.append((i, text))
        else:
            empty += 1
    secs = split_oversize(group_units(units, "slide"))
    return secs, _info("pptx", secs, pages=len(prs.slides), empty_pages=empty, method="slides")


def _read_xlsx(data: bytes) -> tuple[list[Section], dict]:
    import openpyxl
    _check_zip(data)
    wb = openpyxl.load_workbook(io.BytesIO(data), read_only=True, data_only=True)
    units, notes = [], []
    for i, ws in enumerate(wb.worksheets, 1):
        rows = []
        for r, row in enumerate(ws.iter_rows(values_only=True)):
            if r >= MAX_ROWS:
                notes.append(f"Sheet '{ws.title}' truncated to {MAX_ROWS} rows.")
                break
            cells = ["" if v is None else str(v) for v in row[:MAX_COLS]]
            if any(c.strip() for c in cells):
                rows.append("\t".join(cells))
        if rows:
            units.append((i, f"Sheet: {ws.title}\n" + "\n".join(rows)))
    secs = split_oversize(group_units(units, "sheet"))
    return secs, _info("xlsx", secs, method="sheets", notes=notes)


def _decode(data: bytes) -> str:
    for enc in ("utf-8-sig", "utf-16", "cp1256", "latin-1"):
        try:
            return data.decode(enc)
        except (UnicodeDecodeError, UnicodeError):
            continue
    return data.decode("utf-8", errors="replace")


class _Html(HTMLParser):
    SKIP = {"script", "style", "noscript", "svg", "head"}

    def __init__(self):
        super().__init__()
        self.out: list[tuple[bool, str]] = []
        self.skip, self.head = 0, False

    def handle_starttag(self, tag, attrs):
        if tag in self.SKIP:
            self.skip += 1
        self.head = tag in ("h1", "h2", "h3")

    def handle_endtag(self, tag):
        if tag in self.SKIP and self.skip:
            self.skip -= 1
        if tag in ("h1", "h2", "h3"):
            self.head = False

    def handle_data(self, data):
        if not self.skip and data.strip():
            self.out.append((self.head, data.strip()))


def _by_headings(blocks: list[tuple[bool, str]], unit: str = "part") -> list[Section]:
    secs, cur = [], Section("Introduction", 1, 1, "", unit=unit)
    for is_h, t in blocks:
        if is_h:
            if len(cur.text.strip()) > 80:
                secs.append(cur)
                cur = Section(t[:80], len(secs) + 1, len(secs) + 1, "", unit=unit)
            else:
                cur.title = t[:80] if cur.title == "Introduction" else (cur.title + " / " + t)[:80]
        else:
            cur.text += t + "\n"
    if cur.text.strip():
        secs.append(cur)
    for i, s in enumerate(secs, 1):
        s.page_start = s.page_end = i
    return secs


def _read_text(name: str, data: bytes) -> tuple[list[Section], dict]:
    ext = _ext(name)
    raw = _decode(data)
    if ext in ("html", "htm"):
        p = _Html()
        p.feed(raw)
        blocks = p.out
        secs = _by_headings(blocks) if sum(1 for h, _ in blocks if h) >= 2 else \
            group_units([(i, t) for i, (_, t) in enumerate(blocks, 1)], "part")
    elif ext in ("md", "markdown"):
        blocks = [(bool(re.match(r"#{1,3}\s", ln)), re.sub(r"^#{1,3}\s+", "", ln)) for ln in raw.splitlines() if ln.strip()]
        secs = _by_headings(blocks) if sum(1 for h, _ in blocks if h) >= 2 else \
            group_units([(i, t) for i, (_, t) in enumerate(blocks, 1)], "part")
    elif ext in ("csv", "tsv"):
        rows = list(csv.reader(io.StringIO(raw), delimiter="\t" if ext == "tsv" else ","))[:MAX_ROWS]
        secs = group_units([(1, "\n".join("\t".join(c[:MAX_COLS]) for c in rows))], "sheet")
    elif ext == "json":
        try:
            raw = json.dumps(json.loads(raw), ensure_ascii=False, indent=1)
        except ValueError:
            pass
        secs = group_units([(i, ln) for i, ln in enumerate(raw.splitlines(), 1)], "part")
    else:
        secs = group_units([(i, ln) for i, ln in enumerate(raw.splitlines(), 1)], "part")
    for i, s in enumerate(secs, 1):                      # group_units uses line numbers; show part numbers instead
        s.page_start = s.page_end = i
    secs = split_oversize(secs)
    return secs, _info("text", secs, method="text")


# ------------------------------------------------------------------------------------------------ dispatcher
def read_any(name: str, data: bytes, max_pages: int | None = None, vision: Vision | None = None,
             _depth: int = 0) -> tuple[list[Section], dict]:
    """Return (sections, info) for any supported file. Raises ValueError with a user-friendly message otherwise."""
    ext = _ext(name)
    if ext in LEGACY:
        raise ValueError(f"'.{ext}' is an old format. Save it as .{LEGACY[ext]} (File > Save As) and upload again.")
    if ext == "pdf":
        secs, info = read_pdf(data, max_pages=max_pages)
        info.setdefault("kind", "pdf")
        info.setdefault("notes", [])
        return secs, info
    if ext in OFFICE_EXT:
        try:
            return {"docx": lambda: _read_docx(data, vision), "pptx": lambda: _read_pptx(data, vision),
                    "xlsx": lambda: _read_xlsx(data)}[ext]()
        except ValueError:
            raise
        except Exception as e:
            raise ValueError(f"Could not open this .{ext} file (damaged or password-protected?): {e}") from e
    if ext in IMAGE_EXT:
        return _read_image(name, data, vision)
    if ext in TEXT_EXT:
        return _read_text(name, data)
    if ext == "zip":
        if _depth:
            raise ValueError("Nested ZIP archives are not supported.")
        z = _check_zip(data)
        allsecs: list[Section] = []
        info = _info("zip", [], pages=0, pages_read=0)
        members = [m for m in z.infolist() if not m.is_dir() and "__MACOSX" not in m.filename
                   and not PurePosixPath(m.filename).name.startswith(".")]
        if len(members) > MAX_ZIP_MEMBERS:
            info["notes"].append(f"Archive has {len(members)} files; only the first {MAX_ZIP_MEMBERS} were read.")
        for m in members[:MAX_ZIP_MEMBERS]:
            try:
                secs, i2 = read_any(PurePosixPath(m.filename).name, z.read(m), max_pages, vision, _depth=1)
            except ValueError as e:
                info["notes"].append(f"{m.filename}: {e}")
                continue
            for s in secs:
                s.title = f"{PurePosixPath(m.filename).name}: {s.title}"[:90]
            allsecs += secs
            for k in ("pages", "pages_read", "scanned_pages", "empty_pages"):
                info[k] += i2.get(k, 0)
            info["notes"] += i2.get("notes", [])
            info["truncated"] |= i2.get("truncated", False)
        for i, s in enumerate(allsecs):
            s.index = i
        info.update(sections=len(allsecs), chars=sum(len(s.text) for s in allsecs))
        return allsecs, info
    if ext in MEDIA_EXT:
        raise ValueError("Audio/video files are transcribed separately when you press Generate.")
    raise ValueError(f"Unsupported file type '.{ext}'. Supported: {', '.join('.' + e for e in SUPPORTED_EXT)}.")
