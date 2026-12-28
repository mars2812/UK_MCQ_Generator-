"""Phase 2 unit tests: question verification (blind_solve, judge, finalise, trust_of). No network, no model.
Run:  python tests/test_verification.py      (or: python -m pytest tests/test_verification.py)"""
import json, os, sys, tempfile, threading
from pathlib import Path
from types import SimpleNamespace
ROOT = Path(__file__).resolve().parent.parent; sys.path.insert(0, str(ROOT))
os.environ["UKMCQ_TESTING"] = "1"                 # never load the real .env (keys) during tests
from app import core, verification as vf
from app.db import DB, trust_of, ai_status_of, READY


# ---------------------------------------------------------------- helpers
def gq(stem="Work out 1/2 + 1/4", opts=("3/4", "1/3", "1/6", "3/8"), comp="1/2 + 1/4", expl="1/2 + 1/4 = 3/4", sid="S1"):
    return core.GenQuestion(stem=stem, options=[core.GenOption(text=t, rationale="r") for t in opts], computation=comp, explanation=expl, curriculum_statement_id=sid)

def text_q(stem="Which organelle releases energy by respiration?", opts=("mitochondria", "nucleus", "ribosome", "vacuole")):
    return gq(stem=stem, opts=opts, comp=None, expl="Respiration happens in the mitochondria")

ST = core.CurriculumStatement(id="S1", key_stage="KS3", year_bands=["Year 8"], strand="Number", text="calculate exactly with fractions", verified_in_official_text=True)
CFG = core.RunConfig()
GOOD_VERDICT = {"exactly_one_correct_option": True, "explanation_supports_key": True, "statement_match": True, "year_group_fit": "appropriate", "ambiguity_or_other_issues": []}

def fin(q, blind, verdict, cfg=CFG, idx=0):
    ch, _ = core.analyse(q)
    return core.finalise(cfg, q, ch, ST, {}, {}, idx, blind, verdict, 0.0)

def ok_b(a): return vf.StepOutcome(vf.OK, value=a)
def ok_j(**kw): return vf.StepOutcome(vf.OK, value={**GOOD_VERDICT, **kw})


class FakeClient:
    """Stands in for the Groq SDK: `reply(prompt) -> str` decides what the 'model' returns, so real JSON parsing and retries are exercised."""
    def __init__(self, reply):
        self.reply, self.prompts = reply, []
        self.chat = SimpleNamespace(completions=SimpleNamespace(create=self._create))
    def _create(self, **kw):
        user = kw["messages"][-1]["content"]; self.prompts.append(user)
        content = self.reply(user, len(self.prompts))
        return SimpleNamespace(usage=SimpleNamespace(total_tokens=10),
                               choices=[SimpleNamespace(finish_reason="stop", message=SimpleNamespace(content=content))])

def llm_with(reply, max_calls=40):
    return core.LLM("openai/gpt-oss-20b", Path(tempfile.mkdtemp()), client=FakeClient(reply), max_calls=max_calls, max_json_retries=1)

def ids_in(prompt): import re; return re.findall(r"\[(q\w+)\]", prompt)


# ================================================================ 1. stable unique ids
def test_question_id_is_stable_and_unique():
    q = gq()
    a, b = fin(q, ok_b("3/4"), ok_j()).question_id, fin(gq(), ok_b("3/4"), ok_j(), idx=5).question_id
    assert a == b, "same content must give the same id, whatever its position"
    assert a != fin(q, ok_b("3/4"), ok_j(), cfg=core.RunConfig(difficulty="Hard")).question_id, "other difficulty -> other id"
    assert a != fin(q, ok_b("3/4"), ok_j(), cfg=core.RunConfig(year_group="Year 7")).question_id, "other year -> other id"
    assert a != fin(gq(opts=("3/4", "1/3", "1/6", "5/8")), ok_b("3/4"), ok_j()).question_id, "other options -> other id"
    assert a.startswith("Q_") and len(a) == 18

def test_review_ids_are_content_based_and_never_collide():
    q1, q2, q3 = gq(), gq(stem="Work out 1/3 + 1/6", comp="1/3 + 1/6", opts=("1/2", "2/9", "1/9", "2/3")), gq()
    ids = vf.assign_review_ids([q1, q2, q3])
    assert len(set(ids.values())) == 3, "identical questions still get distinct review ids"
    again = vf.assign_review_ids([q2, q1])
    assert again[id(q1)] == ids[id(q1)] and again[id(q2)] == ids[id(q2)], "id does not depend on list order"


# ================================================================ 2-4. every requested question gets an outcome; missing / incomplete detected
def test_blind_every_id_gets_an_outcome_and_missing_is_detected():
    items = [("qa", "s1"), ("qb", "s2"), ("qc", "s3")]
    llm = llm_with(lambda p, n: json.dumps({"answers": [{"id": "qa", "final_answer": "3/4"}, {"id": "qzz", "final_answer": "9"}]}))
    out = core.blind_solve(llm, items)
    assert set(out) == {"qa", "qb", "qc"}, "one outcome per requested id, unknown ids ignored"
    assert out["qa"].ok and out["qb"].status == vf.MISSING and out["qc"].status == vf.MISSING
    assert "no answer" in out["qb"].reason
    assert any("unknown ids" in w for w in llm.warnings), "invented ids are reported"

def test_blind_incomplete_answers_are_detected():
    answers = [SimpleNamespace(id="q1", final_answer=""), SimpleNamespace(id="q2", final_answer="unknown"),
               SimpleNamespace(id="q3", final_answer="1/2"), SimpleNamespace(id="q3", final_answer="3/4"),
               SimpleNamespace(id="q4", final_answer=None), SimpleNamespace(id="q5", final_answer="7"), SimpleNamespace(id="q5", final_answer="7")]
    out, extras = vf.collect_blind(answers, ["q1", "q2", "q3", "q4", "q5"])
    assert [out[i].status for i in ("q1", "q2", "q3", "q4")] == [vf.INCOMPLETE] * 4
    assert "different answers" in out["q3"].reason
    assert out["q5"].ok and out["q5"].value == "7", "a repeated identical answer is fine"

def test_reviewer_missing_and_incomplete_verdicts_are_detected():
    vs = [{"id": "q1", **GOOD_VERDICT}, {"id": "q2", "exactly_one_correct_option": True, "year_group_fit": "appropriate"},
          {"id": "q3", **GOOD_VERDICT, "year_group_fit": "maybe"},
          {"id": "q4", **GOOD_VERDICT}, {"id": "q4", **GOOD_VERDICT, "exactly_one_correct_option": False}]
    out, _ = vf.collect_verdicts([core.JudgeVerdict(**v) for v in vs], ["q1", "q2", "q3", "q4", "q5"])
    assert out["q1"].ok
    assert out["q2"].status == vf.INCOMPLETE and "explanation_supports_key" in out["q2"].reason and "statement_match" in out["q2"].reason
    assert out["q3"].ok and out["q3"].value["year_group_fit"] is None, "an unclear level is a minor warning, not an incomplete review (Phase 7)"
    assert out["q4"].status == vf.INCOMPLETE and "contradictory" in out["q4"].reason
    assert out["q5"].status == vf.MISSING


# ================================================================ 5. never AI-verified when a required step is missing
def test_missing_steps_block_ai_verified():
    q = gq()
    assert fin(q, ok_b("3/4"), ok_j()).decision == "machine_verified", "control: everything complete and clean"
    for blind, verdict, what in [(None, ok_j(), "blind_solve"), (ok_b("3/4"), None, "judge"), (None, None, "blind_solve"),
                                 (vf.StepOutcome(vf.MISSING, reason="x"), ok_j(), "blind_solve"), (ok_b("3/4"), vf.StepOutcome(vf.INCOMPLETE, reason="y"), "judge"),
                                 (vf.StepOutcome(vf.ERROR, reason="quota"), ok_j(), "blind_solve")]:
        f = fin(q, blind, verdict); d = f.model_dump()
        assert f.decision == "needs_human_review", (what, f.decision)
        assert f.verification_blockers and any(b.startswith(what) for b in f.verification_blockers), f.verification_blockers
        d["second_opinion"] = {"label": "pass"}
        assert trust_of(d, "pending") == "unverified", "a second reviewer's pass cannot cover a missing required step"

def test_empty_blind_answer_is_not_agreement():
    for bad in ("", "  ", "unknown", "N/A", "I don't know", None):
        assert not core.same_answer(bad, "3/4"), bad
        assert not core.same_answer(bad, "mitochondria"), bad
    f = fin(gq(), "", ok_j())                                         # old-style plain empty string
    assert f.decision != "machine_verified" and f.verification["blind_solve"]["status"] == vf.INCOMPLETE


# ================================================================ 6. malformed JSON / unexpected replies handled safely
def test_malformed_json_is_retried_then_recorded_as_error():
    calls = {"n": 0}
    def reply(p, n):
        calls["n"] += 1
        return "Sure! Here are the answers: q1 is 3/4"                 # never valid JSON
    out = core.blind_solve(llm_with(reply), [("q1", "a"), ("q2", "b")])
    assert {o.status for o in out.values()} == {vf.ERROR} and "LLMOutputError" in out["q1"].reason
    assert calls["n"] == 2, "bounded retries (max_json_retries=1)"

def test_recovers_after_one_bad_reply_and_accepts_lenient_shapes():
    def reply(p, n):
        if n == 1: return "{not json"
        return "```json\n" + json.dumps({"answers": {"q1": 0.75, "q2": 12}}) + "\n```"   # fenced, mapping instead of list, numbers instead of strings
    out = core.blind_solve(llm_with(reply), [("q1", "a"), ("q2", "b")])
    assert out["q1"].ok and out["q1"].value == "0.75" and out["q2"].value == "12"
    assert core.same_answer(out["q1"].value, "3/4"), "0.75 equals 3/4 exactly"

def test_judge_handles_odd_field_types():
    reply = lambda p, n: json.dumps({"verdicts": [{"id": "q1", "exactly_one_correct_option": "true", "explanation_supports_key": True, "statement_match": True,
                                                   "year_group_fit": "Appropriate", "ambiguity_or_other_issues": "units unclear"}, {"id": 7}]})
    out = core.judge(llm_with(reply), CFG, [{"id": "q1"}, {"id": "q2"}])
    assert out["q1"].ok and out["q1"].value["year_group_fit"] == "appropriate" and out["q1"].value["ambiguity_or_other_issues"] == ["units unclear"]
    assert out["q2"].status == vf.MISSING

def test_one_failed_batch_does_not_sink_the_others():
    items = [(f"q{i}", f"stem {i}") for i in range(20)]
    def reply(p, n):
        ids = ids_in(p)
        if "q0" in ids: return "garbage"                              # the first batch always fails
        return json.dumps({"answers": [{"id": i, "final_answer": "1"} for i in ids]})
    out = core.blind_solve(llm_with(reply), items, batch=8)
    assert len(out) == 20
    assert all(out[f"q{i}"].status == vf.ERROR for i in range(8)) and all(out[f"q{i}"].ok for i in range(8, 20))

def test_quota_exhaustion_is_recorded_not_raised():
    out = core.blind_solve(llm_with(lambda p, n: json.dumps({"answers": []}), max_calls=0), [("q1", "x")])
    assert out["q1"].status == vf.ERROR and "QuotaExhausted" in out["q1"].reason


# ================================================================ 7. conflicts between writer and blind solver
def test_numeric_conflict_is_a_blocker():
    f = fin(gq(), ok_b("5/8"), ok_j())
    assert f.decision == "needs_human_review" and any(b.startswith("answer_conflict") for b in f.verification_blockers)
    d = f.model_dump(); d["second_opinion"] = {"label": "pass"}
    assert trust_of(d, "pending") == "unverified", "a model's pass must not override a proven answer conflict"

def test_same_answer_is_strict():
    assert core.same_answer("0.75", "3/4") and core.same_answer("75%", "3/4") and core.same_answer("x = 3/4", "3/4")
    assert core.same_answer("12 cm", "12 cm") and core.same_answer("12", "12 cm"), "a missing unit is not a conflict"
    assert not core.same_answer("12 kg", "12 cm"), "different units are a conflict"
    assert not core.same_answer("3", "Chapter 3") and not core.same_answer("one", "the one on the left")
    assert not core.same_answer("1/2 or 3/4", "3/4"), "two candidate numbers is not a clear answer"
    assert core.same_answer("The mitochondria", "mitochondria") and core.same_answer("the cell membrane", "cell membrane")
    assert not core.same_answer("nucleus", "mitochondria")

def test_text_mismatch_is_unconfirmed_not_a_proven_conflict():
    f = fin(text_q(), ok_b("the powerhouse organelle"), ok_j())
    assert f.decision == "needs_human_review"
    assert not any(b.startswith("answer_conflict") for b in f.verification_blockers), "paraphrase of a text answer is 'unconfirmed', not a hard conflict"
    assert any(c.name == "blind_solve" and "Could not confirm" in c.msg for c in f.checks)

def test_reviewer_key_dispute_is_a_blocker():
    f = fin(gq(), ok_b("3/4"), ok_j(exactly_one_correct_option=False, ambiguity_or_other_issues=["1/3 also defensible"]))
    assert f.decision == "needs_human_review" and any(b.startswith("judge_key_dispute") for b in f.verification_blockers)


# ================================================================ 8. failed verification never reaches Ready to use
def test_failed_and_reported_are_never_ready():
    bad_key = gq(opts=("1/3", "3/4", "1/6", "3/8"))                    # declared key 1/3 is wrong; code recompute says 3/4
    f = fin(bad_key, ok_b("3/4"), ok_j()); d = f.model_dump()
    assert f.decision == "rejected" and ai_status_of(d) == "failed"
    for human in ("pending", "approved"):
        assert trust_of(d, human) == "failed" and trust_of(d, human) not in READY, human
    good = fin(gq(), ok_b("3/4"), ok_j()).model_dump()
    assert trust_of(good, "pending") == "ai_verified" and trust_of(good, "reported") == "reported" and trust_of(good, "rejected") == "failed"
    second_fail = fin(gq(), ok_b("3/4"), ok_j(ambiguity_or_other_issues=["wording"])).model_dump()
    second_fail["decision"] = "rejected"; second_fail["second_opinion"] = {"label": "fail"}
    assert trust_of(second_fail, "pending") == "failed"


# ================================================================ 9. a reason for every failed or incomplete verification
def test_every_non_verified_question_has_reasons():
    cases = [fin(gq(), None, ok_j()), fin(gq(), ok_b("5/8"), ok_j()), fin(gq(opts=("1/3", "3/4", "1/6", "3/8")), ok_b("3/4"), ok_j()),
             fin(text_q(), ok_b("nucleus"), ok_j()), fin(gq(), ok_b("3/4"), vf.StepOutcome(vf.MISSING, reason="The reviewer returned no verdict for this question."))]
    for f in cases:
        assert f.decision != "machine_verified" and f.reasons, f
        assert all(": " in r and r.split(": ", 1)[1].strip() for r in f.reasons), f.reasons
    assert "The reviewer returned no verdict" in " ".join(cases[-1].reasons)
    assert fin(gq(), ok_b("3/4"), ok_j()).reasons == [], "a clean question has nothing to explain"

def test_verification_record_is_stored_per_question():
    f = fin(gq(), vf.StepOutcome(vf.MISSING, reason="none"), ok_j())
    assert f.verification["blind_solve"]["status"] == vf.MISSING and f.verification["judge"]["status"] == vf.OK
    json.dumps(f.model_dump())                                        # must be JSON-serialisable for the database


# ================================================================ 10. human approval is separate from AI verification
def test_human_approval_is_separate_from_ai_status():
    unv = fin(gq(), None, ok_j()).model_dump()
    assert ai_status_of(unv) == "unverified" and trust_of(unv, "approved") == "approved"
    assert unv["decision"] == "needs_human_review", "approving does not rewrite the AI decision"
    ver = fin(gq(), ok_b("3/4"), ok_j()).model_dump()
    assert ai_status_of(ver) == "verified" and trust_of(ver, "pending") == "ai_verified" and trust_of(ver, "approved") == "approved"

def test_db_exposes_both_statuses_separately():
    db = DB(Path(tempfile.mkdtemp()) / "t.sqlite3")
    p = {"mode": "uk", "subject": "Mathematics", "year_group": "Year 8", "topic": "Fractions", "difficulty": "Medium", "n_questions": 3}
    jid = db.create_job(p, "t", "groq")
    qs = [fin(gq(), None, ok_j()).model_dump(), fin(gq(stem="Work out 1/3 + 1/6", comp="1/3 + 1/6", opts=("1/2", "2/9", "1/9", "2/3"), expl="1/3 + 1/6 = 1/2"), ok_b("1/2"), ok_j()).model_dump()]
    db.store_questions(jid, qs)
    rows = {q["question_id"]: q for q in db.questions(jid)}
    unv = rows[qs[0]["question_id"]]; db.review(unv["row_id"], "approved", "checked by me")
    after = {q["question_id"]: q for q in db.questions(jid)}
    a = after[qs[0]["question_id"]]; b = after[qs[1]["question_id"]]
    assert (a["ai_status"], a["human_status"], a["trust"]) == ("unverified", "approved", "approved")
    assert (b["ai_status"], b["human_status"], b["trust"]) == ("verified", "pending", "ai_verified")
    assert a["verification_blockers"] and a["reasons"], "the reason survives the round trip through the database"

def test_legacy_rows_without_verification_record_are_not_upgraded_by_a_pass():
    legacy = {"decision": "needs_human_review", "second_opinion": {"label": "pass"}}     # stored before Phase 2: we cannot tell whether a step was missing
    assert trust_of(legacy, "pending") == "unverified"
    assert trust_of({"decision": "machine_verified"}, "pending") == "ai_verified"


# ================================================================ pipeline wiring
def test_job_is_marked_done_only_after_every_step_is_recorded():
    """Regression for the race found in Phase 1: the Librarian used to mark the job done before its own agent_runs row was closed."""
    from app import agents as ag
    db = DB(Path(tempfile.mkdtemp()) / "t.sqlite3")
    jid = db.create_job({"mode": "uk", "subject": "x", "year_group": "Year 8", "topic": "t", "difficulty": "Easy", "n_questions": 3}, "t", "groq")
    seen = []; real_finish = db.finish_agent
    def spy(run_id, status, **kw):
        seen.append(db.get_job(jid)["status"]); return real_finish(run_id, status, **kw)
    db.finish_agent = spy
    class Lib(ag.Agent):
        name, role = "Librarian", "stores"
        def run(self, ctx): ctx.done_fields = {"stage": "Done", "n_have": 0}
    class Noop(ag.Agent):
        name, role = "Router", "noop"
        def run(self, ctx): pass
    fake_llm = SimpleNamespace(snapshot=lambda: {"calls": 0, "tokens": 0, "cache_hits": 0}, last_provider="groq")
    old = ag.PIPELINE; ag.PIPELINE = [Noop(), Lib()]
    try: ag.run_job(ag.Ctx(job_id=jid, params={"mode": "uk"}, db=db, make_llm=lambda: fake_llm, data_dir=Path(tempfile.mkdtemp())))
    finally: ag.PIPELINE = old
    assert seen and all(s != "done" for s in seen), f"job status while steps were being recorded: {seen}"
    assert db.get_job(jid)["status"] == "done"
    assert all(r["status"] == "done" for r in db.agent_runs(jid))


if __name__ == "__main__":
    tests = [(n, f) for n, f in sorted(globals().items()) if n.startswith("test_") and callable(f)]
    bad = 0
    for n, f in tests:
        try: f(); print(f"OK  {n}")
        except Exception as e:
            bad += 1; import traceback; print(f"BAD {n}: {type(e).__name__}: {e}\n{traceback.format_exc()[-700:]}")
    print(f"\n{len(tests) - bad}/{len(tests)} verification tests passed.")
    sys.exit(1 if bad else 0)