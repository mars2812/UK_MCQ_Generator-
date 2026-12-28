"""Benchmark tests: blind, balanced labelling and honest statistics. No network. Run:  python tests/test_benchmark.py"""
import json, os, sys, tempfile
from pathlib import Path
ROOT = Path(__file__).resolve().parent.parent; sys.path.insert(0, str(ROOT))
os.environ["UKMCQ_TESTING"] = "1"
from app import evaluation as E, policy as pol
from app.db import DB


def q(i, decision, subject="Maths", blockers=(), second=None):
    d = {"stem": f"Question number {i} about {subject}?", "options": {L: f"{L} option {i}" for L in "ABCD"}, "key": "A", "explanation": "because",
         "decision": decision, "checks": [{"name": "recompute", "level": "fail", "msg": "wrong key"}] if decision == "rejected" else [],
         "verification_blockers": list(blockers), "verification": {"mode": "uk", "writer_provider": "groq"}, "policy": {"version": pol.POLICY_VERSION}}
    if second: d["second_opinion"] = second
    return d

def make_db(spec):
    """spec: list of (decision, subject, blockers)."""
    db = DB(Path(tempfile.mkdtemp()) / "t.sqlite3")
    by_subj = {}
    for i, (dec, subj, bl) in enumerate(spec):
        jid = by_subj.get(subj) or db.create_job({"mode": "uk", "subject": subj, "year_group": "Year 8", "topic": "t", "difficulty": "Medium", "n_questions": 5}, "t", "groq")
        by_subj[subj] = jid
        d = q(i, dec, subj, bl); db.store_questions(jid, [{**d, "question_id": f"Q_{i}", "evidence": []}])
    db.x("UPDATE jobs SET status='done', tokens=1000")
    return db

def fps(db): return {qq["d"]["stem"]: fp for fp, qq in E._questions(db).items()}


def test_wilson_interval_is_honest_about_small_samples():
    assert E.wilson(0, 0) is None
    lo, hi = E.wilson(10, 10); assert hi == 100.0 and lo < 75, "10 out of 10 does not prove 100%"
    lo, hi = E.wilson(95, 100); assert 88 < lo < 90 and 97 < hi < 99
    lo, hi = E.wilson(5, 10); assert lo < 50 < hi

def test_labelling_is_blind_and_balanced_across_ai_status():
    db = make_db([("machine_verified", "Maths", ())] * 6 + [("rejected", "Maths", ())] * 2 + [("needs_human_review", "Maths", ("judge missing: x",))] * 2)
    first = [E.next_to_label(db) for _ in range(1)][0]
    assert not any(k in first for k in ("ai_status", "trust", "decision", "checks", "verification_blockers"))
    seen = []
    for _ in range(6):
        n = E.next_to_label(db); seen.append(E._questions(db)[n["fp"]]["ai_status"]); E.set_label(db, n["fp"], "correct")
    assert set(seen[:3]) == {"verified", "failed", "unverified"}, f"the first three cover every AI result, not just the common one: {seen}"

def test_metrics_grade_the_ai_not_the_human_approval():
    db = make_db([("machine_verified", "Maths", ())] * 4 + [("rejected", "Maths", ())] * 2 + [("needs_human_review", "Maths", ("answer_conflict: x",))] * 2)
    f = fps(db); st = sorted(f)
    for s_ in st:
        i = int(s_.split()[2]); E.set_label(db, f[s_], "wrong" if i in (0, 4, 6) else "correct", "B also right" if i == 0 else "")
    for i in (0, 6):                                     # a person approved a verified miss (0) and a WRONG unverified question (6)
        db.review(db.one(f"SELECT id FROM questions WHERE data LIKE '%Question number {i} %'")["id"], "approved", "")
    r = E.evaluate(db)
    assert r["labelled"] == 8
    assert (r["precision_ai_verified"]["k"], r["precision_ai_verified"]["n"]) == (3, 4), "approvals are ignored: question 6 stays unverified, so it is not counted as a verified question"
    assert (r["bad_caught"]["k"], r["bad_caught"]["n"]) == (2, 3)
    assert (r["correct_failed"]["k"], r["correct_failed"]["n"]) == (1, 5) and r["false_alarms"]
    assert r["missed"][0]["human_reason"] == "B also right"
    assert r["caught_by"] == {"failed check: recompute": 1, "blocker: answer_conflict": 1}
    assert r["confusion"]["verified"] == {"correct": 3, "wrong": 1}
    assert r["warnings"] and "at least 30" in r["warnings"][0]
    assert r["cost"]["tokens_per_ai_verified"] == round(db.one("SELECT SUM(tokens) t FROM jobs")["t"] / 4)

def test_flawed_counts_as_bad_and_labels_can_be_changed_or_cleared():
    db = make_db([("machine_verified", "English", ())] * 2); f = list(fps(db).values())
    E.set_label(db, f[0], "flawed"); E.set_label(db, f[1], "correct")
    r = E.evaluate(db); assert r["precision_ai_verified"]["k"] == 1 and r["bad_caught"] == {"k": 0, "n": 1, "pct": 0.0, "ci95": E.wilson(0, 1)}
    E.set_label(db, f[0], "correct"); assert E.evaluate(db)["precision_ai_verified"]["k"] == 2
    E.set_label(db, f[0], ""); assert E.evaluate(db)["labelled"] == 1
    try: E.set_label(db, f[0], "maybe"); assert False
    except ValueError: pass

def test_by_subject_import_runs_and_report():
    db = make_db([("machine_verified", "Maths", ())] * 2 + [("machine_verified", "Science", ())] * 2)
    entries = [{"fp": fp, "human_label": "correct"} for fp in fps(db).values()] + [{"fp": "nope", "human_label": "correct"}, {"fp": "x", "human_label": ""}]
    n, skipped = E.import_labels(db, entries); assert (n, skipped) == (5, 1)
    r = E.evaluate(db); assert set(r["by_subject"]) == {"Maths", "Science"} and r["skipped"] == 1, "a label for an unknown question is skipped"
    rid = E.record_run(db, r, "baseline"); h = E.history(db); assert h[-1]["id"] == rid and h[-1]["note"] == "baseline" and h[-1]["policy_version"] == pol.POLICY_VERSION
    md = E.report_markdown(r, h); assert "| Maths |" in md and "baseline" not in md and "Wilson" in md and "## Saved runs" in md

def test_old_names_still_work():
    db = make_db([("machine_verified", "Maths", ())] * 2); f = list(fps(db).values())
    r = E.evaluate(db, [{"fp": f[0], "human_label": "correct"}, {"fp": f[1], "human_label": "wrong"}])
    assert r["precision_of_ready_pct"] == 50.0 and r["wrong_total"] == 1 and r["wrong_caught"] == 0 and E.labels(db) == {}, "a file is evaluated without being stored"


if __name__ == "__main__":
    tests = [(n, f) for n, f in sorted(globals().items()) if n.startswith("test_") and callable(f)]
    bad = 0
    for n, f in tests:
        try: f(); print(f"OK  {n}")
        except Exception as e:
            bad += 1; import traceback; print(f"BAD {n}: {type(e).__name__}: {e}\n{traceback.format_exc()[-700:]}")
    print(f"\n{len(tests) - bad}/{len(tests)} benchmark tests passed.")
    sys.exit(1 if bad else 0)
