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


class ClaudeLLM:
    def __init__(self, api_key: str | None = None, model: str = "claude-sonnet-5-5",
                 retries: int = 3):
        import anthropic  # imported lazily so tests run without it
        self._anthropic = anthropic
        self.client = anthropic.Anthropic(api_key=api_key) if api_key else anthropic.Anthropic()
        self.model = model
        self.retries = retries
        self.calls = 0
        # newer SDK / model versions dropped `temperature`; only send it if this SDK still accepts it
        import inspect
        try:
            self.use_temperature = "temperature" in inspect.signature(self.client.messages.create).parameters
        except (TypeError, ValueError):
            self.use_temperature = False

    def json(self, system: str, user: str, max_tokens: int = 4000) -> dict:
        a = self._anthropic
        system = system + "\n\nReturn ONLY one valid JSON object. No prose, no markdown fences."
        last: Exception | None = None
        for attempt in range(self.retries):
            try:
                self.calls += 1
                kw = dict(model=self.model, max_tokens=max_tokens, system=system,
                          messages=[{"role": "user", "content": user}])
                if self.use_temperature:
                    kw["temperature"] = 0.3 if attempt == 0 else 0.0
                resp = self.client.messages.create(**kw)
                text = "".join(b.text for b in resp.content if getattr(b, "type", "") == "text")
                return parse_json(text)
            except (a.AuthenticationError, a.PermissionDeniedError, a.NotFoundError) as e:
                raise FatalLLMError(f"{type(e).__name__}: check the API key / model name. ({e})") from e
            except a.BadRequestError as e:
                if self.use_temperature and "temperature" in str(e).lower():
                    self.use_temperature = False        # this model does not accept it: retry without
                    last = e
                    continue
                raise FatalLLMError(f"Bad request: {e}") from e
            except TypeError as e:           # a code/SDK mismatch is a bug, not something to retry for minutes
                raise FatalLLMError(f"SDK usage error: {e}") from e
            except Exception as e:           # bad JSON, rate limit, network...
                last = e
                time.sleep(1.5 * (attempt + 1))
        raise RuntimeError(f"LLM call failed after {self.retries} attempts: {last}")
