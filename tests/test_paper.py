"""Question paper: all levels in one clean, numbered paper. Run:  python tests/test_paper.py"""
import os, sys
from pathlib import Path
ROOT = Path(__file__).resolve().parent.parent; sys.path.insert(0, str(ROOT))
os.environ["UKMCQ_TESTING"] = "1"
from app import paper

def Q(stem, opts, key, level, trust="ai_verified", decision="machine_verified", review="pending"):
    return {"stem": stem, "options": dict(zip("ABCD", opts)), "key": key, "level": level, "trust": trust, "decision": decision, "review_status": review, "explanation": "e"}

QS = [Q(r"What is the value of \(\sin 30^{\circ}\)?", ["0", "1", r"\(\frac{1}{2}\)", r"\(\frac{\sqrt{3}}{2}\)"], "C", "Easy"),
      Q("What is the longest side called?", ["Adjacent", "Opposite", "Hypotenuse", "Base"], "C", "Easy", trust="approved"),
      Q("Area of a circle, radius 6 cm, π = 3.14?", ["37.68 cm²", "75.36 cm²", "113.04 cm²", "226.08 cm²"], "C", "Medium"),
      Q("Unchecked one", ["1", "2", "3", "4"], "A", "Medium", trust="unverified", decision="needs_human_review"),
      Q("Rejected one", ["1", "2", "3", "4"], "A", "Hard", trust="failed", decision="rejected"),
      Q(r"Evaluate \(\sin 30^\circ+\cos 60^\circ+\tan 45^\circ\)", ["1", "1.5", "2", "2.5"], "C", "Hard"),
      Q("Area is 31_1/2 cm²?", ["31_1/2 cm²", "2", "3", "4"], "A", "Hard", trust="unverified", decision="needs_human_review")]

def test_plain_maths():
    assert paper.plain(r"\(\frac{\sqrt{3}}{2}\)") == "√3/2" and paper.plain(r"\(\sin 30^{\circ}\)") == "sin 30°"
    assert paper.plain(r"\(a^2+b^2=c^2\)") == "a²+b²=c²" and paper.plain(r"\frac{\pi}{2}") == "π/2"
    assert paper.plain(r"\(\frac{3}{4}+\frac{2}{5}\)\times 6") == "3/4+2/5 × 6" and paper.plain("31_1/2 cm²") == "31 1/2 cm²"
    assert paper.plain(r"\frac{1}{\sqrt{2}}") == "1/√2" and paper.plain(r"\frac{x+1}{2}") == "(x+1)/2"
    assert paper.plain(r"\((\frac{3}{4}+\frac{2}{5})\times1\frac{1}{2}\)") == "(3/4+2/5) × 1 1/2", "mixed number"
    assert paper.plain("Plain words stay the same.") == "Plain words stay the same."

def test_ready_paper_numbers_levels_in_order():
    p = paper.build(QS, subject="Mathematics", year="Year 10", topic="Pythagoras", source="t.pdf")
    assert p["title"] == "4 MCQs – Year 10 Mathematics" and p["counts"] == {"Easy": 2, "Medium": 1, "Hard": 1}
    assert [(s["level"], s["first"], s["last"]) for s in p["sections"]] == [("Easy", 1, 2), ("Medium", 3, 3), ("Hard", 4, 4)]
    assert p["sections"][0]["questions"][0]["answer"] == "1/2" and p["not_included_unchecked"] == 2

def test_include_all_never_includes_rejected_or_reported():
    QS2 = QS + [Q("Reported one", ["1", "2", "3", "4"], "A", "Easy", review="reported")]
    p = paper.build(QS2, subject="Mathematics", year="Year 10", topic="t", include="all")
    stems = [q["stem"] for s in p["sections"] for q in s["questions"]]
    assert p["total"] == 6 and "Rejected one" not in stems and "Reported one" not in stems

def test_markdown_looks_like_a_teacher_paper():
    md = paper.markdown(paper.build(QS, subject="Mathematics", year="Year 10", topic="Pythagoras", source="t.pdf"))
    assert "# 4 MCQs – Year 10 Mathematics" in md and "## Section 1: Easy (Questions 1–2)" in md and "## Section 3: Hard (Questions 4–4)" in md
    assert "**Q1.** What is the value of sin 30°?" in md and "- C. 1/2" in md and "**Correct answer: C. 1/2**" in md
    assert "Correct answer" not in paper.markdown(paper.build(QS, subject="M", year="Y", topic="t"), answers=False)


if __name__ == "__main__":
    tests = [(n, f) for n, f in sorted(globals().items()) if n.startswith("test_") and callable(f)]
    bad = 0
    for n, f in tests:
        try: f(); print(f"OK  {n}")
        except Exception as e:
            bad += 1; import traceback; print(f"BAD {n}: {type(e).__name__}: {e}\n{traceback.format_exc()[-600:]}")
    print(f"\n{len(tests) - bad}/{len(tests)} paper tests passed.")
    sys.exit(1 if bad else 0)
