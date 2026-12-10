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
    "sambanova": ("https://api.sambanova.ai/v1", "SAMBANOVA_API_KEY"),     # optional; free-tier terms not verified
    "cohere": ("https://api.cohere.ai/compatibility/v1", "COHERE_API_KEY"),             # trial key (rate-limited)
    "zhipu": ("https://open.bigmodel.cn/api/paas/v4", "ZHIPU_API_KEY"),                 # free GLM Flash models; phone signup
    "zai": ("https://api.z.ai/api/paas/v4", "ZAI_API_KEY"),                             # international Z.ai (GLM); terms unverified
    "siliconflow": ("https://api.siliconflow.com/v1", "SILICONFLOW_API_KEY"),           # free small models; terms unverified
}
# Providers that work with no key at all. Anonymous third parties: OFF unless ENABLE_KEYLESS_PROVIDERS=1,
# because visitors' study files would be sent to them.
KEYLESS = {"llm7": "https://api.llm7.io/v1", "pollinations": "https://gen.pollinations.ai/v1"}
# Used when a provider has no /models listing (or it fails) but the key works.
FALLBACK_MODELS = {"cohere": ["command-a-03-2025", "command-r-plus-08-2024"],
                   "zhipu": ["glm-4.7-flash", "glm-4.5-flash"], "zai": ["glm-4.7-flash", "glm-4.5-flash"],
                   "pollinations": ["openai", "mistral"]}
DEFAULT_ORDER = ["groq", "cerebras", "gemini", "openrouter", "mistral", "nvidia", "sambanova", "huggingface",
                 "cohere", "zhipu", "zai", "siliconflow", "llm7", "pollinations"]
ASR_ORDER = ["groq", "gemini", "huggingface"]                              # providers with free speech-to-text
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
    inflight: int = 0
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

    def __init__(self, backends: list[Backend], timeout: float = 75, max_wait: float = 100, max_inflight: int = 64):
        self.backends = backends
        self.timeout, self.max_wait = timeout, max_wait
        self.lock = threading.RLock()
        self.tl = threading.local()
        self.calls = 0
        self.client = httpx.Client(timeout=timeout, limits=httpx.Limits(max_connections=max(100, max_inflight * 2),
                                                                         max_keepalive_connections=40))
        self.slots = threading.BoundedSemaphore(max_inflight)   # provider calls in flight at once: thousands of visitors share them fairly
        self.deadline = 240
        self.report: list[str] = []
        self.keys: dict[str, tuple[str, str]] = {}      # provider -> (base url, key), for speech-to-text
        self.asr_cool: dict[str, float] = {}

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
        with self.slots:
            with self.lock:
                b.inflight += 1
            try:
                return self._call_inner(b, system, user, max_tokens, want_json)
            finally:
                with self.lock:
                    b.inflight -= 1

    def _call_inner(self, b: Backend, system: str, user, max_tokens: int, want_json: bool) -> str:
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
        # stable sort: keeps the strongest-first order, but spills over to the next model once 2 calls are in flight
        ok.sort(key=lambda b: (b.name == avoid, b.inflight // 2))
        return ok

    def _soonest(self, vision: bool) -> float | None:
        with self.lock:
            t = [b.cooldown_until for b in self.backends if not b.disabled and (b.vision or not vision)]
        return min(t) if t else None

    def complete(self, system: str, user, max_tokens: int = 4000, avoid: str | None = None,
                 want_json: bool = True, vision: bool = False, validate=None):
        """Try models in order until one gives an answer that `validate` accepts. Returns (result, backend_name)."""
        deadline = time.time() + self.deadline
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

    # ------------------------------------------------------------------ speech-to-text (free providers)
    def has_asr(self) -> bool:
        return any(p in self.keys for p in ASR_ORDER)

    def _asr_error(self, prov: str, r: httpx.Response) -> None:
        code = r.status_code
        if code in (401, 403):
            self.asr_cool[prov] = time.time() + 3600
        elif code in (408, 409, 425, 429) or code >= 500:
            self.asr_cool[prov] = time.time() + 60
        else:
            self.asr_cool[prov] = time.time() + 300
        raise _Skip(f"{prov} HTTP {code}: {r.text[:120]}")

    def _asr_groq(self, base: str, key: str, audio: bytes, mime: str, name: str, language: str | None) -> str:
        data = {"model": "whisper-large-v3-turbo", "response_format": "json", "temperature": "0"}
        if language:
            data["language"] = language
        r = self.client.post(f"{base}/audio/transcriptions", headers={"Authorization": f"Bearer {key}"},
                             files={"file": (name, audio, mime)}, data=data, timeout=120)
        if r.status_code != 200:
            self._asr_error("groq", r)
        return str(r.json().get("text", ""))

    def _asr_gemini(self, base: str, key: str, audio: bytes, mime: str, name: str, language: str | None) -> str:
        names = [b.model for b in self.backends if b.provider == "gemini" and not b.disabled]
        model = next((m for m in names if "flash" in m and "lite" not in m), None) or (names[0] if names else "gemini-2.5-flash")
        native = base.removesuffix("/openai")
        prompt = ("Transcribe this audio verbatim, in the language(s) actually spoken. Do not translate, summarise or add "
                  "comments. Output only the transcript text. If there is no speech, output nothing.")
        body = {"contents": [{"parts": [{"text": prompt},
                                        {"inline_data": {"mime_type": mime, "data": base64.b64encode(audio).decode()}}]}]}
        r = self.client.post(f"{native}/models/{model}:generateContent", json=body, headers={"x-goog-api-key": key},
                             timeout=180)
        if r.status_code != 200:
            self._asr_error("gemini", r)
        try:
            parts = r.json()["candidates"][0]["content"]["parts"]
        except (KeyError, IndexError, ValueError):
            return ""
        return "".join(p.get("text", "") for p in parts)

    def _asr_huggingface(self, base: str, key: str, audio: bytes, mime: str, name: str, language: str | None) -> str:
        root = base.removesuffix("/v1")
        r = self.client.post(f"{root}/hf-inference/models/openai/whisper-large-v3", content=audio, timeout=180,
                             headers={"Authorization": f"Bearer {key}", "Content-Type": mime})
        if r.status_code != 200:
            self._asr_error("huggingface", r)
        return str(r.json().get("text", ""))

    def transcribe(self, audio: bytes, mime: str = "audio/mpeg", name: str = "chunk.mp3", language: str | None = None) -> str:
        """Speech-to-text with automatic failover between free providers (Groq Whisper -> Gemini -> HF Whisper)."""
        errors = []
        for attempt in range(2):                          # second pass after a short wait if all were rate-limited
            for prov in ASR_ORDER:
                if prov not in self.keys or self.asr_cool.get(prov, 0) > time.time():
                    continue
                base, key = self.keys[prov]
                try:
                    text = getattr(self, f"_asr_{prov}")(base, key, audio, mime, name, language)
                except _Skip as e:
                    errors.append(str(e))
                    continue
                except (httpx.TimeoutException, httpx.TransportError, ValueError) as e:
                    self.asr_cool[prov] = time.time() + 30
                    errors.append(f"{prov}: {type(e).__name__}")
                    continue
                return text.strip()
            if attempt == 0:
                time.sleep(3)
        raise BusyError("No speech-to-text service is available right now"
                        + (f" ({errors[-1]})" if errors else " (no Groq / Gemini / Hugging Face key configured)") + ".")


# ---------------------------------------------------------------------------------------- construction
def _custom_providers(env: dict) -> list[tuple[str, str, str, list[str]]]:
    """CUSTOM_PROVIDERS="name|https://base/v1|API_KEY|model1,model2" (one per line or separated by ';'). Models optional."""
    out = []
    for line in re.split(r"[;\n]+", env.get("CUSTOM_PROVIDERS", "")):
        parts = [x.strip() for x in line.split("|")]
        if len(parts) >= 3 and re.fullmatch(r"[a-z0-9_-]{2,20}", parts[0].lower()) and parts[1].startswith("http"):
            models = [m.strip() for m in (parts[3] if len(parts) > 3 else "").split(",") if m.strip()]
            out.append((parts[0].lower(), parts[1].rstrip("/"), parts[2], models))
    return out


def build_router(env: dict | None = None, per_provider: int = 6) -> RouterLLM:
    """Build the chain from environment variables / secrets.

    <PROVIDER>_API_KEY            enables a provider (HF_TOKEN for Hugging Face)
    <PROVIDER>_MODELS=a,b,c       pin model IDs instead of auto-discovering
    <PROVIDER>_BASE_URL           override the endpoint
    PROVIDER_ORDER=groq,gemini..  order of providers
    CUSTOM_PROVIDERS="name|base_url|key|models"   add any other OpenAI-compatible provider (one per line)
    ENABLE_KEYLESS_PROVIDERS=1    also use anonymous no-key services (LLM7, Pollinations) - privacy trade-off
    ALLOW_PAID_FALLBACK=1         also append Anthropic (ANTHROPIC_API_KEY) / OpenAI (OPENAI_API_KEY + OPENAI_MODEL)
    """
    from concurrent.futures import ThreadPoolExecutor
    env = dict(os.environ if env is None else env)
    order = [p.strip().lower() for p in env.get("PROVIDER_ORDER", ",".join(DEFAULT_ORDER)).split(",") if p.strip()]
    report: list[str] = []
    keys: dict[str, tuple[str, str]] = {}
    jobs = []
    custom = _custom_providers(env)                       # CUSTOM_PROVIDERS: any OpenAI-compatible endpoint, no code needed
    order += [c[0] for c in custom if c[0] not in order]
    for prov in order:
        if prov in KEYLESS:
            if env.get("ENABLE_KEYLESS_PROVIDERS") != "1":
                continue
            default_base, key = KEYLESS[prov], "none"
        elif prov in PROVIDERS:
            default_base, key_var = PROVIDERS[prov]
            key = env.get(key_var, "").strip()
        elif prov in {c[0] for c in custom}:
            c = next(c for c in custom if c[0] == prov)
            default_base, key = c[1], c[2]
            env.setdefault(f"{prov.upper()}_MODELS", ",".join(c[3]))
        else:
            continue
        if not key:
            report.append(f"{prov}: no key set")
            continue
        base = env.get(f"{prov.upper()}_BASE_URL", default_base).rstrip("/")
        pinned = [m.strip() for m in env.get(f"{prov.upper()}_MODELS", "").split(",") if m.strip()]
        keys[prov] = (base, key)
        jobs.append((prov, base, key, pinned))

    def discover(job):
        prov, base, key, pinned = job
        try:
            with httpx.Client() as client:
                models = [(m, prov in VISION_PROVIDERS) for m in pinned]
                if not models:
                    try:
                        models = discover_models(prov, base, key, per_provider, client)
                    except Exception:
                        if prov not in FALLBACK_MODELS:
                            raise
                        models = []
                    if not models and prov in FALLBACK_MODELS:       # no usable /models listing: well-known free models
                        models = [(m, False) for m in FALLBACK_MODELS[prov]]
        except Exception as e:                              # provider down at startup: skip it
            log.warning("discovery failed for %s: %s", prov, e)
            code = getattr(getattr(e, "response", None), "status_code", None)
            return job, [], f"{prov}: key rejected or provider unreachable ({'HTTP ' + str(code) if code else type(e).__name__})"
        models = models[:per_provider]
        return job, models, (f"{prov}: {len(models)} model(s) found" if models else f"{prov}: key OK but no usable model found")

    backends: list[Backend] = []
    if jobs:
        with ThreadPoolExecutor(len(jobs)) as ex:               # all providers are asked at the same time
            for (prov, base, key, _), models, line in ex.map(discover, jobs):
                report.append(line)
                backends += [Backend(prov, m, base, key, vision=v) for m, v in models]
    if env.get("ALLOW_PAID_FALLBACK") == "1":
        if env.get("ANTHROPIC_API_KEY"):
            backends.append(Backend("anthropic", env.get("ANTHROPIC_MODEL", "claude-haiku-5-5"), "", env["ANTHROPIC_API_KEY"],
                                    vision=False))
        if env.get("OPENAI_API_KEY") and env.get("OPENAI_MODEL"):
            backends.append(Backend("openai", env["OPENAI_MODEL"], env.get("OPENAI_BASE_URL", "https://api.openai.com/v1"),
                                    env["OPENAI_API_KEY"], vision=True))
    def num(name, default):
        try:
            return float(env.get(name, default))
        except ValueError:
            return default
    r = RouterLLM(backends, max_wait=num("ROUTER_MAX_WAIT", 100), max_inflight=int(num("ROUTER_MAX_INFLIGHT", 64)))
    r.report, r.keys = report, keys
    return r
