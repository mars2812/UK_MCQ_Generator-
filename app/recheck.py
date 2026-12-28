"""Re-check stored questions with the CURRENT code checks. No model call, no tokens.

Why: when a bug in a code check is fixed, questions already in the library still carry the old (wrong) result.
This re-runs only the checks that are plain code, on each stored question, and corrects the stored result:
  * structure, distinct values, recompute, simplest form, format cues ... (core.analyse)
  * a second-reviewer "fail" whose only reason was "no source confirms it" becomes "doubtful" (it never said the key was wrong)
It never calls a model, so checks that need one (blind solve, review) are NOT re-run. A question that was rejected by code
before those steps ran, and now passes the code checks, is marked as missing them: it goes to a person, it is never AI-verified.
Comparison questions ("which is the greatest") cannot be re-checked: their comparison details were not saved.
"""
from __future__ import annotations
import json
from datetime import datetime, timezone
from . import core, policy as pol, review as rv
from .db import DB

COMPARISON_MSGS = ("Recomputed winner", "Tie for", "Cannot evaluate comparison")


def _rebuild(d: dict) -> core.GenQuestion:
    key = d["key"]; letters = [key] + [L for L in "ABCD" if L != key]
    rats = d.get("distractor_rationales") or {}
    return core.GenQuestion(stem=d["stem"], options=[core.GenOption(text=d["options"][L], rationale=rats.get(L, "") or "-") for L in letters],
                            computation=d.get("computation"), explanation=d.get("explanation", ""),
                            curriculum_statement_id=d.get("curriculum_statement_id", "") or "-",
                            difficulty=d.get("difficulty") if d.get("difficulty") in ("Easy", "Medium", "Hard") else "Medium")


def recheck_one(d: dict) -> tuple[dict, list[str]]:
    """Returns (updated copy of the stored question, list of plain-language changes). An empty list means nothing changed."""
    d0 = d; d = json.loads(json.dumps(d)); changes: list[str] = []
    old_decision = d.get("decision")
    checks = d.get("checks") or []
    if any(c.get("name") == "recompute" and str(c.get("msg", "")).startswith(COMPARISON_MSGS) for c in checks):
        return d, []                                              # cannot re-check: comparison details were not saved
    # ---- 1. code checks, with today's code
    try:
        new, _ = core.analyse(_rebuild(d))
    except Exception as e:
        return d, []
    new = [c.model_dump() for c in new]; names = {c["name"] for c in new}
    before = {c["name"]: c for c in checks if c["name"] in names}
    for c in new:
        o = before.get(c["name"])
        if o is None or o.get("level") != c["level"]:
            if (o or {}).get("level") == "fail" or c["level"] == "fail":
                changes.append(f"{c['name']}: {(o or {}).get('level', 'none')} -> {c['level']}" + (f" ({c['msg']})" if c.get("msg") else ""))
    checks = [c for c in checks if c["name"] not in names] + new
    # ---- 2. a second-reviewer fail that only said "no source confirms it"
    so = d.get("second_opinion") or {}
    for c in checks:
        if c.get("name") == "second_reviewer" and c.get("level") == "fail" and rv.fail_is_only_about_sources(c.get("msg", "")):
            c["level"] = "warn"; c["msg"] = c.get("msg", "") + " (No source sentence was found; that alone does not make the answer wrong.)"
            if so.get("label") == "fail": so["label"] = "doubtful"; d["second_opinion"] = so
            changes.append("second_reviewer: fail -> doubtful (it only said no source confirms the answer)")
    # ---- 3. steps that never ran because the question was rejected early: they must count as missing
    blockers = list(d.get("verification_blockers") or [])
    if old_decision == "rejected" and not any(c["level"] == "fail" for c in checks):
        for step, label in (("blind_solve", "Blind solve"), ("judge", "Review")):
            ran = (d.get("verification") or {}).get(step, {}).get("status") == "ok"
            if not ran and not any(b.startswith(step) for b in blockers):
                why = f"{label} never ran: this question was rejected by an earlier code check, which has since been fixed."
                checks.append({"name": step, "level": "warn", "msg": why}); blockers.append(f"{step} not_run: {why}")
    new_decision = pol.decide(checks, blockers)
    reviewer_changed = any(c.startswith("second_reviewer") for c in changes)
    if new_decision == old_decision and not reviewer_changed: return json.loads(json.dumps(d0)), []      # result unchanged: leave the stored question alone
    d["checks"], d["verification_blockers"], d["decision"] = checks, blockers, new_decision
    d["reasons"] = [f"{c['name']}: {c.get('msg') or c['level']}" for c in checks if c["level"] != "pass"]
    d["rechecked"] = {"at": datetime.now(timezone.utc).isoformat(timespec="seconds"), "from_decision": old_decision}
    if new_decision != old_decision: changes.append(f"decision: {old_decision} -> {new_decision}")
    return d, changes


def recheck_all(db: DB, apply: bool = False) -> dict:
    """Re-check every stored question. With apply=False nothing is written (a preview)."""
    out = {"checked": 0, "changed": [], "skipped_comparison": 0}
    for r in db.q("SELECT q.id, q.data, q.review_status, j.params FROM questions q JOIN jobs j ON j.id=q.job_id ORDER BY q.id"):
        d = json.loads(r["data"]); out["checked"] += 1
        if any(c.get("name") == "recompute" and str(c.get("msg", "")).startswith(COMPARISON_MSGS) for c in d.get("checks") or []):
            out["skipped_comparison"] += 1; continue
        nd, ch = recheck_one(d)
        if not ch: continue
        before, after = pol.evaluate(d, r["review_status"])["trust"], pol.evaluate(nd, r["review_status"])["trust"]
        out["changed"].append({"row_id": r["id"], "subject": json.loads(r["params"]).get("subject", ""), "stem": d["stem"][:110],
                               "changes": ch, "label_before": before, "label_after": after})
        if apply: db.x("UPDATE questions SET decision=?, data=? WHERE id=?", (nd["decision"], json.dumps(nd, ensure_ascii=False), r["id"]))
    return out
