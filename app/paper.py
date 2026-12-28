"""A clean question paper: every level of a set (or a book) in one document, the way a teacher writes it.

    20 MCQs - Year 10 Mathematics
    Topic: ...
    Section 1: Easy (Questions 1-7)
    Q1. stem
      A. ...
    Correct answer: C. ...

Only the question, options and answer are shown: no checks, badges or rationales. By default only questions that are Ready
(AI-verified or approved) are included, so the paper is something you can hand out. LaTeX is turned into plain readable maths
(\\frac{1}{2} -> 1/2, \\sqrt{3} -> √3, 30^\\circ -> 30°) so the paper reads the same printed, pasted into Word, or as text."""
from __future__ import annotations
import re
from . import policy as pol, variety

LEVELS = ("Easy", "Medium", "Hard")
_SUP = str.maketrans("0123456789-", "⁰¹²³⁴⁵⁶⁷⁸⁹⁻")


def _braced(s: str, i: int) -> tuple[str, int]:
    """s[i] == '{' -> (inside, index after the matching '}')."""
    depth = 0
    for j in range(i, len(s)):
        depth += {"{": 1, "}": -1}.get(s[j], 0)
        if depth == 0: return s[i + 1:j], j + 1
    return s[i + 1:], len(s)


def plain(text: str) -> str:
    """LaTeX maths -> plain readable text with Unicode symbols. Text with no LaTeX is returned unchanged (apart from spacing)."""
    s = str(text or "")
    s = re.sub(r"\\[()\[\]]|\$\$?", "", s)                                   # \( \) \[ \] $ $$
    s = re.sub(r"\\text(?:bf|it|rm)?\{([^{}]*)\}|\\mathrm\{([^{}]*)\}", lambda m: m[1] or m[2] or "", s)
    for _ in range(4):                                                       # \sqrt{x} -> √x or √(x)
        m = re.search(r"\\sqrt\s*\{", s)
        if not m: break
        a, end = _braced(s, m.end() - 1)
        s = s[:m.start()] + ("√" + a if re.fullmatch(r"\w+", a) else f"√({a})") + s[end:]
    s = re.sub(r"\\sqrt\s*(\w)", r"√\1", s)
    s = re.sub(r"\^\s*\{?\s*\\circ\s*\}?|\\circ|\\degree", "°", s)
    for a, b in (("\\times", " × "), ("\\cdot", "·"), ("\\div", " ÷ "), ("\\pi", "π"), ("\\theta", "θ"), ("\\alpha", "α"), ("\\beta", "β"),
                 ("\\approx", "≈"), ("\\leq", "≤"), ("\\geq", "≥"), ("\\le", "≤"), ("\\ge", "≥"), ("\\neq", "≠"), ("\\pm", "±"),
                 ("\\left", ""), ("\\right", ""), ("\\,", " "), ("\\;", " "), ("\\ ", " "), ("\\%", "%"), ("\\infty", "∞")):
        s = s.replace(a, b)
    for _ in range(6):                                                       # \frac{a}{b} -> a/b (brackets when needed), nested
        m = re.search(r"\\[dt]?frac\s*\{", s)
        if not m: break
        a, k = _braced(s, m.end() - 1)
        k2 = k + len(s[k:]) - len(s[k:].lstrip())
        if k2 < len(s) and s[k2] == "{":
            b, end = _braced(s, k2)
        else:                                                                # \frac12 style
            b, end = s[k2:k2 + 1], k2 + 1
        wrap = lambda x: x if re.fullmatch(r"[\w√π.°]+", x.strip()) else f"({x.strip()})"
        gap = " " if m.start() and s[m.start() - 1].isdigit() else ""        # 1\frac{1}{2} is one and a half: 1 1/2, not 11/2
        s = s[:m.start()] + gap + f"{wrap(a)}/{wrap(b)}" + s[end:]
    if re.search(r"\\[dt]?frac(\d)(\d)", s): s = re.sub(r"\\[dt]?frac(\d)(\d)", r"\1/\2", s)
    s = re.sub(r"\\(sin|cos|tan|log|ln)\b", r"\1", s)
    s = re.sub(r"\^\{([-\d]+)\}|\^([-\d])", lambda m: (m[1] or m[2]).translate(_SUP), s)   # x^{2}, x^2 -> x²
    s = re.sub(r"(\d)_(\d+/\d+)", r"\1 \2", s)                              # 31_1/2 -> 31 1/2
    s = re.sub(r"(?<!\\)[{}]", "", s)
    return re.sub(r"[ \t\u202f\u00a0]+", " ", s).strip()


def _level_of(q: dict) -> str:
    return q.get("level") or q.get("difficulty") or "Medium"


def keep(q: dict, include: str) -> bool:
    """include='ready': only questions you can hand out. include='all': everything except rejected or reported ones."""
    if q.get("decision") == "rejected" or q.get("review_status") in ("reported", "rejected") or q.get("trust") in (pol.FAILED, pol.REPORTED): return False
    return include == "all" or q.get("trust") in pol.READY


def build(questions: list[dict], *, subject: str, year: str, topic: str, source: str = "", include: str = "ready",
          coverage: list[str] | None = None) -> dict:
    """The paper as data: title, subtitle lines, and one section per level with numbered questions."""
    by = {lvl: [] for lvl in LEVELS}
    cand = sorted([q for q in questions if keep(q, include)], key=lambda q: q.get("trust") not in pol.READY)   # of two repeats, keep a checked copy
    reps = set(variety.find_repeats([(plain(q["stem"]), plain(q["options"][q["key"]])) for q in cand]))
    for i, q in enumerate(cand):
        if i not in reps: by.setdefault(_level_of(q), []).append(q)
    repeats = len(reps)
    sections, n = [], 0
    for lvl, qs in by.items():
        if not qs: continue
        items = []
        for q in qs:
            n += 1
            opts = {L: plain(q["options"][L]) for L in "ABCD"}
            items.append({"n": n, "stem": plain(q["stem"]), "options": opts, "key": q["key"], "answer": opts[q["key"]],
                          "explanation": plain(q.get("explanation", "")), "trust": q.get("trust"), "row_id": q.get("row_id")})
        sections.append({"level": lvl, "first": items[0]["n"], "last": items[-1]["n"], "questions": items})
    counts = {s["level"]: len(s["questions"]) for s in sections}
    held = sum(1 for q in questions if q.get("decision") != "rejected" and q.get("review_status") not in ("reported", "rejected")
               and q.get("trust") not in (pol.FAILED, pol.REPORTED) and not keep(q, include))
    return {"title": f"{n} MCQs – {year} {subject}".strip(), "topic": topic, "source": source, "coverage": coverage or [],
            "counts": counts, "total": n, "include": include, "not_included_unchecked": held, "repeats_skipped": repeats, "sections": sections}


def markdown(p: dict, answers: bool = True) -> str:
    out = [f"# {p['title']}", "", f"**Topic:** {p['topic']}"]
    if p["source"]:
        out.append(f"Based on your uploaded PDF ({p['source']})" + (f", covering: {', '.join(p['coverage'])}." if p["coverage"] else "."))
    out += [""] + [f"- {c} {lvl}" for lvl, c in p["counts"].items()] + [""]
    for i, s in enumerate(p["sections"], 1):
        out += [f"## Section {i}: {s['level']} (Questions {s['first']}–{s['last']})", ""]
        for q in s["questions"]:
            out += [f"**Q{q['n']}.** {q['stem']}", ""] + [f"- {L}. {q['options'][L]}" for L in "ABCD"] + [""]
            if answers: out += [f"**Correct answer: {q['key']}. {q['answer']}**", ""]
    if not p["total"]: out += ["_No questions are ready yet. Approve some questions, or include unchecked ones._"]
    return "\n".join(out).rstrip() + "\n"
