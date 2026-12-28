"""Backend tests. The REAL groq SDK is used, but its HTTP layer is replaced by a fake Groq server, and GOV.UK / web fetches are faked.
No live API call is made. Run:  python tests/test_app.py"""
import os, sys, json, re, time, tempfile, shutil, io
from fractions import Fraction as F
from pathlib import Path
ROOT = Path(__file__).resolve().parent.parent; sys.path.insert(0, str(ROOT))
os.environ["UKMCQ_TESTING"] = "1"                 # never load the real .env (keys) during tests
os.environ["BOOK_WATCHER"] = "off"                # the book tests resume books themselves; the background watcher would race them
for _k in ("GEMINI_API_KEY", "MISTRAL_API_KEY", "NVIDIA_API_KEY", "HF_TOKEN", "HUGGINGFACE_API_KEY", "LLM_PROVIDERS", "LLM_PROVIDER"): os.environ.pop(_k, None)
TMP = Path(tempfile.mkdtemp()); os.environ.update(DATA_DIR=str(TMP), GROQ_API_KEY="gsk_TEST_ONLY_KEY", MAX_API_CALLS="30")
os.environ["EMBED_MODEL"] = "hash"; os.environ.pop("LLM_PROVIDER", None); os.environ.pop("LLM_PROVIDERS", None); os.environ.pop("HF_TOKEN", None)
os.environ["LLM_PROVIDERS"] = "groq,gemini,mistral,nvidia,huggingface"   # Hugging Face is no longer in the default order; these tests still exercise it
import httpx, groq, pymupdf
from fastapi.testclient import TestClient
from app import core
import tests.fakes as _fakes
from app import main

from tests.fakes import REQ, HF_REQ, MODE
import ast

def make_pdf(pages=3, text=True) -> bytes:
    d = pymupdf.open()
    for p in range(pages):
        pg = d.new_page()
        if text:
            for i in range(8): pg.insert_text((50, 60 + i * 80), f"Photosynthesis paragraph {p}-{i}: plants convert light energy into chemical energy stored in glucose inside chloroplasts using chlorophyll.", fontsize=7)
    b = d.tobytes(); d.close(); return b

def wait(c, job_id, timeout=60):
    t0 = time.time()
    while time.time() - t0 < timeout:
        j = c.get(f"/api/jobs/{job_id}").json()
        if j["status"] in ("done", "error"): return j
        time.sleep(0.05)
    raise AssertionError("job did not finish")

def post(c, **kw):
    files = kw.pop("file", None)
    return c.post("/api/jobs", data={k: str(v) for k, v in kw.items()}, files=files)

results = []
def check(name, fn):
    try: fn(); results.append((name, True, ""))
    except Exception as e:
        import traceback; results.append((name, False, f"{type(e).__name__}: {e}\n{traceback.format_exc()[-600:]}"))

with TestClient(main.app) as c:
    S = {}
    def t_catalog_and_health():
        cat = c.get("/api/catalog").json(); assert "Mathematics" in cat["subjects_uk"] and cat["limits"]["max_questions"] == 15
        assert any(v["topic"] == "fractions" and v["year_group"] == "Year 8" for v in cat["verified"])
        assert any(v["topic"] == "fractions" and v["year_group"] == "Year 6" for v in cat["verified"]), "Year 6 fractions must be catalogued"
        assert all(y in [yy for st in cat["years"] for yy in st["years"]] for y in ("Year 1", "Year 13")) and "AQA" not in json.dumps(cat), "national curriculum only, Years 1-13"
        assert cat["topics"]["Mathematics|KS2"] and "Biology|Post-16" in cat["topics"]
        h = c.get("/api/health").json(); assert h["provider"] == "groq" and h["key_configured"] is True and "gsk_" not in json.dumps(h)
        ic = h["independent_check"]; names = [p["name"] for p in h["providers"] if p["key_configured"]]
        assert ic["ok"] == (len(names) >= 2) and not ic["paused"], ic
        os.environ["GEMINI_API_KEY"] = "test-key-not-used"     # a second provider with a key, so pausing one leaves one
        names = [p["name"] for p in c.get("/api/health").json()["providers"] if p["key_configured"]]
        try:
            from datetime import datetime, timedelta, timezone
            until = (datetime.now(timezone.utc) + timedelta(hours=2)).isoformat(timespec="seconds")
            for n in names[1:]: main.db.block_provider(n, until, "daily quota reached (test)")
            ic2 = c.get("/api/health").json()["independent_check"]
            assert len(names) >= 2 and not ic2["ok"] and len(ic2["usable"]) == 1 and ic2["back_at"] == until, (names, ic2)
        finally:
            main.db.x("DELETE FROM provider_state"); os.environ.pop("GEMINI_API_KEY", None)
        assert c.get("/").status_code == 200 and "UK MCQ" in c.get("/").text
    def t_uk_maths():
        r = post(c, mode="uk", subject="Mathematics", year_group="Year 8", topic="Fractions", difficulty="Medium", n_questions=6).json(); assert r["reused"] is False
        j = wait(c, r["job_id"]); S["uk"] = j; assert j["status"] == "done", j.get("error")
        qs = j["questions"]; dec = {q["decision"] for q in qs}
        assert "rejected" in dec, "wrong-key items must be rejected by the Fraction engine"
        assert all(q["human_review_required"] for q in qs)
        kept = [q for q in qs if q["decision"] != "rejected"]; assert kept and all(q["curriculum_statement_verified"] for q in kept)
        for q in qs:
            if q["decision"] == "rejected": assert any(ch["name"] == "recompute" and ch["level"] == "fail" for ch in q["checks"])
        agents = [e["agent"] for e in j["events"]]
        for a in ("Router", "Curriculum mapper", "Curriculum verifier", "Researcher", "Question writer", "Maths verifier", "Quality gatekeeper", "Librarian"): assert a in agents, (a, agents)
        assert j["llm_calls"] >= 4 and j["tokens"] > 0
    def t_reuse_exact_zero_calls():
        n0 = len(REQ); r = post(c, mode="uk", subject="Mathematics", year_group="Year 8", topic="Fractions", difficulty="Medium", n_questions=5).json()
        assert r["reused"] is True and r["match"] == "exact" and r["job_id"] == S["uk"]["id"] and r["tokens_saved"] > 0, (r, S["uk"]["id"], S["uk"]["n_have"]); assert len(REQ) == n0, "reuse must make zero Groq requests"
    def t_reuse_similar_topic():
        n0 = len(REQ); r = post(c, mode="uk", subject="Mathematics", year_group="Year 8", topic="  FRACTIONS!! ", difficulty="Medium", n_questions=4).json()
        assert r["reused"] is True and len(REQ) == n0
    def t_new_when_more_needed():
        r = post(c, mode="uk", subject="Mathematics", year_group="Year 8", topic="Fractions", difficulty="Medium", n_questions=15).json(); assert r["reused"] is False; assert wait(c, r["job_id"])["status"] == "done"
    def t_different_params_not_reused():
        r = post(c, mode="uk", subject="Mathematics", year_group="Year 8", topic="Fractions", difficulty="Hard", n_questions=3).json(); assert r["reused"] is False; assert wait(c, r["job_id"])["status"] == "done"
    def t_field_mode_human_review_only():
        r = post(c, mode="field", subject="Biology", year_group="Undergraduate", topic="Cell respiration", difficulty="Medium", n_questions=4, book="Campbell Biology").json()
        j = wait(c, r["job_id"]); assert j["status"] == "done", j.get("error"); qs = [q for q in j["questions"] if q["decision"] != "rejected"]
        assert qs and all(q["decision"] == "needs_human_review" for q in qs) and not any(q["curriculum_statement_verified"] for q in qs)
        assert any(ch["name"] == "recompute" and ch["level"] == "warn" for ch in qs[0]["checks"])
    def t_pdf_flow():
        pdf = make_pdf(); r = post(c, mode="pdf", subject="Biology", year_group="Year 10", topic="Photosynthesis", difficulty="Medium", n_questions=4, file={"file": ("bio.pdf", pdf, "application/pdf")}).json()
        assert r["reused"] is False; j = wait(c, r["job_id"]); assert j["status"] == "done", j.get("error")
        assert any(e["agent"] == "PDF reader" for e in j["events"]); qs = [q for q in j["questions"] if q["decision"] != "rejected"]
        assert qs and all(q["decision"] == "needs_human_review" for q in qs) and all(q["curriculum_statement_id"] == "USER-OBJ" for q in qs)
        n0 = len(REQ); r2 = post(c, mode="pdf", subject="Biology", year_group="Year 10", topic="Photosynthesis", difficulty="Medium", n_questions=3, file={"file": ("renamed.pdf", pdf, "application/pdf")}).json()
        assert r2["reused"] is True and r2["job_id"] == r["job_id"] and len(REQ) == n0, "same file bytes under another name must be served from the library"
        r3 = post(c, mode="pdf", subject="Biology", year_group="Year 10", topic="Photosynthesis", difficulty="Medium", n_questions=3, pages="1-2", file={"file": ("bio.pdf", pdf, "application/pdf")}).json()
        assert r3["reused"] is False; wait(c, r3["job_id"])
        assert (TMP / "uploads").exists() and len(list((TMP / "uploads").glob("*.pdf"))) >= 1
    def t_pdf_rejections():
        r = post(c, mode="pdf", subject="X", year_group="Year 7", topic="", difficulty="Medium", n_questions=4, file={"file": ("a.pdf", make_pdf(2, text=False), "application/pdf")}); assert r.status_code == 400 and "scan" in r.json()["detail"].lower()
        r = post(c, mode="pdf", subject="X", year_group="Year 7", topic="", difficulty="Medium", n_questions=4, file={"file": ("a.pdf", b"not a pdf at all", "application/pdf")}); assert r.status_code == 400
        r = post(c, mode="pdf", subject="X", year_group="Year 7", topic="", difficulty="Medium", n_questions=4); assert r.status_code == 400
        r = post(c, mode="pdf", subject="X", year_group="Year 7", topic="", difficulty="Medium", n_questions=4, pages="900", file={"file": ("b.pdf", make_pdf(2), "application/pdf")}); assert r.status_code == 400
    def t_validation():
        assert post(c, mode="uk", subject="Mathematics", year_group="Year 99", topic="x", n_questions=5).status_code == 400
        assert post(c, mode="uk", subject="Mathematics", year_group="Year 8", topic="", n_questions=5).status_code == 400
        assert post(c, mode="bogus", subject="a", year_group="b", topic="c").status_code == 400
        assert post(c, mode="uk", subject="Mathematics", year_group="Year 8", topic="x", difficulty="Insane").status_code == 400
    def t_quota_error_is_clear():
        MODE["fail_daily"] = True
        try:
            r = post(c, mode="uk", subject="Mathematics", year_group="Year 9", topic="Algebra", difficulty="Easy", n_questions=3).json(); j = wait(c, r["job_id"])
            assert j["status"] == "error" and "daily" in j["error"].lower(), j["error"]
        finally: MODE["fail_daily"] = False; c.post("/api/providers/groq/unblock")
    def t_review_export_stats():
        qs = [q for q in S["uk"]["questions"] if q["decision"] != "rejected"]; rid = qs[0]["row_id"]
        assert c.post(f"/api/questions/{rid}/review", json={"status": "approved", "note": "=HYPERLINK(\"http://x\")"}).status_code == 200
        assert c.post(f"/api/questions/{rid}/review", json={"status": "published"}).status_code == 400
        csvt = c.get(f"/api/jobs/{S['uk']['id']}/export?format=csv&approved_only=true").text; rows = csvt.strip().splitlines(); assert len(rows) == 2, rows
        assert "'=HYPERLINK" in csvt, "formula injection must be neutralised"
        js = c.get(f"/api/jobs/{S['uk']['id']}/export?format=json").json(); assert js and all(q["decision"] != "rejected" for q in js)
        st = c.get("/api/stats").json(); assert st["reuse_count"] >= 2 and st["tokens_saved"] > 0 and st["approved"] == 1
        lib = c.get("/api/jobs?q=fractions").json(); assert lib and all("params" not in x for x in lib)
        assert c.delete(f"/api/jobs/{lib[-1]['id']}").status_code == 200
    def t_no_key_message():
        old = os.environ.pop("GROQ_API_KEY"); 
        try:
            r = post(c, mode="uk", subject="Mathematics", year_group="Year 7", topic="Ordering numbers", difficulty="Easy", n_questions=3); assert r.status_code == 503 and "GROQ_API_KEY" in r.json()["detail"]
            assert c.get("/api/jobs").status_code == 200           # library still works without a key
        finally: os.environ["GROQ_API_KEY"] = old
    def t_key_never_leaks():
        blob = json.dumps(c.get("/api/health").json()) + json.dumps(c.get("/api/jobs").json()) + json.dumps(c.get(f"/api/jobs/{S['uk']['id']}").json())
        assert "gsk_TEST_ONLY_KEY" not in blob
        for f in TMP.rglob("*"):
            if f.is_file() and f.suffix in (".json", ".txt", ".sqlite3", ".csv"): assert b"gsk_TEST_ONLY_KEY" not in f.read_bytes(), f

    def t_agent_runs_audit_trail():
        runs = S["uk"]["agent_runs"]; names = [r["agent"] for r in runs]
        assert len(runs) == 17 and names[0] == "Router" and names[-1] == "Librarian", names
        by = {r["agent"]: r for r in runs}
        assert by["PDF reader"]["status"] == "skipped" and by["Evidence builder"]["status"] == "skipped" and by["Library matcher"]["status"] == "done" and by["Second reviewer"]["status"] in ("done", "skipped")
        for a in ("Question writer", "Blind solver", "Reviewer", "Researcher"): assert by[a]["uses_llm"] and by[a]["llm_calls"] >= 1 and by[a]["provider"] == "groq", (a, by[a])
        for a in ("Router", "Curriculum mapper", "Library matcher", "Maths verifier", "Deduplicator", "Quality gatekeeper", "Librarian"): assert not by[a]["uses_llm"] and by[a]["llm_calls"] == 0, a
        assert sum(r["llm_calls"] for r in runs) == S["uk"]["llm_calls"]
        assert len(c.get("/api/agents").json()) == 17
    def t_year6_fractions_is_catalogued_and_live_checked():
        r = post(c, mode="uk", subject="Mathematics", year_group="Year 6", topic="Fractions", difficulty="Medium", n_questions=8).json(); j = wait(c, r["job_id"]); assert j["status"] == "done", j.get("error"); S["y6"] = j
        ev = " ".join(e["message"] for e in j["events"]); assert "candidate statement" in ev and "matched word for word" in ev, ev
        kept = [q for q in j["questions"] if q["decision"] != "rejected"]; assert kept and all(q["curriculum_statement_id"].startswith("Y6-") for q in kept)
        assert all(q["curriculum_statement_verified"] for q in kept)
        assert not any(q["curriculum_statement_id"] == "Y6-FRAC-DIV" for q in j["questions"]), "a statement that is not on GOV.UK must never anchor questions"
        n0 = len(REQ); r2 = post(c, mode="uk", subject="Mathematics", year_group="Year 6", topic="Percentages", difficulty="Medium", n_questions=3).json(); j2 = wait(c, r2["job_id"])
        assert any("stored result" in e["message"] or "matched word" in e["message"] for e in j2["events"])
    def t_non_ascii_survives_everything():
        jid = next(x["id"] for x in c.get("/api/jobs").json() if x["status"] == "done" and x["mode"] == "uk" and x["n_have"] > 0)
        j = c.get(f"/api/jobs/{jid}").json(); assert any("\u2011" in q["stem"] for q in j["questions"])
        csvt = c.get(f"/api/jobs/{jid}/export?format=csv").content.decode("utf-8"); assert "\u2011" in csvt
        jd = TMP / "jobs" / str(jid); assert "\u2011" in (jd / "questions.json").read_text(encoding="utf-8") and (jd / "manifest.json").exists() and (jd / "review_queue.csv").exists()
    def t_source_never_opens_text_files_without_utf8():
        bad = []
        for f in (ROOT / "app").glob("*.py"):
            for n in ast.walk(ast.parse(f.read_text(encoding="utf-8"))):
                if not isinstance(n, ast.Call): continue
                fn = n.func; kws = {k.arg for k in n.keywords}
                if isinstance(fn, ast.Attribute) and fn.attr in ("read_text", "write_text") and "encoding" not in kws: bad.append(f"{f.name}:{n.lineno} {fn.attr}")
                if isinstance(fn, ast.Name) and fn.id == "open":
                    mode = n.args[1].value if len(n.args) > 1 and isinstance(n.args[1], ast.Constant) else next((k.value.value for k in n.keywords if k.arg == "mode"), "r")
                    if "b" not in str(mode) and "encoding" not in kws: bad.append(f"{f.name}:{n.lineno} open")
        assert not bad, f"text I/O without encoding='utf-8' (breaks on Windows): {bad}"
    def t_failover_groq_to_huggingface():
        os.environ["HF_TOKEN"] = "hf_TEST_ONLY_TOKEN"; MODE["fail_daily"] = True; MODE["hf_no_json_mode"] = True; n_hf = len(HF_REQ)
        try:
            r = post(c, mode="uk", subject="Mathematics", year_group="Year 5", topic="Fractions", difficulty="Easy", n_questions=4).json(); j = wait(c, r["job_id"])
            assert j["status"] == "done", j.get("error")
            by = {x["agent"]: x for x in j["agent_runs"]}
            assert by["Question writer"]["provider"] == "huggingface" and by["Blind solver"]["provider"] == "huggingface", by
            ev = " ".join(e["message"] for e in j["events"]); assert "Web research was not available" in ev, ev
            assert any("Groq" in w for w in j["llm_warnings"]), j["llm_warnings"]
            new = HF_REQ[n_hf:]; assert new and all("tools" not in b for b in new)
            assert "response_format" in new[0] and all("response_format" not in b for b in new[1:]), "no JSON mode on this provider: fall back to schema-in-prompt after the first 400"
            assert any(q["decision"] != "rejected" for q in j["questions"])
            h = c.get("/api/health").json(); g = next(p for p in h["providers"] if p["name"] == "groq"); assert g["blocked_until"] and "daily" in g["reason"], g
            assert "hf_TEST_ONLY_TOKEN" not in json.dumps(h) + json.dumps(j)
            assert c.post("/api/providers/groq/unblock").status_code == 200 and not next(p for p in c.get("/api/health").json()["providers"] if p["name"] == "groq")["blocked_until"]
        finally:
            MODE["fail_daily"] = False; MODE["hf_no_json_mode"] = False; os.environ.pop("HF_TOKEN", None); c.post("/api/providers/groq/unblock")
    def t_all_providers_paused_is_clear():
        os.environ["HF_TOKEN"] = "hf_TEST_ONLY_TOKEN"; MODE["fail_daily"] = True; MODE["hf_fail"] = True
        try:
            r = post(c, mode="uk", subject="Mathematics", year_group="Year 4", topic="Fractions", difficulty="Easy", n_questions=3).json(); j = wait(c, r["job_id"])
            assert j["status"] == "error" and ("paused" in j["error"] or "daily" in j["error"].lower() or "monthly" in j["error"].lower() or "rate limit" in j["error"].lower()), j["error"]
        finally:
            MODE["fail_daily"] = False; MODE["hf_fail"] = False; os.environ.pop("HF_TOKEN", None)
            for n in ("groq", "huggingface"): c.post(f"/api/providers/{n}/unblock")

    def t_second_reviewer_filters_but_never_approves():
        r = post(c, mode="field", subject="Biology", year_group="Undergraduate", topic="Enzyme kinetics", difficulty="Medium", n_questions=8, book="Campbell Biology").json()
        j = wait(c, r["job_id"]); assert j["status"] == "done", j.get("error"); by = {x["agent"]: x for x in j["agent_runs"]}
        assert len(c.get("/api/agents").json()) == 17 and by["Second reviewer"]["status"] == "done" and by["Second reviewer"]["llm_calls"] >= 1 and by["Second reviewer"]["provider"] == "groq"
        kept = [q for q in j["questions"] if q["decision"] != "rejected"]; labels = [(q.get("second_opinion") or {}).get("label") for q in kept]
        assert labels and all(l in ("pass", "doubtful") for l in labels) and "pass" in labels and "doubtful" in labels, labels
        assert all(q["review_status"] == "pending" for q in kept), "the reviewer must never approve anything"
        rej = [q for q in j["questions"] if q["decision"] == "rejected"]; assert any(ch["name"] == "second_reviewer" and ch["level"] == "fail" for q in rej for ch in q["checks"]), "a fail must reject the question"
        assert any("Two options" in q["second_opinion"]["reason"] for q in kept if (q.get("second_opinion") or {}).get("label") == "doubtful")
        S["field"] = j
    def t_bulk_approve_is_a_person_click_and_limited():
        j = S["field"]; npass = sum(1 for q in j["questions"] if q["decision"] != "rejected" and q["second_opinion"]["label"] == "pass")
        assert c.post(f"/api/jobs/{j['id']}/bulk-review", json={"status": "approved", "labels": ["bogus"]}).status_code == 400
        ch = c.post(f"/api/jobs/{j['id']}/bulk-review", json={"status": "approved", "labels": ["pass"]}).json()["changed"]; assert ch == npass and ch >= 1, (ch, npass)
        after = c.get(f"/api/jobs/{j['id']}").json()["questions"]
        assert all((q["review_status"] == "approved") == (q["second_opinion"]["label"] == "pass") for q in after if q["decision"] != "rejected"), "doubtful ones must stay pending"
    def t_second_reviewer_uses_a_different_provider_and_checks_pdf_quotes():
        os.environ["HF_TOKEN"] = "hf_TEST_ONLY_TOKEN"
        try:
            pdf = make_pdf(2); n_hf = len(HF_REQ)
            r = post(c, mode="pdf", subject="Biology", year_group="Year 11", topic="Chlorophyll", difficulty="Medium", n_questions=8, file={"file": ("chloro.pdf", pdf, "application/pdf")}).json()
            j = wait(c, r["job_id"]); assert j["status"] == "done", j.get("error"); by = {x["agent"]: x for x in j["agent_runs"]}
            assert by["Question writer"]["provider"] == "groq" and by["Second reviewer"]["provider"] == "huggingface", (by["Question writer"]["provider"], by["Second reviewer"]["provider"])
            kept = [q for q in j["questions"] if q["decision"] != "rejected"]; sec = [q["second_opinion"] for q in kept]
            assert any(s["label"] == "pass" and "photosynthesis" in s["quote"].lower() for s in sec), "a pass must carry a quote that really is in the document"
            bad = [s for s in sec if "invented" in s["quote"]]; assert not bad, "an invented quote must never be kept"
            assert any(s["label"] == "doubtful" and "could not quote" in s["reason"] for s in sec), sec
            assert len(HF_REQ) > n_hf
        finally: os.environ.pop("HF_TOKEN", None)
    def t_library_matcher_reuses_and_carries_approval():
        y6 = S["y6"]; q0 = next(q for q in y6["questions"] if q["decision"] != "rejected")
        assert c.post(f"/api/questions/{q0['row_id']}/review", json={"status": "approved", "note": ""}).status_code == 200
        n0 = len(REQ); r = post(c, mode="uk", subject="Mathematics", year_group="Year 6", topic="Adding fractions", difficulty="Medium", n_questions=5).json()
        assert r["reused"] is False; j = wait(c, r["job_id"]); assert j["status"] == "done", j.get("error")
        assert len(REQ) == n0, "everything was already in the library: zero model requests"
        by = {x["agent"]: x for x in j["agent_runs"]}; assert by["Question writer"]["status"] == "skipped" and by["Researcher"]["status"] == "skipped" and by["Librarian"]["status"] == "done"
        assert j["n_have"] == 5 and j["counts"]["reused_from_library"] == 5 and j["tokens"] == 0
        assert any(q["review_status"] == "approved" for q in j["questions"]), "an approval you gave must follow the question into new sets"
        assert any("already exist in the library" in e["message"] for e in j["events"])
        n1 = len(REQ); r = post(c, mode="uk", subject="Mathematics", year_group="Year 6", topic="Adding fractions", difficulty="Medium", n_questions=14).json(); j2 = wait(c, r["job_id"])
        assert j2["status"] == "done" and len(REQ) > n1 and j2["counts"]["reused_from_library"] >= 5 and any("Generating" in e["message"] for e in j2["events"]), (j2["counts"], j2.get("error"))
        assert {q["question_id"] for q in j2["questions"]}.__len__() == len(j2["questions"]), "no duplicate questions inside one set"
    def t_pdf_text_and_web_research_are_stored_once():
        pdf = make_pdf(); st0 = c.get("/api/stats").json(); assert st0["docs_stored"] >= 1
        r = post(c, mode="pdf", subject="Biology", year_group="Year 10", topic="Chloroplasts and glucose", difficulty="Medium", n_questions=3, file={"file": ("bio.pdf", pdf, "application/pdf")}).json()
        j = wait(c, r["job_id"]); assert j["status"] == "done", j.get("error"); assert any("already stored in the library" in e["message"] for e in j["events"]), [e["message"] for e in j["events"]]
        n_search = sum(1 for b in REQ if "tools" in b)
        r = post(c, mode="field", subject="Biology", year_group="Undergraduate", topic="Enzyme kinetics", difficulty="Hard", n_questions=4, book="Campbell Biology").json(); j = wait(c, r["job_id"]); assert j["status"] == "done", j.get("error")
        assert any("Reused saved research" in e["message"] for e in j["events"]), [e["message"] for e in j["events"]]
        assert sum(1 for b in REQ if "tools" in b) == n_search, "no new web search for a topic that was already researched"
        assert c.get("/api/stats").json()["evidence_cached"] >= 1
    def t_chat_parser_endpoint_costs_zero_tokens():
        n0, h0 = len(REQ), len(HF_REQ)
        def P(text, f=False): return c.post("/api/parse", json={"text": text, "has_file": f}).json()
        a = P("Give me 10 hard Year 9 science questions on cells for revision"); assert (a["mode"], a["subject"], a["year_group"], a["topic"], a["n_questions"], a["difficulty"]) == ("uk", "Science", "Year 9", "Cells", 10, "Hard") and a["understood"]
        b = P("year 6 fractions"); assert b["subject"] == "Mathematics" and b["topic"] == "Fractions" and b["year_group"] == "Year 6"
        d = P("science year 11 forces"); assert d["missing"] == ["subject"] and "Biology" in d["notes"][-1]
        e = P("hello"); assert not e["understood"] and set(e["missing"]) == {"subject", "year_group"} and "Which subject?" in e["reply"]
        g = P("some questions on photosynthesis", True); assert g["mode"] == "pdf" and g["topic"] == "Photosynthesis"
        h = P("12 maths mcqs on adding fractions for Year 6 homework"); assert h["n_questions"] == 12 and h["purpose"] == "Assignment or homework" and h["topic"] == "Adding Fractions"
        k = P("20 questions on fractions year 6 maths"); assert k["n_questions"] == 15 and any("became 15" in x for x in k["notes"])
        assert len(REQ) == n0 and len(HF_REQ) == h0
    def t_every_request_is_groq_json_or_search():
        assert REQ and all(("tools" in r) != ("response_format" in r) for r in REQ), "search and JSON mode must never share a request"
        assert all(r["model"] in ("openai/gpt-oss-120b", "openai/gpt-oss-20b") for r in REQ) and any(r["model"] == "openai/gpt-oss-120b" for r in REQ), "questions are written with gpt-oss-120b by default"
    def t_rag_stores_vectors_once_and_finds_the_right_chunk():
        import numpy as np
        from app import rag
        from app.db import DB
        d = DB(TMP / "rag.sqlite3")
        texts = ["Volcanoes erupt when magma rises through the crust and lava flows from the vent.", "Chloroplasts absorb light so plants can make glucose in photosynthesis.",
                 "The Tudors ruled England from 1485 and Henry VIII broke with Rome.", "A fraction has a numerator above the line and a denominator below it."]
        ch = [core.EvidenceChunk(chunk_id=f"c{i}", source_id="S", text=t) for i, t in enumerate(texts)]
        top, info = rag.retrieve(d, "how plants make glucose using light", ch, 2); assert top[0].chunk_id == "c1", [x.chunk_id for x in top]; assert info["new_vectors"] >= 4
        top2, info2 = rag.retrieve(d, "how plants make glucose using light", ch, 2); assert info2["new_vectors"] == 0, "vectors are stored: never embedded twice"
        assert d.one("SELECT COUNT(*) c FROM chunk_vectors")["c"] >= 5
        v, _ = rag.embed_cached(d, ["abc def"]); assert abs(float(np.linalg.norm(v[0])) - 1) < 1e-4
    def t_pdf_questions_keep_page_numbers_and_stored_evidence():
        words = ["mitochondria","chloroplast","enzyme","membrane","glucose","oxygen","nucleus","ribosome","vacuole","cytoplasm","osmosis","diffusion","protein","carbon","stomata","xylem","phloem","lipid","starch","chlorophyll"]
        d = pymupdf.open()
        for pg_i in range(4):
            pg = d.new_page()
            for i in range(8):
                k = pg_i * 8 + i; pg.insert_text((50, 60 + i * 80), f"Correct fact {k}: the {words[k % 20]} does this job in a re-usable living cell, for question {k}.", fontsize=7)
        pdf = d.tobytes(); d.close()
        r = post(c, mode="pdf", subject="Biology", year_group="Year 10", topic="living cell", difficulty="Medium", n_questions=4, file={"file": ("cellfacts.pdf", pdf, "application/pdf")}).json()
        j = wait(c, r["job_id"]); assert j["status"] == "done", j.get("error")
        assert any("with page numbers" in e["message"] and "(0 with" not in e["message"] for e in j["events"]), "chunks must carry pages"
        kept = [q for q in j["questions"] if q["decision"] != "rejected"]
        sup = [q for q in kept if q["verification"]["grounding"]["status"] == "supported"]; assert sup, [q["verification"].get("grounding") for q in kept]
        e = next(e for e in sup[0]["evidence"] if e["supports"])
        assert isinstance(e["page_start"], int) and 1 <= e["page_start"] <= 4 and e["doc_ref"] == "cellfacts.pdf" and "Correct fact" in e["excerpt"]
        rows = c.get(f"/api/questions/{sup[0]['row_id']}/evidence").json(); assert rows and rows[0]["page_start"] == e["page_start"]
        assert all(not q["verification"]["grounding"]["invalid_ids"] for q in kept)
        assert " p." in c.get(f"/api/jobs/{j['id']}/export?format=csv").text, "the CSV export lists document and page"
    def t_rag_runs_inside_the_pdf_pipeline():
        words = ["volcano magma lava crust vent eruption ash", "photosynthesis chloroplast glucose light chlorophyll stomata", "monarch tudor parliament king crown throne",
                 "numerator denominator fraction simplify equivalent", "river erosion delta meander estuary tributary"]
        dd = pymupdf.open()
        for pg in range(5):
            page = dd.new_page()
            for i in range(8):
                w = words[(pg + i) % 5]
                page.insert_text((40, 50 + i * 90), (f"Section {pg}-{i}: " + (w + " ") * 7)[:95]); page.insert_text((40, 62 + i * 90), (w + " facts and notes about " + w.split()[0] + " " + w)[:95])
        pdf = dd.tobytes(); dd.close()
        r = post(c, mode="pdf", subject="Biology", year_group="Year 10", topic="photosynthesis chloroplast glucose", difficulty="Medium", n_questions=4, file={"file": ("many.pdf", pdf, "application/pdf")}).json()
        j = wait(c, r["job_id"]); assert j["status"] == "done", j.get("error"); msgs = [e["message"] for e in j["events"]]
        assert any(m.startswith("RAG searched") for m in msgs), msgs; assert c.get("/api/stats").json()["vectors_stored"] > 0
    def t_trust_levels_and_report_button():
        r0 = post(c, mode="uk", subject="Mathematics", year_group="Year 6", topic="Fractions", difficulty="Easy", n_questions=5).json(); j = wait(c, r0["job_id"]); assert j["status"] == "done", j.get("error")
        S["easy"] = j; qs = j["questions"]
        assert all(q["trust"] in ("ai_verified", "approved", "unverified", "failed", "reported") for q in qs)
        assert all(q["trust"] == "failed" for q in qs if q["decision"] == "rejected")
        ready = [q for q in qs if q["trust"] in ("ai_verified", "approved")]; assert ready, "maths questions that pass every check are ready"
        assert all(q["decision"] == "machine_verified" or (q.get("second_opinion") or {}).get("label") == "pass" or q["review_status"] == "approved" for q in ready)
        victim = ready[0]; assert c.post(f"/api/questions/{victim['row_id']}/report", json={"reason": "key is wrong"}).status_code == 200
        after = {q["row_id"]: q for q in c.get(f"/api/jobs/{S['easy']['id']}").json()["questions"]}; assert after[victim["row_id"]]["trust"] == "reported" and after[victim["row_id"]]["review_note"] == "key is wrong"
        csv_text = c.get(f"/api/jobs/{S['easy']['id']}/export?format=csv&ready_only=true").text; assert victim["stem"] not in csv_text and "trust" in csv_text.splitlines()[0]
        assert not any(x["_reused"] and x["stem"] == victim["stem"] for x in main.db.reusable_questions({**S["easy"]["params"]}, 0, [], 50)) , "a reported question must never be reused"
        assert c.post("/api/questions/999999/report", json={}).status_code == 404
    def t_policy_is_served_stamped_and_applied():
        from app import policy as pol
        p = c.get("/api/policy").json(); assert p["version"] == pol.POLICY_VERSION and len(p["rules"]) >= 5 and p["second_review_must_be_independent"] is True
        qs = S["easy"]["questions"]; fresh = c.get(f"/api/jobs/{S['easy']['id']}").json()["questions"]
        for q in fresh:
            assert q["policy_version"] == pol.POLICY_VERSION and q["trust_reasons"] and q["ai_status"] in ("verified", "unverified", "failed")
            if not q.get("_reused"): assert q["verification"]["writer_provider"] == "groq" and q["verification"]["mode"] == "uk" and q["policy"]["version"] == pol.POLICY_VERSION
        unv = next((q for q in fresh if q["trust"] == "unverified"), None) or next(q for q in fresh if q["trust"] == "ai_verified" and q["review_status"] == "pending")
        before_ai = unv["ai_status"]
        r = c.post(f"/api/questions/{unv['row_id']}/review", json={"status": "approved", "note": "checked"}).json()
        assert r["trust"] == "approved" and r["human_status"] == "approved" and r["ai_status"] == before_ai, "approval answers with the new label, AI status unchanged"
        r = c.post(f"/api/questions/{unv['row_id']}/review", json={"status": "pending", "note": ""}).json(); assert r["trust"] in ("unverified", "ai_verified")
        field = S["field"]["questions"]                                   # field mode, Groq only: the second reviewer is the writer's own provider
        same = [q for q in field if q["decision"] == "needs_human_review" and (q.get("second_opinion") or {}).get("by") == "groq"]
        assert same and all(q["trust"] != "ai_verified" for q in same), "a pass from the writer's own provider is not independent"
    def t_word_questions_get_a_blind_choice_and_a_clean_review():
        MODE["fit_text"] = "Appropriate for Year 9 pupils"
        try:
            r = post(c, mode="field", subject="Biology", year_group="Year 9", topic="cell organelles blind choice", difficulty="Medium", n_questions=4).json()
            j = wait(c, r["job_id"]); assert j["status"] == "done", j.get("error")
        finally: MODE.pop("fit_text", None)
        kept = [q for q in j["questions"] if q["decision"] != "rejected"]; assert kept
        for q in kept:
            b = q["verification"]["blind_solve"]; assert b["status"] == "ok" and b["value"]["letter"] in "ABCD", b
            assert any(x["name"] == "blind_solve" and x["level"] == "pass" for x in q["checks"]), "the independent model picked the marked answer"
            assert not any(x.startswith(("judge", "blind_solve", "answer_conflict")) for x in q["verification_blockers"]), q["verification_blockers"]
        assert any("chosen from shuffled options" in e["message"] or "Blind solve" in e["message"] for e in j["events"])
        MODE["choose_wrong"] = True
        import shutil; shutil.rmtree(main.DATA / "cache", ignore_errors=True)   # same fake questions as above: drop cached checker replies so the new pick is used
        try:
            r = post(c, mode="field", subject="Biology", year_group="Year 9", topic="cell organelles wrong pick", difficulty="Medium", n_questions=3).json()
            j = wait(c, r["job_id"])
        finally: MODE.pop("choose_wrong", None)
        kept = [q for q in j["questions"] if q["decision"] != "rejected"]
        assert kept and all(any(x.startswith("answer_conflict") for x in q["verification_blockers"]) and q["trust"] != "ai_verified" for q in kept)
    def t_make_new_questions_ignores_the_library():
        a = post(c, mode="field", subject="Biology", year_group="Year 9", topic="fresh set check", difficulty="Easy", n_questions=3).json(); wait(c, a["job_id"])
        same = post(c, mode="field", subject="Biology", year_group="Year 9", topic="fresh set check", difficulty="Easy", n_questions=3).json()
        assert same["reused"] and same["job_id"] == a["job_id"], "normally the library answers for free"
        new = post(c, mode="field", subject="Biology", year_group="Year 9", topic="fresh set check", difficulty="Easy", n_questions=3, force="true").json()
        assert not new.get("reused") and new["job_id"] != a["job_id"]
        j = wait(c, new["job_id"]); assert j["status"] == "done" and j["counts"]["reused_from_library"] == 0
        assert any("library is not used" in e["message"] for e in j["events"])
    def t_all_three_levels_makes_a_group_and_reuses_what_exists():
        n0 = len(REQ); r = post(c, mode="uk", subject="Mathematics", year_group="Year 6", topic="Fractions", difficulty="All", n_questions=5).json()
        assert len(r["group"]) == 3
        js = [wait(c, i) for i in r["group"]]; assert all(j["status"] == "done" for j in js), [j.get("error") for j in js]
        lv = js[0]["levels"]; assert [x["difficulty"] for x in lv] == ["Easy", "Medium", "Hard"] and {x["id"] for x in lv} == set(r["group"])
        assert sorted(j["params"]["difficulty"] for j in js) == ["Easy", "Hard", "Medium"], "one job per level"
        assert js[0]["id"] == S["easy"]["id"], "the Easy set already in the library is reused, not regenerated"
        assert c.post("/api/jobs", data={"mode": "uk", "subject": "Mathematics", "year_group": "Year 6", "topic": "Fractions", "difficulty": "Impossible", "n_questions": "4"}).status_code == 400
        # the question paper puts every level of the group together, numbered, in Easy -> Medium -> Hard order
        pa = c.get(f"/api/jobs/{js[1]['id']}/paper?include=all").json()
        assert [x["level"] for x in pa["sections"]] == [l for l in ("Easy", "Medium", "Hard") if pa["counts"].get(l)] and pa["total"] == sum(pa["counts"].values()) > 0, pa["counts"]
        assert [q["n"] for s_ in pa["sections"] for q in s_["questions"]] == list(range(1, pa["total"] + 1))
        md = c.get(f"/api/jobs/{js[0]['id']}/paper?include=all&format=md")
        assert md.status_code == 200 and "attachment" in md.headers["content-disposition"] and "## Section 1:" in md.text and "Correct answer:" in md.text
        assert "Correct answer:" not in c.get(f"/api/jobs/{js[0]['id']}/paper?include=all&format=md&answers=false").text
        assert c.get("/api/jobs/999999/paper").status_code == 404
    def t_checkers_prefer_a_different_provider_than_the_writer():
        os.environ["HF_TOKEN"] = "hf_TEST_ONLY_TOKEN"
        try:
            r = post(c, mode="pdf", subject="Biology", year_group="Year 12", topic="Glucose storage", difficulty="Hard", n_questions=5, file={"file": ("g.pdf", make_pdf(2), "application/pdf")}).json()
            j = wait(c, r["job_id"]); assert j["status"] == "done", j.get("error"); by = {x["agent"]: x for x in j["agent_runs"]}
            assert by["Question writer"]["provider"] == "groq"
            used = [by[a]["provider"] for a in ("Blind solver", "Reviewer", "Second reviewer") if by[a]["status"] == "done" and by[a]["llm_calls"]]
            assert used and all(p == "huggingface" for p in used), used
        finally: os.environ.pop("HF_TOKEN", None)
    def t_evaluation_measures_the_checks():
        from app import evaluation as E
        tpl = E.export_template(main.db, 50); assert tpl and all("fp" in t and t["human_label"] == "" for t in tpl)
        assert not any(k in t for t in tpl for k in ("trust", "ai_status", "checks", "decision")), "labelling is blind: no AI result in the template"
        qs = E._questions(main.db)
        for t in tpl: t["human_label"] = "wrong" if qs[t["fp"]]["ai_status"] == "failed" else "correct"
        r = E.evaluate(main.db, tpl); assert r["labelled"] == len(tpl) and r["bad_caught"]["pct"] in (100.0, None), r
        if r["precision_ai_verified"]["n"]: assert r["precision_of_ready_pct"] == 100.0
        tpl[0]["human_label"] = ""; assert E.evaluate(main.db, tpl)["skipped"] == 1
        # the app flow: blind next question -> label -> report -> saved run -> markdown
        n0 = c.get("/api/benchmark/next").json(); assert "fp" in n0 and "ai_status" not in n0 and "trust" not in n0 and "checks" not in n0
        assert c.post("/api/benchmark/label", json={"fp": n0["fp"], "label": "maybe"}).status_code == 400
        assert c.post("/api/benchmark/label", json={"fp": n0["fp"], "label": "flawed", "reason": "two answers fit"}).json()["labelled"] == 1
        n1 = c.get("/api/benchmark/next").json(); assert n1.get("fp") != n0["fp"]
        assert c.get("/api/benchmark/next", params={"skip": n1["fp"]}).json().get("fp") != n1["fp"], "skip works"
        rep = c.get("/api/benchmark").json(); assert rep["labelled"] == 1 and rep["confusion"]
        assert c.post("/api/benchmark/runs", json={"note": "first"}).status_code == 200 and c.get("/api/benchmark/runs").json()[-1]["note"] == "first"
        md = c.get("/api/benchmark/report.md").text; assert "Precision of AI-verified" in md and "first" not in md.split("## Saved runs")[0]
        main.db.x("DELETE FROM gold_labels"); main.db.x("DELETE FROM benchmark_runs")
    def t_chat_understands_all_levels_and_counts():
        P = lambda t: c.post("/api/parse", json={"text": t, "has_file": False}).json()
        a = P("10 Year 6 fraction questions"); assert a["n_questions"] == 10 and a["year_group"] == "Year 6"
        b = P("8 year 9 biology questions on cells at all three levels"); assert b["difficulty"] == "All" and b["topic"] == "Cells" and "each level" in b["reply"], b
    def t_huggingface_402_pauses_it_and_the_job_continues_on_groq():
        os.environ["HF_TOKEN"] = "hf_TEST_ONLY_TOKEN"; MODE["hf_402"] = True
        try:
            r = post(c, mode="pdf", subject="Biology", year_group="Year 9", topic="Leaf structure", difficulty="Easy", n_questions=4, file={"file": ("leaf.pdf", make_pdf(2), "application/pdf")}).json()
            j = wait(c, r["job_id"]); assert j["status"] == "done", j.get("error")
            hf = next(p for p in c.get("/api/health").json()["providers"] if p["name"] == "huggingface")
            assert hf["blocked_until"] and "no credits" in hf["reason"], hf
            assert any("Hugging Face" in w for w in j["llm_warnings"]), j["llm_warnings"]
        finally: MODE["hf_402"] = False; os.environ.pop("HF_TOKEN", None); main.db.unblock_provider("huggingface")
    def t_four_agents_own_every_step():
        t = c.get("/api/teams").json(); assert [x["name"] for x in t] == ["Reader", "Curriculum scout", "Writer", "Verifier"] and sorted(x["number"] for x in t) == [1, 2, 3, 4]
        ag = c.get("/api/agents").json(); assert len(ag) == 17 and all(a["team"] in {"reader", "scout", "writer", "verifier"} for a in ag)
        assert sorted(s for x in t for s in x["steps"]) == sorted(a["name"] for a in ag)
    def t_gemini_is_a_default_provider_and_the_adapter_works_against_a_fake_sdk():
        import sys, types as _t
        from pydantic import BaseModel
        from app import providers as pv
        from app.gemini_llm import GeminiLLM
        saved = {k: os.environ.pop(k, None) for k in ("LLM_PROVIDERS", "LLM_PROVIDER")}
        try: assert pv.configured_names() == ["groq", "gemini", "mistral", "nvidia", "cloudflare", "openrouter"]
        finally:
            for k, v in saved.items():
                if v is not None: os.environ[k] = v
        class Cfg:
            def __init__(self, **kw): self.kw = kw
        script = []; seen = []
        class ApiErr(Exception):
            def __init__(self, code, msg): super().__init__(msg); self.code = code
        class Models:
            def generate_content(self, model, contents=None, config=None):
                seen.append((model, config.kw)); nxt = script.pop(0)
                if isinstance(nxt, Exception): raise nxt
                return nxt
        class Client:
            def __init__(self, api_key=None): assert api_key == "AIza-test"; self.models = Models()
        genai = _t.ModuleType("google.genai"); genai.Client = Client
        types = _t.ModuleType("google.genai.types"); types.GenerateContentConfig = Cfg; types.Tool = lambda **kw: ("tool", kw); types.GoogleSearch = lambda: "gs"
        google = _t.ModuleType("google"); google.genai = genai; genai.types = types
        old = {k: sys.modules.get(k) for k in ("google", "google.genai", "google.genai.types")}
        sys.modules.update({"google": google, "google.genai": genai, "google.genai.types": types})
        try:
            class Out(BaseModel):
                answer: str
            R = lambda text="", cands=None, tok=7: _t.SimpleNamespace(text=text, usage_metadata=_t.SimpleNamespace(total_token_count=tok), candidates=cands or [])
            g = GeminiLLM("gemini-test", TMP / "gem-cache", api_key="AIza-test", max_calls=10)
            script[:] = [R("not json"), R('{"answer": "ok"}')]
            o = g.structured("prompt A", Out, system="sys"); assert o.answer == "ok" and g.calls == 2 and g.tokens_used == 14, (g.calls, g.tokens_used)
            assert seen[-1][1]["response_mime_type"] == "application/json" and seen[-1][1]["response_schema"] is Out
            g.structured("prompt A", Out, system="sys"); assert g.cache_hits == 1 and g.calls == 2, "an identical request is answered from the cache"
            gm = _t.SimpleNamespace(grounding_chunks=[_t.SimpleNamespace(web=_t.SimpleNamespace(uri="https://www.gov.uk/x", title="gov.uk"))])
            script[:] = [R("report text", cands=[_t.SimpleNamespace(grounding_metadata=gm)])]
            rep = g.search_report("find sources", "sys"); assert rep["sources"] == [{"uri": "https://www.gov.uk/x", "title": "gov.uk"}] and rep["text"] == "report text"
            script[:] = [R("no sources", cands=[_t.SimpleNamespace(grounding_metadata=None)])]
            try: g.search_report("another", "sys"); raise AssertionError("must refuse research without sources")
            except RuntimeError: pass
            script[:] = [ApiErr(400, "API key not valid. Please pass a valid API key.")]
            try: g.structured("prompt B", Out); raise AssertionError("bad key must raise")
            except EnvironmentError as e: assert "rejected the API key" in str(e) and "AIza" not in str(e)
            script[:] = [ApiErr(429, "Quota exceeded: GenerateRequestsPerDayPerProjectPerModel-FreeTier")]
            try: g.structured("prompt C", Out); raise AssertionError("daily quota must raise")
            except core.QuotaExhausted as e: assert "daily quota" in str(e)
            # the pool: Groq says its daily limit is reached, the same request is answered by Gemini, and Groq is parked in the database
            from app.db import DB
            class Dead:
                calls = tokens_used = cache_hits = 0; model = "dead"; warnings = []; prompt_hashes = []
                def structured(self, *a, **k): raise core.QuotaExhausted("Groq daily limit reached")
            script[:] = [R('{"answer": "from gemini"}')]
            d2 = DB(TMP / "pool-gem.sqlite3"); pool = pv.PoolLLM(["groq", "gemini"], TMP / "pc", d2, max_calls=5, factories={"groq": lambda: Dead(), "gemini": lambda: GeminiLLM("gemini-test", TMP / "gem-cache2", api_key="AIza-test", max_calls=5)})
            assert pool.structured("hello", Out).answer == "from gemini" and pool.last_provider == "gemini" and d2.provider_blocked("groq")
        finally:
            for k, v in old.items():
                if v is None: sys.modules.pop(k, None)
                else: sys.modules[k] = v
    def t_a_missing_provider_package_is_skipped_not_fatal():
        from app import providers as pv
        from app.db import DB
        def boom(): raise ImportError("No module named 'google'")
        class Ok:
            calls = tokens_used = cache_hits = 0; model = "ok"; warnings = []; prompt_hashes = []
        pool = pv.PoolLLM(["groq", "gemini"], TMP / "pc2", DB(TMP / "pool-skip.sqlite3"), factories={"groq": lambda: Ok(), "gemini": boom})
        assert [p.name for p, _ in pool.providers] == ["groq"] and pool.skipped and "google" in pool.skipped[0]
    # ---------------- v7: book mode (long PDFs, saved per section, resume after a crash) ----------------
    _RAW = {}
    def _upload_book(pages=60, outline=None):
        if (pages, str(outline)) in _RAW:                                          # the same file again means the same bytes (pymupdf stamps a new id on every build)
            r = c.post("/api/pdf/inspect", files={"file": ("book.pdf", _RAW[(pages, str(outline))], "application/pdf")}); return r.json()
        d = pymupdf.open()
        for p in range(pages):
            pg = d.new_page()
            for i in range(8): pg.insert_text((50, 60 + i * 80), f"Chapter text {p}-{i}: plants convert light energy into chemical energy stored in glucose inside chloroplasts using chlorophyll number {p * 7 + i}.", fontsize=7)
        if outline: d.set_toc(outline)
        raw = d.tobytes(); d.close(); _RAW[(pages, str(outline))] = raw
        r = c.post("/api/pdf/inspect", files={"file": ("book.pdf", raw, "application/pdf")}); assert r.status_code == 200, r.text
        return r.json()
    def wait_book(bid, timeout=90, until=("done", "done_with_errors", "paused")):
        t0 = time.time()
        while time.time() - t0 < timeout:
            b = c.get(f"/api/books/{bid}").json()
            if b["status"] in until: return b
            time.sleep(0.1)
        raise AssertionError("book did not finish: " + json.dumps(c.get(f"/api/books/{bid}").json()["progress"]))
    def t_book_plan_uses_outline_merges_short_and_cuts_long():
        from app import books as bk
        chars = [1000] * 200
        toc = [(1, "Intro", 1), (1, "Tiny", 3), (1, "Cells", 5), (1, "Huge chapter", 20), (1, "Last", 90)]
        secs = bk.plan_sections(200, chars, toc, block=15)
        assert secs[0]["title"] == "Intro" and secs[0]["pages"] == "1-4", secs[:2]                     # Intro + Tiny merged (Intro was only 2 pages)
        assert any(s["title"].startswith("Huge chapter (part 1)") for s in secs) and all(s["end"] - s["start"] + 1 <= 30 for s in secs)
        assert secs[-1]["end"] == 200 and sum(s["end"] - s["start"] + 1 for s in secs) == 200, "every page belongs to exactly one section"
        plain = bk.plan_sections(100, [900] * 100, [], block=15); assert len(plain) == 7 and plain[0]["pages"] == "1-15" and plain[-1]["pages"] == "91-100"
        blank = bk.plan_sections(30, [900] * 10 + [0] * 20, [], block=15); assert blank[0]["has_text"] and not blank[1]["has_text"]
    def t_book_inspect_and_whole_book_run():
        info = _upload_book(60); S["book_info"] = info
        assert info["n_pages"] == 60 and info["is_book"] and len(info["sections"]) == 4 and all(s["has_text"] for s in info["sections"])
        n0 = len(REQ)
        r = c.post("/api/books", data={"file_sha": info["file_sha"], "file_name": info["file_name"], "subject": "Biology", "year_group": "Year 10", "difficulty": "Medium", "n_questions": "3"}).json()
        assert r["existing"] is False and r["sections"] == 4 and r["jobs"] == 4, r; S["book"] = r["book_id"]
        b = wait_book(r["book_id"]); assert b["status"] == "done", b
        assert b["progress"]["done"] == 4 and b["progress"]["questions"] >= 4 and len(REQ) > n0
        assert [s["status"] for s in b["sections"]] == ["done"] * 4 and len({s["job_id"] for s in b["sections"]}) == 4
        assert all(x["book_id"] is None for x in [] ) and not any("book.pdf ·" in row["title"] for row in c.get("/api/jobs").json()), "section jobs must not flood the library"
        qs = c.get(f"/api/books/{r['book_id']}/questions").json(); assert qs and {q["section"] for q in qs} and all("pages" in q and q["level"] == "Medium" for q in qs)
        csv_text = c.get(f"/api/books/{r['book_id']}/export?format=csv").text; assert "section,pages,level" in csv_text.splitlines()[0]
        assert c.get(f"/api/books/{r['book_id']}/export?format=json").json()
        assert any(x["id"] == r["book_id"] for x in c.get("/api/books").json())
    def t_book_same_file_again_costs_zero_tokens():
        info = _upload_book(60); n0 = len(REQ)
        r = c.post("/api/books", data={"file_sha": info["file_sha"], "file_name": info["file_name"], "subject": "Biology", "year_group": "Year 10", "difficulty": "Medium", "n_questions": "3"}).json()
        assert r["existing"] is True and r["book_id"] == S["book"] and r["resumed"] is False, r
        time.sleep(0.3); assert len(REQ) == n0, "a finished book must be served from the database with zero model calls"
        assert info["existing"] and S["book"] in info["existing"]
    def t_book_other_level_reuses_text_but_generates_new_questions():
        info = S["book_info"]
        r = c.post("/api/books", data={"file_sha": info["file_sha"], "file_name": info["file_name"], "subject": "Biology", "year_group": "Year 10", "difficulty": "All", "n_questions": "3", "sections": "0,2"}).json()
        assert r["existing"] is False and r["sections"] == 2 and r["jobs"] == 6, r
        b = wait_book(r["book_id"]); assert b["status"] == "done" and {s["idx"] for s in b["sections"]} == {0, 2} and {s["level"] for s in b["sections"]} == {"Easy", "Medium", "Hard"}
        reused = [s for s in b["sections"] if s["level"] == "Medium"]
        bp = c.get(f"/api/books/{r['book_id']}/paper?include=all").json()
        assert {x["level"] for x in bp["sections"]} <= {"Easy", "Medium", "Hard"} and bp["source"] == info["file_name"] and bp["total"] > 0
        assert all("library" in s["note"] for s in reused), "Medium for sections 0 and 2 was already made by the first book: no tokens"
    def t_book_crash_midway_then_resume_loses_only_the_running_section():
        from app import books as bk
        info = _upload_book(45); db = main.db
        p = {"mode": "pdf", "subject": "Biology", "year_group": "Year 9", "topic": "", "difficulty": "Easy", "n_questions": 3, "purpose": "", "book": "", "objective": "", "pages": "", "file_sha": info["file_sha"], "file_name": "crash.pdf"}
        secs = [s for s in info["sections"] if s["has_text"]]; assert len(secs) == 3
        bid = db.create_book("crash-test", info["file_sha"], "crash.pdf", 45, p, secs, ["Easy"])
        bk.run_book(db, bid, main.factory, main.DATA, limit=1)                       # one section finished and saved
        pr = db.book_progress(bid); assert pr["done"] == 1 and db.get_book(bid)["status"] == "queued"
        first = db.book_sections(bid)[0]["job_id"]; q_first = len(db.questions(first)); assert q_first > 0
        # --- the crash: section 2 was running, its job half done, the server died ---
        sec2 = db.next_section(bid); half = db.create_job({**p, "pages": sec2["pages"]}, "half", "groq", book_id=bid)
        db.set_status(half, "running", stage="Question writer"); db.set_section(bid, sec2["idx"], "Easy", "running", job_id=half); db.set_book(bid, "running")
        # --- recovery (the same two calls start_worker makes) ---
        db.reset_book_work(bid, include_failed=False)
        assert db.get_job(half)["status"] == "error" and db.next_section(bid)["idx"] == sec2["idx"], "the half-finished section goes back to pending"
        assert db.get_job(first)["status"] == "done" and len(db.questions(first)) == q_first, "the finished section is untouched"
        n0 = len(REQ); bk.run_book(db, bid, main.factory, main.DATA)
        b = db.get_book(bid); sections = db.book_sections(bid)
        assert b["status"] == "done" and [s["status"] for s in sections] == ["done"] * 3 and sections[0]["job_id"] == first, "section 1 was NOT generated again"
        assert db.get_job(half)["status"] == "error", "the stopped job is kept for the audit trail, never reused"
    def t_book_pauses_when_providers_are_out_and_continues_later():
        from app import books as bk
        info = _upload_book(30); db = main.db
        p = {"mode": "pdf", "subject": "Biology", "year_group": "Year 8", "topic": "", "difficulty": "Hard", "n_questions": 3, "purpose": "", "book": "", "objective": "", "pages": "", "file_sha": info["file_sha"], "file_name": "pause.pdf"}
        bid = db.create_book("pause-test", info["file_sha"], "pause.pdf", 30, p, info["sections"], ["Hard"])
        MODE["fail_daily"] = True
        try: bk.run_book(db, bid, main.factory, main.DATA)
        finally: MODE["fail_daily"] = False
        b = db.get_book(bid); assert b["status"] == "paused" and (b["note"].startswith("Paused: Groq reached its free daily limit") or b["note"].startswith("Paused: no model provider could do the next step (Groq: daily quota reached")), b
        assert db.q("SELECT id FROM books WHERE status='paused' AND (note LIKE 'Paused: every%' OR note LIKE 'Paused: no model provider%' OR note LIKE 'Paused: % reached its free daily limit%' OR note LIKE 'Paused: no model provider could do%')"), "the watcher must still find it"
        assert db.book_progress(bid)["pending"] == 2 and db.book_progress(bid)["failed"] == 0, "a limit is not a failure: every section is still pending"
        db.unblock_provider("groq")
        bk.run_book(db, bid, main.factory, main.DATA)
        assert db.get_book(bid)["status"] == "done" and db.book_progress(bid)["done"] == 2
    def t_book_rejects_scans_bad_files_and_missing_upload():
        r = c.post("/api/pdf/inspect", files={"file": ("x.pdf", make_pdf(3, text=False), "application/pdf")}); assert r.status_code == 400 and "scan" in r.json()["detail"].lower()
        assert c.post("/api/pdf/inspect", files={"file": ("x.pdf", b"not a pdf", "application/pdf")}).status_code == 400
        assert c.post("/api/books", data={"file_sha": "deadbeef", "subject": "Biology", "year_group": "Year 8"}).status_code == 400
        assert c.get("/api/books/99999").status_code == 404
    def t_book_delete_removes_its_sections_but_not_shared_jobs():
        info = _upload_book(20)
        r = c.post("/api/books", data={"file_sha": info["file_sha"], "file_name": "del.pdf", "subject": "Biology", "year_group": "Year 7", "difficulty": "Easy", "n_questions": "3"}).json()
        wait_book(r["book_id"]); assert c.delete(f"/api/books/{r['book_id']}").status_code == 200
        assert c.get(f"/api/books/{r['book_id']}").status_code == 404 and not main.db.q("SELECT 1 FROM jobs WHERE book_id=?", (r["book_id"],))
    for name, fn in [(k[2:], v) for k, v in list(locals().items()) if k.startswith("t_") and callable(v)]: check(name, fn)

shutil.rmtree(TMP, ignore_errors=True)
for n, ok, m in results: print(f"{'OK ' if ok else 'BAD'} {n:36s} {m}")
bad = [r for r in results if not r[1]]
print(f"\n{len(results) - len(bad)}/{len(results)} backend tests passed (fake Groq server; no live API call)."); sys.exit(1 if bad else 0)
