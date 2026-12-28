"""Benchmark: how trustworthy are the automatic checks, measured against a person's judgement. No model call, no tokens.

How it works
  1. A person labels questions BLIND: they see the question, options, key and explanation, but never what the AI checks concluded,
     so their judgement cannot be nudged by the label. Labels: correct, wrong (the key is wrong or another option is also right),
     flawed (the key is right but the question is ambiguous, off-level or badly written: not fit to give pupils).
  2. Questions to label are picked balanced across AI results and subjects, so the sample is not all "AI-verified" questions.
  3. Each labelled question is compared with its AI STATUS under the current policy (verified / unverified / failed). Human approval
     is deliberately ignored here: the benchmark grades the machines, not your own clicks.

Main numbers
  precision of AI-verified   of the questions the AI checks verified, how many a person judged correct. The number that matters most.
  bad caught                 of the wrong or flawed questions, how many the checks kept out of the ready list.
  correct held back          of the correct questions, how many the checks did not verify (extra human work, not a safety problem).
  correct failed             correct questions the checks REJECTED (false alarms).
Every percentage comes with a 95% Wilson interval, because with small samples the true value can be far from the point estimate.
"""
from __future__ import annotations
import json, math
from collections import Counter
from datetime import datetime, timezone
from .db import DB, question_fp
from . import policy as pol
from .policy import READY                 # kept for older imports: the one definition of "ready to use"

LABELS = ("correct", "wrong", "flawed")
BAD = ("wrong", "flawed")
MIN_RELIABLE = 30                         # fewer verified questions than this: the precision interval is too wide to rely on


# ---------------------------------------------------------------- questions and labels
def _questions(db: DB) -> dict[str, dict]:
    """Newest stored copy of every distinct question (by content fingerprint), with its AI status under the current policy."""
    out = {}
    for r in db.q("SELECT q.id, q.data, q.review_status, j.params FROM questions q JOIN jobs j ON j.id=q.job_id ORDER BY q.id DESC"):
        d = json.loads(r["data"]); fp = question_fp(d["stem"], d["options"])
        if fp in out: continue
        p = json.loads(r["params"]); ai, reasons = pol.ai_status(d)
        out[fp] = {"fp": fp, "row_id": r["id"], "d": d, "ai_status": ai, "ai_reasons": reasons, "subject": p.get("subject", "") or "(none)",
                   "year_group": p.get("year_group", ""), "mode": p.get("mode", ""), "difficulty": p.get("difficulty", "")}
    return out


def _blind(q: dict) -> dict:
    d = q["d"]
    return {"fp": q["fp"], "stem": d["stem"], "options": d["options"], "key": d["key"], "explanation": d.get("explanation", ""),
            "subject": q["subject"], "year_group": q["year_group"], "mode": q["mode"], "difficulty": q["difficulty"]}


def labels(db: DB) -> dict[str, dict]:
    return {r["fp"]: dict(r) for r in db.q("SELECT fp,label,reason,labelled_at,source FROM gold_labels")}


def set_label(db: DB, fp: str, label: str, reason: str = "", source: str = "app") -> None:
    label = (label or "").strip().lower()
    if label in ("", "clear"):
        db.x("DELETE FROM gold_labels WHERE fp=?", (fp,)); return
    if label not in LABELS: raise ValueError(f"label must be one of {LABELS}")
    db.x("INSERT OR REPLACE INTO gold_labels(fp,label,reason,labelled_at,source) VALUES(?,?,?,?,?)",
         (fp, label, " ".join((reason or "").split())[:300], datetime.now(timezone.utc).isoformat(timespec="seconds"), source))


def import_labels(db: DB, entries: list[dict]) -> tuple[int, int]:
    """Labels from a file (the old JSON workflow). Returns (imported, skipped)."""
    n = skipped = 0
    for g in entries:
        lab = (g.get("human_label") or g.get("label") or "").strip().lower()
        fp = g.get("fp") or (question_fp(g["stem"], g["options"]) if g.get("stem") and g.get("options") else "")
        if lab not in LABELS or not fp: skipped += 1; continue
        set_label(db, fp, lab, g.get("reason", ""), source="file"); n += 1
    return n, skipped


def _queue(db: DB) -> list[dict]:
    """Unlabelled questions in a balanced order: always draw from the (AI status, subject) group with the fewest labels so far."""
    qs, lab = _questions(db), labels(db)
    done = Counter((qs[fp]["ai_status"], qs[fp]["subject"]) for fp in lab if fp in qs)
    pools: dict[tuple, list] = {}
    for q in qs.values():
        if q["fp"] not in lab: pools.setdefault((q["ai_status"], q["subject"]), []).append(q)
    order = []
    while any(pools.values()):
        g = min((k for k, v in pools.items() if v), key=lambda k: (done[k], k))
        order.append(pools[g].pop(0)); done[g] += 1
    return order


def next_to_label(db: DB, skip: set | None = None) -> dict | None:
    q = [x for x in _queue(db) if x["fp"] not in (skip or set())]
    return {**_blind(q[0]), "remaining": len(q), "labelled": len(labels(db))} if q else None


def export_template(db: DB, limit: int = 100) -> list[dict]:
    """Blind, balanced questions for labelling in a file. Fill `human_label` with correct, wrong or flawed (and optionally `reason`)."""
    return [{**_blind(q), "human_label": "", "reason": ""} for q in _queue(db)[:limit]]


# ---------------------------------------------------------------- statistics
def wilson(k: int, n: int, z: float = 1.96) -> tuple[float, float] | None:
    if not n: return None
    p = k / n; den = 1 + z * z / n; c = (p + z * z / (2 * n)) / den; h = z * math.sqrt(p * (1 - p) / n + z * z / (4 * n * n)) / den
    return round(100 * max(0.0, c - h), 1), round(100 * min(1.0, c + h), 1)


def _rate(k: int, n: int) -> dict:
    return {"k": k, "n": n, "pct": round(100 * k / n, 1) if n else None, "ci95": wilson(k, n)}


def _caught_by(q: dict) -> str:
    d = q["d"]
    fails = [c["name"] for c in d.get("checks", []) if c.get("level") == "fail"]
    if q["ai_status"] == "failed": return "failed check: " + ", ".join(sorted(set(fails)) or ["unknown"])
    blockers = sorted({b.split(":", 1)[0].split(" ", 1)[0] for b in d.get("verification_blockers") or []})
    if blockers: return "blocker: " + ", ".join(blockers)
    return "warnings not cleared"


def _block(rows: list[tuple[str, dict]]) -> dict:
    ver = [l for l, q in rows if q["ai_status"] == "verified"]
    bad = [q for l, q in rows if l in BAD]; good = [q for l, q in rows if l == "correct"]
    return {"labelled": len(rows),
            "precision_ai_verified": _rate(ver.count("correct"), len(ver)),
            "bad_caught": _rate(sum(q["ai_status"] != "verified" for q in bad), len(bad)),
            "correct_held_back": _rate(sum(q["ai_status"] != "verified" for q in good), len(good)),
            "correct_failed": _rate(sum(q["ai_status"] == "failed" for q in good), len(good))}


def evaluate(db: DB, gold: list[dict] | None = None) -> dict:
    """Compare human labels with the AI status of each question. gold=None uses the labels stored in the app;
    a list (from a JSON file: `fp` or `stem`+`options`, and `human_label`) is used as given, without storing it."""
    qs = _questions(db)
    if gold is None:
        lab = {fp: (v["label"], v["reason"]) for fp, v in labels(db).items()}; skipped = 0
    else:
        lab, skipped = {}, 0
        for g in gold:
            l = (g.get("human_label") or g.get("label") or "").strip().lower()
            fp = g.get("fp") or (question_fp(g["stem"], g["options"]) if g.get("stem") and g.get("options") else "")
            if l not in LABELS or not fp: skipped += 1; continue
            lab[fp] = (l, g.get("reason", ""))
    rows = []
    for fp, (l, why) in lab.items():
        if fp not in qs: skipped += 1; continue
        rows.append((l, {**qs[fp], "human_reason": why}))
    res = {"policy_version": pol.POLICY_VERSION, "skipped": skipped, **_block(rows),
           "confusion": {s: dict(Counter(l for l, q in rows if q["ai_status"] == s)) for s in ("verified", "unverified", "failed")},
           "caught_by": dict(Counter(_caught_by(q) for l, q in rows if l in BAD and q["ai_status"] != "verified").most_common()),
           "missed": [{"fp": q["fp"], "row_id": q["row_id"], "label": l, "subject": q["subject"], "stem": q["d"]["stem"][:160], "human_reason": q["human_reason"],
                       "why_ai_verified": q["ai_reasons"][:1]} for l, q in rows if l in BAD and q["ai_status"] == "verified"],
           "false_alarms": [{"fp": q["fp"], "row_id": q["row_id"], "subject": q["subject"], "stem": q["d"]["stem"][:160], "caught_by": _caught_by(q)}
                            for l, q in rows if l == "correct" and q["ai_status"] == "failed"],
           "by_subject": {s: _block([(l, q) for l, q in rows if q["subject"] == s]) for s in sorted({q["subject"] for _, q in rows})},
           "by_mode": {m: _block([(l, q) for l, q in rows if q["mode"] == m]) for m in sorted({q["mode"] for _, q in rows})},
           "pool": {"questions": len(qs), "unlabelled": len(qs) - len(rows), "by_ai_status": dict(Counter(q["ai_status"] for q in qs.values()))}}
    t = db.one("SELECT COALESCE(SUM(tokens),0) t FROM jobs WHERE status='done'")["t"]; v = res["pool"]["by_ai_status"].get("verified", 0)
    res["cost"] = {"tokens_spent": t, "ai_verified_questions": v, "tokens_per_ai_verified": round(t / v) if v else None}
    n_ver = res["precision_ai_verified"]["n"]
    res["warnings"] = ([f"Only {n_ver} AI-verified questions are labelled; label at least {MIN_RELIABLE} before relying on the precision figure."] if n_ver < MIN_RELIABLE else []) + \
                      ([f"Only {res['bad_caught']['n']} wrong or flawed questions are labelled, so 'bad caught' is very uncertain."] if 0 < res["bad_caught"]["n"] < 10 else [])
    # names used by the first version of this module (tools and tests written against it keep working)
    p, b, c = res["precision_ai_verified"], res["bad_caught"], res["correct_held_back"]
    res.update(ready_total=p["n"], ready_correct=p["k"], precision_of_ready_pct=p["pct"], wrong_total=b["n"], wrong_caught=b["k"], wrong_caught_pct=b["pct"],
               correct_total=c["n"], correct_held_back_pct=c["pct"])       # (the old integer `correct_held_back` is now res["correct_held_back"]["k"])
    return res


# ---------------------------------------------------------------- runs over time
def _models() -> dict:
    try:
        from . import providers as pv
        return {n: pv.model_for(n) for n in pv.configured_names() if pv.PROVIDERS[n].key()}
    except Exception:
        return {}


def record_run(db: DB, result: dict, note: str = "") -> int:
    return db.x("INSERT INTO benchmark_runs(at,policy_version,models,n_labelled,result,note) VALUES(?,?,?,?,?,?)",
                (datetime.now(timezone.utc).isoformat(timespec="seconds"), result["policy_version"], json.dumps(_models()), result["labelled"],
                 json.dumps(result, ensure_ascii=False), note[:200]))


def history(db: DB) -> list[dict]:
    out = []
    for r in db.q("SELECT id,at,policy_version,models,n_labelled,result,note FROM benchmark_runs ORDER BY id"):
        res = json.loads(r["result"])
        out.append({"id": r["id"], "at": r["at"], "policy_version": r["policy_version"], "models": json.loads(r["models"] or "{}"), "labelled": r["n_labelled"],
                    "note": r["note"], "precision_ai_verified": res["precision_ai_verified"], "bad_caught": res["bad_caught"], "correct_held_back": res["correct_held_back"]})
    return out


def _fmt(r: dict) -> str:
    if r["pct"] is None: return "n/a (nothing labelled)"
    lo, hi = r["ci95"]; return f"{r['pct']}% ({r['k']} of {r['n']}; 95% CI {lo}–{hi}%)"


def report_markdown(res: dict, runs: list[dict] | None = None) -> str:
    L = [f"# UK MCQ Studio benchmark", "", f"Policy {res['policy_version']}, {res['labelled']} questions labelled blind by a person "
         f"(out of {res['pool']['questions']} stored).", ""]
    L += ["## Headline", "", "| Measure | Result |", "|---|---|",
          f"| Precision of AI-verified (correct among those the checks verified) | {_fmt(res['precision_ai_verified'])} |",
          f"| Wrong or flawed questions kept out of the ready list | {_fmt(res['bad_caught'])} |",
          f"| Correct questions held back for a person | {_fmt(res['correct_held_back'])} |",
          f"| Correct questions wrongly rejected | {_fmt(res['correct_failed'])} |",
          f"| Tokens per AI-verified question | {res['cost']['tokens_per_ai_verified'] or 'n/a'} |", ""]
    for w in res["warnings"]: L.append(f"> {w}")
    if res["warnings"]: L.append("")
    L += ["## AI status against human label", "", "| AI status | correct | wrong | flawed |", "|---|---|---|---|"]
    for s, c in res["confusion"].items(): L.append(f"| {s} | {c.get('correct', 0)} | {c.get('wrong', 0)} | {c.get('flawed', 0)} |")
    if res["caught_by"]:
        L += ["", "## What caught the bad questions", ""] + [f"- {k}: {v}" for k, v in res["caught_by"].items()]
    L += ["", "## Bad questions the checks verified (missed)", ""]
    L += [f"- [{m['label']}, {m['subject']}] {m['stem']}" + (f" — {m['human_reason']}" if m["human_reason"] else "") for m in res["missed"]] or ["- none"]
    if res["by_subject"]:
        L += ["", "## By subject", "", "| Subject | labelled | precision of AI-verified | bad caught |", "|---|---|---|---|"]
        for s, b in res["by_subject"].items(): L.append(f"| {s} | {b['labelled']} | {_fmt(b['precision_ai_verified'])} | {_fmt(b['bad_caught'])} |")
    if runs:
        L += ["", "## Saved runs", "", "| Date | Policy | Models | Labelled | Precision of AI-verified | Bad caught |", "|---|---|---|---|---|---|"]
        for r in runs: L.append(f"| {r['at'][:10]} | {r['policy_version']} | {', '.join(f'{k}: {v}' for k, v in r['models'].items()) or '-'} | {r['labelled']} | "
                                f"{_fmt(r['precision_ai_verified'])} | {_fmt(r['bad_caught'])} |")
    L += ["", "Method: labels were given without seeing the AI result; questions to label were drawn balanced across AI status and subject; "
          "human approvals are ignored so the figures grade the automatic checks only. Intervals are 95% Wilson score intervals."]
    return "\n".join(L) + "\n"
