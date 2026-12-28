"""Re-check every stored question with today's code checks. No model call, no tokens.

  python tools/recheck.py            preview: shows what would change, writes nothing
  python tools/recheck.py --apply    saves the changes (a backup of the database is made first, in data/backups/)

Stop the app (Ctrl+C) before using --apply."""
import argparse, json, os, sqlite3, sys
from datetime import datetime
from pathlib import Path
ROOT = Path(__file__).resolve().parent.parent; sys.path.insert(0, str(ROOT))
from app.db import DB
from app.recheck import recheck_all

ap = argparse.ArgumentParser(description="Re-check stored questions with the current code checks (no tokens).")
ap.add_argument("--apply", action="store_true", help="save the changes (makes a backup first)")
a = ap.parse_args()
path = Path(os.getenv("DATA_DIR") or ROOT / "data") / "library.sqlite3"
if a.apply:
    bdir = path.parent / "backups"; bdir.mkdir(exist_ok=True)
    backup = bdir / f"library-before-recheck-{datetime.now():%Y%m%d-%H%M%S}.sqlite3"
    src = sqlite3.connect(path); dst = sqlite3.connect(backup); src.backup(dst); dst.close(); src.close()
    print(f"Backup saved: {backup}")
res = recheck_all(DB(path), apply=a.apply)
print(f"Checked {res['checked']} stored questions. {len(res['changed'])} would change" if not a.apply else f"Checked {res['checked']} stored questions. {len(res['changed'])} changed", end="")
print(f"; {res['skipped_comparison']} comparison questions could not be re-checked (their details were not saved).")
for c in res["changed"]:
    print(f"\n  [{c['subject']}] {c['stem']}")
    print(f"     label: {c['label_before']} -> {c['label_after']}")
    for x in c["changes"]: print(f"     - {x}")
if res["changed"] and not a.apply: print("\nNothing was saved. To save these changes: stop the app, then run  python tools/recheck.py --apply")
