"""Thin LLM wrapper that always returns parsed JSON. Swap the backend freely."""
from __future__ import annotations

import json
import re
import time
from typing import Protocol


class FatalLLMError(RuntimeError):
    """Errors retrying cannot fix (bad API key, no access, unknown model). Aborts the whole run."""


class LLM(Protocol):
    def json(self, system: str, user: str, max_tokens: int = 4000) -> dict: ...


def _close_brackets(s: str) -> str:
    """Append the closers a truncated JSON text is missing (ignores brackets inside strings)."""
    stack, in_str, esc = [], False, False
    for ch in s:
        if in_str:
            if esc:
                esc = False
            elif ch == "\\":
                esc = True
            elif ch == '"':
                in_str = False
        elif ch == '"':
            in_str = True
        elif ch in "{[":
            stack.append("}" if ch == "{" else "]")
        elif ch in "}]" and stack:
            stack.pop()
    return s + "".join(reversed(stack))


def _salvage(text: str) -> dict:
    """A model hit max_tokens mid-answer: keep every complete item before the cut."""
    start = text.find("{")
    if start == -1:
        raise json.JSONDecodeError("no JSON object", text, 0)
    s = text[start:]
    for m in list(re.finditer(r"\}\s*,", s))[::-1][:200]:
        try:
            d = json.loads(_close_brackets(s[:m.start() + 1]))
        except json.JSONDecodeError:
            continue
        if isinstance(d, dict) and d:
            return d
    raise json.JSONDecodeError("unsalvageable JSON", text, 0)


def parse_json(text: str) -> dict:
    """Tolerant JSON extraction for open models: strips <think> blocks and code fences, finds the outer
    {...}, and as a last resort salvages the complete part of a truncated answer."""
    text = re.sub(r"<think>.*?</think>", "", text or "", flags=re.S | re.I)
    text = re.sub(r"^.*</think>", "", text, flags=re.S | re.I)          # unterminated opening tag
    text = text.strip()
    text = re.sub(r"^```(?:json)?|```$", "", text, flags=re.M).strip()
    try:
        d = json.loads(text)
    except json.JSONDecodeError:
        start, end = text.find("{"), text.rfind("}")
        try:
            if start == -1 or end <= start:
                raise json.JSONDecodeError("no object", text, 0)
            d = json.loads(text[start:end + 1])
        except json.JSONDecodeError:
            d = _salvage(text)
    if not isinstance(d, dict):
        raise json.JSONDecodeError("top-level JSON is not an object", text, 0)
    return d
