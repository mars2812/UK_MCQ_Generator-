"""LLM provider pool.

Free-tier friendly failover: providers are tried in the order given by LLM_PROVIDERS (default "groq,gemini,huggingface"; only providers with a key are used).
A provider that hits a rate limit / daily quota / bad key is parked in the database until it should work again, and the
SAME request moves to the next provider. Nothing is silently switched to a paid service: only providers whose key you
configured are used.

Hugging Face is reached through its OpenAI-compatible Inference Providers router with plain `requests` (no extra SDK).
It has no Browser Search, so web research stays on Groq (or Gemini if enabled); when research is unavailable the
Researcher agent says so and the questions go to human review instead of pretending research happened.
"""
from __future__ import annotations
import os, json, time, re
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from pathlib import Path
from types import SimpleNamespace
from typing import Optional
import requests
from . import core


class SearchUnavailable(RuntimeError): ...        # no configured provider can do web search right now


# ---------- Hugging Face client: just enough of the chat-completions surface for core.LLM ----------
class APIConnectionError(Exception):
    status_code = None
class APITimeoutError(Exception):
    status_code = None
class HFHTTPError(Exception):
    def __init__(self, status: int, msg: str, headers=None):
        super().__init__(msg); self.status_code = status; self.response = SimpleNamespace(headers=headers or {})

def _ns(o):
    if isinstance(o, dict): return SimpleNamespace(**{k: _ns(v) for k, v in o.items()})
    if isinstance(o, list): return [_ns(x) for x in o]
    return o

class _Completions:
    def __init__(self, owner): self.owner = owner
    def create(self, **kw): return self.owner._create(**kw)

class OpenAICompatClient:
    """Just enough of the OpenAI chat-completions surface for core.LLM, over plain `requests` (no extra SDK).
    Used for the Hugging Face router and for Mistral. `min_interval` spaces requests out (Mistral's free tier allows about 1 per second)."""
    URL = ""
    LABEL = "provider"
    def __init__(self, token: str, timeout: float = 90.0, session=None, min_interval: float = 0.0, url: str = ""):
        self.token, self.timeout, self.json_mode = token, timeout, True
        self.url = url or self.URL; self.min_interval = min_interval; self._last = 0.0
        self.session = session or requests.Session()
        self.chat = SimpleNamespace(completions=_Completions(self))
    def _pace(self):
        if self.min_interval:
            import time
            wait = self._last + self.min_interval - time.monotonic()
            if wait > 0: time.sleep(wait)
            self._last = time.monotonic()
    def _create(self, **kw):
        if kw.get("tools"): raise HFHTTPError(400, f"Web search tools are not available through {self.LABEL}.")
        body = {"model": kw["model"], "messages": kw["messages"], "temperature": kw.get("temperature", 0.2),
                "max_tokens": kw.get("max_completion_tokens", 4096), "stream": False}
        if kw.get("response_format") and self.json_mode: body["response_format"] = kw["response_format"]
        body.update(kw.get("extra_body") or {})
        for attempt in (0, 1):
            self._pace()
            try:
                r = self.session.post(self.url, headers={"Authorization": f"Bearer {self.token}"}, json=body, timeout=self.timeout)
            except requests.Timeout as e: raise APITimeoutError(str(e)) from e
            except requests.ConnectionError as e: raise APIConnectionError(str(e)) from e
            if r.status_code == 400 and "response_format" in body and attempt == 0 and re.search(r"response_format|json", r.text, re.I):
                self.json_mode = False; body.pop("response_format"); continue      # this model/provider has no JSON mode: rely on schema-in-prompt + validation
            break
        if r.status_code >= 400: raise HFHTTPError(r.status_code, r.text[:400], dict(r.headers))
        return _ns(r.json())

class HFClient(OpenAICompatClient):
    URL = "https://router.huggingface.co/v1/chat/completions"; LABEL = "Hugging Face"

class NvidiaClient(OpenAICompatClient):
    """NVIDIA NIM API catalog (build.nvidia.com): free developer access, about 40 requests per minute, for development and prototyping
    (not production) under NVIDIA's terms. Nemotron reasoning models think out loud unless the system prompt starts with /no_think."""
    URL = "https://integrate.api.nvidia.com/v1/chat/completions"; LABEL = "NVIDIA"
    def __init__(self, token: str, **kw): kw.setdefault("min_interval", float(os.getenv("NVIDIA_MIN_INTERVAL", "1.6"))); super().__init__(token, **kw)
    def _create(self, **kw):
        m = str(kw.get("model", "")).lower()
        if re.search(r"nemotron-\d", m):                           # Nemotron 3.x and later: thinking is a chat-template switch
            return super()._create(**{**kw, "extra_body": {"chat_template_kwargs": {"enable_thinking": False}}})
        if "nemotron" in m:                                         # older Llama-based Nemotron: /no_think in the system prompt
            msgs = [dict(m) for m in kw["messages"]]
            if msgs and msgs[0].get("role") == "system": msgs[0]["content"] = "/no_think\n" + msgs[0]["content"]
            else: msgs.insert(0, {"role": "system", "content": "/no_think"})
            kw = {**kw, "messages": msgs}
        return super()._create(**kw)

class MistralClient(OpenAICompatClient):
    """Mistral La Plateforme (free Experiment plan: no card, rate-limited, and Mistral may use requests to train its models)."""
    URL = "https://api.mistral.ai/v1/chat/completions"; LABEL = "Mistral"
    def __init__(self, token: str, **kw): kw.setdefault("min_interval", float(os.getenv("MISTRAL_MIN_INTERVAL", "1.1"))); super().__init__(token, **kw)


class CloudflareClient(OpenAICompatClient):
    """Cloudflare Workers AI (free: 10,000 Neurons a day, no card). OpenAI-compatible endpoint per account. The token needs only the
    'Workers AI' permission (Read + Edit). Default model Llama 3.3 70B: a different model family from Groq's gpt-oss, so it is a real second opinion."""
    LABEL = "Cloudflare"
    def __init__(self, token: str, account_id: str = "", **kw):
        acct = account_id or os.getenv("CLOUDFLARE_ACCOUNT_ID", "")
        kw.setdefault("url", f"https://api.cloudflare.com/client/v4/accounts/{acct}/ai/v1/chat/completions")
        super().__init__(token, **kw)

class OpenRouterClient(OpenAICompatClient):
    """OpenRouter free models (IDs ending in :free): 20 requests a minute and 50 a day (1,000 a day after a one-time 10-credit top-up).
    Failed attempts count too, so it is best kept last in LLM_PROVIDERS as a backup."""
    URL = "https://openrouter.ai/api/v1/chat/completions"; LABEL = "OpenRouter"
    def __init__(self, token: str, **kw):
        kw.setdefault("min_interval", float(os.getenv("OPENROUTER_MIN_INTERVAL", "3.2"))); kw.setdefault("timeout", 60.0)   # free models can be slow: give up sooner
        super().__init__(token, **kw)


# ---------- providers ----------
@dataclass
class Provider:
    name: str; label: str; env_keys: tuple; supports_search: bool
    def key(self) -> str:
        for k in self.env_keys:
            if os.getenv(k): return os.getenv(k)
        return ""

class _TwoKeyProvider(Provider):
    """A provider that needs a second setting besides its key (Cloudflare: the account ID). Counted as configured only when both are set."""
    def __init__(self, *a, also: str = ""): super().__init__(*a); self.also = also
    def key(self) -> str:
        k = Provider.key(self)
        return k if k and os.getenv(self.also) else ""

PROVIDERS = {
    "groq": Provider("groq", "Groq", ("GROQ_API_KEY",), True),
    "huggingface": Provider("huggingface", "Hugging Face", ("HF_TOKEN", "HUGGINGFACE_API_KEY"), False),
    "gemini": Provider("gemini", "Gemini", ("GEMINI_API_KEY",), True),
    "mistral": Provider("mistral", "Mistral", ("MISTRAL_API_KEY",), False),
    "nvidia": Provider("nvidia", "NVIDIA", ("NVIDIA_API_KEY",), False),
    "cloudflare": _TwoKeyProvider("cloudflare", "Cloudflare", ("CLOUDFLARE_API_TOKEN",), False, also="CLOUDFLARE_ACCOUNT_ID"),
    "openrouter": Provider("openrouter", "OpenRouter", ("OPENROUTER_API_KEY",), False),
}
DEFAULT_ORDER = "groq,gemini,mistral,nvidia,cloudflare,openrouter"
SHORT_WAIT = float(os.getenv("SHORT_WAIT_SECONDS", "90"))     # wait for a provider whose pause ends this soon, instead of failing the step
_sleep = time.sleep          # Hugging Face still works: add it to LLM_PROVIDERS if you want it

def configured_names() -> list[str]:
    raw = os.getenv("LLM_PROVIDERS") or os.getenv("LLM_PROVIDER") or DEFAULT_ORDER
    names = [n.strip().lower() for n in raw.split(",") if n.strip()]
    alias = {"hf": "huggingface", "hugging_face": "huggingface", "hugging-face": "huggingface", "nim": "nvidia", "nvidia_nim": "nvidia",
             "nvidia-nim": "nvidia", "workers-ai": "cloudflare", "workers_ai": "cloudflare", "cf": "cloudflare", "open-router": "openrouter"}
    names = [alias.get(n, n) for n in names]
    bad = [n for n in names if n not in PROVIDERS]
    if bad: raise SystemExit(f"Unknown provider(s) {bad}. Use any of: {', '.join(PROVIDERS)}.")
    return list(dict.fromkeys(names))

def model_for(name: str) -> str:
    return {"groq": os.getenv("GROQ_MODEL", "openai/gpt-oss-120b"),        # 120b: same free tier, far fewer malformed JSON replies than 20b
            "huggingface": os.getenv("HF_MODEL", "openai/gpt-oss-20b"),
            "gemini": os.getenv("GEMINI_MODEL", "gemini-3.8-flash"),        # Google: gemini-2.5-flash is no longer available to new users
            "mistral": os.getenv("MISTRAL_MODEL", "mistral-small-latest"),
            "nvidia": os.getenv("NVIDIA_MODEL", "nvidia/nemotron-3.5-lightning-30b-a3b"),
            "cloudflare": os.getenv("CLOUDFLARE_MODEL", "@cf/meta/llama-3.3-70b-instruct-fp8-fast"),
            "openrouter": os.getenv("OPENROUTER_MODEL", "openrouter/free")}[name]

def _relabel(e: Exception, label: str) -> Exception:
    try: return type(e)(str(e).replace("Groq", label))
    except Exception: return e

def _midnight_utc() -> datetime:
    n = datetime.now(timezone.utc); return (n + timedelta(days=1)).replace(hour=0, minute=1, second=0, microsecond=0)

def provider_detail(e: Exception) -> str:
    """The provider's own error text (from the original HTTP error), short and without keys, so a pause reason says what the provider said."""
    c = e.__cause__ or e; t = str(c)
    try:
        j = json.loads(t)
        if isinstance(j, dict):
            err = j.get("error")
            t = j.get("message") or j.get("detail") or (err.get("message") if isinstance(err, dict) else err) or t
    except Exception:
        pass
    t = re.sub(r"(gsk_|nvapi-|hf_|AIza|sk-or-)[\w\-]+", "[key]", " ".join(str(t or "").split()))
    return t[:110]


def block_until(e: Exception) -> tuple[datetime, str]:
    """How long to park a provider after this failure. Short pauses for per-minute limits, long ones only for real daily/credit/key problems.
    (A malformed reply is NOT a provider problem and never parks the provider: see PoolLLM._run.)"""
    msg = str(e).lower(); now = datetime.now(timezone.utc)
    if isinstance(e, core.ModelUnavailable): return now + timedelta(hours=24), "model no longer available: change its _MODEL line in .env"
    if isinstance(e, EnvironmentError): return now + timedelta(hours=24), "key rejected or missing"
    if "no credits" in msg or "pre-paid credits" in msg or "payment required" in msg: return now + timedelta(hours=24), "no credits left (payment required)"
    if "daily" in msg or "per day" in msg or "per-day" in msg: return _midnight_utc(), "daily quota reached"
    if "per month" in msg or "monthly" in msg: return now + timedelta(hours=24), "monthly quota reached"
    if isinstance(e, core.LLMRequestTooLarge): return now + timedelta(minutes=1), "request too large for this model's limit"
    m = re.search(r"asks for a (\d+)s pause", msg)
    if m: return now + timedelta(seconds=int(m[1]) + 5), "per-minute rate limit"
    if "rate limit" in msg or "429" in msg or "too many requests" in msg: return now + timedelta(minutes=1), "per-minute rate limit"
    if any(k in msg for k in ("timeout", "connection", "service", "unavailable", "502", "503", "504", "500")): return now + timedelta(minutes=3), "service or network error"
    return now + timedelta(minutes=5), "provider error"


class PoolLLM:
    """Same surface as core.LLM (structured, search_report, calls, tokens_used ...) but fails over between providers.
    One global call budget covers all providers together."""
    def __init__(self, names: list[str], cache_dir: Path, db, max_calls: int = 25, factories: Optional[dict] = None):
        self.db, self.max_calls = db, max_calls
        self.providers: list[tuple[Provider, object]] = []
        self.search_model = ""; self.skipped: list[str] = []
        for n in names:
            p = PROVIDERS[n]
            if not p.key() and not (factories and n in factories): continue
            try:
                llm = (factories[n]() if factories and n in factories else self._build(n, p, Path(cache_dir), max_calls))
            except ImportError as e:                                     # for example google-genai is not installed: skip that provider, keep the others
                self.skipped.append(f"{p.label}: {e}"); continue
            llm.provider_name = n
            self.providers.append((p, llm))
        if not self.providers: raise EnvironmentError("No LLM provider could be started. " + ("; ".join(self.skipped) + ". Run: pip install -r requirements.txt" if self.skipped else "Set GROQ_API_KEY, GEMINI_API_KEY and/or HF_TOKEN in the .env file."))
        self.last_provider = self.providers[0][0].name
        self.failover_notes: list[str] = []
        self._seen: dict[str, tuple[int, int]] = {}
    # --- construction ---
    @staticmethod
    def _build(n: str, p: Provider, cache: Path, max_calls: int):
        model = model_for(n)
        if n == "groq":
            return core.LLM(model, cache, api_key=p.key(), max_calls=max_calls, search_model=os.getenv("GROQ_SEARCH_MODEL", model))
        if n == "huggingface":
            return core.LLM(model, cache, max_calls=max_calls, client=HFClient(p.key()), reasoning_effort="")
        if n == "mistral":
            return core.LLM(model, cache, max_calls=max_calls, client=MistralClient(p.key()), reasoning_effort="")
        if n == "nvidia":
            return core.LLM(model, cache, max_calls=max_calls, client=NvidiaClient(p.key()), reasoning_effort="")
        if n == "cloudflare":
            return core.LLM(model, cache, max_calls=max_calls, client=CloudflareClient(p.key()), reasoning_effort="")
        if n == "openrouter":
            return core.LLM(model, cache, max_calls=max_calls, client=OpenRouterClient(p.key()), reasoning_effort="")
        from .gemini_llm import GeminiLLM
        return GeminiLLM(model, cache, api_key=p.key(), max_calls=max_calls)
    # --- aggregated counters (the rest of the code reads these like on core.LLM) ---
    calls = property(lambda s: sum(l.calls for _, l in s.providers))
    tokens_used = property(lambda s: sum(l.tokens_used for _, l in s.providers))
    cache_hits = property(lambda s: sum(getattr(l, "cache_hits", 0) for _, l in s.providers))
    warnings = property(lambda s: [w for _, l in s.providers for w in getattr(l, "warnings", [])])
    prompt_hashes = property(lambda s: [h for _, l in s.providers for h in getattr(l, "prompt_hashes", [])])
    model = property(lambda s: ", ".join(f"{p.name}:{l.model}" for p, l in s.providers))
    def snapshot(self) -> dict:
        return {"calls": self.calls, "tokens": self.tokens_used, "cache_hits": self.cache_hits}
    def per_provider(self) -> dict:
        return {p.name: {"calls": l.calls, "tokens": l.tokens_used} for p, l in self.providers}
    # --- failover core ---
    def _account(self, p: Provider, llm):
        c0, t0 = self._seen.get(p.name, (0, 0)); c1, t1 = llm.calls, llm.tokens_used
        if c1 > c0 or t1 > t0: self.db.add_usage(p.name, c1 - c0, t1 - t0)
        self._seen[p.name] = (c1, t1)
    def _candidates(self, need_search=False, avoid=()):
        out = []
        for p, llm in self.providers:
            if need_search and not p.supports_search: continue
            if self.db.provider_blocked(p.name): continue
            out.append((p, llm))
        return sorted(out, key=lambda pl: pl[0].name in avoid)      # providers in `avoid` go last (used so a different model reviews the writer's work)
    def _run(self, method: str, need_search: bool, *a, avoid=(), **kw):
        """Try the request; if every provider is out but one comes back within SHORT_WAIT seconds (a per-minute limit), wait for it once."""
        try:
            return self._run_once(method, need_search, *a, avoid=avoid, **kw)
        except (core.QuotaExhausted, SearchUnavailable) as e:
            if "API-call budget" in str(e): raise
            soon = self._seconds_until_one_is_free()
            if soon is None or soon > SHORT_WAIT: raise
            self.failover_notes.append(f"waited {soon:.0f}s for a per-minute limit to end"); _sleep(soon + 1)
            return self._run_once(method, need_search, *a, avoid=avoid, **kw)

    def _seconds_until_one_is_free(self) -> Optional[float]:
        now = datetime.now(timezone.utc); waits = []
        for p, _ in self.providers:
            b = self.db.provider_blocked(p.name)
            if b is None: return 0.0
            waits.append((datetime.fromisoformat(b) - now).total_seconds())
        return max(0.0, min(waits)) if waits else None

    def _run_once(self, method: str, need_search: bool, *a, avoid=(), **kw):
        if self.calls >= self.max_calls:
            raise core.QuotaExhausted(f"API-call budget of {self.max_calls} reached (MAX_API_CALLS). Saved results are reused on the next run. Raise the budget deliberately if you want more calls.")
        cands = self._candidates(need_search, avoid); last: Optional[Exception] = None
        if not cands:
            if need_search: raise SearchUnavailable("No configured provider with web search is available right now (Groq Browser Search needs a working GROQ_API_KEY).")
            raise core.QuotaExhausted("Every configured provider is paused: " + "; ".join(
                f"{p.label} until {self.db.provider_blocked(p.name)} UTC ({self.db.provider_info(p.name)['reason']})" for p, _ in self.providers)
                + ". Saved questions in the library still work. Try again later.")
        output_errors, tried = 0, []
        for p, llm in cands:
            try:
                r = getattr(llm, method)(*a, **kw)
                self._account(p, llm); self.last_provider = p.name; return r
            except (AssertionError, TypeError, AttributeError, KeyError, NameError): raise          # a bug in our own code must not be hidden as a provider failure
            except core.LLMOutputError as e:                             # a malformed reply to THIS request: the provider is fine, so do not park it
                self._account(p, llm); output_errors += 1
                self.failover_notes.append(f"{p.label}: malformed reply to one request (tried the next provider)")
                last = _relabel(e, p.label)
            except Exception as e:                                       # a provider-side failure: park that provider and let the next one try the same request
                self._account(p, llm)
                if "API-call budget" in str(e): raise
                until, why = block_until(e)
                said = provider_detail(e)
                if said and said.lower() not in why.lower() and not isinstance(e, core.ModelUnavailable): why = f"{why}: {said}"
                elif isinstance(e, core.ModelUnavailable):
                    m = re.search(r"suggests ([\w./\-]+)", str(e)); why = why + (f" (provider suggests {m.group(1)})" if m else "")
                self.db.block_provider(p.name, until.isoformat(timespec="seconds"), why)
                self.failover_notes.append(f"{p.label}: {why}"); tried.append(f"{p.label}: {why}")
                last = _relabel(e, p.label)
        if output_errors and isinstance(last, core.LLMOutputError): raise last
        if output_errors: raise core.LLMOutputError(f"No provider produced a valid reply ({output_errors} malformed, the rest unavailable). Last error: {last}")
        skipped = [f"{p.label}: paused" for p, _ in self.providers if p.name not in {q.name for q, _ in cands}]
        raise core.ProvidersUnavailable("No model provider could do this step. " + "; ".join(tried + skipped) +
                                        ". Each one is retried automatically when its pause ends.") from last
    def structured(self, prompt, schema, system=None, temperature: float = 0.2, avoid=()):
        return self._run("structured", False, prompt, schema, system=system, temperature=temperature, avoid=tuple(avoid))
    def search_report(self, prompt: str, system: str) -> dict:
        return self._run("search_report", True, prompt, system)
