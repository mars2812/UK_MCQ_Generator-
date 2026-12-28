"""Re-check tool tests: stored questions get today's code checks, without any model call. Run:  python tests/test_recheck.py"""
import json, os, sys, tempfile
from pathlib import Path
ROOT = Path(__file__).resolve().parent.parent; sys.path.insert(0, str(ROOT))
os.environ["UKMCQ_TESTING"] = "1"
from app import recheck as R, policy as pol
from app.db import DB

def stored(stem, opts, key="A", comp=None, checks=(), decision="rejected", second=None, ver=None):
    d = {"question_id": "Q_" + str(abs(hash(stem)))[:8], "stem": stem, "options": dict(zip("ABCD", opts)), "key": key, "explanation": f"The answer is {dict(zip('ABCD', opts))[key]}",
         "computation": comp, "difficulty": "Medium", "curriculum_statement_id": "S1", "distractor_rationales": {L: "misconception" for L in "ABCD"},
         "checks": [dict(c) for c in checks], "decision": decision, "verification_blockers": [], "verification": ver or {"blind_solve": {"status": "not_run"}, "judge": {"status": "not_run"}, "mode": "uk", "writer_provider": "groq"},
         "policy": {"version": pol.POLICY_VERSION}, "evidence": []}
    if second: d["second_opinion"] = second
    return d

MIXED = stored(r"Find the value of \(5\frac12 - 2\frac34\).", ["2_3/4", "2_3/8", "3_1/4", "2_1/4"], comp="5_1/2-2_3/4",
               checks=[{"name": "recompute", "level": "fail", "msg": "Recomputed value 11/4 matches NO option."}, {"name": "distinct_values", "level": "fail", "msg": "equal"}])
XYLEM = stored("Which structure transports water from roots to leaves?", ["Xylem vessels", "Phloem sieve tubes", "Chloroplasts", "Guard cells"],
               checks=[{"name": "structure", "level": "pass"}, {"name": "blind_solve", "level": "pass"}, {"name": "judge", "level": "pass"},
                       {"name": "second_reviewer", "level": "fail", "msg": "No source sentence confirms xylem function"}],
               second={"label": "fail", "by": "nvidia"}, ver={"blind_solve": {"status": "ok"}, "judge": {"status": "ok"}, "mode": "uk", "writer_provider": "groq"})
TWINS = stored("Calculate (3/4 + 2/5) x 6/7.", ["69/70", "23/20", "138/140", "23/28"], comp="(3/4+2/5)*6/7", checks=[{"name": "recompute", "level": "fail", "msg": "Multiple options equal"}])
WRONGKEY = stored("Which is NOT a type of enquiry?", ["Fair testing", "Pattern seeking", "Measuring resistance", "Observing over time"],
                  checks=[{"name": "structure", "level": "pass"}, {"name": "second_reviewer", "level": "fail", "msg": "The marked option is actually listed; the correct answer is measuring resistance."}],
                  second={"label": "fail"}, ver={"blind_solve": {"status": "ok"}, "judge": {"status": "ok"}, "mode": "uk", "writer_provider": "groq"})
COMPARE = stored("Which fraction is the greatest?", [r"\frac{3}{4}", r"\frac{2}{3}", r"\frac{7}{10}", r"\frac{5}{8}"],
                 checks=[{"name": "recompute", "level": "fail", "msg": "Recomputed winner A is in options [0, 1, 2, 3], declared key is option 0."}])
GOOD = stored("Work out 1/2 + 1/4.", ["3/4", "1/3", "1/6", "3/8"], comp="1/2+1/4", decision="machine_verified",
              ver={"blind_solve": {"status": "ok"}, "judge": {"status": "ok"}, "mode": "uk", "writer_provider": "groq"})


def test_a_fixed_bug_unrejects_the_question_but_never_makes_it_ai_verified():
    d, ch = R.recheck_one(MIXED)
    assert d["decision"] == "needs_human_review" and any("recompute: fail -> pass" in c for c in ch)
    assert pol.evaluate(d, "pending")["trust"] == "unverified", "blind solve and review never ran, so a person must check it"
    assert any(b.startswith("blind_solve not_run") for b in d["verification_blockers"]) and d["rechecked"]["from_decision"] == "rejected"

def test_source_only_second_review_fail_becomes_doubtful():
    d, ch = R.recheck_one(XYLEM)
    assert d["decision"] == "needs_human_review" and d["second_opinion"]["label"] == "doubtful" and any("doubtful" in c for c in ch)
    assert pol.evaluate(d, "pending")["trust"] == "unverified"

def test_real_problems_stay_rejected_and_unchanged_questions_are_left_alone():
    for q in (TWINS, WRONGKEY):
        d, ch = R.recheck_one(q); assert d["decision"] == "rejected" and pol.evaluate(d, "pending")["trust"] == "failed", ch
    assert R.recheck_one(GOOD)[1] == [] and R.recheck_one(COMPARE)[1] == []

def test_preview_writes_nothing_and_apply_writes():
    db = DB(Path(tempfile.mkdtemp()) / "t.sqlite3")
    jid = db.create_job({"mode": "uk", "subject": "Maths", "year_group": "Year 8", "topic": "t", "difficulty": "Medium", "n_questions": 6}, "t", "groq")
    db.store_questions(jid, [MIXED, XYLEM, TWINS, WRONGKEY, COMPARE, GOOD])
    snap = [r["data"] for r in db.q("SELECT data FROM questions ORDER BY id")]
    p = R.recheck_all(db, apply=False)
    assert p["checked"] == 6 and p["skipped_comparison"] == 1 and len(p["changed"]) == 2 and [r["data"] for r in db.q("SELECT data FROM questions ORDER BY id")] == snap
    assert {c["label_before"] for c in p["changed"]} == {"failed"} and {c["label_after"] for c in p["changed"]} == {"unverified"}
    R.recheck_all(db, apply=True)
    dec = {json.loads(r["data"])["stem"]: r["decision"] for r in db.q("SELECT decision, data FROM questions")}
    want = {MIXED["stem"]: "needs_human_review", XYLEM["stem"]: "needs_human_review", TWINS["stem"]: "rejected",
            WRONGKEY["stem"]: "rejected", COMPARE["stem"]: "rejected", GOOD["stem"]: "machine_verified"}
    assert dec == want, dec
    assert R.recheck_all(db, apply=False)["changed"] == [], "running it again changes nothing"


if __name__ == "__main__":
    tests = [(n, f) for n, f in sorted(globals().items()) if n.startswith("test_") and callable(f)]
    bad = 0
    for n, f in tests:
        try: f(); print(f"OK  {n}")
        except Exception as e:
            bad += 1; import traceback; print(f"BAD {n}: {type(e).__name__}: {e}\n{traceback.format_exc()[-700:]}")
    print(f"\n{len(tests) - bad}/{len(tests)} recheck tests passed.")
    sys.exit(1 if bad else 0)
