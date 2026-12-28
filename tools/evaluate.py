"""Benchmark the AI checks against a person's labels. No model call, no tokens. The easiest way is the Quality page in the app (#/quality);
this tool does the same from the command line.

  python tools/evaluate.py report                 show the numbers and write outputs/benchmark_<date>.md (for a report)
  python tools/evaluate.py report --save "note"   ... and save this result as a run, to compare later (after changing a model or the policy)
  python tools/evaluate.py history                list saved runs
  python tools/evaluate.py template gold.json     write up to 100 BLIND, balanced questions to label in a file (human_label: correct, wrong or flawed)
  python tools/evaluate.py import gold.json       store the labels from that file in the app

Reads the same database as the app (DATA_DIR, default ./data)."""
import argparse, json, os, sys
from datetime import date
from pathlib import Path
ROOT = Path(__file__).resolve().parent.parent; sys.path.insert(0, str(ROOT))
from app.db import DB
from app import evaluation as ev

ap = argparse.ArgumentParser(description="Benchmark the AI checks against human labels.")
sub = ap.add_subparsers(dest="cmd")
r = sub.add_parser("report"); r.add_argument("--save", metavar="NOTE", nargs="?", const="", default=None)
sub.add_parser("history")
t = sub.add_parser("template"); t.add_argument("file"); t.add_argument("--limit", type=int, default=100)
i = sub.add_parser("import"); i.add_argument("file")
ap.add_argument("legacy", nargs="?", help=argparse.SUPPRESS)          # old form: python tools/evaluate.py gold.json
ap.add_argument("--template", action="store_true", help=argparse.SUPPRESS)
a = ap.parse_args()
data = Path(os.getenv("DATA_DIR") or ROOT / "data"); db = DB(data / "library.sqlite3")

if a.cmd is None and a.legacy:                                      # old workflow keeps working
    a.cmd, a.file = ("template", a.legacy) if a.template else ("import", a.legacy); a.limit = 100; a.save = None
if a.cmd == "template":
    Path(a.file).write_text(json.dumps(ev.export_template(db, a.limit), indent=2, ensure_ascii=False), encoding="utf-8")
    print(f"Wrote {a.file}. For each question set human_label to correct, wrong or flawed (reason optional), then:  python tools/evaluate.py import {a.file}")
elif a.cmd == "import":
    n, skipped = ev.import_labels(db, json.loads(Path(a.file).read_text(encoding="utf-8")))
    print(f"Stored {n} labels ({skipped} entries without a valid label were skipped). Now run:  python tools/evaluate.py report")
elif a.cmd == "history":
    for h in ev.history(db):
        p = h["precision_ai_verified"]; b = h["bad_caught"]
        print(f"#{h['id']} {h['at'][:16]}  policy {h['policy_version']}  labelled {h['labelled']}  precision {p['pct']}%  bad caught {b['pct']}%  {h['note']}")
else:
    res = ev.evaluate(db)
    if a.cmd == "report" and a.save is not None:
        if res["labelled"]: print(f"Saved as run #{ev.record_run(db, res, a.save)}.")
        else: print("Nothing labelled yet, so nothing was saved.")
    out = ROOT / "outputs"; out.mkdir(exist_ok=True); f = out / f"benchmark_{date.today().isoformat()}.md"
    f.write_text(ev.report_markdown(res, ev.history(db)), encoding="utf-8")
    fmt = lambda x: "n/a" if x["pct"] is None else f"{x['pct']}% ({x['k']}/{x['n']}, 95% CI {x['ci95'][0]}-{x['ci95'][1]}%)"
    print(f"Labelled: {res['labelled']} of {res['pool']['questions']} stored questions (policy {res['policy_version']})")
    print(f"  Precision of AI-verified : {fmt(res['precision_ai_verified'])}")
    print(f"  Bad questions caught     : {fmt(res['bad_caught'])}")
    print(f"  Correct ones held back   : {fmt(res['correct_held_back'])}")
    print(f"  Correct ones rejected    : {fmt(res['correct_failed'])}")
    for w in res["warnings"]: print("  ! " + w)
    if res["missed"]: print("  Missed (bad but AI-verified):"); [print(f"    - [{m['label']}] {m['stem'][:100]}") for m in res["missed"]]
    print(f"Report written to {f}")
