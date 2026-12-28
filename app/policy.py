"""UK MCQ Studio verification policy (Phase 4). THE one place that decides how far a question can be trusted.

Everything else (finalise, the database, exports, the library matcher, the interface) asks this module; nothing re-implements the rules.
The rules are applied when a question is READ, so a stored question is always judged by the current policy, and the version that was in
force when it was generated is kept with it for the audit trail.

Five labels, in priority order (the first that applies wins):
  reported     a person said the answer is wrong. Hidden from Ready and never reused, whatever else is true.
  failed       a person rejected it, or an automated check FAILED (wrong recomputed key, duplicate values, a reviewer's "fail" ...).
  approved     a person explicitly approved it. Human approval is recorded separately from the AI result and never changes it.
  ai_verified  every REQUIRED automated check is complete and passed (see below).
  unverified   anything else: a required check is missing, incomplete, in conflict, or only soft warnings remain unresolved.

AI-verified requires ALL of:
  1. no automated check failed;
  2. no BLOCKER: every required step returned a complete answer (blind solve, review), writer and blind solver do not disagree on a numeric
     answer, the reviewer does not dispute the key, required evidence exists and states the answer, no invented evidence id, page or quotation;
  3. either no warning at all (decision machine_verified), or only SOFT warnings that an INDEPENDENT second reviewer has cleared.

The second-reviewer rule (a second AI agreeing is supporting evidence, never proof):
  * it can clear soft warnings only (style, year fit, unconfirmed text match, objective not checkable by code),
  * it can never clear a blocker, and never overrides a failed check or a person,
  * it only counts when it is independent: a different provider from the one that wrote the question,
  * for questions from a PDF its pass only counts with a quote that code found in the document,
    EXCEPT for a calculation that code has proved (2026-12.1, any subject): the recomputed answer equals the key, an independent blind
    solver reached the same answer, and the review was complete. A document teaches the method but never contains these exact numbers,
    so no sentence can be quoted; the proof is the calculation. Then a missing quote is not required, and an independent reviewer that
    only said "I cannot quote a source" (without disputing the key) still clears the soft warnings. Word questions are unchanged.
"""
from __future__ import annotations
import re
from datetime import datetime, timezone

POLICY_VERSION = "2026-12.1"

REPORTED, FAILED, APPROVED, AI_VERIFIED, UNVERIFIED = "reported", "failed", "approved", "ai_verified", "unverified"
LABELS = (REPORTED, FAILED, APPROVED, AI_VERIFIED, UNVERIFIED)
READY = (APPROVED, AI_VERIFIED)
REQUIRE_INDEPENDENT_SECOND_REVIEW = True

# blocker categories (prefix of each entry in verification_blockers) and what they mean
BLOCKERS = {
    "blind_solve": "The blind solver did not return a complete answer.",
    "judge": "The reviewer did not return a complete verdict.",
    "answer_conflict": "The writer's answer and the blind solver's answer disagree.",
    "judge_key_dispute": "The reviewer says the question does not have exactly one correct option.",
    "insufficient_evidence": "No source passage states the answer.",
    "invalid_evidence_ids": "The writer cited evidence that does not exist.",
    "invented_page_reference": "The question mentions a page its evidence is not on.",
    "unverified_quotation": "The question quotes text that is not in the document.",
    "level_above": "The reviewer says the content is beyond what pupils in this year group are taught.",
}

RULES = [  # shown on the "How it works" page via GET /api/policy, so the page always matches the code
    ("Reported", "Someone reported the answer as wrong. It leaves the ready list and is never reused, even if it was approved or AI-verified."),
    ("Failed", "An automated check failed (for example the recomputed maths answer is not the marked key, or a reviewer judged the key wrong), or a person rejected it."),
    ("Approved", "A person explicitly approved it. This is recorded separately from the AI result: approving never changes what the checks found."),
    ("AI-verified", "Every required automated check finished and passed: exact maths where it applies, a complete blind solve that agrees, a complete review with no dispute, and, where required, a source passage that states the answer."),
    ("Unverified", "A required check is missing or incomplete, two checks disagree, the evidence does not support the answer, or a warning is still open. A person must look at it."),
    ("Questions with no source", "Outside PDF mode, a question whose answer no source sentence states (common for skills such as grammar) can be AI-verified only when every AI check agrees: an independent model picked the marked answer without seeing the key, the review was complete with no dispute, and an independent second reviewer passed it. PDF questions must always be backed by your document."),
    ("Calculations proved by code", "In any subject, a calculation question whose answer code recomputed exactly, that an independent model also solved to the same answer without seeing the options, and whose review was complete, does not need a quoted sentence from your PDF: documents teach the method, not these exact numbers. Word questions from a PDF still need a quote."),
    ("A second AI agreeing", "Is supporting evidence, never proof. It can clear minor warnings, but never a missing check, a disagreement or missing evidence. It only counts when it comes from a different provider than the writer and, for PDFs, quotes a sentence that code finds in your file."),
]


def _blocker_kind(b: str) -> str:
    head = b.split(":", 1)[0].strip()
    return head.split(" ", 1)[0]                     # "blind_solve missing" -> "blind_solve"


def decide(checks: list, blockers: list) -> str:
    """Decision stored with a NEW question: rejected / needs_human_review / machine_verified."""
    level = lambda c: c.level if hasattr(c, "level") else c["level"]
    if any(level(c) == "fail" for c in checks): return "rejected"
    if blockers or any(level(c) == "warn" for c in checks): return "needs_human_review"
    return "machine_verified"


def code_proved(d: dict) -> bool:
    """The answer is proved by calculation, not by a sentence: code recomputed the key, an independent blind solver got the same
    value without seeing the options, and the review was complete."""
    checks = d.get("checks", [])
    passed = lambda n: any(c.get("name") == n and c.get("level") == "pass" for c in checks) and not any(c.get("name") == n and c.get("level") != "pass" for c in checks)
    v = d.get("verification") or {}
    return passed("recompute") and passed("blind_solve") and (v.get("judge") or {}).get("status") == "ok" and v.get("blind_solve", {}).get("status") == "ok"

def _only_lacked_a_quote(so: dict) -> bool:
    """A 'doubtful' second review that does not doubt the key: its only problem was not finding a sentence to quote."""
    from . import review as rv
    reason = so.get("reason") or ""
    if rv._WRONG_KEY.search(reason): return False
    return rv.fail_is_only_about_sources(reason) or bool(re.search(r"could not quote|cannot quote|can'?t quote|no (exact |direct )?(sentence|quote)", reason, re.I))

def _second_review_clears(d: dict) -> tuple[bool, str]:
    so = d.get("second_opinion") or {}
    proved = code_proved(d)
    if so.get("label") != "pass" and not (proved and so.get("label") == "doubtful" and _only_lacked_a_quote(so)): return False, ""
    if "verification" not in d:
        return False, "Stored before the current policy, so it cannot be shown that every required check ran."
    writer = (d.get("verification") or {}).get("writer_provider", "")
    if REQUIRE_INDEPENDENT_SECOND_REVIEW and (not so.get("by") or not writer or so.get("by") == writer):
        return False, "The second reviewer's pass came from the same provider as the writer, so it is not independent."
    if proved and so.get("label") != "pass":
        return True, "The answer is proved by calculation: code recomputed it, an independent model solved it to the same value, and the review was complete. The independent second reviewer did not dispute it (it only could not quote a sentence, which a calculation does not need)."
    if (d.get("verification") or {}).get("mode") == "pdf" and not (so.get("quote") or "").strip() and not proved:
        return False, "For a PDF question the second reviewer's pass needs a quote that is found in the document."
    checks = d.get("checks", [])
    no_source = any(c.get("name") == "grounding" and c.get("level") == "warn" for c in checks)
    if no_source:                          # no source states the answer: only FULL independent agreement may clear it
        blind_ok = any(c.get("name") == "blind_solve" and c.get("level") == "pass" for c in checks)
        judge_ok = (d.get("verification") or {}).get("judge", {}).get("status") == "ok"
        if not (blind_ok and judge_ok):
            return False, ("No source states the answer, and the independent blind check did not confirm the key, so a person must check it."
                           if not blind_ok else "No source states the answer, and the review was not complete, so a person must check it.")
        return True, "No source sentence states the answer, but every AI check agreed: an independent model picked the marked answer without seeing the key, the review was complete, and an independent second reviewer passed it."
    return True, "An independent second reviewer cleared the remaining minor warnings."


def ai_status(d: dict) -> tuple[str, list[str]]:
    """What the automated checks concluded, ignoring any person: (failed | verified | unverified, reasons)."""
    if d.get("decision") == "rejected":
        fails = [f"{c['name']}: {c.get('msg') or 'failed'}" for c in d.get("checks", []) if c.get("level") == "fail"]
        return "failed", fails or ["An automated check failed."]
    if d.get("decision") == "machine_verified": return "verified", ["Every required automated check passed."]
    blockers = d.get("verification_blockers") or []
    if code_proved(d): blockers = [b for b in blockers if _blocker_kind(b) != "insufficient_evidence"]   # a calculation needs no quoted sentence
    if blockers:
        return "unverified", [BLOCKERS.get(_blocker_kind(b), "") + (" " if BLOCKERS.get(_blocker_kind(b)) else "") + f"({b})" for b in blockers]
    ok, why = _second_review_clears(d)
    if ok: return "verified", [why]
    warns = [f"{c['name']}: {c.get('msg') or 'warning'}" for c in d.get("checks", []) if c.get("level") == "warn"]
    return "unverified", ([why] if why else []) + (warns or ["Not every check could confirm this question."])


def evaluate(d: dict, review_status: str) -> dict:
    """The full verdict for one stored question: trust label, AI status, human status, and the reasons behind the label."""
    ai, reasons = ai_status(d)
    human = review_status or "pending"
    if human == "reported": trust, why = REPORTED, ["Reported as wrong" + (f": {d.get('review_note')}" if d.get("review_note") else ".")]
    elif human == "rejected": trust, why = FAILED, ["Rejected by a person."]
    elif ai == "failed": trust, why = FAILED, reasons
    elif human == "approved": trust, why = APPROVED, ["Approved by a person."] + ([] if ai == "verified" else ["The automated checks alone did not verify it: " + "; ".join(reasons[:2])])
    elif ai == "verified": trust, why = AI_VERIFIED, reasons
    else: trust, why = UNVERIFIED, reasons
    return {"trust": trust, "ai_status": ai, "human_status": human, "ready": trust in READY, "reasons": why,
            "policy_version": POLICY_VERSION, "generated_under": (d.get("policy") or {}).get("version", "before 2026-11.1")}


def stamp(verification: dict, mode: str, writer_provider: str) -> dict:
    """Context the policy needs later, saved with every new question."""
    v = dict(verification); v["mode"] = mode; v["writer_provider"] = writer_provider; return v


def record() -> dict:
    return {"version": POLICY_VERSION, "applied_at": datetime.now(timezone.utc).isoformat(timespec="seconds")}


def describe() -> dict:
    return {"version": POLICY_VERSION, "labels": list(LABELS), "ready": list(READY), "rules": [{"name": a, "text": b} for a, b in RULES],
            "blockers": BLOCKERS, "second_review_must_be_independent": REQUIRE_INDEPENDENT_SECOND_REVIEW}
