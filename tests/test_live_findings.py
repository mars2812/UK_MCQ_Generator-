"""Regression tests built from the first real benchmark (8 Dec 2026): correct questions that the checks wrongly REJECTED.
Each test uses the real question text. No network. Run:  python tests/test_live_findings.py"""
import os, sys
from pathlib import Path
ROOT = Path(__file__).resolve().parent.parent; sys.path.insert(0, str(ROOT))
os.environ["UKMCQ_TESTING"] = "1"
from app import core, review as rv

def gq(stem, opts, comp=None, comparison=None, rule=None):
    return core.GenQuestion(stem=stem, options=[core.GenOption(text=t, rationale="r") for t in opts], computation=comp, explanation="x",
                            curriculum_statement_id="S", comparison=comparison, comparison_rule=rule)
def levels(q): ch, _ = core.analyse(q); return {c.name: c.level for c in ch}, ch


def test_mixed_numbers_written_with_underscore():
    assert core.parse_option("2_3/4").value == core.Fraction(11, 4) and core.parse_option("-1_1/2").value == core.Fraction(-3, 2)
    lv, ch = levels(gq(r"Find the value of \(5\frac12 - 2\frac34\).", ["2_3/4", "2_3/8", "3_1/4", "2_1/4"], comp="5_1/2-2_3/4"))
    assert lv["recompute"] == "pass" and lv.get("distinct_values") != "fail", [(c.name, c.level, c.msg) for c in ch]

def test_greatest_fraction_written_in_latex():
    items = [core.CompareItem(name=n, value=v) for n, v in (("A", "3/4"), ("B", "2/3"), ("C", "7/10"), ("D", "5/8"))]
    lv, ch = levels(gq("Which of the following fractions is the greatest?", [r"\frac{3}{4}", r"\frac{2}{3}", r"\frac{7}{10}", r"\frac{5}{8}"], comparison=items, rule="max"))
    assert lv["recompute"] == "pass", [(c.name, c.level, c.msg) for c in ch]
    bad = [core.CompareItem(name=n, value=v) for n, v in (("A", "2/3"), ("B", "3/4"), ("C", "7/10"), ("D", "5/8"))]
    assert levels(gq("Which is the greatest?", [r"\frac{2}{3}", r"\frac{3}{4}", r"\frac{7}{10}", r"\frac{5}{8}"], comparison=bad, rule="max"))[0]["recompute"] == "fail", "a wrong key is still caught"

def test_comparison_names_match_whole_words_not_fragments():
    assert core._options_naming("Tom", 5, ["Tom has 5", "Tomas has 3", "Ann", "Bo"]) == [0]
    assert core._options_naming("A", 1, ["Apple", "Banana", "Cat", "Dog"]) == [0], "a single letter means the option letter"

def test_linear_equations_are_solved_exactly():
    assert core.solve_linear("x-(5/8)*x=6") == 16 and core.solve_linear("3x+2=11") == 3 and core.solve_linear("2(x+1)=10") == 4
    lv, _ = levels(gq(r"A number is \(\frac{5}{8}\) of itself plus 6. What is the number?", ["16", "18", "12", "14"], comp="x-(5/8)*x=6"))
    assert lv["recompute"] == "pass"
    assert levels(gq("A number is 5/8 of itself plus 6. What is it?", ["18", "16", "12", "14"], comp="x-(5/8)*x=6"))[0]["recompute"] == "fail", "a wrong key is still caught"

def test_a_computation_code_cannot_read_is_not_a_failure():
    lv, ch = levels(gq("What is x if x squared is 49?", ["7", "6", "8", "5"], comp="x*x=49"))
    assert lv["recompute"] == "warn" and "could not be checked" in [c for c in ch if c.name == "recompute"][0].msg

def test_second_reviewer_fail_for_missing_source_is_only_doubtful():
    for r in ["No source sentence confirms xylem function", "No source sentence confirms mitochondria function", "The sources do not mention chloroplasts"]:
        assert rv.fail_is_only_about_sources(r), r
    for r in ["The marked option is actually listed in the curriculum; the correct NOT-listed answer is measuring electrical resistance.",
              "Explanation incorrectly states Mixed-media sculpture, but Animation is the correct non-listed media.", "No source confirms it and option B is also correct"]:
        assert not rv.fail_is_only_about_sources(r), r
    assert "NOT a reason to fail" in rv.build_prompt([], [], False)

def test_genuine_problems_are_still_rejected():
    assert levels(gq("Calculate (3/4 + 2/5) x 6/7.", ["69/70", "23/20", "138/140", "23/28"], comp="(3/4+2/5)*6/7"))[0]["recompute"] == "fail", "two equal answers"
    assert levels(gq("Which titles are mentioned?", ["Fine art and photography", "Fine art and photography", "Textiles", "3D design"]))[0]["structure"] == "fail", "duplicate options"


if __name__ == "__main__":
    tests = [(n, f) for n, f in sorted(globals().items()) if n.startswith("test_") and callable(f)]
    bad = 0
    for n, f in tests:
        try: f(); print(f"OK  {n}")
        except Exception as e:
            bad += 1; import traceback; print(f"BAD {n}: {type(e).__name__}: {e}\n{traceback.format_exc()[-600:]}")
    print(f"\n{len(tests) - bad}/{len(tests)} live-finding tests passed.")
    sys.exit(1 if bad else 0)
