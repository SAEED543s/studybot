"""Audio / video / voice-note -> text sections.

The media is decoded with ffmpeg into small mono 32 kbps MP3 chunks (10 min each, ~2.4 MB) so it fits every free
speech-to-text API, the chunks are transcribed in parallel (the router fails over between Groq Whisper, Gemini and
Hugging Face Whisper), and the transcript becomes ordinary Sections - so verification, evidence quotes, questions,
summaries and exports work exactly as for a PDF.
"""
from __future__ import annotations

import os
import re
import shutil
import subprocess
import tempfile
from concurrent.futures import ThreadPoolExecutor, as_completed
from typing import Callable

from .pdf_reader import Section, group_units, split_oversize

AUDIO_EXT = {"mp3", "wav", "m4a", "aac", "ogg", "oga", "opus", "flac", "wma", "amr", "weba"}
VIDEO_EXT = {"mp4", "mov", "mkv", "avi", "m4v", "webm"}
MEDIA_EXT = AUDIO_EXT | VIDEO_EXT
SEGMENT_S = 600


def is_media(name: str) -> bool:
    return name.rsplit(".", 1)[-1].lower() in MEDIA_EXT if "." in name else False


def ffmpeg_exe() -> str:
    exe = shutil.which("ffmpeg")
    if exe:
        return exe
    try:
        import imageio_ffmpeg                       # pip wheel that bundles a static ffmpeg binary
        return imageio_ffmpeg.get_ffmpeg_exe()
    except Exception as e:
        raise ValueError("Audio/video support needs ffmpeg, which is not installed on this server.") from e


def split_audio(data: bytes, ext: str, max_minutes: int = 90) -> list[bytes]:
    """Decode any audio/video into <=10-minute mono MP3 chunks (first `max_minutes` only)."""
    ext = re.sub(r"[^a-z0-9]", "", ext.lower())[:5] or "bin"
    with tempfile.TemporaryDirectory() as d:
        src = os.path.join(d, f"in.{ext}")
        with open(src, "wb") as f:
            f.write(data)
        cmd = [ffmpeg_exe(), "-nostdin", "-v", "error", "-i", src, "-vn", "-ac", "1", "-ar", "16000",
               "-c:a", "libmp3lame", "-b:a", "32k", "-t", str(max_minutes * 60),
               "-f", "segment", "-segment_time", str(SEGMENT_S), "-reset_timestamps", "1",
               os.path.join(d, "out_%03d.mp3")]
        try:
            r = subprocess.run(cmd, capture_output=True, timeout=900)
        except subprocess.TimeoutExpired as e:
            raise ValueError("Decoding this audio/video took too long.") from e
        files = sorted(f for f in os.listdir(d) if f.startswith("out_"))
        if r.returncode != 0 or not files:
            raise ValueError("Could not decode this audio/video file (damaged, DRM-protected or no audio track).")
        return [open(os.path.join(d, f), "rb").read() for f in files]


def transcribe_media(transcribe: Callable[[bytes], str], name: str, data: bytes, max_minutes: int = 90,
                     workers: int = 4, progress: Callable[[int, int], None] | None = None) -> tuple[list[Section], dict]:
    """`transcribe(chunk_bytes) -> text` is router.transcribe. Returns (sections, info)."""
    ext = name.rsplit(".", 1)[-1] if "." in name else "bin"
    chunks = split_audio(data, ext, max_minutes)
    texts = [""] * len(chunks)
    with ThreadPoolExecutor(min(workers, len(chunks))) as ex:
        futs = {ex.submit(transcribe, c): i for i, c in enumerate(chunks)}
        for k, f in enumerate(as_completed(futs), 1):      # progress is reported from the calling thread only (UI-safe)
            texts[futs[f]] = f.result()
            if progress:
                progress(k, len(chunks))
    units = [(i * SEGMENT_S // 60, t) for i, t in enumerate(texts) if len(t.split()) >= 5]
    total_min = len(chunks) * SEGMENT_S // 60
    secs = group_units(units, "min")
    for s in secs:                                   # a unit starts at its chunk's first minute; the section ends 10 min later
        s.page_end = min(s.page_end + SEGMENT_S // 60, total_min)
    secs = split_oversize(secs)
    for s in secs:
        s.title = f"{name.rsplit('.', 1)[0][:40]}: {s.title}"[:90]
    info = {"kind": "audio", "pages": len(chunks), "pages_read": len(chunks), "scanned_pages": 0,
            "empty_pages": len(chunks) - len(units), "truncated": False, "method": "transcript",
            "sections": len(secs), "chars": sum(len(s.text) for s in secs),
            "notes": [f"{name}: transcribed {len(units)} of {len(chunks)} ten-minute part(s) with speech-to-text. "
                      f"Spoken-lecture transcripts can contain recognition errors."]}
    if len(units) < len(chunks):
        info["notes"].append(f"{name}: {len(chunks) - len(units)} part(s) had no recognisable speech.")
    return secs, info
