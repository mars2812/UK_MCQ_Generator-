"""SQLite library (one database, standard library only).
Tables: jobs (+ request fingerprints), events, agent_runs (one row per agent per job), questions (+ content fingerprints), files (PDF SHA-256),
reuse_log, curriculum_statements (catalogue + live GOV.UK verification status), provider_state / provider_usage (free-tier failover)."""
from __future__ import annotations
import json, sqlite3, threading, re, hashlib
from datetime import datetime, timezone
from pathlib import Path
from typing import Optional
from . import policy as pol, explain

_lock = threading.RLock()

def now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")

def norm_text(s: str) -> str:
    return " ".join(re.sub(r"[^a-z0-9 ]+", " ", (s or "").lower()).split())

def tokens(s: str) -> set[str]:
    return set(norm_text(s).split())

_STOP = {"and", "of", "the", "a", "an", "to", "in", "on", "for", "with", "about", "basic", "basics", "introduction", "intro", "using", "questions", "question"}
def _stem(w: str) -> str:
    for suf in ("ing", "es", "s"):
        if len(w) > 4 and w.endswith(suf): return w[: -len(suf)]
    return w
def topic_tokens(s: str) -> set[str]:
    return {_stem(w) for w in norm_text(s).split() if w not in _STOP}
def topic_sim(a: str, b: str) -> float:
    """Word-stem overlap between two topic strings (0 to 1). 'adding fractions' vs 'Fractions' => 1.0; 'fractions' vs 'photosynthesis' => 0."""
    x, y = topic_tokens(a), topic_tokens(b)
    if not x and not y: return 1.0
    if not x or not y: return 0.0
    return len(x & y) / len(x | y)

def scope_key(p: dict) -> str:
    """Everything except the topic and question count. Same scope + (near-)same topic => reuse."""
    keys = ["mode", "subject", "key_stage", "year_group", "difficulty", "board", "book", "objective", "file_sha", "pages"]
    return hashlib.sha256(json.dumps([norm_text(str(p.get(k, ""))) for k in keys]).encode()).hexdigest()

def question_fp(stem: str, options: dict) -> str:
    """Content fingerprint of a question: same stem and same set of options => same fingerprint, whatever the order or punctuation."""
    return hashlib.sha256((norm_text(stem) + "|" + "|".join(sorted(norm_text(str(v)) for v in options.values()))).encode()).hexdigest()

def exact_key(p: dict) -> str:
    return hashlib.sha256((scope_key(p) + "|" + norm_text(p.get("topic", ""))).encode()).hexdigest()

def ai_status_of(d: dict) -> str:
    """What the automated checks concluded, ignoring any person: failed / verified / unverified. The rules live in app/policy.py."""
    return pol.ai_status(d)[0]

def trust_of(d: dict, review_status: str) -> str:
    """One label: reported > failed > approved > ai_verified > unverified. The rules live in app/policy.py."""
    return pol.evaluate(d, review_status)["trust"]

READY = pol.READY

class DB:
    def __init__(self, path: Path):
        Path(path).parent.mkdir(parents=True, exist_ok=True)
        self.con = sqlite3.connect(str(path), check_same_thread=False)
        self.con.row_factory = sqlite3.Row
        with _lock:
            self.con.executescript("""
            PRAGMA journal_mode=WAL;
            CREATE TABLE IF NOT EXISTS jobs(
              id INTEGER PRIMARY KEY AUTOINCREMENT, exact_key TEXT, scope_key TEXT, topic_norm TEXT,
              mode TEXT, title TEXT, params TEXT, status TEXT, stage TEXT, error TEXT,
              file_sha TEXT, file_name TEXT, n_requested INTEGER, n_have INTEGER DEFAULT 0,
              counts TEXT, manifest TEXT, llm_calls INTEGER DEFAULT 0, tokens INTEGER DEFAULT 0, provider TEXT,
              created_at TEXT, finished_at TEXT);
            CREATE INDEX IF NOT EXISTS ix_jobs_exact ON jobs(exact_key, status);
            CREATE INDEX IF NOT EXISTS ix_jobs_scope ON jobs(scope_key, status);
            CREATE TABLE IF NOT EXISTS events(id INTEGER PRIMARY KEY AUTOINCREMENT, job_id INTEGER, agent TEXT, message TEXT, at TEXT);
            CREATE TABLE IF NOT EXISTS questions(
              id INTEGER PRIMARY KEY AUTOINCREMENT, job_id INTEGER, position INTEGER, qid TEXT, decision TEXT,
              data TEXT, review_status TEXT DEFAULT 'pending', review_note TEXT DEFAULT '');
            CREATE INDEX IF NOT EXISTS ix_q_job ON questions(job_id);
            CREATE TABLE IF NOT EXISTS files(sha256 TEXT PRIMARY KEY, name TEXT, pages INTEGER, chars INTEGER, first_seen TEXT);
            CREATE TABLE IF NOT EXISTS reuse_log(id INTEGER PRIMARY KEY AUTOINCREMENT, job_id INTEGER, how TEXT, tokens_saved INTEGER, at TEXT);
            CREATE TABLE IF NOT EXISTS agent_runs(
              id INTEGER PRIMARY KEY AUTOINCREMENT, job_id INTEGER, seq INTEGER, agent TEXT, role TEXT, uses_llm INTEGER DEFAULT 0, status TEXT,
              provider TEXT DEFAULT '', llm_calls INTEGER DEFAULT 0, tokens INTEGER DEFAULT 0, cache_hits INTEGER DEFAULT 0, detail TEXT DEFAULT '',
              started_at TEXT, ended_at TEXT);
            CREATE INDEX IF NOT EXISTS ix_runs_job ON agent_runs(job_id);
            CREATE TABLE IF NOT EXISTS curriculum_statements(
              id TEXT PRIMARY KEY, subject TEXT, key_stage TEXT, year_bands TEXT, strand TEXT, tags TEXT, text TEXT, text_sha TEXT,
              source_url TEXT, status TEXT DEFAULT 'unchecked', match_score REAL DEFAULT 0, checked_at TEXT);
            CREATE TABLE IF NOT EXISTS doc_extracts(doc_key TEXT PRIMARY KEY, file_sha TEXT, pages TEXT, n_pages INTEGER, text TEXT, created_at TEXT);
            CREATE TABLE IF NOT EXISTS evidence_cache(ekey TEXT PRIMARY KEY, subject TEXT, year_group TEXT, topic_norm TEXT, research_text TEXT, sources_json TEXT,
              records_json TEXT, chunks_json TEXT, created_at TEXT);
            CREATE TABLE IF NOT EXISTS provider_state(name TEXT PRIMARY KEY, blocked_until TEXT, reason TEXT, updated_at TEXT);
            CREATE TABLE IF NOT EXISTS chunk_vectors(chash TEXT, model TEXT, vec BLOB, PRIMARY KEY(chash, model));
            CREATE TABLE IF NOT EXISTS job_groups(gid TEXT, job_id INTEGER, difficulty TEXT, PRIMARY KEY(gid, job_id));
            CREATE TABLE IF NOT EXISTS books(id INTEGER PRIMARY KEY AUTOINCREMENT, bkey TEXT UNIQUE, file_sha TEXT, file_name TEXT, n_pages INTEGER, params TEXT,
              status TEXT, note TEXT DEFAULT '', created_at TEXT, updated_at TEXT);
            CREATE TABLE IF NOT EXISTS book_sections(book_id INTEGER, idx INTEGER, title TEXT, pages TEXT, level TEXT, job_id INTEGER, status TEXT DEFAULT 'pending', note TEXT DEFAULT '',
              PRIMARY KEY(book_id, idx, level));
            CREATE TABLE IF NOT EXISTS gold_labels(fp TEXT PRIMARY KEY, label TEXT, reason TEXT DEFAULT '', labelled_at TEXT, source TEXT DEFAULT 'app');
            CREATE TABLE IF NOT EXISTS benchmark_runs(id INTEGER PRIMARY KEY AUTOINCREMENT, at TEXT, policy_version TEXT, models TEXT, n_labelled INTEGER, result TEXT, note TEXT DEFAULT '');
            CREATE TABLE IF NOT EXISTS question_evidence(id INTEGER PRIMARY KEY AUTOINCREMENT, question_row_id INTEGER, job_id INTEGER, qid TEXT,
              chunk_id TEXT, source_id TEXT, doc_ref TEXT, url TEXT, page_start INTEGER, page_end INTEGER, linked_by TEXT, relevance REAL,
              supports INTEGER, excerpt TEXT, created_at TEXT);
            CREATE INDEX IF NOT EXISTS ix_qe_q ON question_evidence(question_row_id);
            CREATE INDEX IF NOT EXISTS ix_qe_job ON question_evidence(job_id);
            CREATE TABLE IF NOT EXISTS provider_usage(day TEXT, provider TEXT, calls INTEGER DEFAULT 0, tokens INTEGER DEFAULT 0, PRIMARY KEY(day, provider));
            """)
            cols = {r["name"] for r in self.con.execute("PRAGMA table_info(questions)").fetchall()}
            if "fp" not in cols: self.con.execute("ALTER TABLE questions ADD COLUMN fp TEXT DEFAULT ''")
            dcols = {r["name"] for r in self.con.execute("PRAGMA table_info(doc_extracts)").fetchall()}
            if "page_map" not in dcols: self.con.execute("ALTER TABLE doc_extracts ADD COLUMN page_map TEXT")
            jcols = {r["name"] for r in self.con.execute("PRAGMA table_info(jobs)").fetchall()}
            if "book_id" not in jcols: self.con.execute("ALTER TABLE jobs ADD COLUMN book_id INTEGER")
            self.con.execute("CREATE INDEX IF NOT EXISTS ix_q_fp ON questions(fp)"); self.con.execute("CREATE INDEX IF NOT EXISTS ix_q_qid ON questions(qid)"); self.con.commit()

    # ---- generic helpers ----
    def q(self, sql, args=()):
        with _lock: return [dict(r) for r in self.con.execute(sql, args).fetchall()]
    def one(self, sql, args=()):
        r = self.q(sql, args); return r[0] if r else None
    def x(self, sql, args=()):
        with _lock:
            cur = self.con.execute(sql, args); self.con.commit(); return cur.lastrowid

    # ---- jobs ----
    def create_job(self, p: dict, title: str, provider: str, book_id: Optional[int] = None) -> int:
        return self.x("""INSERT INTO jobs(exact_key,scope_key,topic_norm,mode,title,params,status,stage,file_sha,file_name,n_requested,provider,created_at,book_id)
                         VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?)""",
                      (exact_key(p), scope_key(p), norm_text(p.get("topic", "")), p["mode"], title, json.dumps(p), "queued", "Waiting in queue",
                       p.get("file_sha", ""), p.get("file_name", ""), int(p["n_questions"]), provider, now(), book_id))
    def set_stage(self, job_id, stage): self.x("UPDATE jobs SET stage=? WHERE id=?", (stage, job_id))
    def set_status(self, job_id, status, **kw):
        sets, args = ["status=?"], [status]
        for k, v in kw.items(): sets.append(f"{k}=?"); args.append(v)
        self.x(f"UPDATE jobs SET {', '.join(sets)} WHERE id=?", (*args, job_id))
    def add_event(self, job_id, agent, message): self.x("INSERT INTO events(job_id,agent,message,at) VALUES(?,?,?,?)", (job_id, agent, message, now()))
    def events(self, job_id): return self.q("SELECT agent,message,at FROM events WHERE job_id=? ORDER BY id", (job_id,))
    def get_job(self, job_id): return self.one("SELECT * FROM jobs WHERE id=?", (job_id,))

    def find_reusable(self, p: dict):
        """Exact match first, then same scope with a near-identical topic. A finished job is reused if it holds enough questions OR already
        tried for at least that many (the quality gates may have removed some; regenerating would waste tokens for the same result)."""
        n = int(p["n_questions"])
        r = self.one("SELECT * FROM jobs WHERE exact_key=? AND status='done' AND (n_have>=? OR n_requested>=?) AND n_have>0 ORDER BY n_have ASC LIMIT 1", (exact_key(p), n, n))
        if r: return r, "exact"
        want = tokens(p.get("topic", ""))
        best = None
        for c in self.q("SELECT * FROM jobs WHERE scope_key=? AND status='done' AND (n_have>=? OR n_requested>=?) AND n_have>0", (scope_key(p), n, n)):
            sim = topic_sim(p.get("topic", ""), c["topic_norm"])
            if sim >= 0.8 and (best is None or sim > best[0]): best = (sim, c)
        return (best[1], "similar") if best else (None, None)

    def log_reuse(self, job_id, how):
        j = self.get_job(job_id)
        self.x("INSERT INTO reuse_log(job_id,how,tokens_saved,at) VALUES(?,?,?,?)", (job_id, how, int(j["tokens"] or 0), now()))

    def store_questions(self, job_id, finals) -> int:
        """Stores the questions with their content fingerprints. Returns how many already existed in OTHER jobs (cross-library duplicates).
        Questions copied from the library carry their review status with them (keys _review_status / _review_note / _reused)."""
        rank = {"machine_verified": 0, "needs_human_review": 1}
        ordered = sorted(finals, key=lambda f: rank.get(f["decision"], 2)); dups = 0
        for i, f in enumerate(ordered):
            fp = question_fp(f["stem"], f["options"])
            rs, rn, reused = f.get("_review_status", "pending"), f.get("_review_note", ""), f.get("_reused", False)
            data = {k: v for k, v in f.items() if not k.startswith("_")}
            if not reused and self.one("SELECT 1 x FROM questions WHERE fp=? AND job_id<>? LIMIT 1", (fp, job_id)): dups += 1
            row = self.x("INSERT INTO questions(job_id,position,qid,decision,data,fp,review_status,review_note) VALUES(?,?,?,?,?,?,?,?)",
                         (job_id, i, f["question_id"], f["decision"], json.dumps(data, ensure_ascii=False), fp, rs, rn))
            self.store_evidence(row, job_id, f["question_id"], f.get("evidence") or [])
        return dups

    def store_evidence(self, row_id, job_id, qid, evidence: list[dict]):
        """One row per (question, evidence chunk): which document, which page, how relevant, whether it states the answer, and a verbatim excerpt."""
        for e in evidence:
            if not e.get("chunk_id"): continue
            self.x("""INSERT INTO question_evidence(question_row_id,job_id,qid,chunk_id,source_id,doc_ref,url,page_start,page_end,linked_by,relevance,supports,excerpt,created_at)
                      VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?)""", (row_id, job_id, qid, e["chunk_id"], e.get("source_id", e["chunk_id"].split("#")[0]), e.get("doc_ref", ""), e.get("url", ""),
                      e.get("page_start"), e.get("page_end"), e.get("linked_by", "writer"), e.get("relevance"), int(bool(e.get("supports"))) if "supports" in e else None,
                      (e.get("excerpt") or "")[:600], now()))
    def question_evidence(self, row_id):
        return self.q("SELECT chunk_id,source_id,doc_ref,url,page_start,page_end,linked_by,relevance,supports,excerpt FROM question_evidence WHERE question_row_id=? ORDER BY supports DESC, relevance DESC", (row_id,))

    def reusable_questions(self, p: dict, job_id: int, candidate_ids: list, n: int, min_sim: float = 0.6) -> list[dict]:
        """Questions already in the library that fit this request: same scope (subject, level, difficulty, source), not rejected, and either anchored to one of the
        same curriculum statements or on a similar topic. Approved first, then machine verified, then the rest. No model call."""
        want = p.get("topic", ""); out, seen = [], set()
        rows = self.q("""SELECT q.id row_id, q.data, q.review_status, q.review_note, q.decision, j.topic_norm FROM questions q JOIN jobs j ON j.id=q.job_id
                         WHERE j.scope_key=? AND j.status='done' AND j.id<>? AND q.decision<>'rejected' AND q.review_status NOT IN ('rejected','reported')""", (scope_key(p), job_id))
        rank = {"approved": 0}
        rows.sort(key=lambda r: (rank.get(r["review_status"], 1), 0 if r["decision"] == "machine_verified" else 1, r["row_id"]))
        for r in rows:
            d = json.loads(r["data"]); fp = question_fp(d["stem"], d["options"])
            if fp in seen: continue
            by_stmt = d.get("curriculum_statement_id") in candidate_ids and d.get("curriculum_statement_id") != "USER-OBJ"
            if not (by_stmt or topic_sim(want, r["topic_norm"]) >= min_sim): continue
            seen.add(fp); d["_review_status"], d["_review_note"], d["_reused"] = r["review_status"], r["review_note"], True; out.append(d)
            if len(out) >= n: break
        return out

    # ---- stored PDF text and cached web evidence (so the same material is never re-read or re-researched) ----
    def doc_get(self, key): return self.one("SELECT * FROM doc_extracts WHERE doc_key=?", (key,))
    def doc_put(self, key, sha, pages, n_pages, text, page_map=None):
        self.x("INSERT OR REPLACE INTO doc_extracts(doc_key,file_sha,pages,n_pages,text,created_at,page_map) VALUES(?,?,?,?,?,?,?)",
               (key, sha, pages, n_pages, text, now(), json.dumps(page_map) if page_map else None))
    def doc_set_page_map(self, key, page_map): self.x("UPDATE doc_extracts SET page_map=? WHERE doc_key=?", (json.dumps(page_map), key))
    def evidence_get(self, key, max_age_days=30):
        r = self.one("SELECT * FROM evidence_cache WHERE ekey=?", (key,))
        if not r: return None
        cut = (datetime.now(timezone.utc) - __import__("datetime").timedelta(days=max_age_days)).isoformat(timespec="seconds")
        return r if r["created_at"] >= cut else None
    def evidence_put(self, key, subject, year, topic_norm, text, sources, records, chunks):
        self.x("INSERT OR REPLACE INTO evidence_cache(ekey,subject,year_group,topic_norm,research_text,sources_json,records_json,chunks_json,created_at) VALUES(?,?,?,?,?,?,?,?,?)",
               (key, subject, year, topic_norm, text, json.dumps(sources), json.dumps(records, default=str), json.dumps(chunks, default=str), now()))

    def questions(self, job_id, limit=None):
        rows = self.q("SELECT id,qid,decision,data,review_status,review_note FROM questions WHERE job_id=? ORDER BY position" + (" LIMIT ?" if limit else ""), (job_id, limit) if limit else (job_id,))
        out = []
        for r in rows:
            d = json.loads(r.pop("data")); d["row_id"] = r["id"]; d["review_status"] = r["review_status"]; d["review_note"] = r["review_note"]
            ev = pol.evaluate(d, r["review_status"])
            d["trust"], d["ai_status"], d["human_status"], d["trust_reasons"], d["policy_version"] = ev["trust"], ev["ai_status"], ev["human_status"], ev["reasons"], ev["policy_version"]
            d["plain_reasons"] = explain.plain_reasons(d, ev["trust"], ev["reasons"])
            out.append(d)
        return out
    def question_trust(self, row_id) -> Optional[dict]:
        r = self.one("SELECT data,review_status,review_note FROM questions WHERE id=?", (row_id,))
        if not r: return None
        d = json.loads(r["data"]); d["review_note"] = r["review_note"]; return pol.evaluate(d, r["review_status"])
    def report(self, row_id, reason):
        """A teacher or student says this question is wrong. It disappears from the ready list and from library reuse; the reason is kept."""
        self.x("UPDATE questions SET review_status='reported', review_note=? WHERE id=?", (reason[:500], row_id))
    # ---- vectors (RAG) and level groups ----
    def put_vector(self, chash, model, blob): self.x("INSERT OR REPLACE INTO chunk_vectors(chash,model,vec) VALUES(?,?,?)", (chash, model, blob))
    def add_group(self, gid, job_id, difficulty): self.x("INSERT OR IGNORE INTO job_groups(gid,job_id,difficulty) VALUES(?,?,?)", (gid, job_id, difficulty))
    def levels_of(self, job_id):
        g = self.one("SELECT gid FROM job_groups WHERE job_id=? ORDER BY rowid DESC LIMIT 1", (job_id,))
        if not g: return []
        rows = self.q("SELECT j.id, g.difficulty, j.status, j.n_have FROM job_groups g JOIN jobs j ON j.id=g.job_id WHERE g.gid=?", (g["gid"],))
        order = {"Easy": 0, "Medium": 1, "Hard": 2}; return sorted(rows, key=lambda r: order.get(r["difficulty"], 9))

    def bulk_review(self, job_id, status, labels):
        """Approve/reject every non-rejected question of a job whose second-reviewer label is in `labels` (a person clicked the button). Returns the count."""
        n = 0
        for r in self.q("SELECT id,data,decision FROM questions WHERE job_id=? AND decision<>'rejected' AND review_status='pending'", (job_id,)):
            lab = (json.loads(r["data"]).get("second_opinion") or {}).get("label")
            if lab in labels or (r["decision"] == "machine_verified" and "machine" in labels):
                self.x("UPDATE questions SET review_status=? WHERE id=?", (status, r["id"])); n += 1
        return n
    def review(self, row_id, status, note):
        self.x("UPDATE questions SET review_status=?, review_note=? WHERE id=?", (status, note[:500], row_id))

    # ---- files ----
    def seen_file(self, sha): return self.one("SELECT * FROM files WHERE sha256=?", (sha,))
    def add_file(self, sha, name, pages, chars):
        self.x("INSERT OR IGNORE INTO files(sha256,name,pages,chars,first_seen) VALUES(?,?,?,?,?)", (sha, name, pages, chars, now()))

    # ---- library / stats ----
    def library(self, q: str = "", limit: int = 100):
        rows = self.q("SELECT j.id,j.mode,j.title,j.status,j.n_have,j.counts,j.created_at,j.finished_at,j.tokens,j.file_name,j.params,"
                      "(SELECT g.gid FROM job_groups g WHERE g.job_id=j.id ORDER BY g.rowid DESC LIMIT 1) AS gid "
                      "FROM jobs j WHERE j.book_id IS NULL ORDER BY j.id DESC LIMIT ?", (limit,))
        qn = norm_text(q)
        out = []
        for r in rows:
            if qn and qn not in norm_text(r["title"] + " " + (r["file_name"] or "") + " " + r["params"]): continue
            r["counts"] = json.loads(r["counts"] or "{}"); r["difficulty"] = (json.loads(r["params"]) or {}).get("difficulty", ""); r.pop("params")
            if r["status"] == "done":                       # judged by the CURRENT policy, like everywhere else (the stored counts are from generation time)
                r["ready"] = sum(1 for x in self.questions(r["id"]) if x["trust"] in pol.READY)
            out.append(r)
        return out
    def stats(self):
        jobs = self.one("SELECT COUNT(*) c, COALESCE(SUM(tokens),0) t, COALESCE(SUM(llm_calls),0) k FROM jobs WHERE status='done'")
        qs = self.one("SELECT COUNT(*) c FROM questions")
        ru = self.one("SELECT COUNT(*) c, COALESCE(SUM(tokens_saved),0) s FROM reuse_log")
        ap = self.one("SELECT SUM(review_status='approved') a, SUM(review_status='pending') p FROM questions")
        vec = self.one("SELECT COUNT(*) c FROM chunk_vectors")["c"]; docs = self.one("SELECT COUNT(*) c FROM doc_extracts")["c"]; ev = self.one("SELECT COUNT(*) c FROM evidence_cache")["c"]
        return {"vectors_stored": vec, "docs_stored": docs, "evidence_cached": ev, "jobs": jobs["c"], "questions": qs["c"], "tokens_spent": jobs["t"], "api_calls": jobs["k"], "reuse_count": ru["c"],
                "tokens_saved": ru["s"], "approved": ap["a"] or 0, "pending": ap["p"] or 0}
    # ---- books: a long PDF is split into sections; every section is its own saved job, so a crash loses at most the section in progress ----
    def book_by_key(self, bkey): return self.one("SELECT * FROM books WHERE bkey=?", (bkey,))
    def get_book(self, book_id): return self.one("SELECT * FROM books WHERE id=?", (book_id,))
    def create_book(self, bkey, sha, name, n_pages, params, sections: list[dict], levels: list[str]) -> int:
        bid = self.x("INSERT INTO books(bkey,file_sha,file_name,n_pages,params,status,created_at,updated_at) VALUES(?,?,?,?,?,?,?,?)", (bkey, sha, name, n_pages, json.dumps(params), "queued", now(), now()))
        for s in sections:
            for lvl in levels:
                self.x("INSERT OR IGNORE INTO book_sections(book_id,idx,title,pages,level,status) VALUES(?,?,?,?,?,'pending')", (bid, s["idx"], s["title"], s["pages"], lvl))
        return bid
    def set_book(self, book_id, status, note=None):
        if note is None: self.x("UPDATE books SET status=?, updated_at=? WHERE id=?", (status, now(), book_id))
        else: self.x("UPDATE books SET status=?, note=?, updated_at=? WHERE id=?", (status, note[:400], now(), book_id))
    def next_section(self, book_id):
        return self.one("SELECT * FROM book_sections WHERE book_id=? AND status='pending' ORDER BY idx, CASE level WHEN 'Easy' THEN 0 WHEN 'Medium' THEN 1 ELSE 2 END LIMIT 1", (book_id,))
    def set_section(self, book_id, idx, level, status, job_id=None, note=""):
        self.x("UPDATE book_sections SET status=?, job_id=COALESCE(?, job_id), note=? WHERE book_id=? AND idx=? AND level=?", (status, job_id, note[:300], book_id, idx, level))
    def book_sections(self, book_id): return self.q("SELECT idx,title,pages,level,job_id,status,note FROM book_sections WHERE book_id=? ORDER BY idx, CASE level WHEN 'Easy' THEN 0 WHEN 'Medium' THEN 1 ELSE 2 END", (book_id,))
    def reset_book_work(self, book_id, include_failed=True):
        """Resume: a section that was running when the server stopped goes back to pending (its half-finished job is marked stopped); failed ones are retried too."""
        for r in self.q("SELECT idx, level, job_id FROM book_sections WHERE book_id=? AND status IN ('running'" + (",'failed'" if include_failed else "") + ")", (book_id,)):
            if r["job_id"]:
                j = self.get_job(r["job_id"])
                if j and j["status"] in ("queued", "running"): self.set_status(r["job_id"], "error", stage="Stopped", error="Stopped before it finished. The section is retried when the book resumes.")
            self.set_section(book_id, r["idx"], r["level"], "pending")
    def book_progress(self, book_id) -> dict:
        rows = self.q("SELECT s.status, s.job_id, j.n_have, j.tokens, j.llm_calls FROM book_sections s LEFT JOIN jobs j ON j.id=s.job_id WHERE s.book_id=?", (book_id,))
        c: dict = {"total": len(rows), "done": 0, "pending": 0, "running": 0, "failed": 0, "skipped": 0, "questions": 0, "tokens": 0, "calls": 0}
        for r in rows:
            c[r["status"]] = c.get(r["status"], 0) + 1; c["questions"] += int(r["n_have"] or 0) if r["status"] == "done" else 0; c["tokens"] += int(r["tokens"] or 0); c["calls"] += int(r["llm_calls"] or 0)
        return c
    def book_questions(self, book_id, level: str = "") -> list[dict]:
        out = []
        for s in self.book_sections(book_id):
            if s["status"] != "done" or not s["job_id"] or (level and s["level"] != level): continue
            for q in self.questions(s["job_id"]):
                q["section"] = s["title"]; q["pages"] = s["pages"]; q["level"] = s["level"]; out.append(q)
        return out
    def books(self):
        rows = self.q("SELECT id,file_name,n_pages,status,note,params,created_at,updated_at FROM books ORDER BY id DESC")
        for r in rows: r["progress"] = self.book_progress(r["id"]); r["params"] = json.loads(r["params"])
        return rows
    def delete_book(self, book_id):
        for s in self.q("SELECT DISTINCT job_id FROM book_sections WHERE book_id=? AND job_id IS NOT NULL", (book_id,)):
            j = self.get_job(s["job_id"])
            shared = self.one("SELECT 1 x FROM book_sections WHERE job_id=? AND book_id<>? LIMIT 1", (s["job_id"], book_id))
            if j and j["book_id"] == book_id and not shared: self.delete_job(s["job_id"])
        self.x("DELETE FROM book_sections WHERE book_id=?", (book_id,)); self.x("DELETE FROM books WHERE id=?", (book_id,))

    def delete_job(self, job_id):
        for t in ("events", "questions", "question_evidence", "reuse_log", "agent_runs", "job_groups"): self.x(f"DELETE FROM {t} WHERE job_id=?", (job_id,))
        self.x("DELETE FROM jobs WHERE id=?", (job_id,))


    # ---- agent runs (one row per agent per job: the audit trail of who did what) ----
    def start_agent(self, job_id, seq, agent, role, uses_llm) -> int:
        return self.x("INSERT INTO agent_runs(job_id,seq,agent,role,uses_llm,status,started_at) VALUES(?,?,?,?,?,?,?)", (job_id, seq, agent, role, int(uses_llm), "running", now()))
    def finish_agent(self, run_id, status, provider="", calls=0, tokens=0, cache_hits=0, detail=""):
        self.x("UPDATE agent_runs SET status=?,provider=?,llm_calls=?,tokens=?,cache_hits=?,detail=?,ended_at=? WHERE id=?", (status, provider, calls, tokens, cache_hits, detail[:400], now(), run_id))
    def agent_runs(self, job_id): return self.q("SELECT seq,agent,role,uses_llm,status,provider,llm_calls,tokens,cache_hits,detail,started_at,ended_at FROM agent_runs WHERE job_id=? ORDER BY seq", (job_id,))

    # ---- curriculum catalogue ----
    def seed_curriculum(self, statements: list[dict]):
        """Insert catalogue statements. An unchanged statement keeps its verification status; changed text resets it to 'unchecked'."""
        for st in statements:
            sha = hashlib.sha256(norm_text(st["text"]).encode()).hexdigest()
            cur = self.one("SELECT text_sha FROM curriculum_statements WHERE id=?", (st["id"],))
            row = (st["subject"], st["key_stage"], json.dumps(st["year_bands"]), st["strand"], json.dumps(st["tags"]), st["text"], sha, st.get("source_url", ""))
            if cur is None:
                self.x("INSERT INTO curriculum_statements(subject,key_stage,year_bands,strand,tags,text,text_sha,source_url,id) VALUES(?,?,?,?,?,?,?,?,?)", (*row, st["id"]))
            elif cur["text_sha"] != sha:
                self.x("UPDATE curriculum_statements SET subject=?,key_stage=?,year_bands=?,strand=?,tags=?,text=?,text_sha=?,source_url=?,status='unchecked',match_score=0,checked_at=NULL WHERE id=?", (*row, st["id"]))
    def _st(self, r):
        r["year_bands"] = json.loads(r["year_bands"]); r["tags"] = json.loads(r["tags"]); return r
    def statements(self, subject: str, year_group: str, topic: str):
        """Catalogue statements for this subject and year whose topic tags match the requested topic (best match first)."""
        want = norm_text(topic); toks = set(want.split()); out = []
        for r in self.q("SELECT * FROM curriculum_statements WHERE subject=? AND status<>'not_found'", (subject,)):
            r = self._st(r)
            if year_group not in r["year_bands"]: continue
            score = 0
            for t in r["tags"]:
                nt = norm_text(t)
                if nt and (nt in want or (want and want in nt)): score += 2
                elif set(nt.split()) & toks - {"and", "of", "the"}: score += 1
            if score: out.append((score, r))
        return [r for _, r in sorted(out, key=lambda x: -x[0])]
    def set_statement_status(self, sid, ok: bool, score: float):
        self.x("UPDATE curriculum_statements SET status=?,match_score=?,checked_at=? WHERE id=?", ("verified" if ok else "not_found", score, now(), sid))
    def statements_due(self, ids, max_age_days=14):
        """Ids whose live check is missing or older than max_age_days."""
        cut = (datetime.now(timezone.utc) - __import__("datetime").timedelta(days=max_age_days)).isoformat(timespec="seconds"); due = []
        for sid in ids:
            r = self.one("SELECT status,checked_at FROM curriculum_statements WHERE id=?", (sid,))
            if not r or r["status"] == "unchecked" or not r["checked_at"] or r["checked_at"] < cut: due.append(sid)
        return due
    def catalog_verified(self):
        out = []
        for r in self.q("SELECT * FROM curriculum_statements WHERE status<>'not_found'"):
            r = self._st(r)
            for y in r["year_bands"]:
                for t in r["tags"]: out.append({"subject": r["subject"], "year_group": y, "topic": t, "statement_id": r["id"]})
        return out
    def curriculum_summary(self):
        return self.q("SELECT status, COUNT(*) n FROM curriculum_statements GROUP BY status")

    # ---- provider failover state ----
    def provider_blocked(self, name):
        r = self.one("SELECT blocked_until FROM provider_state WHERE name=?", (name,))
        if r and r["blocked_until"] and r["blocked_until"] > now(): return r["blocked_until"]
        return None
    def block_provider(self, name, until_iso, reason):
        self.x("INSERT INTO provider_state(name,blocked_until,reason,updated_at) VALUES(?,?,?,?) ON CONFLICT(name) DO UPDATE SET blocked_until=excluded.blocked_until,reason=excluded.reason,updated_at=excluded.updated_at", (name, until_iso, reason, now()))
    def unblock_provider(self, name): self.x("DELETE FROM provider_state WHERE name=?", (name,))
    def add_usage(self, provider, calls, tokens):
        day = now()[:10]
        self.x("INSERT INTO provider_usage(day,provider,calls,tokens) VALUES(?,?,?,?) ON CONFLICT(day,provider) DO UPDATE SET calls=calls+excluded.calls,tokens=tokens+excluded.tokens", (day, provider, calls, tokens))
    def provider_info(self, name):
        st = self.one("SELECT blocked_until,reason FROM provider_state WHERE name=?", (name,)); u = self.one("SELECT calls,tokens FROM provider_usage WHERE day=? AND provider=?", (now()[:10], name))
        blocked = st["blocked_until"] if st and st["blocked_until"] > now() else None
        return {"blocked_until": blocked, "reason": st["reason"] if blocked else "", "calls_today": (u or {}).get("calls", 0), "tokens_today": (u or {}).get("tokens", 0)}
