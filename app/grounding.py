"""Evidence grounding (Phase 3). Plain code: no model call, no tokens.

For every generated question this module decides which evidence chunks support it, and whether that support is enough:
  * cited ids are checked against the chunks that really exist (invented or excluded ids are removed and reported),
  * each cited chunk is scored for relevance to the question and for whether it actually contains the correct answer,
  * if the writer cited nothing useful, the best supporting chunk is searched for in the evidence pool (linked_by = "code"),
  * page references and quotations written into the question are checked against the real sources,
  * the excerpt shown to people is copied verbatim from the chunk, and page numbers come only from the PDF itself.

When is support REQUIRED?
  * questions from an uploaded PDF: always (they must stay grounded in that document),
  * any question whose answer is not recomputed by code (no `computation` / `comparison`): yes, otherwise the answer rests only
    on the model's general knowledge,
  * calculation questions (maths) outside PDF mode: no, the exact recomputation is the proof; evidence is only scope.
Missing required support: for PDF questions a verification BLOCKER (only a person can clear it). Outside PDF mode (policy 2026-11.2)
it is a minor warning that can be cleared only by full AI agreement: the independent blind choice picked the key, the review is complete
with no dispute, and an independent second reviewer passed it (rules in app/policy.py).
"""
from __future__ import annotations
import re
from typing import Callable, Optional
from .db import norm_text, topic_tokens

# words that say what kind of question it is, not what it is about
QUESTION_WORDS = {"what", "which", "does", "do", "did", "is", "are", "was", "were", "following", "why", "how", "when", "where", "who", "whom",
                  "true", "false", "statement", "statements", "best", "describe", "describes", "correct", "option", "answer", "most", "likely",
                  "these", "this", "that", "they", "it", "its", "can", "will", "would", "should", "be", "been", "has", "have", "from", "by", "as", "at",
                  "or", "not", "according", "text", "passage", "document", "source"}
REL_OK, REL_WEAK = 0.25, 0.15            # relevance thresholds (0..1)
MAX_EVIDENCE = 3
_PAGE_REF = re.compile(r"\b(?:page|pages|pg\.?|pp?\.)\s*(\d{1,4})", re.I)
_QUOTE = re.compile(r"[\"“]([^\"”]{25,400})[\"”]")
_SENT = re.compile(r"(?<=[.!?])\s+")


def content_tokens(s: str) -> set[str]:
    return {t for t in topic_tokens(s) if t not in QUESTION_WORDS and len(t) > 1}


def page_label(c) -> str:
    a, b = getattr(c, "page_start", None), getattr(c, "page_end", None)
    if not a: return ""
    return f"p. {a}" if not b or b == a else f"pp. {a}-{b}"


def best_excerpt(text: str, key_toks: set, stem_toks: set, limit: int = 300) -> str:
    """The sentence of the chunk that best matches the answer and the question, copied VERBATIM (never rewritten).
    A sentence longer than `limit` is cut at a word boundary and marked with an ellipsis."""
    sents = [s.strip() for s in _SENT.split(text) if s.strip()]
    if not sents: return ""
    def score(s):
        t = topic_tokens(s); return (len(t & key_toks), len(t & stem_toks), -len(s))
    s = max(sents, key=score)
    if len(s) <= limit: return s
    return s[:limit].rsplit(" ", 1)[0] + " …"


def _is_calc(q) -> bool:
    return bool(q.computation or (q.comparison and q.comparison_rule))


def score_chunk(q, chunk, cos: Optional[float] = None) -> dict:
    """How well one chunk supports one question. `cos` is an optional semantic similarity (0..1) from a real embedding model."""
    stem_t, key_t, ch_t = content_tokens(q.stem), content_tokens(q.options[0].text), topic_tokens(chunk.text)
    stem_cov = len(stem_t & ch_t) / len(stem_t) if stem_t else 0.0
    key_cov = len(key_t & ch_t) / len(key_t) if key_t else 0.0
    rel = stem_cov if cos is None else 0.5 * stem_cov + 0.5 * max(0.0, min(1.0, cos))
    if _is_calc(q):
        supports = rel >= REL_OK + 0.05                         # a calculation's answer is not in the text: the TOPIC must be
    else:
        need = 1.0 if len(key_t) <= 3 else 0.75                 # short answers must appear in full, long ones mostly
        supports = bool(key_t) and key_cov >= need and rel >= REL_WEAK
    return {"relevance": round(rel, 3), "key_coverage": round(key_cov, 3), "supports": supports, "_key_t": key_t, "_stem_t": stem_t}


def _entry(chunk, rec, sc: dict, linked_by: str) -> dict:
    return {"chunk_id": chunk.chunk_id, "source_id": chunk.source_id, "doc_ref": getattr(rec, "title", "") or getattr(rec, "resolved_url", ""),
            "url": getattr(rec, "resolved_url", ""), "page_start": getattr(chunk, "page_start", None), "page_end": getattr(chunk, "page_end", None),
            "tier": getattr(rec, "tier", 3), "role": getattr(rec, "role", ""), "licence_hint": getattr(rec, "licence_hint", ""),
            "snapshot_sha256": getattr(rec, "sha256", ""), "retrieved_at": getattr(rec, "retrieved_at", ""),
            "linked_by": linked_by, "relevance": sc["relevance"], "key_coverage": sc["key_coverage"], "supports": sc["supports"],
            "excerpt": best_excerpt(chunk.text, sc["_key_t"], sc["_stem_t"])}


def assess(q, pool: list, records_by_id: dict, doc_mode: bool, cosine: Optional[Callable[[str, list], list]] = None) -> dict:
    """Grounding result for one question. `pool` = all usable evidence chunks (excluded sources already removed).
    `cosine(query, chunks)` may return one similarity per chunk (semantic embedder); without it scoring is lexical only."""
    by_id = {c.chunk_id: c for c in pool if c.source_id in records_by_id}
    calc = _is_calc(q); required = doc_mode or not calc
    checks: list[tuple[str, str, str]] = []; blockers: list[str] = []

    cited = list(dict.fromkeys(q.evidence_chunk_ids or []))
    valid = [c for c in cited if c in by_id]; invalid = [c for c in cited if c not in by_id]
    cos = {}
    if cosine and by_id:
        try:
            sims = cosine(q.stem + " " + q.options[0].text, list(by_id.values()))
            cos = {c.chunk_id: float(s) for c, s in zip(by_id.values(), sims)}
        except Exception:
            cos = {}
    scored = {cid: score_chunk(q, c, cos.get(cid)) for cid, c in by_id.items()}

    evidence = [_entry(by_id[c], records_by_id[by_id[c].source_id], scored[c], "writer") for c in valid]
    if not any(e["supports"] for e in evidence):                 # writer gave nothing that proves the answer: look for it ourselves
        ranked = sorted(scored.items(), key=lambda kv: (kv[1]["supports"], kv[1]["key_coverage"], kv[1]["relevance"]), reverse=True)
        for cid, sc in ranked[:1]:
            if cid not in valid and (sc["supports"] or sc["relevance"] >= REL_WEAK):
                evidence.append(_entry(by_id[cid], records_by_id[by_id[cid].source_id], sc, "code"))
    evidence = sorted(evidence, key=lambda e: (e["supports"], e["relevance"]), reverse=True)[:MAX_EVIDENCE]

    best = max((e["relevance"] for e in evidence), default=0.0)
    supported = [e for e in evidence if e["supports"]]
    status = "supported" if supported else ("weak" if best >= REL_WEAK else "none")

    # ---- invented evidence ids
    if invalid:
        msg = f"Cited evidence id(s) that do not exist or come from an excluded source were removed: {invalid[:5]}."
        checks.append(("evidence_ids", "warn", msg))
        if required: blockers.append(f"invalid_evidence_ids: {msg}")
    # ---- is the answer backed by evidence?
    if supported:
        e = supported[0]; where = (e["doc_ref"] or e["source_id"]) + (f", {page_label_e(e)}" if e["page_start"] else "")
        checks.append(("grounding", "pass", f"Answer supported by {where}" + (" (found by code)" if e["linked_by"] == "code" else "") + "."))
    elif required:
        why = ("no evidence chunks were available" if not by_id else
               "the evidence found is related but does not state the answer" if status == "weak" else "no evidence chunk relates to this question")
        src = "your uploaded document" if doc_mode else "the research sources"
        msg = f"Insufficient evidence: {why}, so the answer may rest on the model's general knowledge rather than {src}."
        if doc_mode:                       # PDF questions must come from the uploaded document: a hard block
            checks.append(("grounding", "warn", msg)); blockers.append(f"insufficient_evidence: {why} ({src}).")
        else:                              # UK / field mode (policy 2026-11.2): a minor warning that only full AI agreement can clear (see policy.py)
            checks.append(("grounding", "warn", msg + " It can still be AI-verified if the independent blind choice, the review and an independent second reviewer all agree."))
    elif valid:
        checks.append(("grounding", "warn", "The cited evidence does not appear to support this question (the answer itself is checked by exact calculation)."))
    else:
        checks.append(("grounding", "pass", "Evidence not required: the answer is checked by exact calculation."))
    # ---- page references written into the question must be real
    text = f"{q.stem} {q.explanation}"
    refs = sorted({int(m) for m in _PAGE_REF.findall(text)})
    if refs:
        real = set()
        for e in evidence:
            if e["page_start"]: real.update(range(e["page_start"], (e["page_end"] or e["page_start"]) + 1))
        bad = [p for p in refs if p not in real]
        if bad:
            msg = f"The question mentions page(s) {bad}, but its evidence is on " + (f"page(s) {sorted(real)}." if real else "no known page.")
            checks.append(("page_reference", "warn", msg)); blockers.append(f"invented_page_reference: {msg}")
        else:
            checks.append(("page_reference", "pass", f"Page reference(s) {refs} match the evidence."))
    # ---- quotations written into the question must exist in a source
    quotes = [m.strip() for m in _QUOTE.findall(text)]
    if quotes:
        corpus = [norm_text(c.text) for c in by_id.values()]
        missing = [s for s in quotes if norm_text(s) and not any(norm_text(s) in t for t in corpus)]
        if missing:
            checks.append(("quotation", "warn", f"Quoted text not found in any source (it may be invented): {missing[0][:80]!r}."))
            if doc_mode: blockers.append("unverified_quotation: quoted text is not in your document")
        else:
            checks.append(("quotation", "pass", "Quoted text found in the sources."))
    return {"required": required, "status": status, "best_relevance": round(best, 3), "evidence": evidence, "invalid_ids": invalid,
            "checks": checks, "blockers": blockers}


def page_label_e(e: dict) -> str:
    a, b = e.get("page_start"), e.get("page_end")
    if not a: return ""
    return f"p. {a}" if not b or b == a else f"pp. {a}-{b}"


def quote_support(quote: str, stem: str, key_text: str, chunks: list):
    """The chunk that really contains `quote`, if the quote is long enough to prove something and is about this question
    (it shares at least two content words with the question and its answer, including one from the answer). Otherwise None."""
    q = norm_text(quote)
    if len(q.split()) < 6:                 # a short maths fact ("sin 30° = 1/2") proves an answer only if it states the key itself
        k, st = norm_text(key_text), set(norm_text(stem).split())
        if len(q.split()) < 3 or not k or not re.search(r"\d", q) or f" {k} " not in f" {q} ": return None
        rest = set(q.split()) - set(k.split())
        if len(rest & st) < 2: return None          # it must be about THIS question (sin AND 30), not another fact with the same answer
        for c in chunks:
            if f" {q} " in f" {norm_text(c.text)} ": return c
        return None
    qt, key_t = topic_tokens(quote), content_tokens(key_text)
    about = qt & (content_tokens(stem) | key_t)
    if len(about) < 2 or not (qt & key_t): return None
    for c in chunks:
        if q in norm_text(c.text): return c
    return None


def page_of_quote(quote: str, chunks: list) -> str:
    """Page label of the chunk that really contains `quote` ('' when unknown). Used to show where a reviewer's quote came from."""
    q = norm_text(quote)
    if not q: return ""
    for c in chunks:
        if q in norm_text(c.text): return page_label(c)
    return ""
