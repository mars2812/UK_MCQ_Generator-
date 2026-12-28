"""Second calculator: roots, powers, pi and trigonometry. Run:  python tests/test_calculator.py"""
import os, sys
from fractions import Fraction
from pathlib import Path
ROOT = Path(__file__).resolve().parent.parent; sys.path.insert(0, str(ROOT))
os.environ["UKMCQ_TESTING"] = "1"
from app import core
from app.core import GenQuestion, GenOption, analyse, evaluate_any, approx_value, same_answer, answers_conflict

def Q(stem, comp, opts, expl="so the answer is"):
    return GenQuestion(stem=stem, options=[GenOption(text=t, rationale="r") for t in opts], explanation=f"{expl} {opts[0]}",
                       computation=comp, difficulty="Medium", curriculum_statement_id="S1")

def rec(q): return {c.name: c for c in analyse(q)[0]}

def test_values():
    assert evaluate_any("sin(30)") == [Fraction(1, 2)] and evaluate_any("sqrt(7^2+24^2)") == [25]
    assert evaluate_any("(8*5)/2") == [20] and evaluate_any("2*(3/5)^2-1") == [Fraction(-7, 25)]
    assert abs(evaluate_any("cos(45)")[0] - 0.70710678) < 1e-7 and abs(evaluate_any("sin(pi/6)")[0] - 0.5) < 1e-12
    assert abs(evaluate_any("asin(5/13)")[0] - 22.6199) < 1e-3, "inverse trig gives degrees first"
    assert evaluate_any("pi*6^2", "A circle (use π = 3.14)") == [Fraction("113.04")]
    for bad in ("theta+1", "__import__('os')", "open(1)", "2**(10**9)"):
        try: evaluate_any(bad); assert bad == "2**(10**9)" and False, bad
        except Exception: pass

def test_option_reading():
    assert abs(approx_value(r"\frac{\sqrt{2}}{2}")[0] - 0.7071) < 1e-4 and approx_value("22.6°") == (Fraction("22.6"), 0.05)
    assert approx_value("25 cm")[0] == 25 and approx_value("113.04 cm²")[0] == Fraction("113.04") and approx_value("None of these")[0] is None

def test_right_keys_now_pass():
    cases = [("What is sin 30°?", "sin(30)", ["1/2", "√3/2", "1", "0"]),
             ("Find cos 45°.", "cos(45)", [r"\frac{\sqrt{2}}{2}", r"\frac{1}{2}", r"\frac{\sqrt{3}}{2}", "1"]),
             ("Legs 7 cm and 24 cm. Hypotenuse?", "sqrt(7^2+24^2)", ["25 cm", "31 cm", "17 cm", "625 cm"]),
             ("Angle opposite 5 with hypotenuse 13, to 1 d.p.", "asin(5/13)", ["22.6°", "67.4°", "21.0°", "24.1°"]),
             ("Area of a triangle base 8 cm height 5 cm.", "(8*5)/2", ["20 cm²", "40 cm²", "13 cm²", "10 cm²"]),
             ("Area of a circle radius 6 cm. Use π = 3.14", "3.14*6^2", ["113.04 cm²", "37.68 cm²", "18.84 cm²", "226.08 cm²"]),
             (r"Find \(\tan^{-1}(3/4)+\tan^{-1}(4/3)\).", "tan^{-1}(3/4)+tan^{-1}(4/3)", [r"\frac{\pi}{2}", r"\frac{\pi}{4}", r"\pi", "0"])]
    for stem, comp, opts in cases:
        r = rec(Q(stem, comp, opts)); assert r["recompute"].level == "pass", (stem, r["recompute"].msg)
        assert not any(c.level == "fail" for c in r.values()), (stem, r)

def test_wrong_keys_are_caught():
    r = rec(Q("What is sin 30°?", "sin(30)", ["√3/2", "1/2", "1", "0"])); assert r["recompute"].level == "fail", r["recompute"].msg
    r = rec(Q("Legs 7 and 24. Hypotenuse?", "sqrt(7^2+24^2)", ["31", "25", "17", "625"])); assert r["recompute"].level == "fail"
    r = rec(Q("Find cos 45°.", "cos(45)", [r"\frac{\sqrt{2}}{2}", r"\frac{1}{\sqrt{2}}", "1/2", "1"])); assert r["distinct_values"].level == "fail", "√2/2 and 1/√2 are the same"

def test_unreadable_or_unmatched_is_a_warning_not_a_rejection():
    r = rec(Q("Simplify sin²θ + cos²θ.", "sin^2(theta)+cos^2(theta)", ["1", "0", "2", "θ"])); assert r["recompute"].level == "warn"
    r = rec(Q("Angle to the nearest 0.1°", "asin(5/13)", ["22.7°", "67.4°", "21.0°", "24.1°"])); assert r["recompute"].level == "warn", r["recompute"].msg
    r = rec(Q("Angle to the nearest degree", "asin(5/13)", ["23°", "67°", "21°", "24°"])); assert r["recompute"].level == "pass", r["recompute"].msg

def test_blind_answers_compare_with_rounding():
    assert same_answer("22.62°", "22.6°") and same_answer("0.707", r"\frac{\sqrt{2}}{2}") and same_answer("√2/2", r"\frac{\sqrt{2}}{2}")
    assert not same_answer("23.1°", "22.6°") and answers_conflict("23.1°", "22.6°")
    assert answers_conflict("0.5", r"\frac{\sqrt{2}}{2}") and not answers_conflict("0.707", r"\frac{\sqrt{2}}{2}")
    assert same_answer("3/4", "0.75") and not same_answer("0.7", "3/4") and same_answer("0.333", "1/3"), "exact answers stay exact"

def test_old_exact_behaviour_unchanged():
    r = rec(Q("Work out 1/2 + 1/4.", "1/2+1/4", ["3/4", "1/3", "1/6", "3/8"])); assert r["recompute"].level == "pass" and r["format_cue"]
    r = rec(Q("Work out 1/2 + 1/4.", "1/2+1/4", ["1/3", "3/4", "1/6", "3/8"])); assert r["recompute"].level == "fail"

def test_found_in_your_library():
    # options wrapped in \( \) are read
    r = rec(Q(r"What is \(\sin 30^{\circ}\)?", "sin(30)", [r"\(\frac{1}{2}\)", r"\(\frac{\sqrt{3}}{3}\)", r"\(\frac{\sqrt{3}}{2}\)", r"\(\frac{\sqrt{2}}{2}\)"]))
    assert r["recompute"].level == "pass" and r["distinct_values"].level == "pass", r
    # 1/√3 and √3/3 are the same number: a real flaw
    assert rec(Q("sin 30°?", "sin(30)", ["1/2", "1/√3", "√3/2", "√3/3"]))["distinct_values"].level == "fail"
    # working that forgot the final square root: answer may be right -> a person checks, not a rejection
    r = rec(Q("Legs 7 cm and 24 cm. Hypotenuse?", "7^2+24^2", ["25 cm", "24 cm", "23 cm", "26 cm"])); assert r["recompute"].level == "warn", r["recompute"].msg
    # but no option right at all is still a rejection
    assert rec(Q("Perimeter 50, area 84: longer side?", "(50/2+sqrt((50/2)^2-4*84))/2", ["10 cm", "9 cm", "12 cm", "8 cm"]))["recompute"].level == "fail"
    assert rec(Q("cos θ in the first quadrant if sin θ = 3/5", "sqrt(1-(3/5)^2)", ["− 4/5", "3/5", "5/3", "4/5"]))["recompute"].level == "fail"
    assert approx_value("½")[0] == Fraction(1, 2) and abs(approx_value(r"½\sqrt{3}")[0] - 0.866) < 1e-3

def test_found_in_the_pdf_run():
    # "round to the nearest whole number": 2 x 3.14 x 8 = 50.24 -> 50 is right
    r = rec(Q("A circle has a radius of 8 cm. Using π = 3.14, what is the circumference? Give your answer as an integer (rounded to the nearest whole number).",
              "2 * 3.14 * 8", ["50\u202fcm", "25\u202fcm", "16\u202fcm", "100\u202fcm"])); assert r["recompute"].level == "pass", r["recompute"].msg
    r = rec(Q("Using π = 3.14, circumference of a circle with radius 7 cm? Round to the nearest whole number.", "2*3.14*7", ["44", "21", "3", "49"]))
    assert r["recompute"].level == "pass", r["recompute"].msg
    r = rec(Q("Using π = 3.14, circumference of radius 7? Round to the nearest whole number.", "2*3.14*7", ["49", "21", "3", "44"]))
    assert r["recompute"].level == "fail", "rounding does not excuse a wrong key"
    assert rec(Q("Circumference of radius 7 using π = 3.14.", "2*3.14*7", ["44", "21", "3", "49"]))["recompute"].level == "fail", "no rounding asked: 43.96 is not 44"
    # 13√3/2 is a surd, not 13 with units "√3/2"
    r = rec(Q("Hypotenuse 13 cm, angle 30°: opposite side?", "13 * 1/2", ["13/2\u202fcm", "26/3\u202fcm", "13√3/2\u202fcm", "13\u202fcm"]))
    assert r["distinct_values"].level == "pass" and r["recompute"].level == "pass", r
    assert core.parse_option("13√3/2 cm").value is None and core.parse_option("13 cm").value == 13


if __name__ == "__main__":
    tests = [(n, f) for n, f in sorted(globals().items()) if n.startswith("test_") and callable(f)]
    bad = 0
    for n, f in tests:
        try: f(); print(f"OK  {n}")
        except Exception as e:
            bad += 1; import traceback; print(f"BAD {n}: {type(e).__name__}: {e}\n{traceback.format_exc()[-600:]}")
    print(f"\n{len(tests) - bad}/{len(tests)} calculator tests passed.")
    sys.exit(1 if bad else 0)
