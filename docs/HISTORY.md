# Development history

The notes below are the README as it grew version by version (v4 to v12). They are kept for the record; the current description is in ../README.md and ARCHITECTURE.md.

---

# UK MCQ Studio (notes up to v12)

Multiple-choice questions from a PDF, from any field or book, or from the National Curriculum for England (Year 1 to 13).
Everything runs in the backend by 17 single-purpose agents (grouped into four agents) and is stored in one SQLite database (`data/library.sqlite3`).

## Run (Windows, macOS, Linux)
1. `pip install -r requirements.txt`
2. Copy `.env.example` to `.env` and paste your `GROQ_API_KEY` (free) and, optionally, `HF_TOKEN`.
3. `python run.py` then open http://127.0.0.1:8000

## Providers (v10)
Keys go in `.env`: `GROQ_API_KEY`, `GEMINI_API_KEY` (aistudio.google.com/apikey), `MISTRAL_API_KEY` (console.mistral.ai, free Experiment plan), `NVIDIA_API_KEY` (build.nvidia.com, free developer access, about 40 requests a minute), and optionally `HF_TOKEN`. Default order is groq, gemini, mistral, nvidia (Hugging Face is supported but must be added to `LLM_PROVIDERS`); only providers with a key are used.
NVIDIA defaults to `nvidia/nemotron-3.5-lightning-30b-a3b` (`NVIDIA_MODEL` to change; pick a model whose build.nvidia.com page is not marked deprecated). Its thinking mode is switched off, and any thinking text a model writes before its JSON is ignored.
Groq writes with `openai/gpt-oss-120b` by default (same free tier as gpt-oss-20b, far fewer malformed JSON replies); set `GROQ_MODEL` to change it. Mistral defaults to `mistral-small-latest` and requests to it are spaced about one per second. On its free plan Mistral may use requests, including text from your PDFs, to train its models.
A malformed or cut-off reply is not treated as an outage: a cut-off reply is retried once with more room, then the same request goes to the next provider, and no provider is paused for it. Per-minute limits pause a provider for about a minute; daily, monthly, credit and key problems pause it longer. A paused book says which provider stopped and why.
When one hits its limit it is paused and the same request goes to the next. Gemini can also do the web research (Google Search grounding) when Groq is paused.
The Gemini provider is tested against a fake of its SDK only, not the live service. On start the app prints which keys it found (never the keys) and warns if `.env` is missing.

## Interface (v5)
Pages: Home (landing with a live example), Create (chat plus manual form), Library (search and filters), results, Status (providers, storage, savings; paused providers can be resumed), How it works, Your data.
Exercise-book look with a serif for questions, light and dark mode, keyboard focus and reduced-motion support, and a layout that works on a phone. The pages are static files in `static/` (no build step).
Note: fonts load from Google Fonts; offline, the browser falls back to system fonts.

## The four agents
**Agent 1 Reader** (reads and fingerprints your file, stores its text and chunks) · **Agent 4 Curriculum scout** (UK objectives and sources, research stored) ·
**Agent 2 Writer** (RAG search, writes questions in small batches) · **Agent 3 Verifier** (serves repeats from the database, otherwise checks every question and stores it).
Each agent owns a few small single-purpose steps (listed below). They stay separate on purpose: most are plain code with zero tokens, and any step can be skipped, for example when the library already has the answer.
The job page shows the four agents with their steps; the `agent_runs` table keeps one row per step as the audit trail.

## Steps (one job each; the ones marked code never call a model)
Router (code) · Curriculum mapper (code) · **Library matcher** (code: reuses questions already stored, generates only the shortfall) · PDF reader (code) · Evidence builder (code) ·
Curriculum verifier (code, live GOV.UK check cached in the database) · Researcher (model, Groq Browser Search; saved research is reused) · Source fetcher (code) · Evidence ranker (code) ·
Question writer (model) · Deduplicator (code) · Maths verifier (code, exact fractions) · Blind solver (model) · Reviewer (model) · Quality gatekeeper (code) ·
**Second reviewer** (model, a different provider from the writer when one is available: pass / doubtful / fail with a reason; for PDFs it must quote the proving sentence and code checks the quote exists) · Librarian (code, database).
The second reviewer filters; it never approves. Only a person's click approves a question ("Approve all that passed" is one click by you).
Every run is recorded per agent in the `agent_runs` table and shown on the job page under "How this set was made".

## Database (what makes repeats free)
`jobs` request fingerprints (exact key + scope key) · `files` PDF SHA-256 · `questions` with content fingerprints · `curriculum_statements` catalogue with live
verification status · `agent_runs` · `events` · `reuse_log` · `provider_state` / `provider_usage` (which provider is paused, usage per day).
A repeat request, the same PDF under another name, or a near-identical topic is answered from the database with zero model calls.
Also stored: the extracted text of every PDF (per file and page range), the researched web evidence per subject/year/topic (30 days), and every question with a content fingerprint.
A new request is first matched against stored questions (same level and objective, or a similar topic); approved questions carry their approval along, and only the shortfall is generated.

## Chat box
Type a request in plain English ("10 hard Year 9 science questions on cells") or attach a PDF. A rule-based parser (no model call, zero tokens) fills the form, shows what it understood, and asks for anything missing.

## Providers and free-tier limits
Groq is tried first, then Hugging Face if you set `HF_TOKEN`. A provider that reports a rate or daily limit is paused in the database and the same request moves on.
Hugging Face has no web search, so research stays on Groq; without research the questions are written from the curriculum objective only and go to human review.
Free limits are per model and per account and change; nothing is unlimited. No paid provider is used unless you enable billing yourself with a provider.

## Curriculum scope
One national framework: National Curriculum for England (Years 1 to 11) plus DfE subject content for Years 12 to 13. School schemes and exam-board specifications are not used.
Catalogue statements are verified word for word against the live GOV.UK text (maths). Unverified topics, other subjects, PDFs and fields always go to human review.

## AI checks for word-based questions (v11)
Questions code cannot recompute (science, history, reading ...) get a **blind choice**: an independent model (never the writer's provider) sees the stem and the four options in a shuffled order, never the key, and picks one; code compares its pick with the marked key exactly. A different pick is a real conflict and blocks AI-verified. Maths keeps the blind solve (work the answer out with no options; code compares the exact value).
The reviewer's level judgement is read the way models write it ("Appropriate for Year 5" = appropriate); a missing level is a minor warning, not a missing review.
When the word-overlap evidence check cannot find support, the second reviewer copies the sentence from a source that supports the answer; code checks the sentence is really in that source and is about this question. Only then does it count as evidence. A paraphrase or an unrelated sentence counts for nothing.
So a word-based question becomes AI-verified when: the independent blind choice matches the key, the review is complete with no dispute, the answer is supported by a source sentence, and an independent second reviewer passes it.

## Quality benchmark (v12)
How far can you trust "AI-verified"? Open **Quality** in the menu. You judge stored questions BLIND (you see question, options, key and explanation, never what the checks said): Correct, Wrong answer, or Flawed (right answer but not fit for pupils). Questions are drawn balanced across AI results and subjects.
The app then reports, against the AI status only (your approvals are ignored, so it grades the machines): precision of AI-verified, bad questions caught, correct ones held back, correct ones wrongly rejected, each with a 95% Wilson range; which checks caught the bad ones; which bad ones slipped through; results by subject; and tokens per AI-verified question.
Save a result as a run, change a model or the policy, label a few more, and compare. Download the report as Markdown for a write-up.
Command line: `python tools/evaluate.py report` (writes outputs/benchmark_<date>.md), `report --save "note"`, `history`, `template gold.json` and `import gold.json`.
Label at least 30 AI-verified questions before trusting the precision figure; 10 out of 10 correct still only shows it is above about 72%.

## Questions with no source (policy 2026-11.2)
Outside PDF mode, a question whose answer no source sentence states (typical for skills such as grammar or punctuation) is no longer blocked: missing evidence is a minor warning that can be cleared ONLY when the independent blind choice picked the marked answer, the review was complete with no dispute, and an independent second reviewer passed it. PDF questions must still be backed by the uploaded document.

## Verification policy (v9, policy 2026-11.1)
All trust rules live in one file, `app/policy.py`; the database, exports, library reuse and the "How it works" page (via `GET /api/policy`) all read from it.
Labels, first match wins: **Reported** (someone reported it: hidden and never reused) > **Failed** (an automated check failed, or a person rejected it) >
**Approved** (a person approved it) > **AI-verified** (every required automated check finished and passed) > **Unverified** (anything else).
Only Approved and AI-verified are **Ready to use**.

AI-verified needs: no failed check; no blocker (a missing or incomplete blind solve or review, a numeric answer conflict, a disputed key, missing evidence where evidence is required, an invented evidence id, page or quotation); and either no warning at all or only minor warnings cleared by an **independent** second reviewer.
A second AI agreeing is supporting evidence, never proof: it can clear minor warnings only, it must come from a different provider than the writer, and for PDFs it must quote a sentence that code finds in the document. With a single provider configured, text questions therefore wait for a person.
Human approval is stored separately from the AI result and never changes it. Every question shows the reasons for its label and the policy version it was made under; stored questions are always judged by the current policy.
AI-verified is not a guarantee. For exams or other high-stakes use, a teacher should still read the questions.

## RAG (v4)
Document and web evidence is searched by meaning plus keywords (`app/rag.py`). Vectors are stored in the database (`chunk_vectors`), so a chunk is embedded once, ever.
`EMBED_MODEL=auto` (default) uses a small local model through `fastembed` (all-MiniLM-L6-v2, about 90 MB, downloaded once, no tokens, no key). If it cannot be downloaded, the built-in hashing embedder is used:
it needs nothing, but it matches shared words, not meaning. The job log says which one ran. `EMBED_MODEL=hash` forces the fallback.

## Evidence grounding (v8)
Every question is checked against its evidence by code (no model call). Cited evidence ids must exist (invented ids are removed and reported), each passage is scored for relevance and for whether it actually states the answer, and when the writer cited nothing useful the best supporting passage is found and linked (marked "found by code").
PDF pages are kept: each evidence chunk records the page(s) it came from, read from the PDF itself, and the question shows the document, page and a word-for-word excerpt. Page numbers and quotations written into a question are checked against the real sources.
Support is required for PDF questions and for any answer that code cannot recompute; without it the question goes to a person and cannot become AI-verified. Evidence links are stored in the `question_evidence` table (`GET /api/questions/{id}/evidence`) and listed in the CSV export.

## All three levels
Choose "All three levels" (or say "at all three levels" in the chat). One job per level runs in the queue; levels already in the library are reused. The result page has Easy / Medium / Hard tabs. The number of questions is per level.

## Measuring quality
`python tools/evaluate.py --template gold.json` writes stored questions for you to label (`human_label`: correct or wrong); `python tools/evaluate.py gold.json` then reports how many "ready" questions were truly correct,
how many wrong ones the checks caught, and how many correct ones were held back. Re-run after any change to prompts, models or retrieval to see if it helped.

## Tests
`python tests/test_benchmark.py` (benchmark), `python tests/test_ai_checks.py` (blind choice, level reading, quoted evidence), `python tests/test_providers.py` (Mistral, NVIDIA, failover and pauses), `python tests/test_policy.py` (verification policy), `python tests/test_grounding.py` (evidence and page tests), `python tests/test_verification.py` (verification unit tests: missing, malformed and conflicting checks; no server needed) and `python tests/test_app.py` (fake model servers, no live calls; the real embedding model and the live providers are not exercised). `python tests/demo_server.py` runs the app against the fakes on port 8123.


## Long PDFs and books (v7)

Upload a PDF of 40 pages or more and the Create page offers **book mode**. It cuts the document into sections (the PDF's chapters when it has an outline, otherwise blocks of 15 pages), and you choose the whole book or only some chapters.

* **Each section is its own small job.** It is written, checked and saved to the database before the next one starts.
* **A crash loses at most the section in progress.** On restart the app continues every unfinished book from its first pending section. Finished sections are never generated again.
* **Uploading the same file again** with the same choices opens the same book and carries on. A finished book is served from the database with zero model calls. A different difficulty reuses the stored text and any section the library already holds, and writes only what is missing.
* **Free limits pause the book, they do not break it.** When every provider is at its free limit the book pauses and checks every minute (`BOOK_WATCH_SECONDS`); it continues by itself when a provider is available, or press Resume.
* **Fair sharing.** A book works on `BOOK_SECTIONS_PER_TURN` sections (default 3), then goes back behind any single requests that arrived meanwhile.
* **Section jobs stay out of the Library list.** The book is one entry; its page shows every section and level, progress, totals and the downloads (ready questions, all saved, JSON).
* The cost line before starting (about 8 model calls per section and level) is a planning figure, not a promise.

Limits: text-based PDFs only (no OCR), 25 MB per file, 3 to 15 questions per level per section, and the quality of a section depends on its evidence like any other PDF request (AI-verified is not a guarantee).
