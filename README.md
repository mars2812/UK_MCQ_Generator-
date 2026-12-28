# UK MCQ Studio

A multi-agent system that writes multiple-choice questions for pupils in England, then checks them with code and with a second,
independent AI before anything is marked **Ready to use**.

Questions can come from three places:

| Mode | You give | Evidence used |
|---|---|---|
| **UK curriculum** | Year group, subject, topic, number of questions | National Curriculum statements, plus teaching sources found by web research |
| **Your PDF** | A PDF (long books are split into sections) | The document itself, with page numbers |
| **Field or book** | Any subject outside the school curriculum | Web research |

Every request can be made at **Easy, Medium and Hard** together, and the result can be opened as a clean, numbered
**question paper** with answer lines, ready to print or download.

> AI-verified does not mean guaranteed. It means every required automatic check finished and agreed. For exams or other
> high-stakes use, a teacher should still read the questions.

---

## Quick start

```bash
pip install -r requirements.txt
cp .env.example .env          # then add at least one key (see Providers)
python run.py                 # open http://127.0.0.1:8000
```

On start the app prints which keys it found and which providers it will use (never the keys themselves).

---

## How a question is made

17 single-purpose steps, grouped into four agents. Most steps are plain code and cost no tokens.

| Agent | Steps | What it does |
|---|---|---|
| **1 Reader** | Router, PDF reader, Evidence builder | Understands the request, reads and fingerprints the file, cuts it into evidence chunks |
| **4 Curriculum scout** | Curriculum mapper, Curriculum verifier, Researcher, Source fetcher | Finds the official objectives (checked word for word against GOV.UK) and trusted teaching sources |
| **2 Writer** | Evidence ranker, Question writer, Deduplicator | Picks the best evidence (RAG), writes questions in small batches, removes repeats |
| **3 Verifier** | Library matcher, Maths verifier, Blind solver, Reviewer, Quality gatekeeper, Second reviewer, Librarian | Reuses stored questions, checks every new one, decides its label, saves it |

See [docs/ARCHITECTURE.md](docs/ARCHITECTURE.md) for diagrams and details.

### The checks

| Check | Done by | Catches |
|---|---|---|
| **Recompute the answer** | Code: exact fractions, plus roots, powers, π and trigonometry with rounding rules | Wrong keys, two options with the same value |
| **Blind solve / blind choice** | A *different* AI, which never sees the key (options shuffled for word questions) | Keys that another model would not reach |
| **Review** | An AI judge | Ambiguity, two correct options, content beyond the year group, outdated science |
| **Evidence** | Code | Answers no source supports; invented page numbers, ids or quotations |
| **Second review** | A *different* AI from the writer | Remaining doubts. It can clear minor warnings, never a real problem |
| **Variety** | Code (plus meaning, when the embedding model is installed) | The same question in other words, within a level or across levels |
| **Level and wording** | Code | Questions about the curriculum itself, terms beyond the key stage (biology), American spelling |

### Labels (policy `2026-12.1`, in `app/policy.py`)

The first label that applies wins:

**Reported** (someone said it is wrong) → **Failed** (a check failed or a person rejected it) → **Approved** (a person approved it) →
**AI-verified** (every required check finished and passed) → **Unverified** (anything else: a person should look).

Only **Approved** and **AI-verified** are *Ready to use*. Key rules:

- A checker must come from a **different provider** than the writer. With only one provider available, nothing becomes AI-verified,
  and the app warns you before you start.
- **PDF questions** need a sentence that code finds in your document, except a **calculation proved by code** (recomputed, solved
  to the same value by an independent model, and fully reviewed): any subject, no quote needed.
- Stored questions are always judged by the **current** policy. The version they were made under is kept for the audit trail.

---

## Providers (all free tiers)

Keys go in `.env`. Only providers with a key are used, in the order given by `LLM_PROVIDERS`. A provider that hits its limit is
paused (a minute for per-minute limits, until midnight UTC for daily ones) and the same request moves to the next one.

| Provider | Setting(s) | Default model | Notes |
|---|---|---|---|
| Groq | `GROQ_API_KEY` | `openai/gpt-oss-120b` | Also does the web research |
| Gemini | `GEMINI_API_KEY` | `gemini-3.8-flash` | Can also do web research |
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

- **Create**: type a request in plain English ("8 Year 9 science questions on photosynthesis at all three levels") or fill the form.
  Tick **Make new questions** to skip the library.
- **Results**: Ready / Unverified / Failed / Reported boxes (each explained), the reason behind every label in plain English,
  evidence with page numbers, and **Question paper (all levels)**.
- **Review mode**: "Review them one by one" shows every question that needs your check, across all three levels, one at a time.
  Keys: **A** approve, **R** reject, **W** report a wrong answer, **S** skip, **←** back.
- **Library**: one row per request (Easy, Medium and Hard together) and per book. Repeats and near-identical requests are served from the database with zero tokens.
- **Quality**: label stored questions blind (Correct / Wrong / Flawed) and measure how far *AI-verified* can be trusted.
- **Status**: provider pauses, usage and storage.

---

## Measuring quality

The **Quality** page grades the automatic checks against your own labels, ignoring your approvals:

- precision of AI-verified, bad questions caught, correct questions held back or wrongly rejected, each with a 95% Wilson range;
- which checks caught the bad questions, and which slipped through;
- saved runs to compare before and after a change, and a Markdown report.

```bash
python tools/evaluate.py report --save "note"   # writes outputs/benchmark_<date>.md
python tools/recheck.py                           # re-run today's code checks on stored questions (preview; --apply saves, with a backup)
```

Label at least 30 AI-verified questions before trusting the precision figure (10 out of 10 correct still only shows it is above about 72%).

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
  db.py                SQLite: jobs, questions, evidence, curriculum, provider state, labels
  books.py, chat.py, curriculum.py, gemini_llm.py, review.py
static/                the interface (plain HTML/JS/CSS, no build step)
tests/                 unit and end-to-end tests with fake model servers (no live calls)
tools/                 check_providers.py, evaluate.py, recheck.py
docs/                  ARCHITECTURE.md, HISTORY.md
```

---

## Tests

All tests run offline against fake providers; no key is used and nothing is charged.

```bash
python tests/test_app.py            # end-to-end: jobs, levels, books, paper, reuse (50)
python tests/test_providers.py      # failover, pauses, every provider's request shape (24)
python tests/test_verification.py   # missing, malformed and conflicting checker replies (23)
python tests/test_policy.py         # the trust rules (19)
python tests/test_grounding.py      # evidence, quotes, pages (18)
python tests/test_variety.py        # repeats, level words, spelling, sub-topics (17)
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
