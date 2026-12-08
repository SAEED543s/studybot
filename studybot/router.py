"""Free-first multi-provider LLM router.

Many free OpenAI-compatible providers (Groq, Cerebras, Gemini, OpenRouter, Mistral, NVIDIA, Hugging Face), each
with several open models, are chained. When a model hits its rate limit / quota / outage it is put on cooldown
and the next one answers - the visitor never notices. Models are *discovered* from each provider's /models
endpoint (no stale hard-coded IDs). Paid providers (Anthropic, OpenAI) are only used if the owner explicitly
enables them. Every answer must still pass the pipeline's verification, whatever model produced it.
"""
from __future__ import annotations

import base64
import logging
import os
import re
import threading
import time
from dataclasses import dataclass

import httpx

from .llm import FatalLLMError, parse_json

log = logging.getLogger("studybot.router")


class BusyError(FatalLLMError):
    """Every configured model is cooling down / unavailable right now."""


class _Skip(Exception):
    """This backend can't answer this call (already put on cooldown / disabled). Try the next one."""


# name -> (OpenAI-compatible base URL, env var holding the free API key)
PROVIDERS = {
    "groq": ("https://api.groq.com/openai/v1", "GROQ_API_KEY"),
    "cerebras": ("https://api.cerebras.ai/v1", "CEREBRAS_API_KEY"),
    "gemini": ("https://generativelanguage.googleapis.com/v1beta/openai", "GEMINI_API_KEY"),
    "openrouter": ("https://openrouter.ai/api/v1", "OPENROUTER_API_KEY"),
    "mistral": ("https://api.mistral.ai/v1", "MISTRAL_API_KEY"),
    "nvidia": ("https://integrate.api.nvidia.com/v1", "NVIDIA_API_KEY"),
    "huggingface": ("https://router.huggingface.co/v1", "HF_TOKEN"),
}
DEFAULT_ORDER = ["groq", "cerebras", "gemini", "openrouter", "mistral", "nvidia", "huggingface"]
VISION_PROVIDERS = {"gemini"}

# Preference order when discovering models (strongest instruction-followers first). Unmatched models are used last.
PREFER = [r"gpt-oss-120b", r"qwen3.*(235|480|397|122|110|80|72|32|30|27)b|qwen3\.", r"llama-3\.3-70b|llama-4|405b",
          r"deepseek", r"kimi", r"minimax", r"glm", r"mistral-(large|medium|small)", r"gemini-.*(pro|flash)",
          r"gpt-oss-20b", r"llama-3\.1-8b"]
EXCLUDE = re.compile(r"whisper|tts|guard|embed|moderat|rerank|orpheus|audio|image|imagen|veo|lyria|live|robot|"
                     r"dall|vision-only|ocr|safeguard|transcri|speech|stealth|toolcall|lfm-.*-[0-9.]+b$", re.I)


@dataclass
class Backend:
    provider: str
    model: str
    base: str
    key: str
    vision: bool = False
    max_out: int = 6000
    cooldown_until: float = 0.0
    disabled: str = ""
    ok: int = 0
    fail: int = 0
    bad_json: int = 0
    json_streak: int = 0
    fail_streak: int = 0
    json_mode: bool = True
    last_error: str = ""

    @property
    def name(self) -> str:
        return f"{self.provider}/{self.model}"


def _score(model_id: str) -> int:
    for i, pat in enumerate(PREFER):
        if re.search(pat, model_id, re.I):
            return i
    return len(PREFER)


def discover_models(provider: str, base: str, key: str, limit: int, client: httpx.Client) -> list[tuple[str, bool]]:
    """Ask the provider which models it offers; return up to `limit` (id, vision) best text models."""
    r = client.get(f"{base}/models", headers={"Authorization": f"Bearer {key}"}, timeout=20)
    r.raise_for_status()
    found = []
    for m in r.json().get("data", []):
        mid = str(m.get("id", ""))
        if not mid or EXCLUDE.search(mid):
            continue
        if provider == "openrouter":                      # only genuinely free text models
            p = m.get("pricing") or {}
            if not (mid.endswith(":free") or (str(p.get("prompt")) == "0" and str(p.get("completion")) == "0")):
                continue
            arch = m.get("architecture") or {}
            if "text" not in (arch.get("output_modalities") or ["text"]):
                continue
        ctx = m.get("context_length") or m.get("context_window") or 0
        if ctx and ctx < 16000:
            continue
        vis = provider in VISION_PROVIDERS or "image" in ((m.get("architecture") or {}).get("input_modalities") or [])
        found.append((mid.removeprefix("models/") if provider == "gemini" else mid, vis))
    found.sort(key=lambda t: (_score(t[0]), t[0]))
    return found[:limit]


class RouterLLM:
    """Same interface as ClaudeLLM (`json(system, user, max_tokens)`), plus `avoid=` for cross-model checking."""
    supports_avoid = True

    def __init__(self, backends: list[Backend], timeout: float = 90, max_wait: float = 30):
        self.backends = backends
        self.timeout, self.max_wait = timeout, max_wait
        self.lock = threading.RLock()
        self.tl = threading.local()
        self.calls = 0
        self.client = httpx.Client(timeout=timeout)
        self.report: list[str] = []

    # ------------------------------------------------------------------ introspection
    @property
    def last_backend(self) -> str | None:
        return getattr(self.tl, "name", None)

    def status(self) -> list[dict]:
        now = time.time()
        with self.lock:
            return [{"model": b.name, "state": ("disabled: " + b.disabled) if b.disabled else
                     (f"cooling {int(b.cooldown_until - now)}s" if b.cooldown_until > now else "ready"),
                     "ok": b.ok, "failed": b.fail, "bad_json": b.bad_json, "vision": b.vision}
                    for b in self.backends]

    def ready_count(self) -> int:
        now = time.time()
        with self.lock:
            return sum(1 for b in self.backends if not b.disabled and b.cooldown_until <= now)

    # ------------------------------------------------------------------ core
    def _cool(self, b: Backend, seconds: float, why: str) -> None:
        with self.lock:
            seconds = min(seconds * (2 ** min(b.fail_streak, 5)), max(seconds, 900))   # back off while it keeps failing
            b.fail_streak += 1
            b.cooldown_until = time.time() + seconds
            b.fail += 1
            b.last_error = why
        log.warning("%s cooling %.0fs: %s", b.name, seconds, why)

    def _disable_provider(self, provider: str, why: str) -> None:
        with self.lock:
            for x in self.backends:
                if x.provider == provider:
                    x.disabled = why

    def _call(self, b: Backend, system: str, user, max_tokens: int, want_json: bool) -> str:
        for _attempt in range(3):                              # a few in-place fixes (json mode / max_tokens)
            payload = {"model": b.model, "temperature": 0.2, "max_tokens": min(max_tokens, b.max_out),
                       "messages": [{"role": "system", "content": system}, {"role": "user", "content": user}]}
            if want_json and b.json_mode:
                payload["response_format"] = {"type": "json_object"}
            try:
                with self.lock:
                    self.calls += 1
                if b.provider == "anthropic":
                    return self._call_anthropic(b, system, user, max_tokens)
                r = self.client.post(f"{b.base}/chat/completions", json=payload, timeout=self.timeout,
                                     headers={"Authorization": f"Bearer {b.key}"})
            except (httpx.TimeoutException, httpx.TransportError) as e:
                self._cool(b, 20, f"network: {type(e).__name__}")
                raise _Skip() from e
            code, body = r.status_code, r.text[:400]
            if code == 200:
                try:
                    msg = r.json()["choices"][0]["message"]
                except (KeyError, IndexError, ValueError) as e:
                    self._cool(b, 30, "malformed response")
                    raise _Skip() from e
                text = msg.get("content") or ""
                if not text.strip():                            # reasoning models sometimes answer in another field
                    text = msg.get("reasoning_content") or ""
                return text
            low = body.lower()
            if code == 400 and b.json_mode and ("response_format" in low or "json" in low):
                b.json_mode = False                              # this model can't do JSON mode: retry plain
                continue
            if code == 400 and ("max_tokens" in low or "max_completion_tokens" in low):
                b.max_out = max(1024, b.max_out // 2)
                continue
            if code in (401, 403):
                self._disable_provider(b.provider, f"auth {code}")
                raise _Skip()
            if code == 404:
                with self.lock:
                    b.disabled, b.fail = "model not found", b.fail + 1
                raise _Skip()
            if code == 402:
                self._cool(b, 3600, "payment required")
                raise _Skip()
            if code in (408, 409, 425, 429) or code >= 500:
                try:
                    wait = float(r.headers.get("retry-after", ""))
                except ValueError:
                    wait = 0.0
                daily = any(w in low for w in ("per day", "daily", "quota", "tokens per day", "rpd", "tpd"))
                self._cool(b, wait or (900 if daily else 45 if code == 429 else 20), f"HTTP {code}")
                raise _Skip()
            self._cool(b, 300, f"HTTP {code}: {body[:120]}")    # other 4xx: this model/request is not usable now
            raise _Skip()
        self._cool(b, 120, "could not adapt request")
        raise _Skip()

    def _call_anthropic(self, b: Backend, system: str, user, max_tokens: int) -> str:
        import anthropic
        c = anthropic.Anthropic(api_key=b.key)
        try:
            resp = c.messages.create(model=b.model, max_tokens=max_tokens, system=system,
                                     messages=[{"role": "user", "content": user}])
        except (anthropic.AuthenticationError, anthropic.PermissionDeniedError):
            self._disable_provider("anthropic", "auth")
            raise _Skip()
        except Exception as e:
            self._cool(b, 60, f"anthropic: {type(e).__name__}")
            raise _Skip() from e
        return "".join(x.text for x in resp.content if getattr(x, "type", "") == "text")

    def _candidates(self, avoid: str | None, vision: bool) -> list[Backend]:
        now = time.time()
        with self.lock:
            ok = [b for b in self.backends if not b.disabled and b.cooldown_until <= now and (b.vision or not vision)]
        if avoid:                                               # prefer a *different* model; same one only as fallback
            ok.sort(key=lambda b: b.name == avoid)
        return ok

    def _soonest(self, vision: bool) -> float | None:
        with self.lock:
            t = [b.cooldown_until for b in self.backends if not b.disabled and (b.vision or not vision)]
        return min(t) if t else None

    def complete(self, system: str, user, max_tokens: int = 4000, avoid: str | None = None,
                 want_json: bool = True, vision: bool = False, validate=None):
        """Try models in order until one gives an answer that `validate` accepts. Returns (result, backend_name)."""
        deadline = time.time() + 120
        bad_rounds = 0
        while True:
            cands = self._candidates(avoid, vision)
            if not cands:
                soon = self._soonest(vision)
                if soon is None:
                    raise BusyError("No AI model is available (none configured, or all rejected the API keys).")
                wait = soon - time.time()
                if wait > self.max_wait or time.time() + wait > deadline:
                    raise BusyError("All free AI models are busy right now (rate limits). Please try again in a few minutes.")
                time.sleep(max(0.2, wait + 0.2))
                continue
            progressed = False
            for b in cands:
                try:
                    text = self._call(b, system, user, max_tokens, want_json)
                    result = validate(text) if validate else text
                except _Skip:
                    progressed = True
                    continue
                except (ValueError, KeyError, TypeError) as e:          # invalid JSON / failed validation: next model
                    with self.lock:
                        b.bad_json += 1
                        b.json_streak += 1
                        b.last_error = f"bad output: {str(e)[:80]}"
                        if b.json_streak >= 3:
                            b.cooldown_until = time.time() + 300
                    continue
                with self.lock:
                    b.ok += 1
                    b.json_streak = b.fail_streak = 0
                self.tl.name = b.name
                return result, b.name
            if not progressed:
                bad_rounds += 1
                if bad_rounds >= 2:
                    raise RuntimeError("Every available model returned unusable output for this request.")

    # ------------------------------------------------------------------ public API
    def json(self, system: str, user: str, max_tokens: int = 4000, avoid: str | None = None,
             required: tuple = ()) -> dict:
        system = system + "\n\nReturn ONLY one valid JSON object. No prose, no markdown fences, no <think> text."

        def validate(text: str) -> dict:
            d = parse_json(text)
            missing = [k for k in required if k not in d]
            if missing:                                   # typically a truncated answer
                raise ValueError(f"missing keys {missing}")
            return d
        d, _ = self.complete(system, user, max_tokens, avoid=avoid, validate=validate)
        return d

    def describe_image(self, data: bytes, mime: str = "image/png") -> str:
        """Transcribe text and describe diagrams/formulas using a vision-capable free model (e.g. Gemini)."""
        url = f"data:{mime};base64," + base64.b64encode(data).decode()
        parts = [{"type": "text", "text": "Transcribe ALL text in this image exactly. Then describe any diagram, chart, "
                  "table or formula faithfully (labels, axes, values, relationships). Do not invent anything."},
                 {"type": "image_url", "image_url": {"url": url}}]
        text, _ = self.complete("You are an accurate OCR and figure-description assistant.", parts, 2000,
                                want_json=False, vision=True)
        return text.strip()

    def has_vision(self) -> bool:
        with self.lock:
            return any(b.vision and not b.disabled for b in self.backends)


# ---------------------------------------------------------------------------------------- construction
def build_router(env: dict | None = None, per_provider: int = 4) -> RouterLLM:
    """Build the chain from environment variables / secrets.

    <PROVIDER>_API_KEY            enables a provider (HF_TOKEN for Hugging Face)
    <PROVIDER>_MODELS=a,b,c       pin model IDs instead of auto-discovering
    <PROVIDER>_BASE_URL           override the endpoint
    PROVIDER_ORDER=groq,gemini..  order of providers
    ALLOW_PAID_FALLBACK=1         also append Anthropic (ANTHROPIC_API_KEY) / OpenAI (OPENAI_API_KEY + OPENAI_MODEL)
    """
    env = dict(os.environ if env is None else env)
    order = [p.strip().lower() for p in env.get("PROVIDER_ORDER", ",".join(DEFAULT_ORDER)).split(",") if p.strip()]
    backends: list[Backend] = []
    report: list[str] = []
    with httpx.Client() as client:
        for prov in order:
            if prov not in PROVIDERS:
                continue
            default_base, key_var = PROVIDERS[prov]
            key = env.get(key_var, "").strip()
            if not key:
                report.append(f"{prov}: no key set")
                continue
            base = env.get(f"{prov.upper()}_BASE_URL", default_base).rstrip("/")
            pinned = [m.strip() for m in env.get(f"{prov.upper()}_MODELS", "").split(",") if m.strip()]
            try:
                models = [(m, prov in VISION_PROVIDERS) for m in pinned] or \
                    discover_models(prov, base, key, per_provider, client)
            except Exception as e:                              # provider down at startup: skip it
                log.warning("discovery failed for %s: %s", prov, e)
                code = getattr(getattr(e, "response", None), "status_code", None)
                report.append(f"{prov}: key rejected or provider unreachable ({'HTTP ' + str(code) if code else type(e).__name__})")
                continue
            report.append(f"{prov}: {len(models[:per_provider])} model(s) found" if models else f"{prov}: key OK but no usable model found")
            backends += [Backend(prov, m, base, key, vision=v) for m, v in models[:per_provider]]
    if env.get("ALLOW_PAID_FALLBACK") == "1":
        if env.get("ANTHROPIC_API_KEY"):
            backends.append(Backend("anthropic", env.get("ANTHROPIC_MODEL", "claude-haiku-5-5"), "", env["ANTHROPIC_API_KEY"],
                                    vision=False))
        if env.get("OPENAI_API_KEY") and env.get("OPENAI_MODEL"):
            backends.append(Backend("openai", env["OPENAI_MODEL"], env.get("OPENAI_BASE_URL", "https://api.openai.com/v1"),
                                    env["OPENAI_API_KEY"], vision=True))
    r = RouterLLM(backends)
    r.report = report
    return r
