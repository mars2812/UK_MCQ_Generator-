"""Phase 4 unit tests: the verification policy (app/policy.py). No network, no model.
Run:  python tests/test_policy.py      (or: python -m pytest tests/test_policy.py)"""
import os, re, sys
from pathlib import Path
ROOT = Path(__file__).resolve().parent.parent; sys.path.insert(0, str(ROOT))
os.environ["UKMCQ_TESTING"] = "1"                 # never load the real .env (keys) during tests
from app import policy as pol, core, verification as vf, evaluation, db as dbmod


def q(decision="needs_human_review", blockers=(), checks=None, second=None, mode="uk", writer="groq", legacy=False):
    d = {"decision": decision, "verification_blockers": list(blockers),
         "checks": checks if checks is not None else ([{"name": "judge", "level": "warn", "msg": "fit=above"}] if decision == "needs_human_review" else []),
         "policy": {"version": pol.POLICY_VERSION}}
    if not legacy: d["verification"] = {"mode": mode, "writer_provider": writer}
    if second: d["second_opinion"] = second
    return d

PASS_OTHER = {"label": "pass", "by": "gemini", "quote": ""}
FAIL_CHECK = [{"name": "recompute", "level": "fail", "msg": "Recomputed value 3/4 matches option(s) [1], not the declared key."}]


# ================================================================ the five labels and their priority
def test_each_label_and_priority_order():
    assert pol.evaluate(q("machine_verified"), "pending")["trust"] == "ai_verified"
    assert pol.evaluate(q(), "pending")["trust"] == "unverified"
    assert pol.evaluate(q(), "approved")["trust"] == "approved"
    assert pol.evaluate(q("rejected", checks=FAIL_CHECK), "pending")["trust"] == "failed"
    assert pol.evaluate(q("machine_verified"), "rejected")["trust"] == "failed", "a person's rejection is a failure"
    for d in (q("machine_verified"), q(), q("rejected", checks=FAIL_CHECK)):
        assert pol.evaluate({**d, "review_note": "key wrong"}, "reported")["trust"] == "reported", "reported beats everything"
    assert pol.evaluate(q("rejected", checks=FAIL_CHECK), "approved")["trust"] == "failed", "approving cannot hide a failed automated check"

def test_only_approved_and_ai_verified_are_ready():
    assert pol.READY == ("approved", "ai_verified") and evaluation.READY is pol.READY and dbmod.READY is pol.READY, "one definition of ready"
    for d, h, ready in [(q("machine_verified"), "pending", True), (q(), "approved", True), (q(), "pending", False),
                        (q("rejected", checks=FAIL_CHECK), "pending", False), (q("machine_verified"), "reported", False)]:
        assert pol.evaluate(d, h)["ready"] is ready, (d["decision"], h)

def test_decide_for_new_questions():
    C = core.Check
    assert pol.decide([C(name="a", level="pass")], []) == "machine_verified"
    assert pol.decide([C(name="a", level="pass")], ["blind_solve missing: x"]) == "needs_human_review", "a blocker alone is enough to hold it"
    assert pol.decide([C(name="a", level="warn")], []) == "needs_human_review"
    assert pol.decide([C(name="a", level="fail"), C(name="b", level="pass")], ["x"]) == "rejected"


# ================================================================ the second-reviewer rule
def test_independent_second_reviewer_can_clear_soft_warnings():
    r = pol.evaluate(q(second=PASS_OTHER), "pending")
    assert r["trust"] == "ai_verified" and "independent" in r["reasons"][0]

def test_second_reviewer_never_clears_a_blocker():
    for b in ["blind_solve missing: no answer", "judge incomplete: fields", "answer_conflict: 3/4 vs 5/8", "judge_key_dispute: two answers",
              "insufficient_evidence: none (doc)", "invalid_evidence_ids: x", "invented_page_reference: p12", "unverified_quotation: x"]:
        r = pol.evaluate(q(blockers=[b], second=PASS_OTHER), "pending")
        assert r["trust"] == "unverified" and any(pol.BLOCKERS[b.split(':')[0].split(' ')[0]] in x for x in r["reasons"]), (b, r["reasons"])

def test_second_reviewer_from_the_writers_provider_does_not_count():
    r = pol.evaluate(q(second={"label": "pass", "by": "groq"}), "pending")
    assert r["trust"] == "unverified" and "not independent" in " ".join(r["reasons"])
    assert pol.evaluate(q(second={"label": "pass"}), "pending")["trust"] == "unverified", "unknown reviewer = not shown to be independent"

def test_pdf_pass_needs_a_quote():
    assert pol.evaluate(q(mode="pdf", second={"label": "pass", "by": "gemini", "quote": ""}), "pending")["trust"] == "unverified"
    assert pol.evaluate(q(mode="pdf", second={"label": "pass", "by": "gemini", "quote": "Plants make glucose."}), "pending")["trust"] == "ai_verified"

def test_doubtful_or_failing_second_opinion_never_verifies():
    for lab in ("doubtful", "fail"):
        assert pol.evaluate(q(second={"label": lab, "by": "gemini"}), "pending")["trust"] == "unverified"

def test_questions_from_before_the_policy_are_judged_conservatively():
    r = pol.evaluate(q(legacy=True, second=PASS_OTHER), "pending")
    assert r["trust"] == "unverified" and r["generated_under"] == pol.POLICY_VERSION
    old = {"decision": "needs_human_review", "checks": [], "second_opinion": PASS_OTHER}
    assert pol.evaluate(old, "pending")["generated_under"] == "before 2026-11.1"


# ================================================================ policy 2026-11.2: no source sentence (skills like grammar), outside PDF mode
NO_SOURCE = {"name": "grounding", "level": "warn", "msg": "Insufficient evidence: no evidence chunks were available"}
BLIND_PASS = {"name": "blind_solve", "level": "pass", "msg": "An independent model picked the marked answer."}
def ns(checks, judge="ok", mode="uk", second=PASS_OTHER):
    d = q(checks=checks, second=second, mode=mode); d["verification"]["judge"] = {"status": judge}; return d

def test_no_source_is_cleared_only_by_full_independent_agreement():
    r = pol.evaluate(ns([NO_SOURCE, BLIND_PASS]), "pending")
    assert r["trust"] == "ai_verified" and "every AI check agreed" in r["reasons"][0]
    assert pol.evaluate(ns([NO_SOURCE, {"name": "blind_solve", "level": "warn", "msg": "Could not confirm"}]), "pending")["trust"] == "unverified", "blind check must agree"
    assert pol.evaluate(ns([NO_SOURCE]), "pending")["trust"] == "unverified", "no blind check at all"
    assert pol.evaluate(ns([NO_SOURCE, BLIND_PASS], judge="incomplete"), "pending")["trust"] == "unverified", "review must be complete"
    assert pol.evaluate(ns([NO_SOURCE, BLIND_PASS], second={"label": "pass", "by": "groq"}), "pending")["trust"] == "unverified", "second reviewer must be independent"
    assert pol.evaluate(ns([NO_SOURCE, BLIND_PASS], second=None), "pending")["trust"] == "unverified", "a second reviewer pass is still required"

def test_pdf_questions_still_need_the_document():
    from app import grounding as gr, core as C
    g = gr.assess(C.GenQuestion(stem="Which gas do plants release at night?", options=[C.GenOption(text=t, rationale="r") for t in ("carbon dioxide", "oxygen", "nitrogen", "argon")],
                                explanation="x", curriculum_statement_id="S"), [], {}, doc_mode=True)
    assert any(b.startswith("insufficient_evidence") for b in g["blockers"]), "PDF mode keeps the hard block"
    d = ns([NO_SOURCE, BLIND_PASS], mode="pdf", second={"label": "pass", "by": "gemini", "quote": "x"}); d["verification_blockers"] = g["blockers"]
    assert pol.evaluate(d, "pending")["trust"] == "unverified"


# ================================================================ human approval stays separate
def test_approval_is_recorded_separately_and_explains_itself():
    d = q(blockers=["answer_conflict: 3/4 vs 5/8"])
    r = pol.evaluate(d, "approved")
    assert (r["trust"], r["ai_status"], r["human_status"]) == ("approved", "unverified", "approved")
    assert "Approved by a person." in r["reasons"] and any("did not verify" in x for x in r["reasons"]), "the label says the AI did not verify it"
    assert d["decision"] == "needs_human_review" and d["verification_blockers"], "approval never rewrites the AI record"

def test_every_label_has_reasons():
    for d, h in [(q("machine_verified"), "pending"), (q(), "pending"), (q(), "approved"), (q("rejected", checks=FAIL_CHECK), "pending"),
                 (q(), "reported"), (q(), "rejected"), (q(blockers=["judge missing: x"]), "pending")]:
        r = pol.evaluate(d, h); assert r["reasons"] and all(isinstance(x, str) and x for x in r["reasons"]), (h, r)
    assert "Recomputed value" in pol.evaluate(q("rejected", checks=FAIL_CHECK), "pending")["reasons"][0]


# ================================================================ the policy, the code and the page stay in step
def test_every_blocker_the_code_can_raise_is_described_in_the_policy():
    src = "".join((ROOT / "app" / f).read_text(encoding="utf-8") for f in ("core.py", "grounding.py"))
    raised = set(re.findall(r'blockers\.append\(f?"([a-z_]+)', src))
    assert raised and raised <= set(pol.BLOCKERS), raised - set(pol.BLOCKERS)

def test_new_questions_carry_the_policy_version():
    g = core.GenQuestion(stem="Work out 1/2 + 1/4", options=[core.GenOption(text=t, rationale="r") for t in ("3/4", "1/3", "1/6", "3/8")],
                         computation="1/2 + 1/4", explanation="1/2 + 1/4 = 3/4", curriculum_statement_id="S1")
    st = core.CurriculumStatement(id="S1", key_stage="KS3", year_bands=["Year 8"], strand="N", text="x", verified_in_official_text=True)
    ch, _ = core.analyse(g)
    ok = vf.StepOutcome(vf.OK, value={"exactly_one_correct_option": True, "explanation_supports_key": True, "statement_match": True, "year_group_fit": "appropriate", "ambiguity_or_other_issues": []})
    f = core.finalise(core.RunConfig(), g, ch, st, {}, {}, 0, vf.StepOutcome(vf.OK, value="3/4"), ok, 0.0)
    assert f.policy["version"] == pol.POLICY_VERSION and f.decision == "machine_verified"
    assert pol.evaluate(f.model_dump(), "pending")["trust"] == "ai_verified"

def test_policy_description_covers_every_label():
    d = pol.describe(); names = {r["name"].lower().replace("-", "_") for r in d["rules"]}
    assert {"reported", "failed", "approved", "ai_verified", "unverified"} <= names and d["version"] == pol.POLICY_VERSION


# ================================================================ 2026-12.1: calculations proved by code need no PDF quote
def _calc(blind="pass", recompute="pass", judge="ok", label="doubtful", reason="The marked answer 12 m is correct. The reviewer could not quote a sentence from your document that proves the answer.", by="nvidia", blockers=()):
    d = q(blockers=blockers, mode="pdf", checks=[{"name": "recompute", "level": recompute}, {"name": "blind_solve", "level": blind},
          {"name": "curriculum_evidence", "level": "warn", "msg": "No official curriculum text"}], second={"label": label, "reason": reason, "by": by, "quote": ""})
    d["verification"].update({"blind_solve": {"status": "ok" if blind == "pass" else "error"}, "judge": {"status": judge}})
    return pol.evaluate(d, "pending")["trust"]

def test_proved_calculation_needs_no_quote():
    assert _calc() == "ai_verified", "ladder 13/5 -> 12: code, blind solver and reviewer all agree"
    assert _calc(label="pass") == "ai_verified"
    assert _calc(blockers=["insufficient_evidence: the evidence does not state the answer"]) == "ai_verified"

def test_proved_calculation_still_has_limits():
    assert _calc(blind="warn") == "unverified", "blind solver did not agree"
    assert _calc(recompute="warn") == "unverified", "code could not recompute it"
    assert _calc(judge="error") == "unverified", "review incomplete"
    assert _calc(by="groq") == "unverified", "the reviewer must be independent of the writer"
    assert _calc(reason="The key is wrong; the answer should be 13 m.") == "unverified", "a reviewer that doubts the key still blocks"
    assert _calc(label="fail", reason="Answer should be 13 m") == "unverified"
    assert _calc(blockers=["answer_conflict: key 17 vs 19"]) == "unverified", "real blockers are never waived"
    assert _calc(blockers=["unverified_quotation: not in the document"]) == "unverified"

def test_word_questions_from_a_pdf_still_need_a_quote():
    d = q(mode="pdf", checks=[{"name": "blind_solve", "level": "pass"}, {"name": "recompute", "level": "warn", "msg": "No machine-checkable computation"}],
          second={"label": "pass", "by": "nvidia", "quote": ""})
    d["verification"].update({"blind_solve": {"status": "ok"}, "judge": {"status": "ok"}})
    assert pol.evaluate(d, "pending")["trust"] == "unverified"


if __name__ == "__main__":
    tests = [(n, f) for n, f in sorted(globals().items()) if n.startswith("test_") and callable(f)]
    bad = 0
    for n, f in tests:
        try: f(); print(f"OK  {n}")
        except Exception as e:
            bad += 1; import traceback; print(f"BAD {n}: {type(e).__name__}: {e}\n{traceback.format_exc()[-700:]}")
    print(f"\n{len(tests) - bad}/{len(tests)} policy tests passed.")
    sys.exit(1 if bad else 0)
