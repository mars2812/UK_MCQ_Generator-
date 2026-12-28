"""Plain-English reasons for a question's label, for teachers. The policy's own reasons stay in `trust_reasons` (audit trail);
these are the same facts in everyday words, at most three, most important first. No model call."""
from __future__ import annotations
import re

# (pattern on the technical reason, plain sentence). The first matching rule wins for each reason; order = importance.
_RULES = [
    (r"^Reported as wrong", None),                                     # kept as written
    (r"^Rejected by a person", None),
    (r"^Approved by a person", "You approved it."),
    (r"answer_conflict|answers? disagree|picked .* but|blind solver answered|a different (pick|answer)",
     "Another AI worked it out without seeing the answer and got a different one."),
    (r"judge_key_dispute|not have exactly one correct option", "The reviewer thinks more than one option could be right (or none)."),
    (r"recompute: Recomputed value .* (matches NO option|not the declared key|matches option)", "Code worked out the answer, and it is not the marked one."),
    (r"distinct_values", "Two of the options have the same value."),
    (r"structure", "The options are missing or repeated."),
    (r"key_simplest_form", "The answer is not written in its simplest form."),
    (r"level_above|above what pupils", "The reviewer says this is beyond what pupils in this year group are taught."),
    (r"same provider as the writer|not independent", "Only the AI that wrote it was available to check it, so it was not checked independently."),
    (r"blind_solve|blind solver did not return|Blind solve never ran|blind choice", "The AI that answers without seeing the key did not reply, so the answer was not double-checked."),
    (r"The reviewer did not return|judge (missing|incomplete|error|not_run)|review was not complete", "The reviewing AI did not give a full verdict."),
    (r"invalid_evidence_ids|invented_page|unverified_quotation|quotes text that is not", "It mentions a page or a quotation that is not in the source."),
    (r"insufficient_evidence|No source (passage|sentence) states|grounding:.*(Insufficient|no supporting)|does not state the answer",
     "No source sentence was found that confirms the answer."),
    (r"could not be checked by code", "The code could not read the working, so the answer was not recalculated."),
    (r"format_cue.*longer|much longer", "The correct option is much longer than the others, so pupils could guess it."),
    (r"format_cue", "The correct option looks different from the others (format or units), so pupils could guess it."),
    (r"level for the year group: below", "The reviewer thinks it is too easy for this year group."),
    (r"level for the year group: above", "The reviewer thinks it is too hard for this year group."),
    (r"explanation supports key: False", "The explanation does not match the marked answer."),
    (r"tests the objective: False", "The reviewer is not sure it tests the topic asked for."),
    (r"second_reviewer|second reviewer", "The second AI reviewer had doubts."),
    (r"curriculum_evidence|No official curriculum text", "Not matched to an official curriculum statement, so a person should confirm it fits."),
    (r"No machine-checkable computation", None),                       # normal for word questions: not a reason worth showing
    (r"Every required automated check passed|every AI check agreed|cleared the remaining minor warnings|proved by calculation",
     "Code and independent AIs checked it and agreed."),
]


def plain_reasons(d: dict, trust: str, reasons: list[str], limit: int = 3) -> list[str]:
    out: list[str] = []
    for r in reasons or []:
        for pat, text in _RULES:
            if re.search(pat, r, re.I):
                if text is None and re.match(r"^(Reported|Rejected)", r): text = r.split(" (")[0]
                if text and text not in out: out.append(text)
                break
        else:
            t = re.sub(r"^[a-z_ ]+:\s*", "", r).split(" (")[0].strip()
            if t and t not in out: out.append(t[0].upper() + t[1:] if len(t) > 1 else t)
    so = d.get("second_opinion") or {}
    if trust == "unverified" and so.get("label") in ("doubtful", "fail") and so.get("reason"):
        doubt = "The second AI reviewer said: " + so["reason"].strip().rstrip(".") + "."
        out = [x for x in out if x != "The second AI reviewer had doubts."]
        out.insert(0 if not out else 1, doubt)
    if trust == "unverified" and not out: out.append("Not every check could confirm it, so a person should read it.")
    return out[:limit]
