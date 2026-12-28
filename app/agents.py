"""Agent layer: every task a human editorial team would do is its own agent.

Each agent has ONE job, reads and writes a shared Ctx, and leaves a row in the `agent_runs` table (who did what, with which provider,
how many model calls and tokens). Twelve of the seventeen agents never call a model: orchestration, parsing, curriculum look-ups, fetching, maths
checking, de-duplication and quality gates are plain code, so they cost zero tokens. Only the Researcher, Question writer, Blind solver, Reviewer and
Second reviewer call an LLM, and they go through the provider pool (Groq first, then Hugging Face if configured).

Deliberately hand-rolled rather than built on a framework: the work is a fixed pipeline, so a framework would add dependencies and no value.

 1 Router            2 Curriculum mapper   3 Library matcher     4 PDF reader        5 Evidence builder   6 Curriculum verifier
 7 Researcher (LLM) 8 Source fetcher      9 Evidence ranker    10 Question writer (LLM) 11 Deduplicator  12 Maths verifier
13 Blind solver (LLM) 14 Reviewer (LLM)  15 Quality gatekeeper 16 Second reviewer (LLM, a different model if one is available) 17 Librarian
"""
from __future__ import annotations
import random
import csv, json, re
from dataclasses import dataclass, field
from datetime import datetime, timezone
from pathlib import Path
from typing import Optional
import pymupdf
from . import core, variety
from .curriculum import YEAR_KS
from .db import DB, topic_tokens, question_fp
from .providers import SearchUnavailable
from . import review as rv
from . import rag
from . import verification as vf
from . import grounding as gr
from . import policy as pol
import hashlib


# ------------------------------------------------------------------ PDF helpers (used by the API too)
def parse_pages(spec: str, n_pages: int) -> list[int]:
    if not spec.strip(): return list(range(n_pages))
    pages: set[int] = set()
    for part in spec.split(","):
        part = part.strip()
        if not part: continue
        m = re.fullmatch(r"(\d+)\s*-\s*(\d+)", part)
        if m: a, b = int(m[1]), int(m[2]); pages.update(range(min(a, b), max(a, b) + 1))
        elif part.isdigit(): pages.add(int(part))
        else: raise ValueError(f"Page range '{spec}' is not valid. Use something like 3-10, 15.")
    out = sorted(p - 1 for p in pages if 1 <= p <= n_pages)
    if not out: raise ValueError(f"Page range '{spec}' has no pages inside this {n_pages}-page document.")
    return out

def extract_pdf_pages(path: Path, pages_spec: str = "") -> tuple[str, int, list]:
    """Text of the chosen pages plus a page map [[page_no (1-based), start offset in the text], ...], so every evidence chunk knows its page."""
    with pymupdf.open(str(path)) as doc:
        idx = parse_pages(pages_spec, doc.page_count)
        paras, page_map, offset = [], [], 0
        for i in idx:
            first = True
            for b in doc[i].get_text("blocks"):
                t = " ".join(str(b[4]).split())
                if len(t) <= 25: continue
                if paras: offset += 2                          # the "\n\n" that joins paragraphs
                if first: page_map.append([i + 1, offset]); first = False
                paras.append(t); offset += len(t)
        return "\n\n".join(paras), doc.page_count, page_map

def extract_pdf(path: Path, pages_spec: str = "") -> tuple[str, int]:
    text, n, _ = extract_pdf_pages(path, pages_spec); return text, n


def pdf_text_pages(db: DB, path: Path, sha: str, pages_spec: str = "") -> tuple[str, int, list]:
    """Extracted text and page map of a PDF, stored in the database per (file, pages) so the same document is never re-read.
    Text stored before Phase 3 has no page map: it is rebuilt once from the file (plain code, no model) and saved."""
    key = f"{sha}|{' '.join((pages_spec or '').split())}"
    hit = db.doc_get(key)
    if hit and hit.get("page_map"): return hit["text"], hit["n_pages"], json.loads(hit["page_map"])
    if hit and path.exists():
        text, n, pm = extract_pdf_pages(path, pages_spec)
        if text == hit["text"]: db.doc_set_page_map(key, pm); return text, n, pm
        return hit["text"], hit["n_pages"], []              # stored text differs from the file: never guess pages
    if hit: return hit["text"], hit["n_pages"], []
    text, n, pm = extract_pdf_pages(path, pages_spec); db.doc_put(key, sha, pages_spec or "", n, text, pm); return text, n, pm

def pdf_text(db: DB, path: Path, sha: str, pages_spec: str = "") -> tuple[str, int]:
    text, n, _ = pdf_text_pages(db, path, sha, pages_spec); return text, n


# ------------------------------------------------------------------ shared state
@dataclass
class Ctx:
    job_id: int; params: dict; db: DB; make_llm: callable; data_dir: Path
    llm: object = None
    cfg: Optional[core.RunConfig] = None
    text: str = ""; n_pages: int = 0; page_map: list = field(default_factory=list)
    statements: list = field(default_factory=list)          # core.CurriculumStatement, what the writer is told to cover
    candidate_ids: list = field(default_factory=list)       # catalogue ids found by the Curriculum mapper
    rows: list = field(default_factory=list)                # the catalogue rows themselves
    research: Optional[dict] = None
    records: list = field(default_factory=list); chunks: list = field(default_factory=list); prompt_chunks: list = field(default_factory=list)
    raw: list = field(default_factory=list); unique: list = field(default_factory=list); dropped: list = field(default_factory=list)
    analysed: list = field(default_factory=list); survivors: list = field(default_factory=list)
    blind: dict = field(default_factory=dict); verdicts: dict = field(default_factory=dict); review_skipped: bool = False   # blind/verdicts: review id -> vf.StepOutcome
    review_ids: dict = field(default_factory=dict)          # id(question object) -> stable content-based review id
    done_fields: dict = field(default_factory=dict)         # set by the Librarian; the job is marked done only after its own step is recorded
    finals: list = field(default_factory=list); rejected: list = field(default_factory=list); manifest: dict = field(default_factory=dict)
    need: int = -1                                          # questions still to generate after the library matcher (-1 = not decided yet)
    reused: list = field(default_factory=list)              # question dicts copied from the library
    second: dict = field(default_factory=dict)              # qid -> second-reviewer opinion
    writer_provider: str = ""; ev_key: str = ""; ev_cached: bool = False
    avoid: list = field(default_factory=list)               # stems already made for the other levels of the same request
    agent: str = ""
    def say(self, msg, agent=None):
        a = agent or self.agent
        self.db.add_event(self.job_id, a, msg); self.db.set_stage(self.job_id, f"{a}: {msg}")


class Agent:
    name = "agent"; role = ""; uses_llm = False
    def skip(self, ctx: Ctx) -> Optional[str]: return None          # a reason string => agent is skipped (and shown as skipped)
    def run(self, ctx: Ctx) -> None: raise NotImplementedError


# ------------------------------------------------------------------ 1-3: intake
class Router(Agent):
    name, role = "Router", "Turns the request into a run configuration"
    def run(self, ctx):
        p = ctx.params; yg = p.get("year_group", "")
        ks = p.get("key_stage") or YEAR_KS.get(yg, "General")
        curriculum = "National Curriculum for England" if p["mode"] == "uk" and ks.startswith(("KS", "Post")) else ("General (non-curriculum)" if p["mode"] != "uk" else "National Curriculum for England")
        topic = (p.get("topic") or p["subject"]) + (f" (from the book or text: {p['book']})" if p.get("book") else "")
        llm = ctx.llm
        ctx.cfg = core.RunConfig(model=llm.model, search_model=getattr(llm, "search_model", "") or "", curriculum=curriculum, key_stage=ks, year_group=yg,
                                 subject=p["subject"], topic=topic, difficulty=p["difficulty"], n_questions=int(p["n_questions"]),
                                 max_chunks_in_prompt=6, max_api_calls=llm.max_calls, output_dir=str(ctx.data_dir / "jobs" / str(ctx.job_id)))
        core.OUT = Path(ctx.cfg.output_dir); (core.OUT / "snapshots").mkdir(parents=True, exist_ok=True)
        ctx.say(f"{p['mode'].upper()} request: {ctx.cfg.subject}, {yg}, {ctx.cfg.curriculum}, {ctx.cfg.difficulty}, {ctx.cfg.n_questions} questions.")

class PdfReader(Agent):
    name, role = "PDF reader", "Extracts the text of the uploaded PDF"
    def skip(self, ctx): return None if ctx.params["mode"] == "pdf" else "not a PDF request"
    def run(self, ctx):
        p = ctx.params
        path = ctx.data_dir / "uploads" / f"{p['file_sha']}.pdf"
        was = ctx.db.doc_get(f"{p['file_sha']}|{' '.join((p.get('pages') or '').split())}")
        ctx.text, ctx.n_pages, ctx.page_map = pdf_text_pages(ctx.db, path, p["file_sha"], p.get("pages", ""))
        if len(ctx.text) < 400:
            raise ValueError("This PDF has almost no extractable text. It may be a scan or image-only file. Upload a text-based PDF (OCR is not built in).")
        ctx.say(("Text of this document was already stored in the library (no re-reading): " if was else "Read ") + f"{ctx.n_pages} pages, {len(ctx.text):,} characters of text.")

class EvidenceBuilder(Agent):
    name, role = "Evidence builder", "Cuts the document into evidence chunks and records its fingerprint"
    def skip(self, ctx): return None if ctx.params["mode"] == "pdf" else "not a PDF request"
    def run(self, ctx):
        p, cfg = ctx.params, ctx.cfg
        sid = "SRC_" + p["file_sha"][:10]
        chunks = core.chunk_text(ctx.text, sid, page_map=ctx.page_map)
        if not chunks: raise ValueError("No usable text paragraphs were found in the selected pages.")
        if not p.get("topic", "").strip() and len(chunks) > cfg.max_chunks_in_prompt:      # no focus topic: spread evidence over the whole document
            step = len(chunks) / cfg.max_chunks_in_prompt
            chunks = [chunks[int(i * step)] for i in range(cfg.max_chunks_in_prompt)]
        rec = core.SourceRecord(source_id=sid, title=p.get("file_name", "uploaded.pdf"), grounding_url=f"upload://{p['file_sha']}", resolved_url=f"upload://{p['file_sha']}",
                                domain="uploaded-file", tier=2, role="teaching_reference", fetched=True, http_status=200, content_type="application/pdf",
                                sha256=p["file_sha"], retrieved_at=datetime.now(timezone.utc).isoformat(),
                                licence_hint="user-supplied document: you are responsible for having the right to use it")
        ctx.records, ctx.chunks = [rec], chunks
        ctx.research = {"text": f"User-supplied document {p.get('file_name')}: {ctx.n_pages} pages, {len(ctx.text)} characters, {len(chunks)} evidence chunks.", "sources": []}
        paged = sum(1 for c in chunks if c.page_start)
        ctx.say(f"{len(chunks)} evidence chunks built ({paged} with page numbers). Questions will be based on this document only.")


# ------------------------------------------------------------------ 4-5: curriculum
def _unverified(ctx: Ctx, why: str):
    p, cfg = ctx.params, ctx.cfg
    text = (p.get("objective") or "").strip() or (f"Answer questions on {cfg.topic} in {cfg.subject} at {cfg.year_group}." if p["mode"] != "pdf"
                                                  else f"Questions grounded in the supplied document, focus: {cfg.topic}.")
    ctx.statements = [core.CurriculumStatement(id="USER-OBJ", key_stage=cfg.key_stage, year_bands=[cfg.year_group], strand=cfg.subject, text=text)]
    ctx.say(f"{why} Every question will be sent to human review.")

class CurriculumMapper(Agent):
    name, role = "Curriculum mapper", "Finds the National Curriculum statements that cover this topic, from the database catalogue"
    def run(self, ctx):
        p, cfg = ctx.params, ctx.cfg
        if p["mode"] != "uk" or not cfg.key_stage.startswith("KS"):
            return _unverified(ctx, "This request is not tied to a National Curriculum key stage, so there is no statutory objective to check.")
        rows = ctx.db.statements(cfg.subject, cfg.year_group, p.get("topic", ""))[:4]       # at most 4: each statement costs generation requests
        ctx.candidate_ids = [r["id"] for r in rows]
        if not rows:
            return _unverified(ctx, f"No statement is catalogued for {cfg.subject} / {p.get('topic', '')} in {cfg.year_group}.")
        ctx.say(f"{len(rows)} candidate statement(s) in the catalogue: {', '.join(ctx.candidate_ids)}.")
        ctx.rows = rows

class LibraryMatcher(Agent):
    name, role = "Library matcher", "Reuses questions already in the library for this scope and topic, so only the shortfall is generated"
    def run(self, ctx):
        cfg, p = ctx.cfg, ctx.params; n = int(p["n_questions"])
        if p.get("fresh"):
            ctx.reused, ctx.need, cfg.n_questions = [], n, n
            ctx.say("You asked for new questions, so the library is not used for this set."); return
        ctx.reused = ctx.db.reusable_questions(p, ctx.job_id, ctx.candidate_ids, n)
        ctx.need = max(0, n - len(ctx.reused)); cfg.n_questions = max(ctx.need, 1)
        if ctx.reused:
            ap = sum(1 for q in ctx.reused if q.get("_review_status") == "approved")
            ctx.say(f"{len(ctx.reused)} of {n} questions already exist in the library ({ap} approved by you)." + (f" Generating {ctx.need} more." if ctx.need else " Nothing needs generating."))
        else:
            ctx.say("No matching questions in the library yet; generating all of them.")

class CurriculumVerifier(Agent):
    name, role = "Curriculum verifier", "Checks the statements word for word against the live GOV.UK programme of study (result cached in the database)"
    def skip(self, ctx): return None if ctx.candidate_ids else "no catalogue statements to check"   # (run_job also skips it when the library already covers the request)
    def run(self, ctx):
        cfg = ctx.cfg; rows = {r["id"]: r for r in ctx.rows}
        due = ctx.db.statements_due(ctx.candidate_ids)
        if due:
            try:
                st = [core.CurriculumStatement(id=i, key_stage=rows[i]["key_stage"], year_bands=rows[i]["year_bands"], strand=rows[i]["strand"], text=rows[i]["text"]) for i in due]
                checked = core.verify_statements(st, core.fetch_official_text())
                for s in checked: ctx.db.set_statement_status(s.id, s.verified_in_official_text, s.match_score)
                ctx.say(f"Live GOV.UK check: {sum(s.verified_in_official_text for s in checked)} of {len(checked)} matched word for word.")
            except Exception as e:
                # statements stay 'unchecked': a network failure is not evidence that the text is wrong
                return _unverified(ctx, f"Could not reach GOV.UK to verify the statements ({type(e).__name__}).")
        else:
            ctx.say("Statements were verified recently; using the stored result (no GOV.UK request).")
        ok = []
        for i in ctx.candidate_ids:
            r = ctx.db.one("SELECT * FROM curriculum_statements WHERE id=?", (i,))
            if r and r["status"] == "verified":
                ok.append(core.CurriculumStatement(id=r["id"], key_stage=r["key_stage"], year_bands=json.loads(r["year_bands"]), strand=r["strand"], text=r["text"],
                                                   verified_in_official_text=True, match_score=r["match_score"]))
        if not ok: return _unverified(ctx, "None of the catalogued statements matched the live GOV.UK text.")
        ctx.statements = ok
        ctx.say(f"{len(ok)} verified statement(s) will anchor the questions.")


# ------------------------------------------------------------------ 6-8: research and evidence
def _evidence_key(ctx: Ctx) -> str:
    p = ctx.params
    parts = [ctx.cfg.subject.lower(), ctx.cfg.year_group.lower(), " ".join(sorted(db_topic_tokens(p.get("topic", "")))), ctx.cfg.curriculum]
    if not core._is_maths(ctx.cfg): parts.append(core.RESEARCH_VERSION)      # research for other subjects now looks for teaching content: do not reuse the old kind
    return hashlib.sha256("|".join(parts).encode()).hexdigest()

db_topic_tokens = topic_tokens

class Researcher(Agent):
    name, role, uses_llm = "Researcher", "Web research with Groq Browser Search (never mixed with question writing); saved research is reused", True
    def skip(self, ctx): return "using your uploaded document, no web research" if ctx.params["mode"] == "pdf" else None
    def run(self, ctx):
        ctx.ev_key = _evidence_key(ctx)
        hit = ctx.db.evidence_get(ctx.ev_key)
        if hit:
            ctx.research = {"text": hit["research_text"], "sources": json.loads(hit["sources_json"])}
            ctx.records = [core.SourceRecord(**d) for d in json.loads(hit["records_json"])]; ctx.chunks = [core.EvidenceChunk(**d) for d in json.loads(hit["chunks_json"])]
            ctx.ev_cached = True
            ctx.say(f"Reused saved research and {len(ctx.chunks)} evidence chunks for this topic (saved {hit['created_at'][:10]}). No search, no tokens.")
            return
        try:
            ctx.research = core.research(ctx.cfg, ctx.llm)
            ctx.say(f"Found {len(ctx.research['sources'])} candidate source URLs (they are checked by the Source fetcher before use).")
        except (SearchUnavailable, core.QuotaExhausted, core.LLMOutputError, core.LLMRequestTooLarge, RuntimeError, ValueError) as e:
            if "API-call budget" in str(e): raise
            ctx.research = {"text": "", "sources": []}
            ctx.say(f"Web research was not available ({str(e)[:160]}). Questions will be written from the curriculum objective only, with no web evidence, so a person must review them.")

class SourceFetcher(Agent):
    name, role = "Source fetcher", "Fetches and inspects the pages: licence hints, robots.txt, source tier, content hash, chunks"
    def skip(self, ctx):
        if ctx.params["mode"] == "pdf": return "using your uploaded document"
        if ctx.ev_cached: return "evidence was reused from the library"
        return None if (ctx.research or {}).get("sources") else "no source URLs to fetch"
    def run(self, ctx):
        ctx.records, ctx.chunks = core.acquire_sources(ctx.research["sources"], ctx.cfg)
        ctx.say(f"{len(ctx.records)} candidates, {sum(r.fetched for r in ctx.records)} fetched, {len(ctx.chunks)} evidence chunks.")
        if ctx.ev_key and any(r.fetched for r in ctx.records):
            ctx.db.evidence_put(ctx.ev_key, ctx.cfg.subject, ctx.cfg.year_group, " ".join(sorted(db_topic_tokens(ctx.params.get("topic", "")))), ctx.research["text"],
                                ctx.research["sources"], [r.model_dump() for r in ctx.records], [c.model_dump() for c in ctx.chunks])

class EvidenceRanker(Agent):
    name, role = "Evidence ranker", "RAG: finds the chunks that best match the topic and objective by meaning plus keywords (vectors are stored, never re-computed)"
    def run(self, ctx):
        cfg = ctx.cfg; excluded = {r.source_id for r in ctx.records if r.role == "excluded"}; tier1 = {r.source_id for r in ctx.records if r.tier == 1}
        pool = [c for c in ctx.chunks if c.source_id not in excluded]
        has_focus = bool((ctx.params.get("topic") or "").strip()) or ctx.params["mode"] != "pdf"
        if not has_focus or len(pool) <= cfg.max_chunks_in_prompt:       # a PDF with no topic is spread over the whole document; a short pool needs no search
            ctx.prompt_chunks = core.rank_chunks(ctx.chunks, ctx.records, ctx.statements, cfg)
            ctx.say(f"{len(ctx.prompt_chunks)} of {len(ctx.chunks)} chunks go into the prompts."); return
        subs = variety.subtopics(cfg.subject, cfg.key_stage, ctx.params.get("topic", "")) if ctx.params["mode"] != "pdf" else []
        query = (cfg.topic + ". " + ("; ".join(subs) + ". " if subs else "") + " ".join(s.text for s in ctx.statements))[:600]
        try:
            k = cfg.max_chunks_in_prompt
            facts = [c for c in pool if not variety.curriculum_prose(c.text)]
            if not core._is_maths(cfg) and ctx.params["mode"] != "pdf" and len(facts) >= k:
                # a curriculum document says WHAT to teach; questions need passages that state the facts. At most 2 curriculum passages.
                top, info = rag.retrieve(ctx.db, query, facts, k - 2)
                rest = [c for c in pool if c not in top and variety.curriculum_prose(c.text)]
                top2, _ = rag.retrieve(ctx.db, query, rest, 2, boost={c.chunk_id: 0.1 for c in rest if c.source_id in tier1}) if rest else ([], {})
                top = top + top2
            else:
                top, info = rag.retrieve(ctx.db, query, pool, k, boost={c.chunk_id: 0.1 for c in pool if c.source_id in tier1})
            ctx.prompt_chunks = top
            ctx.say(f"RAG searched {info['considered']} chunks with {info['embedder']}" + ("" if info["semantic"] else " (keyword-style fallback, not semantic)")
                    + f"; {info['new_vectors']} new vectors stored, the rest were reused. {len(top)} chunks go into the prompts.")
        except Exception as e:                                          # retrieval must never stop a job
            ctx.prompt_chunks = core.rank_chunks(ctx.chunks, ctx.records, ctx.statements, cfg)
            ctx.say(f"RAG was not available ({type(e).__name__}); used keyword ranking. {len(ctx.prompt_chunks)} chunks go into the prompts.")


# ------------------------------------------------------------------ 9-11: writing and maths
class _Avoiding:
    """Wraps the provider pool so a checker prefers a different provider (model family) from the one that wrote the questions."""
    def __init__(self, llm, avoid): self._l, self._a = llm, tuple(a for a in avoid if a)
    def structured(self, *a, **kw):
        if hasattr(self._l, "providers") and self._a: kw.setdefault("avoid", self._a)
        return self._l.structured(*a, **kw)
    def __getattr__(self, n): return getattr(self._l, n)

def _other_levels(ctx) -> list[tuple[str, str]]:
    """(stem, answer) of the questions already stored for the other difficulty levels made together with this job."""
    out = []
    for r in ctx.db.levels_of(ctx.job_id):
        if r["id"] == ctx.job_id: continue
        out += [(q["stem"], q["options"][q["key"]]) for q in ctx.db.questions(r["id"]) if q.get("decision") != "rejected"]
    return out

class QuestionWriter(Agent):
    name, role, uses_llm = "Question writer", "Writes original MCQs in small batches, bound to the objective and evidence", True
    def run(self, ctx):
        ctx.avoid = _other_levels(ctx)
        subs = variety.subtopics(ctx.cfg.subject, ctx.cfg.key_stage, ctx.params.get("topic", "")) if ctx.params["mode"] != "pdf" else []
        ctx.raw = core.generate_for_statements(ctx.cfg, ctx.llm, ctx.statements, ctx.prompt_chunks, [s_ for s_, _ in ctx.avoid], subs)
        ctx.writer_provider = ctx.llm.last_provider
        ctx.say(f"{len(ctx.raw)} candidate questions written." + (f" Spread over sub-topics: {', '.join(subs[:6])}{'…' if len(subs) > 6 else ''}." if subs else "")
                + (f" Told to avoid the {len(ctx.avoid)} questions already made for the other levels." if ctx.avoid else ""))

class Deduplicator(Agent):
    name, role = "Deduplicator", "Removes near-duplicate stems and questions that cite an unknown objective"
    def run(self, ctx):
        ids = {s.id for s in ctx.statements}; unique, dropped = [], []
        for q in ctx.raw:
            if q.curriculum_statement_id not in ids: dropped.append((q.stem, "unknown statement id")); continue
            if any(core.near_duplicate(q, u) for u in unique): dropped.append((q.stem, "near-duplicate")); continue
            if len(q.options) != 4 or any(not o.text.strip() for o in q.options): dropped.append((q.stem, "not exactly four options")); continue
            if variety.about_the_curriculum(q.stem): dropped.append((q.stem, "asks about the curriculum, not the subject")); continue
            if ctx.params["mode"] != "pdf" and variety.beyond_level(ctx.cfg.subject, ctx.cfg.key_stage, q.stem + " " + (q.options[0].text if q.options else "")):
                dropped.append((q.stem, f"content beyond {ctx.cfg.year_group}")); continue
            if any(core.same_stem(q.stem, a) for a, _ in ctx.avoid): dropped.append((q.stem, "same as a question in another level")); continue
            unique.append(q)
        reps = set(variety.find_repeats([(q.stem, q.options[0].text if q.options else "") for q in unique], ctx.avoid, ctx.db))
        if reps:
            dropped += [(q.stem, "asks the same thing as another question (other words)") for i, q in enumerate(unique) if i in reps]
            unique = [q for i, q in enumerate(unique) if i not in reps]
        ctx.unique, ctx.dropped = unique, dropped
        why = {}
        for _, r in dropped: why[r] = why.get(r, 0) + 1
        ctx.say(f"{len(unique)} kept, {len(dropped)} dropped" + (" (" + "; ".join(f"{n} {r}" for r, n in why.items()) + ")." if why else "."))

class MathsVerifier(Agent):
    name, role = "Maths verifier", "Recomputes every answer with exact fractions in Python; does not trust the model"
    def run(self, ctx):
        ctx.analysed = [(q, *core.analyse(q)) for q in ctx.unique]
        ctx.survivors = [(q, ch, v) for q, ch, v in ctx.analysed if not any(c.level == "fail" for c in ch)]
        ctx.review_ids = vf.assign_review_ids([q for q, _, _ in ctx.survivors])
        bad = len(ctx.analysed) - len(ctx.survivors)
        ctx.say(f"{len(ctx.survivors)} passed the exact check, {bad} rejected (wrong key, duplicate answers, invalid working or formatting).")


# ------------------------------------------------------------------ 12-13: independent review
def _survivor_ids(ctx: Ctx) -> dict:
    if not ctx.review_ids: ctx.review_ids = vf.assign_review_ids([q for q, _, _ in ctx.survivors])
    return {ctx.review_ids[id(q)]: q for q, _, _ in ctx.survivors}

def _outcome_note(outcomes: dict) -> str:
    c = vf.summarise(outcomes); bad = {k: v for k, v in c.items() if k != vf.OK}
    return f"{c.get(vf.OK, 0)} of {len(outcomes)} complete" + (f"; not usable: {', '.join(f'{v} {k}' for k, v in bad.items())} (those need a person)" if bad else "")

class BlindSolver(Agent):
    name, role, uses_llm = "Blind solver", "A second model answers each stem without seeing the options or the key", True
    def skip(self, ctx): return None if ctx.survivors else "no surviving questions"
    def run(self, ctx):
        ids = _survivor_ids(ctx); checker = _Avoiding(ctx.llm, (ctx.writer_provider,))
        calc = {i: q for i, q in ids.items() if core.is_calculation(q)}
        words = {i: q for i, q in ids.items() if i not in calc}
        ctx.blind = {}
        if calc:                                   # maths: work the answer out with no options shown; code compares the exact value
            ctx.blind.update(core.blind_solve(checker, [(i, q.stem) for i, q in calc.items()]))
        if words:                                  # word-based: choose from the options in a shuffled order, never seeing the key
            items = []
            for i, q in words.items():
                opts = [o.text for o in q.options]; random.Random(i).shuffle(opts); items.append((i, q.stem, opts))
            ctx.blind.update(core.blind_choose(checker, items))
        ctx.say(f"Blind solve: {_outcome_note(ctx.blind)}" + (f" ({len(calc)} worked out, {len(words)} chosen from shuffled options)" if calc and words else "") + ".")

class Reviewer(Agent):
    name, role, uses_llm = "Reviewer", "Structured judge: ambiguity, objective match, year fit, explanation quality", True
    def skip(self, ctx): return None if ctx.survivors else "no surviving questions"
    def run(self, ctx):
        st_by_id = {s.id: s for s in ctx.statements}; ids = _survivor_ids(ctx)
        ctx.verdicts = core.judge(_Avoiding(ctx.llm, (ctx.writer_provider,)), ctx.cfg, [{"id": i, "stem": q.stem, "options": [o.text for o in q.options], "key": "options[0]",
                                                      "explanation": q.explanation, "statement": st_by_id[q.curriculum_statement_id].text} for i, q in ids.items()])
        ctx.say(f"Review: {_outcome_note(ctx.verdicts)}.")


# ------------------------------------------------------------------ 14-15: release
def _cosine_fn(ctx: Ctx):
    """Semantic similarity for grounding, using the SAME local embedder as RAG (stored vectors, no tokens). None with the hashing fallback:
    it only matches shared words, which the lexical score already does."""
    try:
        if not rag.get_embedder().semantic: return None
    except Exception:
        return None
    def cos(query, chunks):
        mat, _ = rag.embed_cached(ctx.db, [c.text for c in chunks]); qv, _ = rag.embed_cached(ctx.db, [query]); return list(mat @ qv[0])
    return cos

class QualityGatekeeper(Agent):
    name, role = "Quality gatekeeper", "Originality, formatting and release decision: rejected, needs_human_review or machine_verified"
    def run(self, ctx):
        cfg = ctx.cfg; st_by_id = {s.id: s for s in ctx.statements}
        chunks_by_id = {c.chunk_id: c for c in ctx.chunks}; records_by_id = {r.source_id: r for r in ctx.records}
        doc_mode = ctx.params["mode"] == "pdf"
        pool = [c for c in ctx.chunks if c.source_id in records_by_id and records_by_id[c.source_id].role != "excluded"]
        cosine = _cosine_fn(ctx) if pool else None
        finals, rejected = [], []
        seen = {q["question_id"] for q in ctx.reused}                 # never add a question the Library matcher already put in this set
        seen_fp = {question_fp(q["stem"], q["options"]) for q in ctx.reused}
        for idx, (q, ch, _) in enumerate(ctx.analysed):
            rid = ctx.review_ids.get(id(q))
            # a survivor with no outcome at all (the step was skipped or crashed) gets NOT_RUN, which blocks AI-verified
            fq = core.finalise(cfg, q, ch, st_by_id[q.curriculum_statement_id], chunks_by_id, records_by_id, idx,
                               ctx.blind.get(rid) if rid else None, ctx.verdicts.get(rid) if rid else None,
                               core.originality_overlap(q.stem, ctx.chunks), grounding=gr.assess(q, pool, records_by_id, doc_mode, cosine))
            fq.verification = pol.stamp(fq.verification, ctx.params["mode"], ctx.writer_provider)   # what the policy needs later (mode, who wrote it)
            fp = question_fp(fq.stem, fq.options)
            if fq.question_id in seen or fp in seen_fp: ctx.dropped.append((q.stem, "duplicate of a question already in this set")); continue
            seen.add(fq.question_id); seen_fp.add(fp)
            (rejected if fq.decision == "rejected" else finals).append(fq)
        ctx.finals, ctx.rejected = (finals[: cfg.n_questions] if ctx.need != 0 else []), rejected
        llm = ctx.llm; total = len(ctx.finals) + len(ctx.reused); mv = sum(f.decision == "machine_verified" for f in ctx.finals) + sum(q["decision"] == "machine_verified" for q in ctx.reused)
        ctx.manifest = {"pipeline_version": core.PIPELINE_VERSION, "config": cfg.model_dump(), "run_at": datetime.now(timezone.utc).isoformat(),
            "llm_providers": llm.model, "llm_model": llm.model, "llm_search_model": getattr(llm, "search_model", ""), "llm_calls": llm.calls,
            "llm_cache_hits": llm.cache_hits, "llm_tokens_used": llm.tokens_used, "llm_warnings": llm.warnings + list(getattr(llm, "failover_notes", [])),
            "prompt_hashes": llm.prompt_hashes, "statements": [s.model_dump() for s in ctx.statements], "sources": [r.model_dump() for r in ctx.records],
            "counts": {"generated": len(ctx.raw), "reused_from_library": len(ctx.reused), "near_duplicates_or_invalid": len(ctx.dropped), "rejected": len(rejected), "kept": total,
                       "machine_verified": mv, "verification_blocked": sum(bool(f.verification_blockers) for f in ctx.finals)},
            "verification_steps": {"blind_solve": vf.summarise(ctx.blind), "judge": vf.summarise(ctx.verdicts),
                                   "grounding": {k: sum(1 for f in ctx.finals if f.verification.get("grounding", {}).get("status") == k) for k in ("supported", "weak", "none")}},
            "report_excerpt": ((ctx.research or {}).get("text") or "")[:1500]}
        c = ctx.manifest["counts"]
        g = ctx.manifest["verification_steps"]["grounding"]
        ctx.say(f"Evidence: {g['supported']} question(s) supported by a source passage, {g['weak']} only loosely related, {g['none']} with no supporting passage.")
        ctx.say(f"{c['kept']} kept ({c['machine_verified']} machine-verified, the rest are marked unverified), {c['rejected']} rejected. Questions that pass the checks are ready to use; any wrong answer can be reported.")

def _ground_by_quote(ctx: Ctx, f, quote: str):
    """A sentence the reviewer copied from a source, CHECKED BY CODE to exist there and to be about this question, counts as evidence.
    The model only points at the sentence; code decides whether it is real. Clears 'insufficient evidence', nothing else."""
    if not (any(b.startswith("insufficient_evidence") for b in f.verification_blockers)
            or any(x.name == "grounding" and x.level == "warn" for x in f.checks)): return
    key_text = f.options[f.key]
    c = gr.quote_support(quote, f.stem, key_text, ctx.chunks)
    if c is None: return
    rec = {r.source_id: r for r in ctx.records}.get(c.source_id)
    f.verification_blockers = [b for b in f.verification_blockers if not b.startswith("insufficient_evidence")]
    f.checks = [x for x in f.checks if not (x.name == "grounding" and x.level == "warn")]
    where = (getattr(rec, "title", "") or c.source_id) + (f", {gr.page_label(c)}" if c.page_start else "")
    f.checks.append(core.Check(name="grounding", level="pass", msg=f"Supported by a sentence the second reviewer quoted from {where}; code confirmed it is in the source."))
    f.evidence = [{"chunk_id": c.chunk_id, "source_id": c.source_id, "doc_ref": getattr(rec, "title", "") or getattr(rec, "resolved_url", ""), "url": getattr(rec, "resolved_url", ""),
                   "page_start": c.page_start, "page_end": c.page_end, "tier": getattr(rec, "tier", 3), "role": getattr(rec, "role", ""), "licence_hint": getattr(rec, "licence_hint", ""),
                   "snapshot_sha256": getattr(rec, "sha256", ""), "retrieved_at": getattr(rec, "retrieved_at", ""), "linked_by": "reviewer quote (checked by code)",
                   "relevance": None, "supports": True, "excerpt": quote[:400]}] + [e for e in (f.evidence or []) if e.get("chunk_id") != c.chunk_id][:2]
    g = f.verification.get("grounding") or {}; g["status"] = "supported"; g["by"] = "reviewer quote"; f.verification["grounding"] = g
    core.refresh_reasons(f)

class SecondReviewer(Agent):
    name, role, uses_llm = "Second reviewer", "A different model re-reads what still needs a person: pass, doubtful or fail, with a reason (it filters; only you approve)", True
    def skip(self, ctx):
        todo = [f for f in ctx.finals if f.decision == "needs_human_review"]
        return None if todo else "nothing left that needs a person (or no new questions)"
    def run(self, ctx):
        todo = [f for f in ctx.finals if f.decision == "needs_human_review"]; doc_mode = ctx.params["mode"] == "pdf"
        done = 0
        for b in range(0, len(todo), 8):
            batch = todo[b:b + 8]
            items = [{"id": f"s{i}", "stem": f.stem, "options": [f.options[l] for l in "ABCD" if l == f.key] + [f.options[l] for l in "ABCD" if l != f.key], "explanation": f.explanation,
                      "objective": f.curriculum_statement_text, "year": f.year_group} for i, f in enumerate(batch)]
            by_cid = {c.chunk_id: c for c in ctx.chunks}; srcs, seen_c = [], set()
            for c in [by_cid.get(e.get("chunk_id")) for f in batch for e in (f.evidence or [])] + list(ctx.prompt_chunks or ctx.chunks[:6]):
                if c is not None and c.chunk_id not in seen_c and len(srcs) < 10: seen_c.add(c.chunk_id); srcs.append(c)
            try:
                out = ctx.llm.structured(rv.build_prompt(items, srcs, doc_mode), rv.OpinionBatch, system=rv.SYSTEM, temperature=0.0, avoid=(ctx.writer_provider,))
            except (core.QuotaExhausted, core.LLMOutputError, core.LLMRequestTooLarge) as e:
                for f in todo[b:]:
                    f.checks.append(core.Check(name="second_reviewer", level="warn", msg=f"Second review did not run ({type(e).__name__}).")); core.refresh_reasons(f)
                ctx.say(f"Second review stopped ({str(e)[:140]}). The remaining questions are waiting for you."); break
            by_id: dict = {}
            for o in out.opinions: by_id.setdefault(o.id, []).append(o)
            prov = ctx.llm.last_provider
            for i, f in enumerate(batch):
                ops = by_id.get(f"s{i}") or []
                if len({o.label for o in ops}) != 1:              # none, or contradictory labels for one question: record it, never guess
                    why = "The second reviewer returned no opinion for this question." if not ops else "The second reviewer gave contradictory opinions."
                    ctx.second[f.question_id] = {"label": "doubtful", "reason": why, "quote": "", "by": prov}
                    f.checks.append(core.Check(name="second_reviewer", level="warn", msg=why)); core.refresh_reasons(f); continue
                o = ops[0]
                label, reason, quote = o.label, o.reason.strip(), o.quote.strip()
                if doc_mode and label == "pass" and not rv.quote_in_sources(quote, ctx.chunks):
                    label, reason = "doubtful", (reason + " " if reason else "") + "The reviewer could not quote a sentence from your document that proves the answer."
                if label == "fail" and rv.fail_is_only_about_sources(reason):                # "no source confirms X" is not "the key is wrong"
                    label, reason = "doubtful", reason + " (No source sentence was found; that alone does not make the answer wrong.)"
                if quote and not rv.quote_in_sources(quote, ctx.chunks): quote = ""          # never keep a quote that is not really in the sources
                ctx.second[f.question_id] = {"label": label, "reason": reason[:300], "quote": quote[:400], "page": gr.page_of_quote(quote, ctx.chunks) if quote else "", "by": prov}; done += 1
                if label == "pass" and quote: _ground_by_quote(ctx, f, quote)
                if label == "fail":
                    f.checks.append(core.Check(name="second_reviewer", level="fail", msg=reason[:300] or "The second reviewer judged the key to be wrong.")); f.decision = "rejected"; core.refresh_reasons(f)
        ctx.finals, moved = [f for f in ctx.finals if f.decision != "rejected"], [f for f in ctx.finals if f.decision == "rejected"]
        ctx.rejected += moved
        cnt = {k: sum(1 for v in ctx.second.values() if v["label"] == k) for k in ("pass", "doubtful", "fail")}
        ctx.say(f"{done} questions reviewed by a second model ({cnt['pass']} pass, {cnt['doubtful']} doubtful, {cnt['fail']} fail and rejected). You still approve each one.")

class Librarian(Agent):
    name, role = "Librarian", "Stores the questions, fingerprints and audit trail in the database and writes the export files"
    def run(self, ctx):
        new = []
        for f in ctx.finals + ctx.rejected:
            d = f.model_dump()
            if f.question_id in ctx.second: d["second_opinion"] = ctx.second[f.question_id]
            new.append(d)
        finals = [q for q in ctx.reused] + [d for d in new if d["decision"] != "rejected"]; rejected = [d for d in new if d["decision"] == "rejected"]
        counts = dict(ctx.manifest.get("counts", {})); counts["kept"] = len(finals); counts["rejected"] = len(rejected)
        counts["machine_verified"] = sum(q["decision"] == "machine_verified" for q in finals); ctx.manifest["counts"] = counts
        out = core.OUT; out.mkdir(parents=True, exist_ok=True)
        clean = lambda q: {k: v for k, v in q.items() if not k.startswith("_")}
        (out / "questions.json").write_text(json.dumps([clean(q) for q in finals], indent=2, ensure_ascii=False), encoding="utf-8")
        (out / "rejected.json").write_text(json.dumps([clean(q) for q in rejected] + [{"stem": s, "reason": r} for s, r in ctx.dropped], indent=2, ensure_ascii=False), encoding="utf-8")
        (out / "manifest.json").write_text(json.dumps(ctx.manifest, indent=2, ensure_ascii=False, default=str), encoding="utf-8")
        with open(out / "review_queue.csv", "w", newline="", encoding="utf-8-sig") as fh:
            w = csv.writer(fh); w.writerow(["question_id", "decision", "second_reviewer", "stem", "A", "B", "C", "D", "key", "statement", "flags"])
            for q in finals:
                flags = "; ".join(f"{c['name']}: {c['msg']}" for c in q["checks"] if c["level"] != "pass")
                w.writerow([q["question_id"], q["decision"], (q.get("second_opinion") or {}).get("label", ""), q["stem"], *[q["options"][l] for l in "ABCD"], q["key"], q["curriculum_statement_id"], flags])
        dups = ctx.db.store_questions(ctx.job_id, finals + rejected)
        # the job is marked done by run_job AFTER this step's own agent_runs row is closed (otherwise a client could see "done" while the Librarian is still "running")
        ctx.done_fields = dict(stage="Done", counts=json.dumps(counts), manifest=json.dumps(ctx.manifest, default=str, ensure_ascii=False),
                               n_have=len(finals), llm_calls=ctx.llm.calls, tokens=ctx.llm.tokens_used, provider=ctx.llm.last_provider,
                               finished_at=datetime.now(timezone.utc).isoformat(timespec="seconds"))
        ctx.say(f"Stored {len(finals)} questions ({len(ctx.reused)} reused, {len(finals) - len(ctx.reused)} new, {len(rejected)} rejected)" + (f"; {dups} were already in the library from another job" if dups else "")
                + ". Asking for the same thing again costs 0 tokens.")


PIPELINE = [Router(), CurriculumMapper(), LibraryMatcher(), PdfReader(), EvidenceBuilder(), CurriculumVerifier(), Researcher(), SourceFetcher(), EvidenceRanker(),
            QuestionWriter(), Deduplicator(), MathsVerifier(), BlindSolver(), Reviewer(), QualityGatekeeper(), SecondReviewer(), Librarian()]
ONLY_WHEN_GENERATING = {"PDF reader", "Evidence builder", "Curriculum verifier", "Researcher", "Source fetcher", "Evidence ranker", "Question writer", "Deduplicator",
                        "Maths verifier", "Blind solver", "Reviewer"}
# The product has FOUR agents. Each one owns a few small steps; a step is a single-purpose unit that leaves its own row in `agent_runs` (the audit trail).
# Steps stay small on purpose: most are plain code (zero tokens), and a step can be skipped (for example when the library already has the answer) without touching the rest.
TEAMS = [
    {"id": "reader", "number": 1, "name": "Reader", "role": "Reads your file or request, fingerprints it, and stores its text and evidence chunks in the database.",
     "steps": ["Router", "PDF reader", "Evidence builder"]},
    {"id": "scout", "number": 4, "name": "Curriculum scout", "role": "For UK curriculum and field requests: finds the official objectives and the sources, and stores the research so it is never repeated.",
     "steps": ["Curriculum mapper", "Curriculum verifier", "Researcher", "Source fetcher"]},
    {"id": "writer", "number": 2, "name": "Writer", "role": "Searches the evidence (RAG) and writes the questions with answers in small batches, then drops duplicates.",
     "steps": ["Evidence ranker", "Question writer", "Deduplicator"]},
    {"id": "verifier", "number": 3, "name": "Verifier", "role": "Serves repeats straight from the database. Otherwise checks every new question (exact maths, a different model, a quoted proof) and stores the result.",
     "steps": ["Library matcher", "Maths verifier", "Blind solver", "Reviewer", "Quality gatekeeper", "Second reviewer", "Librarian"]},
]
_TEAM_OF = {step: t["id"] for t in TEAMS for step in t["steps"]}
assert set(_TEAM_OF) == {a.name for a in PIPELINE}, "every step must belong to exactly one of the four agents"
AGENT_INFO = [{"name": a.name, "role": a.role, "uses_llm": a.uses_llm, "team": _TEAM_OF[a.name]} for a in PIPELINE]


def run_job(ctx: Ctx):
    run_id = None
    try:
        ctx.llm = ctx.make_llm()
        for seq, agent in enumerate(PIPELINE):
            ctx.agent = agent.name
            why = "the library already holds enough matching questions" if (ctx.need == 0 and agent.name in ONLY_WHEN_GENERATING) else agent.skip(ctx)
            run_id = ctx.db.start_agent(ctx.job_id, seq, agent.name, agent.role, agent.uses_llm)
            if why:
                ctx.db.finish_agent(run_id, "skipped", detail=why); run_id = None; continue
            before, prov0 = ctx.llm.snapshot(), ctx.llm.last_provider
            try:
                agent.run(ctx)
            except Exception as e:
                after = ctx.llm.snapshot()
                ctx.db.finish_agent(run_id, "failed", provider=ctx.llm.last_provider, calls=after["calls"] - before["calls"], tokens=after["tokens"] - before["tokens"], detail=f"{type(e).__name__}: {e}")
                run_id = None; raise
            after = ctx.llm.snapshot(); used = after["calls"] > before["calls"]
            ctx.db.finish_agent(run_id, "done", provider=ctx.llm.last_provider if used else "", calls=after["calls"] - before["calls"],
                                tokens=after["tokens"] - before["tokens"], cache_hits=after["cache_hits"] - before["cache_hits"]); run_id = None
        if ctx.done_fields: ctx.db.set_status(ctx.job_id, "done", **ctx.done_fields)
        else: ctx.db.set_status(ctx.job_id, "error", stage="Stopped", error="The pipeline ended without storing its results.")
    except core.ProvidersUnavailable as e:
        ctx.db.set_status(ctx.job_id, "error", stage="Stopped", error=str(e))
    except core.QuotaExhausted as e:
        ctx.db.set_status(ctx.job_id, "error", stage="Stopped", error=f"Rate limit or budget reached. {e}")
    except core.LLMRequestTooLarge as e:
        ctx.db.set_status(ctx.job_id, "error", stage="Stopped", error=f"The request was too large for the model's free-tier limit. {e}")
    except (ValueError, EnvironmentError, RuntimeError, core.LLMOutputError) as e:
        ctx.db.set_status(ctx.job_id, "error", stage="Stopped", error=str(e))
    except Exception as e:                                  # unexpected: record, never crash the worker
        ctx.db.set_status(ctx.job_id, "error", stage="Stopped", error=f"Unexpected error: {type(e).__name__}: {e}")
