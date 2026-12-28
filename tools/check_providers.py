"""Check every model provider in your .env with ONE tiny request each, and print exactly what each provider says.
Never prints your keys. Costs about 4 small requests in total.

  python tools/check_providers.py            check each provider and show current pauses
  python tools/check_providers.py --unblock  also clear all pauses (do this after fixing .env)
"""
from __future__ import annotations
import os, sys, tempfile
from pathlib import Path
ROOT = Path(__file__).resolve().parent.parent; sys.path.insert(0, str(ROOT)); os.chdir(ROOT)
try:
    from dotenv import load_dotenv; load_dotenv(ROOT / ".env")
except Exception:
    pass
from pydantic import BaseModel
from app import core, providers as pv
from app.db import DB


class Ping(BaseModel):
    ok: bool
    answer: str = ""


def main() -> int:
    names = pv.configured_names()
    print(f"Providers in LLM_PROVIDERS: {', '.join(names)}\n")
    app_db = ROOT / "data" / "library.sqlite3"
    if app_db.exists():
        db = DB(app_db)
        if "--unblock" in sys.argv:
            for n in pv.PROVIDERS: db.unblock_provider(n)
            print("All provider pauses cleared.\n")
        print("Current pauses recorded by the app:")
        any_paused = False
        for n in names:
            info = db.provider_info(n)
            if info["blocked_until"]:
                any_paused = True; print(f"  {pv.PROVIDERS[n].label:<12} paused until {info['blocked_until']} UTC: {info['reason']}")
        if not any_paused: print("  none")
        print()
    test_db = DB(Path(tempfile.mkdtemp()) / "check.sqlite3"); cache = Path(tempfile.mkdtemp())
    results = []
    for n in names:
        p = pv.PROVIDERS[n]; label = f"{p.label} ({pv.model_for(n)})"
        if not p.key():
            print(f"  -- {label}: no key in .env, skipped"); continue
        try:
            llm = pv.PoolLLM([n], cache, test_db, max_calls=20)._build(n, p, cache, 20)
            if hasattr(llm, "max_http_retries"): llm.max_http_retries = 1        # show the real answer quickly instead of retrying
            if hasattr(llm, "max_json_retries"): llm.max_json_retries = 1
        except Exception as e:
            print(f"  XX {label}: could not start: {type(e).__name__}: {str(e)[:200]}"); results.append(False); continue
        try:
            r = llm.structured('Reply with JSON only: {"ok": true, "answer": "1/2 + 1/4 = 3/4"}', Ping, temperature=0.0)
            print(f"  OK {label}: replied {r.model_dump()}"); results.append(True)
        except Exception as e:
            said = pv.provider_detail(e); why = pv.block_until(e)[1]; e = pv._relabel(e, p.label)
            print(f"  XX {label}: {why}. {type(e).__name__}: {str(e)[:220]}" + (f"\n     Provider said: {said}" if said and said not in str(e) else ""))
            results.append(False)
    print("\nWhat to do:")
    print("  model no longer available -> change that provider's *_MODEL line in .env (the message may name the replacement)")
    print("  key rejected               -> copy the key again from the provider's site into .env (no quotes, no spaces)")
    print("  daily quota reached        -> wait for the reset (Groq: 00:00 UTC) or use another provider")
    print("  'Service tier capacity'    -> Mistral's free tier is busy for that model: try MISTRAL_MODEL=mistral-medium-latest or retry later")
    print("Then run:  python tools/check_providers.py --unblock")
    return 0 if results and all(results) else 1


if __name__ == "__main__":
    sys.exit(main())