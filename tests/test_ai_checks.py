"""Phase 7 tests: AI models can verify word-based questions. Blind CHOICE (shuffled options, no key), lenient year-fit reading,
and evidence from a reviewer's quote that code confirms. No network. Run:  python tests/test_ai_checks.py"""
import json, os, sys, tempfile
from pathlib import Path
from types import SimpleNamespace
ROOT = Path(__file__).resolve().parent.parent; sys.path.insert(0, str(ROOT))
os.environ["UKMCQ_TESTING"] = "1"
from app import core, verification as vf, grounding as gr, policy as pol, agents as ag


class FakeClient:
    def __init__(self, reply): self.reply, self.prompts = reply, []; self.chat = SimpleNamespace(completions=SimpleNamespace(create=self._c))
    def _c(self, **kw):
        u = kw["messages"][-1]["content"]; self.prompts.append(u)
        return SimpleNamespace(usage=SimpleNamespace(total_tokens=5), choices=[SimpleNamespace(finish_reason="stop", message=SimpleNamespace(content=self.reply(u)))])
def llm_with(reply): return core.LLM("openai/gpt-oss-120b", Path(tempfile.mkdtemp()), client=FakeClient(reply), max_calls=20, max_json_retries=1)

FAIR = core.GenQuestion(stem="Which of the following best describes a fair test in a scientific investigation?",
    options=[core.GenOption(text=t, rationale="r") for t in ("Changing only one variable while keeping all others constant", "Only observing without recording any data",
                                                             "Changing several variables at once to see combined effects", "Using the same materials but different procedures each time")],
    explanation="A fair test changes only one variable.", curriculum_statement_id="S1")
ST = core.CurriculumStatement(id="S1", key_stage="KS2", year_bands=["Year 5", "Year 6"], strand="Working scientifically", text="planning fair tests", verified_in_official_text=True)
CFG = core.RunConfig(subject="Science", year_group="Year 5")
GOOD = {"exactly_one_correct_option": True, "explanation_supports_key": True, "statement_match": True, "year_group_fit": "appropriate", "ambiguity_or_other_issues": []}
def fin(blind, verdict=None):
    ch, _ = core.analyse(FAIR)
    return core.finalise(CFG, FAIR, ch, ST, {}, {}, 0, blind, verdict or vf.StepOutcome(vf.OK, value=GOOD), 0.0)


# ---------------------------------------------------------------- the year-fit bug seen live
def test_year_fit_is_read_the_way_real_models_write_it():
    for raw, want in [("appropriate", "appropriate"), ("Appropriate for Year 5", "appropriate"), ("APPROPRIATE.", "appropriate"), ("too easy", "below"),
                      ("Below the expected level", "below"), ("above KS2", "above"), ("too difficult for Year 3", "above"), ("suitable", "appropriate"),
                      ("", None), (None, None), ("maybe", None)]:
        assert vf.year_fit(raw) == want, (raw, vf.year_fit(raw))

def test_reviewer_saying_appropriate_for_year_5_is_a_complete_clean_verdict():
    reply = lambda u: json.dumps({"verdicts": [{"id": "q1", **GOOD, "year_group_fit": "Appropriate for Year 5"}, {"id": "q2", **{k: v for k, v in GOOD.items() if k != "year_group_fit"}}]})
    llm = llm_with(reply); out = core.judge(llm, CFG, [{"id": "q1"}, {"id": "q2"}])
    assert out["q1"].ok and out["q1"].value["year_group_fit"] == "appropriate"
    assert out["q2"].ok and out["q2"].value["year_group_fit"] is None, "no level given: still a complete review"
    assert "below, appropriate or above" in llm.client.prompts[0], "the allowed words are back in the prompt"
    assert core.JudgeVerdict.model_json_schema()["properties"]["year_group_fit"]["enum"] == ["below", "appropriate", "above"]
    f = fin(vf.StepOutcome(vf.OK, value={"picked": FAIR.options[0].text, "letter": "B"}), out["q2"])
    assert not f.verification_blockers and any(c.name == "judge" and c.level == "warn" and "not stated" in c.msg for c in f.checks), "missing level = minor warning only"


# ---------------------------------------------------------------- blind choice for word-based questions
def test_blind_choice_sees_shuffled_options_and_never_the_key():
    seen = {}
    def reply(u):
        seen["u"] = u; return json.dumps({"choices": [{"id": "qa", "letter": "C"}]})
    opts = ["Only observing", "Changing several variables", "Changing only one variable", "Different procedures"]
    out = core.blind_choose(llm_with(reply), [("qa", FAIR.stem, opts)])
    assert out["qa"].ok and out["qa"].value == {"picked": "Changing only one variable", "letter": "C"}
    assert "key" not in seen["u"].lower() and "C) Changing only one variable" in seen["u"]

def test_letters_are_read_however_the_model_writes_them():
    o = ["alpha beta", "gamma delta", "epsilon zeta", "eta theta"]
    for raw, want in [("B", "B"), ("b)", "B"), ("(c)", "C"), ("Option D", "D"), ("The answer is A", "A"), ("gamma delta", "B"), ("D. eta theta", "D"), ("E", None), ("", None), ("both", None)]:
        assert vf.parse_letter(raw, o) == want, (raw, vf.parse_letter(raw, o))
    out, _ = vf.collect_choices([SimpleNamespace(id="q1", letter="A"), SimpleNamespace(id="q1", letter="C"), SimpleNamespace(id="q2", letter="Z")],
                                [("q1", "s", o), ("q2", "s", o), ("q3", "s", o)])
    assert out["q1"].status == vf.INCOMPLETE and out["q2"].status == vf.INCOMPLETE and out["q3"].status == vf.MISSING

def test_blind_choice_agreeing_passes_and_disagreeing_is_a_real_conflict():
    ok = fin(vf.StepOutcome(vf.OK, value={"picked": FAIR.options[0].text, "letter": "C"}))
    assert any(c.name == "blind_solve" and c.level == "pass" for c in ok.checks) and not ok.verification_blockers and ok.blind_answer == FAIR.options[0].text
    bad = fin(vf.StepOutcome(vf.OK, value={"picked": FAIR.options[2].text, "letter": "A"}))
    assert any(b.startswith("answer_conflict") for b in bad.verification_blockers)

def test_word_question_can_now_be_ai_verified_end_to_end():
    f = fin(vf.StepOutcome(vf.OK, value={"picked": FAIR.options[0].text, "letter": "C"}))
    d = f.model_dump(); d["verification"] = pol.stamp(d["verification"], "uk", "groq")
    assert d["decision"] == "needs_human_review" and not d["verification_blockers"], "only minor warnings left (no exact recompute for words)"
    d["second_opinion"] = {"label": "pass", "by": "mistral", "quote": ""}
    assert pol.evaluate(d, "pending")["trust"] == "ai_verified"
    d["second_opinion"]["by"] = "groq"; assert pol.evaluate(d, "pending")["trust"] == "unverified", "the independence rule still holds"


# ---------------------------------------------------------------- evidence from a quote that code confirms
CURR = core.EvidenceChunk(chunk_id="SRC_nc#c3", source_id="SRC_nc", text="Pupils should be taught to plan different types of scientific enquiries. "
       "A fair test is one in which only one variable is changed while all the other variables are kept constant. Pupils record results.", page_start=12, page_end=12)
def ctx_with(f):
    rec = SimpleNamespace(source_id="SRC_nc", title="National curriculum in England: science programmes of study", resolved_url="https://www.gov.uk/x", tier=1, role="curriculum_authority", licence_hint="OGL", sha256="s", retrieved_at="t")
    return SimpleNamespace(chunks=[CURR], records=[rec])

def unsupported():
    f = fin(vf.StepOutcome(vf.OK, value={"picked": FAIR.options[0].text, "letter": "C"}))
    f.verification_blockers.append("insufficient_evidence: the evidence found is related but does not state the answer (the research sources).")
    f.checks.append(core.Check(name="grounding", level="warn", msg="Insufficient evidence")); f.verification["grounding"] = {"status": "weak", "required": True}
    return f

def test_a_real_quote_from_the_source_grounds_the_answer():
    f = unsupported()
    ag._ground_by_quote(ctx_with(f), f, "A fair test is one in which only one variable is changed while all the other variables are kept constant.")
    assert not f.verification_blockers and f.verification["grounding"]["status"] == "supported"
    e = f.evidence[0]; assert e["linked_by"].startswith("reviewer quote") and e["page_start"] == 12 and e["excerpt"] in CURR.text
    assert any(c.name == "grounding" and c.level == "pass" and "code confirmed" in c.msg for c in f.checks)

def test_invented_short_or_unrelated_quotes_change_nothing():
    for q in ["A fair test means changing one thing at a time and keeping everything else the same.",     # paraphrase: not in the source
              "only one variable",                                                                          # too short to prove anything
              "Pupils should be taught to plan different types of scientific enquiries."]:                 # real, but not about the answer
        f = unsupported(); ag._ground_by_quote(ctx_with(f), f, q)
        assert any(b.startswith("insufficient_evidence") for b in f.verification_blockers), q

def test_a_quote_never_clears_other_blockers():
    f = unsupported(); f.verification_blockers.append("answer_conflict: x")
    ag._ground_by_quote(ctx_with(f), f, "A fair test is one in which only one variable is changed while all the other variables are kept constant.")
    assert f.verification_blockers == ["answer_conflict: x"]


if __name__ == "__main__":
    tests = [(n, f) for n, f in sorted(globals().items()) if n.startswith("test_") and callable(f)]
    bad = 0
    for n, f in tests:
        try: f(); print(f"OK  {n}")
        except Exception as e:
            bad += 1; import traceback; print(f"BAD {n}: {type(e).__name__}: {e}\n{traceback.format_exc()[-600:]}")
    print(f"\n{len(tests) - bad}/{len(tests)} AI-check tests passed.")
    sys.exit(1 if bad else 0)