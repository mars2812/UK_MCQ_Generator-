"""Book mode: a long PDF is split into sections and every section becomes its own small job.

Why: one request over 1000 pages cannot fit a model prompt, and one crash would lose everything. Here
  * a section is a few pages (a chapter when the PDF has an outline, otherwise a block of pages),
  * each section is generated, checked and SAVED before the next starts, so a crash loses at most the section in progress,
  * progress is a row per section and level in the database, so a restart, or uploading the same file again, continues from the first unfinished section,
  * a section the library already holds is skipped for free (the same exact-match reuse as every other request),
  * if every model provider is paused (daily free limits), the book pauses itself and carries on when one is available again.
Nothing here calls a model: splitting and bookkeeping are plain code."""
from __future__ import annotations
import hashlib, json, re
from pathlib import Path
import pymupdf
from . import agents as ag
from .db import DB, norm_text

BLOCK_PAGES = 15          # default size of a section when the PDF has no usable outline
MAX_SECTION_PAGES = 30    # an outline chapter longer than this is cut into blocks
MIN_SECTION_PAGES = 4     # shorter outline entries are merged into the next one
MIN_TEXT = 400            # a section with fewer characters than this is skipped (cover pages, images, scans)
BOOK_MIN_PAGES = 40       # the interface offers book mode from this size
CALLS_PER_SECTION_LEVEL = 8   # rough planning figure shown to the user, not a promise


def inspect_pdf(path: Path, block: int = BLOCK_PAGES) -> dict:
    """Page count, characters per page and a section plan. Reading only, no model."""
    with pymupdf.open(str(path)) as doc:
        n = doc.page_count
        chars = [len(doc[i].get_text("text").strip()) for i in range(n)]
        toc = [(lvl, " ".join(str(t).split())[:90], pg) for lvl, t, pg in doc.get_toc(simple=True) if pg and 1 <= pg <= n]
    return {"n_pages": n, "chars": chars, "sections": plan_sections(n, chars, toc, block)}


def plan_sections(n: int, chars: list[int], toc: list, block: int = BLOCK_PAGES) -> list[dict]:
    top = [(t, pg) for lvl, t, pg in toc if lvl == min((x[0] for x in toc), default=1)]
    starts: list[tuple[str, int]] = []
    if len(top) >= 3:
        seen = set()
        for t, pg in sorted(top, key=lambda x: x[1]):
            if pg in seen: continue
            seen.add(pg); starts.append((t, pg))
        if starts[0][1] > 1: starts.insert(0, ("Front matter", 1))
    spans: list[tuple[str, int, int]] = []
    if starts:
        for i, (t, a) in enumerate(starts):
            b = (starts[i + 1][1] - 1) if i + 1 < len(starts) else n
            if b >= a: spans.append((t, a, b))
        merged: list[tuple[str, int, int]] = []                       # glue very short entries onto the next one
        for t, a, b in spans:
            if merged and (merged[-1][2] - merged[-1][1] + 1) < MIN_SECTION_PAGES: pt, pa, _ = merged[-1]; merged[-1] = (pt, pa, b)
            else: merged.append((t, a, b))
        spans = merged
        cut: list[tuple[str, int, int]] = []                          # cut very long chapters into blocks
        for t, a, b in spans:
            if b - a + 1 <= MAX_SECTION_PAGES: cut.append((t, a, b)); continue
            k = 1
            for s in range(a, b + 1, block):
                cut.append((f"{t} (part {k})", s, min(b, s + block - 1))); k += 1
        spans = cut
    else:
        spans = [(f"Pages {a}-{min(n, a + block - 1)}", a, min(n, a + block - 1)) for a in range(1, n + 1, block)]
    out = []
    for i, (t, a, b) in enumerate(spans):
        c = sum(chars[a - 1:b])
        out.append({"idx": i, "title": t, "pages": f"{a}-{b}" if b > a else str(a), "start": a, "end": b, "chars": c, "has_text": c >= MIN_TEXT})
    return out


def book_key(p: dict, levels: list[str], indices: list[int]) -> str:
    keys = ["subject", "year_group", "topic", "n_questions"]
    return hashlib.sha256(json.dumps([p["file_sha"], [norm_text(str(p.get(k, ""))) for k in keys], levels, sorted(indices)]).encode()).hexdigest()


def estimate(n_sections: int, n_levels: int) -> dict:
    jobs = n_sections * n_levels
    return {"sections": n_sections, "levels": n_levels, "jobs": jobs, "approx_model_calls": jobs * CALLS_PER_SECTION_LEVEL}


PAUSE_MARKERS = ("Rate limit or budget reached", "No LLM key", "No LLM provider", "paused", "No model provider could do this step")


def pause_note(err: str) -> str:
    """Why a book paused, in plain words, with each provider's real reason (a limit, a key problem, a malformed-reply cool-down ...)."""
    if "No model provider could do this step." in err:
        return "Paused: " + err.split("No model provider could do this step. ", 1)[1].split(". Each one", 1)[0].join(["no model provider could do the next step (", ")."]) + \
               " It continues by itself when one is available, or press Resume."
    reasons = re.findall(r"([A-Z][A-Za-z ]+?) until (\S+) UTC \((.*?)\)(?=;|\.|$)", err)
    if reasons:
        parts = "; ".join(f"{name.strip()}: {why}, until {until[11:16]} UTC" for name, until, why in reasons)
        head = "Paused: no model provider is available right now (" + parts + ")."
    elif "daily limit" in err.lower() or "per day" in err.lower() or "daily quota" in err.lower():
        prov = re.search(r"(Groq|Gemini|Mistral|NVIDIA|Hugging Face)", err)
        head = f"Paused: {prov.group(1) if prov else 'a provider'} reached its free daily limit and no other provider is available."
    elif "API-call budget" in err:
        head = "Paused: this section used its whole model-call budget (MAX_API_CALLS)."
    else:
        head = "Paused: no model provider is available right now. " + err[:160]
    return head + " It continues by itself when one is available, or press Resume."


def run_book(db: DB, book_id: int, make_llm, data_dir: Path, provider_name: str = "", limit: int = 0) -> None:
    """Works through the pending sections in order. Returns when the book is done or paused, or after `limit` generated sections (the book then goes back to the queue,
    so a quick request from someone else is not stuck behind a whole book). Safe to call again at any time: it continues where it stopped."""
    made = 0
    b = db.get_book(book_id)
    if not b: return
    p = json.loads(b["params"]); path = Path(data_dir) / "uploads" / f"{b['file_sha']}.pdf"
    db.reset_book_work(book_id, include_failed=False)
    db.set_book(book_id, "running", note="")
    while True:
        if not db.get_book(book_id): return                          # deleted while running
        if limit and made >= limit: db.set_book(book_id, "queued"); return
        sec = db.next_section(book_id)
        if not sec: break
        pl = {**p, "mode": "pdf", "pages": sec["pages"], "difficulty": sec["level"]}
        hit, how = db.find_reusable(pl)
        if hit:
            db.log_reuse(hit["id"], how); db.set_section(book_id, sec["idx"], sec["level"], "done", job_id=hit["id"], note="already in your library, no tokens used"); continue
        try:
            text, _ = ag.pdf_text(db, path, b["file_sha"], sec["pages"])
        except FileNotFoundError:
            db.set_book(book_id, "paused", note="The stored PDF is missing. Upload the same file again to continue."); return
        except Exception as e:
            db.set_section(book_id, sec["idx"], sec["level"], "skipped", note=f"Could not read these pages: {e}"[:200]); continue
        if len(text) < MIN_TEXT:
            db.set_section(book_id, sec["idx"], sec["level"], "skipped", note="No readable text on these pages."); continue
        job_id = db.create_job(pl, f"{b['file_name']} · {sec['title']}", provider_name, book_id=book_id)
        db.set_section(book_id, sec["idx"], sec["level"], "running", job_id=job_id)
        db.set_status(job_id, "running", stage="Starting")
        ag.run_job(ag.Ctx(job_id=job_id, params=pl, db=db, make_llm=make_llm, data_dir=Path(data_dir))); made += 1
        j = db.get_job(job_id)
        if j["status"] == "done":
            db.set_section(book_id, sec["idx"], sec["level"], "done", job_id=job_id); continue
        err = j["error"] or "Stopped."
        if any(m in err for m in PAUSE_MARKERS):                      # providers are out of free capacity: wait, do not burn through every section
            db.set_section(book_id, sec["idx"], sec["level"], "pending", job_id=job_id)
            db.set_book(book_id, "paused", note=pause_note(err)); return
        db.set_section(book_id, sec["idx"], sec["level"], "failed", job_id=job_id, note=err[:250])
    pr = db.book_progress(book_id)
    db.set_book(book_id, "done" if not pr["failed"] else "done_with_errors", note=f"{pr['questions']} questions saved." + (f" {pr['failed']} section(s) failed; Resume retries them." if pr["failed"] else ""))