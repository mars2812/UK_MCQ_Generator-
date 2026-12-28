"""Phase 3 unit tests: evidence grounding, page numbers and evidence storage. No network, no model.
Run:  python tests/test_grounding.py      (or: python -m pytest tests/test_grounding.py)"""
import json, os, sys, tempfile
from pathlib import Path
ROOT = Path(__file__).resolve().parent.parent; sys.path.insert(0, str(ROOT))
os.environ["UKMCQ_TESTING"] = "1"                 # never load the real .env (keys) during tests
import pymupdf
from app import core, grounding as gr, verification as vf
from app.db import DB, trust_of, ai_status_of
from app import agents as ag


# ---------------------------------------------------------------- helpers
def rec(sid="SRC_doc", title="cells.pdf", role="teaching_reference"):
    return core.SourceRecord(source_id=sid, title=title, grounding_url=f"upload://{sid}", resolved_url=f"upload://{sid}", domain="uploaded-file",
                             tier=2, role=role, fetched=True, sha256="abc", retrieved_at="now")

def chunk(i, text, sid="SRC_doc", page=None):
    return core.EvidenceChunk(chunk_id=f"{sid}#c{i}", source_id=sid, text=text, page_start=page, page_end=page)

POOL = [chunk(0, "Mitochondria are the site of aerobic respiration. They release energy from glucose for the cell.", page=4),
        chunk(1, "The nucleus contains genetic material which controls the activities of the cell.", page=5),
        chunk(2, "Chloroplasts absorb light energy for photosynthesis in plant cells. Chlorophyll is green.", page=7)]
RECS = {"SRC_doc": rec()}

def q(stem="Which part of the cell is the site of aerobic respiration?", opts=("mitochondria", "nucleus", "ribosome", "vacuole"), ev=(), expl="Aerobic respiration happens in the mitochondria", comp=None):
    return core.GenQuestion(stem=stem, options=[core.GenOption(text=t, rationale="r") for t in opts], computation=comp, explanation=expl,
                            curriculum_statement_id="USER-OBJ", evidence_chunk_ids=list(ev))

def make_pdf(pages) -> bytes:
    d = pymupdf.open()
    for lines in pages:
        pg = d.new_page()
        for i, t in enumerate(lines): pg.insert_text((50, 60 + i * 80), t, fontsize=7)
    b = d.tobytes(); d.close(); return b

ST = core.CurriculumStatement(id="USER-OBJ", key_stage="KS3", year_bands=["Year 9"], strand="Biology", text="cells")
CFG = core.RunConfig(subject="Biology", year_group="Year 9")
GOOD_J = vf.StepOutcome(vf.OK, value={"exactly_one_correct_option": True, "explanation_supports_key": True, "statement_match": True, "year_group_fit": "appropriate", "ambiguity_or_other_issues": []})


# ================================================================ page numbers (requirement 8)
def test_pdf_pages_are_kept_through_extraction_and_chunking():
    pdf = make_pdf([[f"Page one paragraph {i}: cells are the basic unit of living organisms in biology." for i in range(4)],
                    [f"Page two paragraph {i}: mitochondria release energy by aerobic respiration in cells." for i in range(4)],
                    [f"Page three paragraph {i}: chloroplasts carry out photosynthesis using light energy." for i in range(4)]])
    path = Path(tempfile.mkdtemp()) / "x.pdf"; path.write_bytes(pdf)
    text, n, pm = ag.extract_pdf_pages(path)
    assert n == 3 and [p for p, _ in pm] == [1, 2, 3]
    for page, off in pm: assert text[off:].startswith(f"Page {['one', 'two', 'three'][page - 1]} paragraph 0"), (page, text[off:off + 20])
    assert ag.extract_pdf(path)[0] == text, "the text itself is unchanged from before Phase 3"
    chunks = core.chunk_text(text, "SRC_x", size=300, page_map=pm)
    for c in chunks:
        assert c.page_start and c.page_end and c.page_start <= c.page_end
        words = {"one": 1, "two": 2, "three": 3}
        seen = {words[w] for w in ("one", "two", "three") if f"Page {w} paragraph" in c.text}
        assert seen and min(seen) == c.page_start and max(seen) == c.page_end, (c.page_start, c.page_end, seen)
    _, _, pm2 = ag.extract_pdf_pages(path, "2-3"); assert [p for p, _ in pm2] == [2, 3], "a page range keeps the REAL page numbers"

def test_chunks_without_a_page_map_have_no_pages():
    cs = core.chunk_text("A paragraph that is long enough to be kept as evidence text.\n\nAnother paragraph long enough to be kept too.", "S")
    assert cs and all(c.page_start is None for c in cs), "never guess a page"

def test_stored_text_from_before_phase3_gets_its_page_map_once():
    db = DB(Path(tempfile.mkdtemp()) / "t.sqlite3")
    pdf = make_pdf([["Alpha paragraph about cells and tissues in living organisms."] * 3, ["Beta paragraph about organs and systems in the human body."] * 3])
    path = Path(tempfile.mkdtemp()) / "y.pdf"; path.write_bytes(pdf)
    text, n = ag.extract_pdf(path); db.doc_put("sha|", "sha", "", n, text)                 # an old row: text but no page map
    t2, n2, pm = ag.pdf_text_pages(db, path, "sha", "")
    assert t2 == text and [p for p, _ in pm] == [1, 2] and json.loads(db.doc_get("sha|")["page_map"]) == pm
    path.unlink(); assert ag.pdf_text_pages(db, path, "sha", "")[2] == pm, "rebuilt map is stored, the file is not needed again"


# ================================================================ evidence linked, validated and relevant (requirements 1-5)
def test_supported_question_links_the_right_passage_with_page_and_verbatim_excerpt():
    g = gr.assess(q(ev=["SRC_doc#c0"]), POOL, RECS, doc_mode=True)
    assert g["status"] == "supported" and not g["blockers"]
    e = g["evidence"][0]
    assert e["chunk_id"] == "SRC_doc#c0" and e["supports"] and e["page_start"] == 4 and e["linked_by"] == "writer" and e["doc_ref"] == "cells.pdf"
    assert e["excerpt"] in POOL[0].text, "excerpt is copied, never rewritten"
    assert ("grounding", "pass") in [(n, l) for n, l, _ in g["checks"]] and "p. 4" in [m for n, _, m in g["checks"] if n == "grounding"][0]

def test_invented_evidence_ids_are_removed_and_block():
    g = gr.assess(q(ev=["SRC_doc#c0", "SRC_doc#c99", "SRC_fake#c1"]), POOL, RECS, doc_mode=True)
    assert g["invalid_ids"] == ["SRC_doc#c99", "SRC_fake#c1"]
    assert all(e["chunk_id"] in {c.chunk_id for c in POOL} for e in g["evidence"]), "only real chunks are ever stored"
    assert any(b.startswith("invalid_evidence_ids") for b in g["blockers"])

def test_excluded_sources_cannot_be_cited():
    pool = POOL + [chunk(0, "Mitochondria are the site of aerobic respiration (forum post).", sid="SRC_bad")]
    recs = {**RECS, "SRC_bad": rec("SRC_bad", role="excluded")}
    usable = [c for c in pool if recs[c.source_id].role != "excluded"]        # what the gatekeeper passes in
    g = gr.assess(q(ev=["SRC_bad#c0"]), usable, recs, doc_mode=False)
    assert "SRC_bad#c0" in g["invalid_ids"] and all(e["source_id"] != "SRC_bad" for e in g["evidence"])

def test_irrelevant_citation_is_detected_and_code_finds_the_real_support():
    g = gr.assess(q(ev=["SRC_doc#c2"]), POOL, RECS, doc_mode=True)          # writer cited the chloroplast passage for a respiration question
    cited = [e for e in g["evidence"] if e["chunk_id"] == "SRC_doc#c2"][0]
    assert not cited["supports"]
    found = [e for e in g["evidence"] if e["linked_by"] == "code"]
    assert found and found[0]["chunk_id"] == "SRC_doc#c0" and found[0]["supports"] and g["status"] == "supported"

def test_question_with_no_supporting_passage_goes_to_a_person():
    g = gr.assess(q(stem="Which gas do plants release at night?", opts=("carbon dioxide", "oxygen", "nitrogen", "argon"), expl="carbon dioxide"), POOL, RECS, doc_mode=True)
    assert g["status"] != "supported" and any(b.startswith("insufficient_evidence") for b in g["blockers"])
    g2 = gr.assess(q(), [], {}, doc_mode=False)                               # field/UK text question with no evidence at all
    assert g2["required"] and not g2["blockers"], "outside PDF mode missing evidence is a minor warning (policy 2026-11.2)"
    assert any(n == "grounding" and l == "warn" and "no evidence chunks were available" in m for n, l, m in g2["checks"])

def test_related_but_not_stating_the_answer_is_weak():
    g = gr.assess(q(stem="Which part of the cell contains genetic material?", opts=("chromosome loops", "cell wall", "vacuole", "cytoplasm"), expl="x"), POOL, RECS, doc_mode=True)
    assert g["status"] == "weak" and g["blockers"], g

def test_calculation_outside_pdf_mode_does_not_need_evidence():
    calc = q(stem="Work out 1/2 + 1/4", opts=("3/4", "1/3", "1/6", "3/8"), comp="1/2 + 1/4", expl="1/2 + 1/4 = 3/4")
    g = gr.assess(calc, POOL, RECS, doc_mode=False)
    assert not g["required"] and not g["blockers"]
    g_pdf = gr.assess(calc, POOL, RECS, doc_mode=True)
    assert g_pdf["required"] and g_pdf["blockers"], "a PDF about cells does not ground a fractions question"

def test_semantic_similarity_is_used_when_available():
    para = q(stem="Where in a cell is glucose broken down to free energy?", opts=("mitochondria", "nucleus", "ribosome", "vacuole"))
    lex = gr.assess(para, POOL, RECS, doc_mode=True)["best_relevance"]
    sem = gr.assess(para, POOL, RECS, doc_mode=True, cosine=lambda query, cs: [0.9 if "Mitochondria" in c.text else 0.1 for c in cs])["best_relevance"]
    assert sem > lex
    assert gr.assess(para, POOL, RECS, True, cosine=lambda *_: 1 / 0)["status"], "a broken embedder never stops grounding"


# ================================================================ no invented quotations or page references (requirement 9)
def test_invented_page_reference_blocks_but_a_real_one_passes():
    bad = gr.assess(q(ev=["SRC_doc#c0"], expl="As stated on page 12, respiration happens in the mitochondria"), POOL, RECS, doc_mode=True)
    assert any(b.startswith("invented_page_reference") for b in bad["blockers"])
    good = gr.assess(q(ev=["SRC_doc#c0"], expl="As stated on page 4, respiration happens in the mitochondria"), POOL, RECS, doc_mode=True)
    assert not good["blockers"] and ("page_reference", "pass") in [(n, l) for n, l, _ in good["checks"]]
    web = gr.assess(q(ev=["SRC_doc#c0"], expl="See p. 3 of the textbook: mitochondria"), POOL, RECS, doc_mode=False)
    assert any(b.startswith("invented_page_reference") for b in web["blockers"])

def test_invented_quotation_is_flagged():
    bad = gr.assess(q(ev=["SRC_doc#c0"], expl='The text says "mitochondria are the powerhouse of every single cell" so the answer is mitochondria'), POOL, RECS, doc_mode=True)
    assert any(n == "quotation" and l == "warn" for n, l, _ in bad["checks"]) and any(b.startswith("unverified_quotation") for b in bad["blockers"])
    ok = gr.assess(q(ev=["SRC_doc#c0"], expl='The text says "Mitochondria are the site of aerobic respiration" so the answer is mitochondria'), POOL, RECS, doc_mode=True)
    assert ("quotation", "pass") in [(n, l) for n, l, _ in ok["checks"]] and not ok["blockers"]

def test_long_excerpt_is_cut_not_rewritten():
    long = "Mitochondria are where aerobic respiration happens " + "and they are very important organelles " * 20 + "in every cell."
    e = gr.best_excerpt(long, {"mitochondria"}, set())
    assert e.endswith("…") and e[:-2] in long and len(e) <= 302

def test_reviewer_quote_page_is_looked_up_not_invented():
    assert gr.page_of_quote("the site of aerobic respiration", POOL) == "p. 4"
    assert gr.page_of_quote("something that is nowhere", POOL) == ""


# ================================================================ grounding drives the verification decision (requirements 6, 7, 10)
def _final(question, grounding):
    ch, _ = core.analyse(question)
    return core.finalise(CFG, question, ch, ST, {c.chunk_id: c for c in POOL}, RECS, 0, vf.StepOutcome(vf.OK, value=question.options[0].text), GOOD_J, 0.0, grounding=grounding)

def test_unsupported_pdf_question_cannot_become_ai_verified():
    nq = q(stem="Which gas do plants release at night?", opts=("carbon dioxide", "oxygen", "nitrogen", "argon"), expl="carbon dioxide")
    f = _final(nq, gr.assess(nq, POOL, RECS, doc_mode=True)); d = f.model_dump(); d["second_opinion"] = {"label": "pass"}
    assert f.verification["grounding"]["status"] != "supported" and any(b.startswith("insufficient_evidence") for b in f.verification_blockers)
    assert trust_of(d, "pending") == "unverified", "a second reviewer's pass cannot replace missing evidence"
    assert trust_of(d, "approved") == "approved", "a person can still approve it"

def test_supported_question_can_be_cleared_by_the_second_reviewer():
    sq = q(ev=["SRC_doc#c0"])
    f = _final(sq, gr.assess(sq, POOL, RECS, doc_mode=True)); d = f.model_dump()
    assert not f.verification_blockers and f.decision == "needs_human_review", "text answers still need a reviewer (no exact recompute)"
    d["verification"].update(mode="pdf", writer_provider="groq")
    d["second_opinion"] = {"label": "pass", "by": "gemini", "quote": "Mitochondria are the site of aerobic respiration."}; assert ai_status_of(d) == "verified"
    d["second_opinion"]["by"] = "groq"; assert ai_status_of(d) == "unverified", "a pass from the writer's own provider is not independent"
    assert f.evidence and f.evidence[0]["page_start"] == 4

def test_evidence_is_stored_in_the_database_and_deleted_with_the_job():
    db = DB(Path(tempfile.mkdtemp()) / "t.sqlite3")
    jid = db.create_job({"mode": "pdf", "subject": "Biology", "year_group": "Year 9", "topic": "cells", "difficulty": "Medium", "n_questions": 3}, "t", "groq")
    sq = q(ev=["SRC_doc#c0", "SRC_doc#c1"]); f = _final(sq, gr.assess(sq, POOL, RECS, doc_mode=True)).model_dump()
    db.store_questions(jid, [f]); row = db.questions(jid)[0]
    rows = db.question_evidence(row["row_id"])
    assert rows and rows[0]["chunk_id"] == "SRC_doc#c0" and rows[0]["page_start"] == 4 and rows[0]["supports"] == 1 and rows[0]["excerpt"] in POOL[0].text
    assert {r["chunk_id"] for r in rows} <= {c.chunk_id for c in POOL}, "every stored evidence id exists"
    db.delete_job(jid); assert db.question_evidence(row["row_id"]) == []


if __name__ == "__main__":
    tests = [(n, f) for n, f in sorted(globals().items()) if n.startswith("test_") and callable(f)]
    bad = 0
    for n, f in tests:
        try: f(); print(f"OK  {n}")
        except Exception as e:
            bad += 1; import traceback; print(f"BAD {n}: {type(e).__name__}: {e}\n{traceback.format_exc()[-700:]}")
    print(f"\n{len(tests) - bad}/{len(tests)} grounding tests passed.")
    sys.exit(1 if bad else 0)