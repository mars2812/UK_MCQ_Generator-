"""Verification bookkeeping (Phase 2).

The rule this module enforces: a verification step only counts if it produced a COMPLETE answer for THAT question.
Missing, empty, duplicated-with-a-different-value, malformed or errored replies are recorded per question with a reason,
and they block "AI-verified". Nothing here calls a model, so it is cheap and fully unit-testable.

Statuses of one step for one question (StepOutcome.status):
  ok          the step returned a complete, well-formed answer for this question
  missing     the model replied, but said nothing about this question id
  incomplete  the model mentioned this id, but the answer was empty, a placeholder ("unknown"), contradictory or had missing fields
  error       the request for this question's batch failed (bad JSON after retries, quota, provider error)
  not_run     the step never ran for this question (for example it was skipped)
"""
from __future__ import annotations
import hashlib, json, re
from dataclasses import dataclass, field, asdict
from typing import Any, Iterable, Optional

OK, MISSING, INCOMPLETE, ERROR, NOT_RUN = "ok", "missing", "incomplete", "error", "not_run"
YEAR_FIT = ("below", "appropriate", "above")

# answers that mean "I could not answer"; they are NOT agreement with anything
PLACEHOLDERS = {"", "unknown", "n a", "na", "none", "null", "not sure", "unsure", "cannot determine", "can t determine", "cannot be determined",
                "i don t know", "dont know", "don t know", "no answer", "insufficient information", "not enough information", "tbd"}


@dataclass
class StepOutcome:
    status: str
    value: Any = None          # blind solver: the answer string; judge: a normalised verdict dict
    reason: str = ""
    def as_dict(self) -> dict: return asdict(self)
    @property
    def ok(self) -> bool: return self.status == OK


def _norm(s: str) -> str:
    return " ".join(re.sub(r"[^a-z0-9 ]+", " ", (s or "").lower()).split())


def review_id(stem: str, options: Iterable[str]) -> str:
    """A short id for one question inside a review request, derived from its content (not its list position),
    so a reordered or partial reply can never be matched to the wrong question."""
    return "q" + hashlib.sha256((_norm(stem) + "|" + "|".join(_norm(o) for o in options)).encode()).hexdigest()[:10]


def assign_review_ids(questions: list) -> dict[int, str]:
    """id(question object) -> unique review id. Identical content gets a numbered suffix instead of a collision."""
    out, used = {}, set()
    for q in questions:
        rid = review_id(q.stem, [o.text for o in q.options]); base, k = rid, 2
        while rid in used: rid = f"{base}x{k}"; k += 1
        used.add(rid); out[id(q)] = rid
    return out


def question_uid(subject: str, year_group: str, difficulty: str, statement_id: str, stem: str, options: Iterable[str]) -> str:
    """Stable, content-based question id: the same question always gets the same id (across runs and jobs),
    and the same stem at another difficulty, level or objective gets a different one."""
    payload = json.dumps([_norm(subject), _norm(year_group), _norm(difficulty), statement_id, _norm(stem), sorted(_norm(o) for o in options)])
    return "Q_" + hashlib.sha256(payload.encode()).hexdigest()[:16]


def _is_placeholder(ans) -> bool:
    return ans is None or _norm(str(ans)) in PLACEHOLDERS


def collect_blind(answers: list, expected_ids: list[str]) -> tuple[dict[str, StepOutcome], list[str]]:
    """Match a blind-solver reply to the ids that were asked. Returns (outcome per expected id, unexpected ids the model invented)."""
    expected = set(expected_ids); got: dict[str, list] = {}; extras = []
    for a in answers or []:
        aid = str(getattr(a, "id", "") or "").strip()
        if aid not in expected:
            if aid: extras.append(aid)
            continue
        got.setdefault(aid, []).append(getattr(a, "final_answer", None))
    out = {}
    for i in expected_ids:
        vals = got.get(i)
        if not vals:
            out[i] = StepOutcome(MISSING, reason="The blind solver returned no answer for this question."); continue
        real = [str(v).strip() for v in vals if not _is_placeholder(v)]
        if not real:
            out[i] = StepOutcome(INCOMPLETE, value=str(vals[0] or ""), reason=f"The blind solver gave no usable answer ({str(vals[0] or 'empty')!r})."); continue
        if len({_norm(v) for v in real}) > 1:
            out[i] = StepOutcome(INCOMPLETE, value=real[0], reason=f"The blind solver gave different answers for the same question: {real[:3]}."); continue
        out[i] = StepOutcome(OK, value=real[0])
    return out, extras


def year_fit(v) -> Optional[str]:
    """Real models say 'Appropriate for Year 5', 'too easy', 'Above KS2 level' ... Map that to below / appropriate / above, or None if unclear."""
    t = _norm(str(v or ""))
    if not t: return None
    hits = [w for w in YEAR_FIT if re.search(rf"\b{w}\b", t)]
    if len(hits) == 1: return hits[0]
    if re.search(r"\btoo (easy|simple|basic)\b|\bbelow\b|\beasier\b", t): return "below"
    if re.search(r"\btoo (hard|difficult|advanced|complex)\b|\bbeyond\b|\bharder\b", t): return "above"
    if re.search(r"\b(suitable|right|fits?|matches|correct level|on level|age appropriate)\b", t): return "appropriate"
    return None


def normalise_verdict(v) -> tuple[Optional[dict], list[str]]:
    """A judge verdict as a plain dict, plus the names of required fields that are missing or invalid."""
    get = (lambda k: v.get(k)) if isinstance(v, dict) else (lambda k: getattr(v, k, None))
    d = {"exactly_one_correct_option": get("exactly_one_correct_option"), "explanation_supports_key": get("explanation_supports_key"),
         "statement_match": get("statement_match"), "year_group_fit": year_fit(get("year_group_fit")),
         "ambiguity_or_other_issues": [str(x).strip() for x in (get("ambiguity_or_other_issues") or []) if str(x).strip()]}
    bad = [k for k in ("exactly_one_correct_option", "explanation_supports_key", "statement_match") if not isinstance(d[k], bool)]
    return d, bad          # a missing or unclear year fit is a minor warning (handled in finalise), never "incomplete"


def collect_verdicts(verdicts: list, expected_ids: list[str]) -> tuple[dict[str, StepOutcome], list[str]]:
    expected = set(expected_ids); got: dict[str, list] = {}; extras = []
    for v in verdicts or []:
        vid = str((v.get("id") if isinstance(v, dict) else getattr(v, "id", "")) or "").strip()
        if vid not in expected:
            if vid: extras.append(vid)
            continue
        got.setdefault(vid, []).append(v)
    out = {}
    for i in expected_ids:
        vs = got.get(i)
        if not vs:
            out[i] = StepOutcome(MISSING, reason="The reviewer returned no verdict for this question."); continue
        norms = [normalise_verdict(v) for v in vs]
        complete = [d for d, bad in norms if not bad]
        if not complete:
            d, bad = norms[0]
            out[i] = StepOutcome(INCOMPLETE, value=d, reason=f"The reviewer's verdict is missing or has invalid fields: {', '.join(bad)}."); continue
        keyset = {json.dumps({k: d[k] for k in ("exactly_one_correct_option", "explanation_supports_key", "statement_match", "year_group_fit")}) for d in complete}
        if len(keyset) > 1:
            out[i] = StepOutcome(INCOMPLETE, value=complete[0], reason="The reviewer gave contradictory verdicts for the same question."); continue
        out[i] = StepOutcome(OK, value=complete[0])
    return out, extras


LETTERS = "ABCD"

def parse_letter(v, options: list[str]) -> Optional[str]:
    """'B', 'b)', 'Option B', 'The answer is B' -> 'B'. If the model wrote the option text instead, match it to the options."""
    raw = str(v or "").strip()
    if not raw: return None
    m = re.fullmatch(r"\(?([A-Da-d])[\).:]?", raw) or re.search(r"\b(?:option|answer|letter|choice)\s*(?:is\s*)?\(?([A-D])\b", raw, re.I)
    if m: return m.group(1).upper()
    t = _norm(raw); exact = [LETTERS[i] for i, o in enumerate(options) if _norm(o) == t]
    if len(exact) == 1: return exact[0]
    m = re.fullmatch(r"([A-D])\W.*", raw)
    return m.group(1) if m else None


def collect_choices(choices: list, items: list[tuple[str, str, list[str]]]) -> tuple[dict[str, StepOutcome], list[str]]:
    """Match a blind-choice reply to the questions asked. value = {"picked": option text, "letter": X} when complete."""
    opts = {i: o for i, _, o in items}; got: dict[str, list] = {}; extras = []
    for c in choices or []:
        cid = str(getattr(c, "id", "") or "").strip()
        if cid not in opts:
            if cid: extras.append(cid)
            continue
        got.setdefault(cid, []).append(getattr(c, "letter", None))
    out = {}
    for i, _, options in items:
        vals = got.get(i)
        if not vals:
            out[i] = StepOutcome(MISSING, reason="The independent solver returned no choice for this question."); continue
        letters = {parse_letter(v, options) for v in vals}
        if None in letters and len(letters) == 1:
            out[i] = StepOutcome(INCOMPLETE, reason=f"The independent solver's choice was not one of the options ({str(vals[0])[:40]!r})."); continue
        letters.discard(None)
        if len(letters) > 1:
            out[i] = StepOutcome(INCOMPLETE, reason=f"The independent solver picked different options for the same question: {sorted(letters)}."); continue
        L = letters.pop(); out[i] = StepOutcome(OK, value={"picked": options[LETTERS.index(L)], "letter": L})
    return out, extras


def failed_batch(ids: list[str], step: str, err: Exception) -> dict[str, StepOutcome]:
    return {i: StepOutcome(ERROR, reason=f"{step} request failed ({type(err).__name__}): {str(err)[:160]}") for i in ids}


def summarise(outcomes: dict[str, StepOutcome]) -> dict[str, int]:
    c: dict[str, int] = {}
    for o in outcomes.values(): c[o.status] = c.get(o.status, 0) + 1
    return c