"""Variety and coverage: no repeats across levels, short maths quotes, unusual dashes. Run:  python tests/test_variety.py"""
import os, sys
from dataclasses import dataclass
from pathlib import Path
ROOT = Path(__file__).resolve().parent.parent; sys.path.insert(0, str(ROOT))
os.environ["UKMCQ_TESTING"] = "1"
from app import core, grounding as gr, paper, variety as V
from app.core import GenQuestion, GenOption, analyse

@dataclass
class Chunk:
    text: str; chunk_id: str = "c1"; source_id: str = "s1"; page_start: int = 3; page_end: int = 3

PDF = [Chunk("In words: sin 30° = 1/2, cos 60° = 1/2, sin 45° = cos 45° = √2/2, tan 45° = 1, sin 60° = √3/2.")]

def test_same_question_in_two_levels_is_recognised():
    a = "Two sides of a triangle are 6 cm and 10 cm and the included angle is 30°. What is the area of the triangle?"
    b = "In a triangle, two sides are 6 cm and 10 cm with an included angle of 30°. What is the area of the triangle?"
    assert core.same_stem(a, b)
    assert not core.same_stem(a, a.replace("6 cm", "8 cm")), "different numbers make a different question"

def test_writer_is_told_what_the_other_levels_already_have():
    st = core.CurriculumStatement(id="S1", key_stage="KS4", year_bands=["Year 10"], strand="t", text="Pythagoras")
    cfg = core.RunConfig(subject="Mathematics", year_group="Year 10", topic="Trig", difficulty="Hard")
    pr = core.build_gen_prompt(cfg, st, [], 3, ["A circle has a radius of 5 cm. What is its circumference?"])
    assert "ALREADY WRITTEN" in pr and "radius of 5 cm" in pr and "Never copy a worked example" in pr
    assert "ALREADY WRITTEN" not in core.build_gen_prompt(cfg, st, [], 3)
    cfg2 = core.RunConfig(subject="Biology", year_group="Year 10", topic="Cells", difficulty="Hard")
    assert "ALREADY WRITTEN" in core.build_gen_prompt(cfg2, st, [], 3, ["What do mitochondria do?"])

def test_short_maths_quote_counts_only_when_it_states_this_answer():
    assert gr.quote_support("sin 30° = 1/2", "What is the exact value of sin 30°?", "1/2", PDF) is not None
    assert gr.quote_support("cos 60° = 1/2", "What is the exact value of sin 30°?", "1/2", PDF) is None, "a different fact with the same answer"
    assert gr.quote_support("sin 30° = 1/2", "What is the exact value of sin 30°?", "√3/2", PDF) is None, "does not state this key"
    assert gr.quote_support("sin 30° = 2/3", "What is the exact value of sin 30°?", "2/3", PDF) is None, "not in the document"

def test_unusual_dash_is_read():
    q = GenQuestion(stem="Hypotenuse 13 cm, opposite 5 cm. Find sin θ.", computation="5/13", explanation="so 5/13", curriculum_statement_id="S1",
                    options=[GenOption(text=t, rationale="r") for t in ["5/13", "√(13²‑5²)/13", "5/12", "13/5"]])
    ch = {c.name: c for c in analyse(q)[0]}
    assert ch["recompute"].level == "pass" and ch["distinct_values"].level == "pass", ch

def test_paper_leaves_out_a_question_repeated_in_two_levels():
    def Q(stem, lvl, trust="ai_verified"):
        return {"stem": stem, "options": dict(zip("ABCD", ["15 cm²", "20 cm²", "12 cm²", "30 cm²"])), "key": "A", "level": lvl, "trust": trust, "decision": "machine_verified", "review_status": "pending"}
    qs = [Q("Two sides of a triangle are 6 cm and 10 cm and the included angle is 30°. What is the area of the triangle?", "Medium"),
          Q("In a triangle, two sides are 6 cm and 10 cm with an included angle of 30°. What is the area of the triangle?", "Hard"),
          Q("A triangle has sides 8 cm and 10 cm with an included angle of 30°. What is its area?", "Hard")]
    p = paper.build(qs, subject="Mathematics", year="Year 10", topic="t")
    assert p["total"] == 2 and p["repeats_skipped"] == 1, p

# ---------------------------------------------------------------- from the Year 9 Science run (24 questions, many repeats)
SCIENCE = [("Why do scientists use microscopes to study cells?", "Cells are too small to be seen with the naked eye"),
           ("Why is a microscope essential for studying cells in Year 9 biology?", "Cells are too small to be seen with the naked eye, requiring magnification to observe them."),
           ("Which statement best describes a tissue?", "A group of similar cells working together to perform a specific function"),
           ("Which statement accurately describes a tissue in the human body?", "A group of similar cells that work together to perform a specific function."),
           ("Which of the following best explains why the human respiratory system is essential during exercise?", "It increases oxygen intake to meet higher metabolic demand and removes carbon dioxide produced by muscles."),
           ("What is the primary role of the human respiratory system during exercise?", "To increase oxygen intake and remove carbon dioxide to meet higher metabolic demand."),
           ("What is an organ?", "A group of different tissues working together to perform a function"),
           ("Which gas is taken up by the blood in the lungs?", "Oxygen")]

def test_same_question_in_other_words_is_found():
    assert V.find_repeats(SCIENCE) == [1, 3, 5], V.find_repeats(SCIENCE)
    assert not V.same_question(*SCIENCE[2], *SCIENCE[6]), "tissue and organ are different questions"

def test_maths_with_different_numbers_is_never_a_repeat():
    a = ("In a right-angled triangle the two shorter sides are 6 cm and 8 cm. What is the hypotenuse?", "10 cm")
    b = ("In a right-angled triangle the two shorter sides are 9 cm and 12 cm. What is the hypotenuse?", "15 cm")
    c = ("What is the exact value of sin 30°?", "1/2"); d = ("What is the value of sin 30°?", "1/2"); e = ("What is the value of cos 60°?", "1/2")
    assert V.find_repeats([a, b]) == [] and V.find_repeats([c, d, e]) == [1]

def test_questions_about_the_curriculum_are_recognised():
    for bad in ("What is the main purpose of studying biology at Key Stage 3?", "Which system is introduced in Year 9 to show how the body works?",
                "Why do Year 9 students study the hierarchical nature of multicellular organisms?", "What is the main role of leaves in photosynthesis as taught in Year 9?"):
        assert V.about_the_curriculum(bad), bad
    for ok in ("A Year 10 student measures a ramp 2 m long. What is its height?", "Which gas is taken up by the blood in the lungs?",
               "What is the value of cos 60°?", "Which organ pumps blood around the body?"):
        assert not V.about_the_curriculum(ok), ok

def test_a_broad_topic_is_spread_over_sub_topics():
    assert "Photosynthesis" in V.subtopics("Science", "KS3", "Biology") and "Acids and alkalis" in V.subtopics("Science", "KS3", "chemistry")
    assert V.subtopics("Biology", "KS4", "") and V.subtopics("Biology", "KS4", "Biology") == V.subtopics("Biology", "KS4", "")
    assert V.subtopics("Science", "KS3", "Photosynthesis") == [], "a specific topic stays as it is"
    class FakeLLM:
        prompts = []
        def structured(self, prompt, schema, **kw): FakeLLM.prompts.append(prompt); return schema(questions=[])
    st = core.CurriculumStatement(id="S1", key_stage="KS3", year_bands=["Year 9"], strand="Science", text="Biology")
    for lvl in ("Easy", "Hard"):
        cfg = core.RunConfig(subject="Science", year_group="Year 9", key_stage="KS3", topic="Biology", difficulty=lvl, n_questions=7)
        core.generate_for_statements(cfg, FakeLLM(), [st], [], (), V.subtopics("Science", "KS3", "Biology"))
    focus = [p.split("SUB-TOPIC FOR THIS BATCH: ")[1].split(" (")[0] for p in FakeLLM.prompts]
    assert len(focus) == 8 and len(set(focus[:4])) == 4, focus
    assert set(focus[:4]) != set(focus[4:]), "Easy and Hard start at different sub-topics"

def test_curriculum_passages_and_length_cue():
    assert V.curriculum_prose("Pupils should be taught about cells as the fundamental unit of living organisms.")
    assert not V.curriculum_prose("Plant cells have a cell wall made of cellulose, which supports the cell.")
    q = GenQuestion(stem="Why do plant cells have a cell wall?", explanation="e", curriculum_statement_id="S1",
                    options=[GenOption(text=t, rationale="r") for t in ["It provides structural support and protects the cell, helping the plant keep its shape", "To move", "To make food", "To store DNA"]])
    assert {c.name: c for c in analyse(q)[0]}["format_cue"].level == "warn"

def test_research_for_other_subjects_looks_for_teaching_content():
    class R:
        def search_report(self, prompt, system): R.p = prompt; return {"text": "", "sources": []}
    core.research(core.RunConfig(subject="Science", year_group="Year 9", key_stage="KS3", topic="Biology"), R())
    assert "BBC Bitesize" in R.p and "Photosynthesis" in R.p and "TEACH" in R.p
    assert core.classify_source("www.bbc.co.uk")[0] == 2 and core.classify_source("www.aqa.org.uk")[0] == 2

# ---------------------------------------------------------------- from the second Year 9 Science run
def test_british_spelling():
    assert V.uk_spelling("Esophagus") == "Oesophagus" and V.uk_spelling("Estrogen") == "Oestrogen" and V.uk_spelling("Water vapor") == "Water vapour"
    assert V.uk_spelling("size, prize, Size") == "size, prize, Size" and V.uk_spelling("") == ""

def _verdict(fit="appropriate", one=True):
    return core.vf.StepOutcome(status="ok", value={"exactly_one_correct_option": one, "explanation_supports_key": True, "statement_match": True,
                                                    "year_group_fit": fit, "ambiguity_or_other_issues": []}, reason="")

def _final(year, fit, one=True, opts=("Alveoli", "Larynx", "Trachea", "Bronchi"), stem="Where does oxygen diffuse into the blood?"):
    cfg = core.RunConfig(subject="Science", year_group=year, key_stage="KS3", topic="Biology", difficulty="Hard")
    st = core.CurriculumStatement(id="S1", key_stage="KS3", year_bands=[year], strand="Science", text="Biology")
    q = GenQuestion(stem=stem, explanation="e " + opts[0], curriculum_statement_id="S1", options=[GenOption(text=t, rationale="r") for t in opts])
    blind = core.vf.StepOutcome(status="ok", value={"picked": opts[0], "letter": "A"}, reason="")
    return core.finalise(cfg, q, [core.Check(name="structure", level="pass")], st, {}, {}, 0, blind, _verdict(fit, one), 0.0)

def test_content_above_the_year_group_is_held_back_for_school_years():
    f = _final("Year 9", "above")
    assert any(b.startswith("level_above") for b in f.verification_blockers) and f.decision != "machine_verified"
    assert not any(b.startswith("level_above") for b in _final("Year 13", "above").verification_blockers), "A level has no later stage"
    assert not any(b.startswith("level_above") for b in _final("Year 9", "appropriate").verification_blockers)

def test_two_correct_answers_and_spelling_in_a_final_question():
    f = _final("Year 9", "appropriate", one=False, stem="During inhalation, which muscle contracts?", opts=("Diaphragm", "Pectoralis", "Abdominals", "External intercostals"))
    assert any(b.startswith("judge_key_dispute") for b in f.verification_blockers)
    g = _final("Year 9", "appropriate", stem="Where is food moved by peristalsis first?", opts=("Esophagus", "Trachea", "Larynx", "Bronchi"))
    assert "Oesophagus" in g.options.values()

def test_writer_and_reviewers_are_told_about_level_and_two_answers():
    st = core.CurriculumStatement(id="S1", key_stage="KS3", year_bands=["Year 9"], strand="Science", text="Biology")
    pr = core.build_gen_prompt(core.RunConfig(subject="Science", year_group="Year 9", key_stage="KS3", topic="Biology"), st, [], 3)
    assert "harder THINKING" in pr and "British English" in pr and "both true" in pr and "Year 9" in pr
    from app import review
    assert "could it also be true" in review.build_prompt([], [], False) and "A-level" in review.build_prompt([], [], False)

# ---------------------------------------------------------------- from the third Year 9 Science run
def test_repeat_with_the_same_answer_in_other_words():
    a = ("In the human respiratory system, where does the primary gas exchange between air and blood occur?", "Alveoli")
    b = ("Which structure in the human respiratory system is the main site where oxygen diffuses into the blood?", "Alveoli")
    assert V.same_question(*a, *b)

def test_content_beyond_the_key_stage_is_found_by_code():
    too_hard = [("Which of the following is a characteristic of skeletal muscle fibres?", "They are multinucleated and striated"),
                ("Which hormone is primarily responsible for triggering ovulation?", "Luteinising hormone (LH)"),
                ("Why do muscle cells switch to anaerobic respiration?", "Cells rely on glycolysis which can proceed without oxygen"),
                ("In a pedigree chart a trait appears in every generation. Which inheritance does this suggest?", "Autosomal dominant inheritance")]
    for s_, a in too_hard: assert V.beyond_level("Science", "KS3", s_ + " " + a), s_
    fine = [("Where does gas exchange happen in the lungs?", "Alveoli"), ("What does a tendon attach?", "Muscles to bones"),
            ("Which gas do plants release in photosynthesis?", "Oxygen"), ("What is a group of similar cells called?", "A tissue")]
    for s_, a in fine: assert not V.beyond_level("Science", "KS3", s_ + " " + a), s_
    assert not V.beyond_level("Biology", "KS4", "Which hormone triggers ovulation? Luteinising hormone"), "GCSE content is fine at KS4"
    assert V.beyond_level("Biology", "KS4", "Where does glycolysis happen? Cytoplasm")
    assert not V.beyond_level("History", "KS3", "glycolysis"), "only biology has a list so far"
    st = core.CurriculumStatement(id="S1", key_stage="KS3", year_bands=["Year 9"], strand="Science", text="Biology")
    assert "glycolysis" in core.build_gen_prompt(core.RunConfig(subject="Science", year_group="Year 9", key_stage="KS3", topic="Biology"), st, [], 3)

# ---------------------------------------------------------------- from the NVIDIA + Cloudflare run
def test_repeat_with_different_word_forms():
    a = ("What is the function of the digestive system?", "breaks down large molecules of food which are then absorbed into the bloodstream")
    b = ("What happens to large food molecules during digestion?", "They are broken down into smaller molecules that can be absorbed into the bloodstream.")
    assert V.same_question(*a, *b)
    c = ("What is the definition of the sine of an acute angle?", "The ratio of the opposite side to the hypotenuse")
    d = ("Which side of a right-angled triangle is always the longest?", "The hypotenuse")
    assert not V.same_question(*c, *d), "two different trigonometry questions"

def test_garbled_checker_reply_is_refused():
    garbled = '{"choices":[{"id":"q28175c40eb\\",\\"letter\\":\\"D\\"},{\\"id\\":\\"q5\\"}","letter":null}]}'
    try: core.ChoiceBatch.model_validate_json(garbled); assert False, "garbled reply accepted"
    except AssertionError: raise
    except Exception: pass
    assert core.ChoiceBatch.model_validate_json('{"choices":[{"id":"q1","letter":"B"},{"id":"q2","letter":null}]}').choices[0].letter == "B", "one bad item is still fine"
    for bad in ('{"verdicts":[{"id":"q1"}]}', '{"answers":[{"id":"q1\\",\\"x","final_answer":""}]}'):
        try: (core.JudgeBatch if "verdicts" in bad else core.BlindBatch).model_validate_json(bad); assert False, bad
        except AssertionError: raise
        except Exception: pass

def test_a_question_without_four_options_is_dropped_not_a_crash():
    from types import SimpleNamespace
    from app import agents
    st = core.CurriculumStatement(id="S1", key_stage="KS3", year_bands=["Year 9"], strand="Science", text="Biology")
    mk = lambda stem, n: GenQuestion(stem=stem, explanation="e", curriculum_statement_id="S1", options=[GenOption(text=f"opt {i}", rationale="r") for i in range(n)])
    said = []
    ctx = SimpleNamespace(statements=[st], raw=[mk("Which organ pumps blood?", 4), mk("Which gas do plants release?", 3), mk("What do roots absorb?", 5)],
                          avoid=[], params={"mode": "uk"}, db=None, cfg=core.RunConfig(subject="Science", year_group="Year 9", key_stage="KS3", topic="Biology"),
                          say=said.append)
    agents.Deduplicator().run(ctx)
    assert [q.stem for q in ctx.unique] == ["Which organ pumps blood?"] and sum(r == "not exactly four options" for _, r in ctx.dropped) == 2, ctx.dropped

# ---------------------------------------------------------------- plain-English reasons for teachers
def test_reasons_are_in_plain_english():
    from app.explain import plain_reasons as P
    r = P({}, "unverified", ["The blind solver did not return a complete answer. (blind_solve not_run: Blind solve never ran)"])
    assert r and "blind" not in r[0].lower() and "not_run" not in r[0], r
    r = P({"second_opinion": {"label": "doubtful", "reason": "Option A is the right answer."}}, "unverified",
          ["The writer's answer and the blind solver's answer disagree. (answer_conflict: ...)"])
    assert r[0].startswith("Another AI worked it out") and "Option A is the right answer" in r[1], r
    r = P({}, "unverified", ["recompute: No machine-checkable computation: route to human/LLM review.",
                             "The second reviewer's pass came from the same provider as the writer, so it is not independent."])
    assert len(r) == 1 and "not checked independently" in r[0], r
    assert P({}, "failed", ["distinct_values: Options [(0, 2)] are equal in value"]) == ["Two of the options have the same value."]
    assert P({}, "unverified", []) == ["Not every check could confirm it, so a person should read it."]


if __name__ == "__main__":
    tests = [(n, f) for n, f in sorted(globals().items()) if n.startswith("test_") and callable(f)]
    bad = 0
    for n, f in tests:
        try: f(); print(f"OK  {n}")
        except Exception as e:
            bad += 1; import traceback; print(f"BAD {n}: {type(e).__name__}: {e}\n{traceback.format_exc()[-600:]}")
    print(f"\n{len(tests) - bad}/{len(tests)} variety tests passed.")
    sys.exit(1 if bad else 0)
