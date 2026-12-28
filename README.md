# UK MCQ Studio

**A multi-agent AI system that writes multiple-choice questions for pupils in England, and checks every question before it is marked ready to use.**

![Python](https://img.shields.io/badge/Python-3-3776AB?logo=python&logoColor=white)
![FastAPI](https://img.shields.io/badge/FastAPI-backend-009688?logo=fastapi&logoColor=white)
![SQLite](https://img.shields.io/badge/SQLite-library-003B57?logo=sqlite&logoColor=white)
![Tests](https://img.shields.io/badge/tests-196%20passing-1F6F5C)
![Free tiers](https://img.shields.io/badge/LLMs-free%20tiers%20only-6E56CF)

![Home page of UK MCQ Studio](docs/screenshots/home.png)

The AI writes the questions, but it is never trusted on its own word. Code recalculates maths answers exactly, an AI from a
**different provider** answers each question without seeing the key, quotes must really appear in the source, and anything
still uncertain goes to a teacher with the reason in plain English.

> AI-verified does not mean guaranteed. It means every required automatic check finished and agreed. For exams or other
> high-stakes use, a teacher should still read the questions.

**Contents:** [What it does](#what-it-does) · [Screenshots](#screenshots) · [How it works](#how-it-works) ·
[Quick start](#quick-start) · [Providers](#providers-all-free-tiers) · [Results](#measured-results) ·
[Project layout](#project-layout) · [Tests](#tests) · [Limits](#limits)

---

## What it does

Questions can come from three places, at **Easy, Medium and Hard** levels together:

| Mode | You give | Evidence used |
|---|---|---|
| **UK curriculum** | Year group, subject, topic, number of questions | National Curriculum statements, checked against GOV.UK, plus teaching sources found by web research |
| **Your PDF** | A text-based PDF (long books are split into sections) | The document itself, with page numbers |
| **Field or book** | Any subject outside the school curriculum | Web research |

Every question comes with four options, the correct key, a reason for every wrong option, an explanation, its evidence and a
full audit trail. The ready questions can be printed as one numbered **question paper** for all three levels.

---

## Screenshots

**Ask in plain English.** The app shows what it understood before it spends anything.

![Chat request and the fields the app understood](docs/screenshots/create-chat.png)

<details>
<summary><b>Or use the form</b></summary>

![The full form: source, year, subject, topic, level and number of questions](docs/screenshots/create-form.png)

</details>

**Results with honest labels.** Each box explains itself, and every question says why it got its label.

![Result page: Ready, Unverified, Failed and Reported](docs/screenshots/results.png)

**Code catches the model's mistakes.** On the left, a question verified by exact recomputation and a blind answer from a
different AI. On the right, the writer gave two options with the same value, and code failed the question.

| Verified | Failed by code |
|---|---|
| ![A verified question with its audit trail](docs/screenshots/question-verified.png) | ![A failed question: two options equal the correct value](docs/screenshots/question-failed.png) |

**Review mode.** One question at a time, with the reason it needs a person, and keyboard shortcuts.

![Review mode](docs/screenshots/review-mode.png)

**A printable question paper** for all three levels, with answers optional.

![Question paper for all three levels](docs/screenshots/question-paper.png)

<details>
<summary><b>More: every agent step recorded, the library and the quality benchmark</b></summary>

**Every step of a run is recorded**, with the provider, requests and tokens of each model step.

![The record of all 17 steps for one run](docs/screenshots/agent-steps.png)

**Library:** every request and book, with its token cost. Opening one again costs nothing.

![Library](docs/screenshots/library.png)

**Quality:** label stored questions blind and measure how far *AI-verified* can be trusted.

![Quality benchmark](docs/screenshots/quality.png)

</details>

---

## How it works

Every request runs through **17 single-purpose steps grouped into four agents**. Eleven steps are plain code and cost no
tokens, five call a language model, and one uses a small local embedding model. The numbers show the order the steps run in.

![Multi-agent workflow: four agents and 17 steps](docs/diagrams/workflow.png)

| Agent | Steps | What it does |
|---|---|---|
| **1 Reader** | Router, PDF reader, Evidence builder | Turns the request into settings; reads a PDF with page numbers, fingerprints it (SHA-256) and cuts it into chunks |
| **4 Curriculum scout** | Curriculum mapper, Curriculum verifier, Researcher, Source fetcher | Finds National Curriculum statements and checks them word for word against GOV.UK; researches the web and fetches pages (robots.txt respected) |
| **2 Writer** | Evidence ranker, Question writer, Deduplicator | Hybrid RAG picks the best evidence; questions are written in small batches; repeats and off-level content are removed |
| **3 Verifier** | Library matcher, Maths verifier, Blind solver, Reviewer, Quality gatekeeper, Second reviewer, Librarian | Reuses stored questions first, checks every new one, decides its label and saves it with an audit trail |

### The checks

| Check | Done by | Catches |
|---|---|---|
| **Recompute the answer** | Code: exact fractions, plus roots, powers, π and trigonometry with rounding | Wrong keys; two options with the same value |
| **Blind solve / blind choice** | A *different* AI that never sees the key (options shuffled for word questions) | Keys another model would not reach |
| **Review** | An AI judge with fixed yes/no fields | Ambiguity, two correct options, content beyond the year group, outdated science |
| **Evidence** | Code | Answers no source supports; invented page numbers, ids or quotations |
| **Second review** | A *different* AI from the writer | Remaining doubts. It can clear minor warnings, never a real problem |
| **Variety** | Code, plus meaning (MiniLM, cosine ≥ 0.86) | The same question in other words, within a level or across levels |
| **Level and wording** | Code | Questions about the curriculum itself, terms beyond the key stage (biology), American spelling |

### Labels (policy `2026-12.1`, in `app/policy.py`)

![How the trust policy turns check results into a label](docs/diagrams/labels.png)

The first label that applies wins: **Reported** → **Failed** → **Approved** → **AI-verified** → **Unverified**.
Only **Approved** and **AI-verified** are *Ready to use*.

- A checker must come from a **different provider** than the writer. With only one provider available, nothing becomes
  AI-verified, and the app warns you before you start.
- **PDF questions** need a sentence that code finds in your document, except a **calculation proved by code** (recomputed,
  solved to the same value by an independent model, and fully reviewed).
- Stored questions are always judged by the **current** policy; the version they were made under is kept for the audit trail.

### Architecture

![System architecture](docs/diagrams/architecture.png)

| Part | Technology |
|---|---|
| Back end | Python, FastAPI, one worker thread and a job queue |
| Interface | Plain HTML, CSS and JavaScript (no build step) |
| Database | SQLite in WAL mode: one file, 18 tables (requests, questions and evidence, saved research and vectors, curriculum, provider state, books and evaluation) |
| Writer model | `openai/gpt-oss-120b` on Groq, with web search |
| Checker models | NVIDIA NIM, Google Gemini, Cloudflare Workers AI, OpenRouter (a different provider from the writer) |
| Retrieval (RAG) | `all-MiniLM-L6-v2` via fastembed on the CPU; score = 0.65 × meaning + 0.35 × keywords; vectors stored once |
| Structured output | Pydantic schemas: every model reply must be valid JSON of an exact shape, or it is rejected and retried |
| Input | PyMuPDF for PDFs; requests and BeautifulSoup for web pages |

**Nothing is paid for twice.** Each PDF is identified by its SHA-256 fingerprint; its text, its search vectors and the
questions made from it are stored. The same request, or the same subject, year, topic and level, is served from the library
with zero model calls, and only a shortfall is written. Tick **Make new questions** to skip reuse.

See [docs/ARCHITECTURE.md](docs/ARCHITECTURE.md) for more detail and [docs/HISTORY.md](docs/HISTORY.md) for how the project developed.

---

## Quick start

```bash
pip install -r requirements.txt
cp .env.example .env          # Windows: copy .env.example .env   then add at least one key
python run.py                 # open http://127.0.0.1:8000
```

On start the app prints which keys it found and which providers it will use (never the keys themselves).
Use **at least two providers**, so the checker can be independent of the writer.

---

## Providers (all free tiers)

Keys go in `.env`, which is never committed. Only providers with a key are used, in the order given by `LLM_PROVIDERS`.
A provider that hits its limit is paused (a minute for per-minute limits, until midnight UTC for daily ones) and the same
request moves to the next one.

| Provider | Setting(s) | Default model | Notes |
|---|---|---|---|
| Groq | `GROQ_API_KEY` | `openai/gpt-oss-120b` | Also does the web research |
| Gemini | `GEMINI_API_KEY` | `gemini-3.8-flash` | Can also do web research; each request times out after `GEMINI_TIMEOUT_SECONDS` (90) |
| Mistral | `MISTRAL_API_KEY` | `mistral-small-latest` | Free plan may train on requests |
| NVIDIA NIM | `NVIDIA_API_KEY` | `nvidia/nemotron-3.5-lightning-30b-a3b` | About 40 requests a minute |
| Cloudflare Workers AI | `CLOUDFLARE_ACCOUNT_ID` + `CLOUDFLARE_API_TOKEN` | `@cf/meta/llama-3.3-70b-instruct-fp8-fast` | 10,000 Neurons a day; token needs only *Workers AI* permission |
| OpenRouter | `OPENROUTER_API_KEY` | `openrouter/free` | 50 requests a day; best kept last |
| Hugging Face | `HF_TOKEN` | `openai/gpt-oss-20b` | Not in the default order |

Change any model with its `*_MODEL` line. Test every provider with one tiny request (stop the app first):

```bash
python tools/check_providers.py            # add --unblock to clear pauses
```

---

## Using it

- **Create:** type a request in plain English ("8 Year 9 science questions on photosynthesis at all three levels"), or open
  **Prefer a form?** for every option.
- **Results:** Ready / Unverified / Failed / Reported boxes, the reason behind every label, evidence with page numbers, and
  **Question paper (all levels)**.
- **Review mode:** every question that needs a check, across all three levels, one at a time.
  Keys: **A** approve, **R** reject, **W** report a wrong answer, **S** skip, **←** back.
- **Library:** one row per request (all three levels together) and per book.
- **Quality:** label stored questions blind (Correct / Wrong / Flawed) and measure the checks.
- **Status:** providers, pauses, usage and storage.

---

## Measured results

Evaluation on 48 stored questions labelled blind (the labeller does not see the AI result), policy `2026-12.1`:

| Metric | Result | 95% Wilson interval |
|---|---|---|
| Precision of AI-verified | 8 / 8 = 100% | 67.6% – 100% |
| Bad questions caught | 7 / 7 = 100% | 64.6% – 100% |
| Correct questions held back for a teacher | 33 / 41 = 80.5% | 66.0% – 89.8% |
| Correct questions rejected | 7 / 41 = 17.1% | 8.5% – 31.3% |

The system is deliberately cautious: nothing wrong reached *Ready*, at the cost of sending many correct questions to a teacher.
The sample is small, so more labels are needed before trusting the precision figure.

```bash
python tools/evaluate.py report --save "note"   # writes outputs/benchmark_<date>.md
python tools/recheck.py                           # re-run today's checks on stored questions (preview; --apply saves, with a backup)
```

---

## Project layout

```
run.py                 start the server (prints keys found and providers in use)
app/
  main.py              FastAPI endpoints and the job queue (one worker)
  agents.py            the 17 steps and the four agents
  core.py              prompts, model calls, maths checks, final decision per question
  policy.py            the trust rules: labels, blockers, independence, versions
  verification.py      parsing and normalising checker replies
  grounding.py         evidence relevance, quotes and page numbers
  variety.py           repeats, curriculum questions, sub-topics, level words, British spelling
  providers.py         the provider pool, failover and pauses
  rag.py               embeddings (fastembed, with an offline fallback) and retrieval
  paper.py             the question paper
  evaluation.py        the quality benchmark
  recheck.py           re-checking stored questions with current code
  explain.py           plain-English reasons for each label
  db.py                SQLite: jobs, questions, evidence, curriculum, provider state, labels
  books.py, chat.py, curriculum.py, gemini_llm.py, review.py
static/                the interface (plain HTML/JS/CSS)
tests/                 unit and end-to-end tests with fake model servers (no live calls)
tools/                 check_providers.py, evaluate.py, recheck.py
docs/                  ARCHITECTURE.md, HISTORY.md, screenshots and diagrams
```

---

## Tests

All 196 tests run offline against fake providers: no key is used and nothing is charged.

```bash
python tests/test_app.py            # end-to-end: jobs, levels, books, paper, reuse (50)
python tests/test_providers.py      # failover, pauses, every provider's request shape (26)
python tests/test_verification.py   # missing, malformed and conflicting checker replies (23)
python tests/test_variety.py        # repeats, level words, spelling, sub-topics (21)
python tests/test_policy.py         # the trust rules (19)
python tests/test_grounding.py      # evidence, quotes, pages (18)
python tests/test_calculator.py     # roots, powers, pi, trigonometry, rounding (9)
python tests/test_ai_checks.py      # blind choice, quoted evidence (9)
python tests/test_live_findings.py  # bugs found in real runs (7)
python tests/test_benchmark.py      # the quality benchmark (6)
python tests/test_paper.py          # the question paper (4)
python tests/test_recheck.py        # re-checking stored questions (4)
```

---

## Limits

- Free tiers run out: a day of heavy testing can use every provider's daily allowance.
- The curriculum catalogue is mainly KS1–KS3 Mathematics; other subjects and GCSE rely on web research.
- Code proves maths answers. For other subjects the checks rely on independent AIs agreeing and on source sentences.
- The "beyond this key stage" word list covers biology only.
- Text-based PDFs only (no OCR), up to 25 MB.
- Never share `.env`: it holds your keys.

---

## Author

**Matrika Dhamala**, MSc Artificial Intelligence, University of East London. Built as an intelligent-systems coursework project.
