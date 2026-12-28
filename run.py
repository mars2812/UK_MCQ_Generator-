"""Start the app:  python run.py   then open http://127.0.0.1:8000"""
import os, sys
os.environ.setdefault("PYTHONUTF8", "1")   # Windows: make every text file default to UTF-8 (also inherited by child processes)
for _s in (sys.stdout, sys.stderr):
    try: _s.reconfigure(encoding="utf-8", errors="replace")
    except Exception: pass
from pathlib import Path
HERE = Path(__file__).resolve().parent
try:
    from dotenv import load_dotenv; load_dotenv(HERE / ".env")      # always the .env that sits next to run.py, whatever folder you start it from
except Exception:
    pass
def _startup_report():
    """Say which keys were found (never the keys themselves), so a missing or misplaced .env is obvious."""
    env = HERE / ".env"
    if not env.exists():
        hint = " (there is a file called .env.txt: rename it to .env)" if (HERE / ".env.txt").exists() else ""
        print(f"[setup] No .env file found at {env}{hint}. Copy .env.example to .env and add your keys.", flush=True)
    found = [n for n, k in (("Groq", "GROQ_API_KEY"), ("Gemini", "GEMINI_API_KEY"), ("Mistral", "MISTRAL_API_KEY"), ("NVIDIA", "NVIDIA_API_KEY"), ("Cloudflare", "CLOUDFLARE_API_TOKEN"), ("OpenRouter", "OPENROUTER_API_KEY"), ("Hugging Face", "HF_TOKEN")) if os.getenv(k)]
    if "Cloudflare" in found and not os.getenv("CLOUDFLARE_ACCOUNT_ID"):
        found.remove("Cloudflare"); print("[setup] CLOUDFLARE_API_TOKEN is set but CLOUDFLARE_ACCOUNT_ID is missing: Cloudflare is not used.", flush=True)
    print("[setup] Model keys found: " + (", ".join(found) if found else "none (the library still works; new questions need a key)"), flush=True)
    names = {"groq": "Groq", "gemini": "Gemini", "mistral": "Mistral", "nvidia": "NVIDIA", "hf": "Hugging Face", "huggingface": "Hugging Face", "nim": "NVIDIA",
             "cloudflare": "Cloudflare", "workers-ai": "Cloudflare", "openrouter": "OpenRouter"}
    order = [p.strip().lower() for p in (os.getenv("LLM_PROVIDERS") or os.getenv("LLM_PROVIDER") or "groq,gemini,mistral,nvidia,cloudflare,openrouter").split(",") if p.strip()]
    used = [names.get(p, p) for p in order if names.get(p, p) in found]
    unused = [n for n in found if n not in used]
    print("[setup] Providers in use: " + (", ".join(used) or "none") + (f"   (key found but not used: {', '.join(unused)})" if unused else ""), flush=True)
import uvicorn
if __name__ == "__main__":
    _startup_report()
    host = os.getenv("HOST", "127.0.0.1")           # local only by default: there is no login, so do not expose it publicly as-is
    uvicorn.run("app.main:app", host=host, port=int(os.getenv("PORT", "8000")), reload=False)