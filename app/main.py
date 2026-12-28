from __future__ import annotations
import os, io, re, csv, json, queue, hashlib, threading, uuid
from pathlib import Path
from typing import Optional
from fastapi import FastAPI, UploadFile, File, Form, HTTPException, Query
from fastapi.responses import FileResponse, JSONResponse, Response
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel

if not os.getenv("UKMCQ_TESTING"):                 # tests must never read your real keys from .env
    try:
        from dotenv import load_dotenv; load_dotenv()
    except Exception:
        pass

from . import core
from .db import DB
from .agents import Ctx, run_job, pdf_text, AGENT_INFO, TEAMS
from .chat import parse_request
from . import curriculum as cur
from . import books as bk
from . import policy as pol, paper
from . import evaluation as ev
from .providers import PoolLLM, PROVIDERS, configured_names, model_for

ROOT = Path(__file__).resolve().parent.parent
DATA = Path(os.getenv("DATA_DIR", ROOT / "data")); (DATA / "uploads").mkdir(parents=True, exist_ok=True)
MAX_UPLOAD = 25 * 1024 * 1024
db = DB(DATA / "library.sqlite3")

def _seed():
    legacy = [{"id": s.id, "subject": "Mathematics", "key_stage": s.key_stage, "year_bands": s.year_bands, "strand": s.strand, "tags": cur.LEGACY_TAGS.get(s.id, [s.strand.lower()]), "text": s.text}
              for s in core.SEED_STATEMENTS]
    db.seed_curriculum(legacy + cur.STATEMENTS)
_seed()

class LLMFactory:
    """Builds the provider pool per job. Order comes from LLM_PROVIDERS (default groq,huggingface); only providers with a key are used."""
    def __init__(self):
        self.names = configured_names()
        self.max_calls = int(os.getenv("MAX_API_CALLS", "25"))
    @property
    def provider(self): return self.names[0]
    @property
    def model(self): return model_for(self.names[0])
    def key_configured(self) -> bool:
        return any(PROVIDERS[n].key() for n in self.names)
    def missing_hint(self) -> str:
        return "No LLM key is set. Add GROQ_API_KEY (console.groq.com) and/or GEMINI_API_KEY (aistudio.google.com), MISTRAL_API_KEY (console.mistral.ai), NVIDIA_API_KEY (build.nvidia.com) or HF_TOKEN to the .env file next to run.py, then restart the app."
    def __call__(self):
        return PoolLLM(self.names, DATA / "cache", db, max_calls=self.max_calls)

factory = LLMFactory()
jobs_q: "queue.Queue[int]" = queue.Queue()

_book_lock = threading.Lock(); _book_waiting: set[int] = set()
def enqueue_book(book_id: int) -> bool:
    """Puts a book on the queue once. Returns False if it is already waiting or running."""
    with _book_lock:
        if book_id in _book_waiting: return False
        _book_waiting.add(book_id)
    db.set_book(book_id, "queued", note=""); jobs_q.put(f"book:{book_id}"); return True

BOOK_SECTIONS_PER_TURN = int(os.getenv("BOOK_SECTIONS_PER_TURN", "3"))
def _worker():
    while True:
        item = jobs_q.get()
        try:
            if isinstance(item, str) and item.startswith("book:"):
                bid = int(item[5:])
                with _book_lock: _book_waiting.discard(bid)
                if not db.get_book(bid): continue
                try:
                    bk.run_book(db, bid, factory, DATA, provider_name=factory.provider, limit=BOOK_SECTIONS_PER_TURN)
                except Exception as e:                                   # never let a book kill the worker; the book stays resumable
                    db.set_book(bid, "paused", note=f"Stopped by an unexpected error ({type(e).__name__}: {e}). Press Resume to continue.")
                if (db.get_book(bid) or {}).get("status") == "queued": enqueue_book(bid)      # next turn goes behind any single requests that arrived meanwhile
                continue
            job_id = item
            j = db.get_job(job_id)
            if not j or j["status"] != "queued": continue
            db.set_status(job_id, "running", stage="Starting")
            run_job(Ctx(job_id=job_id, params=json.loads(j["params"]), db=db, make_llm=factory, data_dir=DATA))
        finally:
            jobs_q.task_done()

def _providers_available() -> bool:
    return factory.key_configured() and any(PROVIDERS[n].key() and not db.provider_info(n)["blocked_until"] for n in factory.names)

def _book_watcher():
    """Every minute: a book that paused because of free-tier limits is put back on the queue as soon as a provider is available again."""
    import time
    if os.getenv("BOOK_WATCHER", "on").lower() == "off": return      # tests drive books themselves; the watcher would race them
    while True:
        time.sleep(float(os.getenv("BOOK_WATCH_SECONDS", "60")))
        try:
            if _providers_available():
                for b in db.q("SELECT id FROM books WHERE status='paused' AND (note LIKE 'Paused: every%' OR note LIKE 'Paused: no model provider%' OR note LIKE 'Paused: % reached its free daily limit%' OR note LIKE 'Paused: no model provider could do%')"): enqueue_book(b["id"])
        except Exception: pass

def start_worker():
    for j in db.q("SELECT id FROM jobs WHERE status='running' AND book_id IS NULL"): db.set_status(j["id"], "error", stage="Stopped", error="The server restarted while this job was running. Submit it again.")
    for j in db.q("SELECT id FROM jobs WHERE status='queued' AND book_id IS NULL ORDER BY id"): jobs_q.put(j["id"])
    for b in db.q("SELECT id,status FROM books WHERE status IN ('running','queued')"):         # a crash or restart: continue every unfinished book from its first pending section
        db.reset_book_work(b["id"], include_failed=False); enqueue_book(b["id"])
    threading.Thread(target=_worker, daemon=True, name="job-worker").start()      # ONE worker: serialises Groq calls and respects free-tier limits
    threading.Thread(target=_book_watcher, daemon=True, name="book-watcher").start()

app = FastAPI(title="UK MCQ Studio")
@app.on_event("startup")
def _startup(): start_worker()

FIELDS = ["Computer Science", "Data Science and AI", "Engineering", "Business and Management", "Economics", "Law", "Medicine and Health", "Biology", "Chemistry", "Physics",
          "Psychology", "History", "Literature", "Languages", "Other"]
LEVELS = ["Beginner", "Intermediate", "Advanced", "Undergraduate", "Postgraduate", "Professional certification"]
YEAR_KS = cur.YEAR_KS

@app.get("/api/catalog")
def catalog():
    return {"subjects_uk": list(cur.SUBJECTS), "subject_stages": cur.SUBJECTS, "years": cur.STAGES, "purposes": cur.PURPOSES, "fields": FIELDS, "levels": LEVELS,
            "board": "National Curriculum for England (Department for Education)", "difficulties": ["Easy", "Medium", "Hard", "All"], "verified": db.catalog_verified(),
            "topics": {f"{s}|{k}": v for (s, k), v in cur.TOPICS.items()},
            "limits": {"min_questions": 3, "max_questions": 15, "max_upload_mb": MAX_UPLOAD // (1024 * 1024)}}

@app.get("/api/health")
def health():
    provs = [{"name": n, "label": PROVIDERS[n].label, "model": model_for(n), "key_configured": bool(PROVIDERS[n].key()), "web_search": PROVIDERS[n].supports_search, **db.provider_info(n)} for n in factory.names]
    usable = [p for p in provs if p["key_configured"] and not p["blocked_until"]]
    paused = [p for p in provs if p["key_configured"] and p["blocked_until"]]
    independent = {"ok": len(usable) >= 2, "usable": [p["label"] for p in usable], "paused": [p["label"] for p in paused],
                   "back_at": min((p["blocked_until"] for p in paused), default=None)}   # questions need a checker from a DIFFERENT provider than the writer
    return {"provider": factory.provider, "model": factory.model, "key_configured": factory.key_configured(), "providers": provs, "queue": jobs_q.qsize(),
            "max_api_calls_per_job": factory.max_calls, "embed_model": os.getenv("EMBED_MODEL", "auto"), "independent_check": independent}

@app.post("/api/providers/{name}/unblock")
def unblock(name: str):
    if name not in PROVIDERS: raise HTTPException(404, "Unknown provider.")
    db.unblock_provider(name); return {"ok": True}

class ParseBody(BaseModel):
    text: str = ""
    has_file: bool = False

@app.post("/api/parse")
def parse(body: ParseBody):
    """Chat box: plain English in, form fields out. Rules only, no model call, zero tokens."""
    return parse_request(body.text, body.has_file)

class BulkBody(BaseModel):
    status: str = "approved"
    labels: list[str] = ["pass"]

@app.post("/api/jobs/{job_id}/bulk-review")
def bulk_review(job_id: int, body: BulkBody):
    """A person clicked 'Approve all the second reviewer passed'. Only pending, non-rejected questions are touched."""
    if not db.get_job(job_id): raise HTTPException(404, "Job not found.")
    if body.status not in ("approved", "rejected"): raise HTTPException(400, "status must be approved or rejected.")
    if any(l not in ("pass", "doubtful", "machine") for l in body.labels): raise HTTPException(400, "labels must be pass, doubtful or machine.")
    return {"changed": db.bulk_review(job_id, body.status, set(body.labels))}

@app.get("/api/policy")
def policy():
    """The verification policy as data, so the How-it-works page always shows the rules the code actually applies."""
    return pol.describe()

# ---------------- benchmark: a person labels questions BLIND; the app measures how trustworthy the AI checks are (no tokens)
class LabelBody(BaseModel):
    fp: str
    label: str
    reason: str = ""

class RunBody(BaseModel):
    note: str = ""

@app.get("/api/benchmark/next")
def benchmark_next(skip: str = ""):
    """The next question to label, chosen balanced across AI results and subjects. The AI result is NOT included (blind labelling).
    `skip`: comma-separated fingerprints the person passed over in this session."""
    return ev.next_to_label(db, {x for x in skip.split(",") if x}) or {"done": True, "labelled": len(ev.labels(db))}

@app.post("/api/benchmark/label")
def benchmark_label(body: LabelBody):
    try: ev.set_label(db, body.fp, body.label, body.reason)
    except ValueError as e: raise HTTPException(400, str(e))
    return {"ok": True, "labelled": len(ev.labels(db))}

@app.get("/api/benchmark")
def benchmark_report():
    return ev.evaluate(db)

@app.get("/api/benchmark/report.md")
def benchmark_markdown():
    return Response(ev.report_markdown(ev.evaluate(db), ev.history(db)), media_type="text/markdown",
                    headers={"Content-Disposition": 'attachment; filename="benchmark.md"'})

@app.post("/api/benchmark/runs")
def benchmark_save(body: RunBody):
    res = ev.evaluate(db)
    if not res["labelled"]: raise HTTPException(400, "Label some questions first.")
    return {"id": ev.record_run(db, res, body.note)}

@app.get("/api/benchmark/runs")
def benchmark_runs():
    return ev.history(db)

@app.get("/api/agents")
def agents(): return AGENT_INFO

@app.get("/api/teams")
def teams(): return TEAMS

@app.get("/api/stats")
def stats(): return db.stats()

def _clean(s: Optional[str], n: int) -> str: return " ".join((s or "").split())[:n]

@app.post("/api/jobs")
async def create_job(mode: str = Form(...), subject: str = Form(""), year_group: str = Form(""), topic: str = Form(""), difficulty: str = Form("Medium"),
                     n_questions: int = Form(8), purpose: str = Form(""), book: str = Form(""), objective: str = Form(""), pages: str = Form(""),
                     force: bool = Form(False), file: Optional[UploadFile] = File(None)):
    if mode not in ("pdf", "field", "uk"): raise HTTPException(400, "mode must be pdf, field or uk.")
    if difficulty not in ("Easy", "Medium", "Hard", "All"): raise HTTPException(400, "difficulty must be Easy, Medium, Hard or All.")
    n_questions = max(3, min(15, int(n_questions)))
    p = {"mode": mode, "subject": _clean(subject, 80), "year_group": _clean(year_group, 60), "topic": _clean(topic, 120), "difficulty": difficulty, "n_questions": n_questions,
         "purpose": _clean(purpose, 40), "book": _clean(book, 120), "objective": _clean(objective, 300), "pages": _clean(pages, 40), "file_sha": "", "file_name": ""}
    if not p["subject"]: raise HTTPException(400, "Choose a subject or field.")
    if not p["year_group"]: raise HTTPException(400, "Choose a year group or level.")
    if mode == "uk":
        if p["year_group"] not in YEAR_KS: raise HTTPException(400, "Choose a valid year group.")
        if not p["topic"]: raise HTTPException(400, "Enter a topic.")
    if mode == "field" and not p["topic"]: raise HTTPException(400, "Enter a topic.")
    if mode == "pdf":
        if file is None: raise HTTPException(400, "Choose a PDF file to upload.")
        raw = await file.read(MAX_UPLOAD + 1)
        if len(raw) > MAX_UPLOAD: raise HTTPException(413, f"PDF is larger than {MAX_UPLOAD // (1024 * 1024)} MB.")
        if not raw.startswith(b"%PDF-"): raise HTTPException(400, "That file is not a PDF.")
        p["file_sha"] = hashlib.sha256(raw).hexdigest()
        p["file_name"] = Path(file.filename or "document.pdf").name[:120]
    levels = ["Easy", "Medium", "Hard"] if difficulty == "All" else [difficulty]
    gid = uuid.uuid4().hex[:12] if len(levels) > 1 else ""
    saved_pdf = False; made: list[dict] = []; first = None
    for lvl in levels:
        pl = {**p, "difficulty": lvl, **({"fresh": True} if force else {})}   # fresh: ignore the library for this set (not part of any reuse key)
        if not force:                                           # library lookup: zero tokens
            hit, how = db.find_reusable(pl)
            if hit:
                db.log_reuse(hit["id"], how)
                if gid: db.add_group(gid, hit["id"], lvl)
                made.append({"job_id": hit["id"], "difficulty": lvl, "reused": True, "match": how, "tokens_saved": int(hit["tokens"] or 0)}); continue
        if mode == "pdf" and not saved_pdf:
            path = DATA / "uploads" / f"{p['file_sha']}.pdf"
            if not path.exists(): path.write_bytes(raw)
            try:
                text, n_pages = pdf_text(db, path, p["file_sha"], p["pages"])
            except ValueError as e:
                raise HTTPException(400, str(e))
            except Exception:
                path.unlink(missing_ok=True); raise HTTPException(400, "This PDF could not be opened. It may be damaged or password-protected.")
            if len(text) < 400: raise HTTPException(400, "This PDF has almost no extractable text. It may be a scan or image-only file. Upload a text-based PDF (OCR is not built in).")
            db.add_file(p["file_sha"], p["file_name"], n_pages, len(text)); saved_pdf = True
        if not factory.key_configured():
            if made: break                                      # earlier levels came from the library; report what we have
            raise HTTPException(503, factory.missing_hint() + " The library still works without it.")
        title = (f"{p['file_name']}" + (f" · {p['topic']}" if p["topic"] else "")) if mode == "pdf" else f"{p['subject']} · {p['year_group']} · {p['topic']}"
        job_id = db.create_job(pl, title, factory.provider)
        if gid: db.add_group(gid, job_id, lvl)
        jobs_q.put(job_id); made.append({"job_id": job_id, "difficulty": lvl, "reused": False, "queued_ahead": max(0, jobs_q.qsize() - 1)})
    f = made[0]
    return {**f, "group": [m["job_id"] for m in made] if gid else []}

def _job_payload(job_id: int, with_questions=True):
    j = db.get_job(job_id)
    if not j: raise HTTPException(404, "Job not found.")
    params = json.loads(j["params"]); manifest = json.loads(j["manifest"] or "{}")
    out = {"id": j["id"], "title": j["title"], "mode": j["mode"], "status": j["status"], "stage": j["stage"], "error": j["error"], "params": params,
           "counts": json.loads(j["counts"] or "{}"), "n_have": j["n_have"], "tokens": j["tokens"], "llm_calls": j["llm_calls"], "provider": j["provider"],
           "created_at": j["created_at"], "finished_at": j["finished_at"], "events": db.events(job_id), "agent_runs": db.agent_runs(job_id),
           "llm_warnings": manifest.get("llm_warnings", []), "model": manifest.get("llm_model"), "levels": db.levels_of(job_id)}
    if with_questions and j["status"] == "done": out["questions"] = db.questions(job_id)
    return out

@app.get("/api/jobs")
def library(q: str = ""): return db.library(q)

@app.get("/api/jobs/{job_id}")
def get_job(job_id: int): return _job_payload(job_id)

@app.delete("/api/jobs/{job_id}")
def delete_job(job_id: int):
    if not db.get_job(job_id): raise HTTPException(404, "Job not found.")
    db.delete_job(job_id); return {"ok": True}

class Review(BaseModel):
    status: str
    note: str = ""

@app.post("/api/questions/{row_id}/review")
def review(row_id: int, body: Review):
    if body.status not in ("approved", "rejected", "pending"): raise HTTPException(400, "status must be approved, rejected or pending.")
    if not db.one("SELECT id FROM questions WHERE id=?", (row_id,)): raise HTTPException(404, "Question not found.")
    db.review(row_id, body.status, body.note); return {"ok": True, **db.question_trust(row_id)}

class Report(BaseModel):
    reason: str = ""

@app.post("/api/questions/{row_id}/report")
def report_question(row_id: int, body: Report):
    """'This answer is wrong.' The question leaves the ready list and is never reused from the library."""
    if not db.one("SELECT id FROM questions WHERE id=?", (row_id,)): raise HTTPException(404, "Question not found.")
    db.report(row_id, " ".join(body.reason.split())[:500] or "Reported as wrong."); return {"ok": True, **db.question_trust(row_id)}

@app.get("/api/questions/{row_id}/evidence")
def question_evidence(row_id: int):
    """The stored evidence of one question: document, page, relevance, whether it states the answer, and a verbatim excerpt."""
    if not db.one("SELECT id FROM questions WHERE id=?", (row_id,)): raise HTTPException(404, "Question not found.")
    return db.question_evidence(row_id)

def _evidence_cell(q) -> str:
    out = []
    for e in q.get("evidence") or []:
        where = e.get("doc_ref") or e.get("url") or e.get("chunk_id", "")
        if e.get("page_start"): where += f" p.{e['page_start']}" + (f"-{e['page_end']}" if e.get("page_end") and e["page_end"] != e["page_start"] else "")
        out.append(where + (" (supports answer)" if e.get("supports") else ""))
    return "; ".join(out)

@app.get("/api/jobs/{job_id}/export")
def export(job_id: int, format: str = Query("csv", pattern="^(csv|json)$"), approved_only: bool = False, ready_only: bool = False):
    if not db.get_job(job_id): raise HTTPException(404, "Job not found.")
    qs = [q for q in db.questions(job_id) if q["decision"] != "rejected" and q["review_status"] not in ("reported", "rejected") and (q["review_status"] == "approved" or not approved_only) and (q["trust"] in pol.READY or not ready_only)]
    if format == "json":
        return Response(json.dumps(qs, indent=2, ensure_ascii=False), media_type="application/json", headers={"Content-Disposition": f'attachment; filename="mcq_job{job_id}.json"'})
    buf = io.StringIO(); w = csv.writer(buf)
    w.writerow(["question_id", "decision", "review_status", "trust", "stem", "A", "B", "C", "D", "key", "explanation", "difficulty", "statement", "statement_verified", "flags", "reviewer_notes", "evidence"])
    def safe(v):                                                    # neutralise spreadsheet formula injection
        v = str(v); return "'" + v if v[:1] in ("=", "+", "-", "@") else v
    for q in qs:
        flags = "; ".join(f"{c['name']}: {c['msg']}" for c in q["checks"] if c["level"] != "pass")
        w.writerow([q["question_id"], q["decision"], q["review_status"], q["trust"], safe(q["stem"]), *[safe(q["options"][l]) for l in "ABCD"], q["key"], safe(q["explanation"]), q["difficulty"],
                    safe(q["curriculum_statement_text"]), q["curriculum_statement_verified"], safe(flags), safe(q["review_note"]), safe(_evidence_cell(q))])
    return Response("﻿" + buf.getvalue(), media_type="text/csv; charset=utf-8", headers={"Content-Disposition": f'attachment; filename="mcq_job{job_id}.csv"'})

# ------------------------------------------------------------------ a clean question paper (all levels together)
def _coverage(qs: list[dict]) -> list[str]:
    seen = []
    for q in qs:
        t = paper.plain(q.get("curriculum_statement_text") or "").rstrip(".")
        t = t if len(t) <= 70 else t[:67].rsplit(" ", 1)[0] + "…"
        if re.match(r"(questions grounded in|objective not|general|n/?a\b)", t, re.I): continue   # placeholder objectives say nothing about coverage
        if t and t not in seen: seen.append(t)
    return seen[:6]

def _nice_name(file_name: str) -> str:
    return re.sub(r"[_\-]+", " ", re.sub(r"\.pdf$", "", file_name or "", flags=re.I)).strip()

def _paper_response(p: dict, fmt: str, answers: bool, name: str):
    if fmt == "md":
        return Response(paper.markdown(p, answers), media_type="text/markdown; charset=utf-8",
                        headers={"Content-Disposition": f'attachment; filename="{name}.md"'})
    return p

@app.get("/api/jobs/{job_id}/paper")
def job_paper(job_id: int, include: str = Query("ready", pattern="^(ready|all)$"), format: str = Query("json", pattern="^(json|md)$"), answers: bool = True):
    """Every level made together with this set (Easy, Medium, Hard), as one numbered paper with answer lines."""
    j = db.get_job(job_id)
    if not j: raise HTTPException(404, "Job not found.")
    params = json.loads(j["params"])
    jobs = [r["id"] for r in db.levels_of(job_id)] or [job_id]
    qs = []
    for jid in jobs:
        lvl = (json.loads(db.get_job(jid)["params"]) or {}).get("difficulty")
        for q in db.questions(jid): q["level"] = lvl or q.get("difficulty"); qs.append(q)
    src = j["file_name"] or ""
    p = paper.build(qs, subject=params.get("subject", ""), year=params.get("year_group", ""), topic=params.get("topic") or _nice_name(src) or j["title"],
                    source=src, include=include, coverage=_coverage([q for q in qs if paper.keep(q, include)]))
    return _paper_response(p, format, answers, f"mcq_paper_job{job_id}")

@app.get("/api/books/{book_id}/paper")
def book_paper(book_id: int, include: str = Query("ready", pattern="^(ready|all)$"), format: str = Query("json", pattern="^(json|md)$"), answers: bool = True):
    b = db.get_book(book_id)
    if not b: raise HTTPException(404, "Book not found.")
    params = json.loads(b["params"]); qs = db.book_questions(book_id)
    p = paper.build(qs, subject=params.get("subject", ""), year=params.get("year_group", ""), topic=params.get("topic") or _nice_name(b["file_name"]),
                    source=b["file_name"], include=include, coverage=_coverage([q for q in qs if paper.keep(q, include)]))
    return _paper_response(p, format, answers, f"mcq_paper_book{book_id}")

# ------------------------------------------------------------------ book mode: long PDFs
@app.post("/api/pdf/inspect")
async def pdf_inspect(file: UploadFile = File(...)):
    """Stores the PDF by fingerprint and returns its sections, so a person can choose the whole book or some chapters. No model call."""
    raw = await file.read(MAX_UPLOAD + 1)
    if len(raw) > MAX_UPLOAD: raise HTTPException(413, f"PDF is larger than {MAX_UPLOAD // (1024 * 1024)} MB.")
    if not raw.startswith(b"%PDF-"): raise HTTPException(400, "That file is not a PDF.")
    sha = hashlib.sha256(raw).hexdigest(); path = DATA / "uploads" / f"{sha}.pdf"
    if not path.exists(): path.write_bytes(raw)
    try:
        info = bk.inspect_pdf(path)
    except Exception:
        path.unlink(missing_ok=True); raise HTTPException(400, "This PDF could not be opened. It may be damaged or password-protected.")
    secs = info["sections"]; readable = [s for s in secs if s["has_text"]]
    if not readable: raise HTTPException(400, "This PDF has almost no extractable text. It may be a scan or image-only file. Upload a text-based PDF (OCR is not built in).")
    name = Path(file.filename or "document.pdf").name[:120]
    db.add_file(sha, name, info["n_pages"], sum(info["chars"]))
    return {"file_sha": sha, "file_name": name, "n_pages": info["n_pages"], "is_book": info["n_pages"] >= bk.BOOK_MIN_PAGES, "sections": secs,
            "existing": [b["id"] for b in db.q("SELECT id FROM books WHERE file_sha=? ORDER BY id DESC", (sha,))]}

@app.post("/api/books")
def create_book(file_sha: str = Form(...), file_name: str = Form("document.pdf"), subject: str = Form(""), year_group: str = Form(""), topic: str = Form(""),
                difficulty: str = Form("All"), n_questions: int = Form(5), sections: str = Form("")):
    if difficulty not in ("Easy", "Medium", "Hard", "All"): raise HTTPException(400, "difficulty must be Easy, Medium, Hard or All.")
    if not _clean(subject, 80): raise HTTPException(400, "Choose a subject or field.")
    if not _clean(year_group, 60): raise HTTPException(400, "Choose a year group or level.")
    path = DATA / "uploads" / f"{file_sha}.pdf"
    if not file_sha.isalnum() or not path.exists(): raise HTTPException(400, "Upload the PDF first.")
    info = bk.inspect_pdf(path); plan = {s["idx"]: s for s in info["sections"] if s["has_text"]}
    try: chosen = sorted({int(x) for x in sections.replace(" ", "").split(",") if x != ""}) if sections.strip() else sorted(plan)
    except ValueError: raise HTTPException(400, "sections must be numbers separated by commas.")
    chosen = [i for i in chosen if i in plan]
    if not chosen: raise HTTPException(400, "None of the chosen sections has readable text.")
    n_questions = max(3, min(15, int(n_questions))); levels = ["Easy", "Medium", "Hard"] if difficulty == "All" else [difficulty]
    p = {"mode": "pdf", "subject": _clean(subject, 80), "year_group": _clean(year_group, 60), "topic": _clean(topic, 120), "difficulty": levels[0], "n_questions": n_questions,
         "purpose": "", "book": "", "objective": "", "pages": "", "file_sha": file_sha, "file_name": Path(file_name).name[:120]}
    key = bk.book_key(p, levels, chosen); old = db.book_by_key(key)
    if old:
        started = old["status"] not in ("done",) and enqueue_book(old["id"]) if factory.key_configured() else False
        return {"book_id": old["id"], "existing": True, "resumed": bool(started), **bk.estimate(len(chosen), len(levels))}
    if not factory.key_configured(): raise HTTPException(503, factory.missing_hint())
    bid = db.create_book(key, file_sha, p["file_name"], info["n_pages"], p, [plan[i] for i in chosen], levels)
    enqueue_book(bid)
    return {"book_id": bid, "existing": False, "resumed": False, **bk.estimate(len(chosen), len(levels))}

def _book_payload(book_id: int, with_sections: bool = True) -> dict:
    b = db.get_book(book_id)
    if not b: raise HTTPException(404, "Book not found.")
    out = {**{k: b[k] for k in ("id", "file_name", "n_pages", "status", "note", "created_at", "updated_at")}, "params": json.loads(b["params"]), "progress": db.book_progress(book_id)}
    if with_sections: out["sections"] = db.book_sections(book_id)
    return out

@app.get("/api/books")
def list_books(): return db.books()

@app.get("/api/books/{book_id}")
def get_book(book_id: int): return _book_payload(book_id)

@app.post("/api/books/{book_id}/resume")
def resume_book(book_id: int):
    b = db.get_book(book_id)
    if not b: raise HTTPException(404, "Book not found.")
    if not factory.key_configured(): raise HTTPException(503, factory.missing_hint())
    db.reset_book_work(book_id, include_failed=True); return {"queued": enqueue_book(book_id)}

@app.delete("/api/books/{book_id}")
def delete_book(book_id: int):
    if not db.get_book(book_id): raise HTTPException(404, "Book not found.")
    db.delete_book(book_id); return {"ok": True}

@app.get("/api/books/{book_id}/questions")
def book_questions(book_id: int, level: str = ""):
    if not db.get_book(book_id): raise HTTPException(404, "Book not found.")
    return db.book_questions(book_id, level)

@app.get("/api/books/{book_id}/export")
def book_export(book_id: int, format: str = Query("csv", pattern="^(csv|json)$"), level: str = "", ready_only: bool = False):
    if not db.get_book(book_id): raise HTTPException(404, "Book not found.")
    qs = [q for q in db.book_questions(book_id, level) if q["decision"] != "rejected" and q["review_status"] not in ("reported", "rejected") and (q["trust"] in pol.READY or not ready_only)]
    if format == "json":
        return Response(json.dumps(qs, indent=2, ensure_ascii=False), media_type="application/json", headers={"Content-Disposition": f'attachment; filename="mcq_book{book_id}.json"'})
    buf = io.StringIO(); w = csv.writer(buf)
    w.writerow(["section", "pages", "level", "question_id", "trust", "stem", "A", "B", "C", "D", "key", "explanation", "evidence"])
    def safe(v):
        v = str(v); return "'" + v if v[:1] in ("=", "+", "-", "@") else v
    for q in qs:
        w.writerow([safe(q["section"]), q["pages"], q["level"], q["question_id"], q["trust"], safe(q["stem"]), *[safe(q["options"][l]) for l in "ABCD"], q["key"], safe(q["explanation"]), safe(_evidence_cell(q))])
    return Response("﻿" + buf.getvalue(), media_type="text/csv; charset=utf-8", headers={"Content-Disposition": f'attachment; filename="mcq_book{book_id}.csv"'})

@app.middleware("http")
async def _fresh_pages(request, call_next):
    """The page, its script and its stylesheet must never come from an old browser cache after an update:
    the browser may keep them, but must check with the server first (a 304 'unchanged' reply costs nothing)."""
    resp = await call_next(request)
    p = request.url.path
    if p == "/" or p.endswith((".html", ".js", ".css")): resp.headers["Cache-Control"] = "no-cache"
    return resp

app.mount("/", StaticFiles(directory=str(ROOT / "static"), html=True), name="static")
