"""Google Gemini provider (free tier with an API key from aistudio.google.com). Same interface as core.LLM (search_report, structured).
Used only when GEMINI_API_KEY is set. Web research uses Gemini's Google Search grounding; JSON output uses the response schema.
Tested here against a fake of the SDK only: it has NOT been run against the live Gemini API."""
from __future__ import annotations
import os, re, json, time, random, hashlib
import requests
from pathlib import Path
from typing import Optional
from .core import QuotaExhausted, LLMOutputError, ModelUnavailable

def _resolve(uri: str) -> str:
    """Grounding links are Google redirect URLs. Follow the redirect so the real site (for example gov.uk) is known and can be ranked as official."""
    if not uri.startswith("https://vertexaisearch.cloud.google.com/"): return uri
    try:
        r = requests.get(uri, allow_redirects=True, stream=True, timeout=8, headers={"User-Agent": "UKMCQStudio/1.0"}); final = r.url; r.close()
        return final if final.startswith("http") else uri
    except Exception: return uri

class GeminiLLM:
    def __init__(self, model: str, cache_dir: Path, api_key: Optional[str] = None, max_calls: int = 20, search_model: Optional[str] = None, **_):
        from google import genai
        from google.genai import types
        key = api_key or os.getenv("GEMINI_API_KEY")
        if not key: raise EnvironmentError("GEMINI_API_KEY is not set.")
        # a hard limit on every request: without it one Gemini reply that never arrives can hang a job for ever
        timeout_ms = int(float(os.getenv("GEMINI_TIMEOUT_SECONDS", "90")) * 1000)
        opts = {"http_options": types.HttpOptions(timeout=timeout_ms)} if hasattr(types, "HttpOptions") else {}
        self._types, self.client = types, genai.Client(api_key=key, **opts)
        self.model, self.search_model = model, search_model or model
        self.max_calls, self.calls, self.attempts, self.cache_hits, self.tokens_used = max_calls, 0, 0, 0, 0
        self.warnings: list[str] = []; self.prompt_hashes: list[str] = []
        self.cache_dir = Path(cache_dir); self.cache_dir.mkdir(parents=True, exist_ok=True)

    def _cache_path(self, kind, prompt, extra):
        h = hashlib.sha256(json.dumps(["gemini", self.model, kind, prompt, extra], sort_keys=True).encode()).hexdigest()
        self.prompt_hashes.append(h[:12]); return self.cache_dir / f"{h}.json"

    def _call(self, **kw):
        for attempt in range(5):
            if self.calls >= self.max_calls: raise QuotaExhausted(f"API-call budget of {self.max_calls} reached.")
            self.attempts += 1
            try:
                r = self.client.models.generate_content(model=self.model, **kw); self.calls += 1
                self.tokens_used += int(getattr(getattr(r, "usage_metadata", None), "total_token_count", 0) or 0); return r
            except Exception as e:
                code, msg = getattr(e, "code", None), str(e)
                if code in (400, 401, 403) and re.search(r"api key|api_key|permission|unauthenticated|invalid", msg, re.I):
                    raise EnvironmentError("Gemini rejected the API key. Check GEMINI_API_KEY in the .env file.") from e
                if code in (404, 410) or "no longer available" in msg.lower() or ("not found" in msg.lower() and "model" in msg.lower()):
                    hint = re.search(r"use (?:models/)?([\w.\-]+)", msg)
                    raise ModelUnavailable(f"The model {self.model!r} is no longer available on Gemini." +
                                           (f" Google suggests {hint.group(1)}: set GEMINI_MODEL={hint.group(1)} in .env." if hint else " Set GEMINI_MODEL in .env to a current model.") +
                                           " " + msg[:160]) from e
                if code == 429 and ("PerDay" in msg or "per day" in msg.lower()):
                    raise QuotaExhausted("Gemini daily quota exhausted. Cached results are reused on the next run.") from e
                if code in (429, 500, 503) and attempt < 4: time.sleep(2 ** attempt + random.random()); continue
                self.calls += 1; raise
        raise QuotaExhausted("Gemini rate limit persisted. Wait and retry.")

    def search_report(self, prompt: str, system: str) -> dict:
        p = self._cache_path("search", prompt, system)
        if p.exists(): self.cache_hits += 1; return json.loads(p.read_text(encoding="utf-8"))
        t = self._types
        r = self._call(contents=prompt, config=t.GenerateContentConfig(system_instruction=system, tools=[t.Tool(google_search=t.GoogleSearch())], temperature=0.2))
        gm = getattr(r.candidates[0], "grounding_metadata", None) if r.candidates else None
        srcs, seen = [], set()
        for ch in (getattr(gm, "grounding_chunks", None) or []):
            w = getattr(ch, "web", None)
            if w and w.uri and w.uri not in seen: seen.add(w.uri); srcs.append({"uri": _resolve(w.uri), "title": w.title or ""})
        if not srcs: raise RuntimeError("Gemini search grounding returned no sources, so no evidence can be fetched.")
        out = {"text": (r.text or "").strip(), "sources": srcs}; p.write_text(json.dumps(out), encoding="utf-8"); return out

    def structured(self, prompt: str, schema, system: Optional[str] = None, temperature: float = 0.2):
        p = self._cache_path("json", prompt, [schema.__name__, system, temperature])
        if p.exists():
            try: obj = schema.model_validate_json(p.read_text(encoding="utf-8")); self.cache_hits += 1; return obj
            except Exception: p.unlink(missing_ok=True)
        t = self._types; last = ""
        for _ in range(3):
            r = self._call(contents=prompt + (f"\n\nPrevious reply rejected: {last}" if last else ""),
                           config=t.GenerateContentConfig(system_instruction=system, response_mime_type="application/json", response_schema=schema, temperature=temperature))
            try: obj = schema.model_validate_json(r.text); p.write_text(obj.model_dump_json(), encoding="utf-8"); return obj
            except Exception as e: last = str(e)[:300]
        raise LLMOutputError(f"{schema.__name__}: no valid JSON from Gemini. Last error: {last}")
