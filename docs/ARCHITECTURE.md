# Architecture

This page explains how UK MCQ Studio turns a request into checked questions, and why each part exists.
The diagrams are Mermaid: they render on GitHub and in VS Code (Markdown Preview Mermaid Support).

## 1. The big picture

```mermaid
flowchart LR
    UI[Browser<br/>static HTML/JS] -->|REST| API[FastAPI<br/>app/main.py]
    API --> Q[(Job queue<br/>one worker)]
    Q --> P[Pipeline of 17 steps<br/>app/agents.py]
    P --> POOL[Provider pool<br/>app/providers.py]
    POOL --> G[Groq] & GE[Gemini] & N[NVIDIA] & C[Cloudflare] & O[OpenRouter]
    P --> DB[(SQLite<br/>data/library.sqlite3)]
    API --> DB
    P --> POL[Policy<br/>app/policy.py]
    API --> POL
```

- **One worker** runs jobs one at a time. That keeps every provider inside its free-tier rate limits and makes runs reproducible.
- **One database** holds everything: requests, questions, evidence, research, curriculum statements, provider pauses, labels and the audit trail.
- **One policy file** decides every label. The API, exports, library reuse and the "How it works" page all read from it, so the rules cannot drift apart.

## 2. The pipeline: four agents, 17 steps

```mermaid
flowchart TB
    subgraph R[Agent 1 · Reader]
        R1[Router] --> R2[PDF reader] --> R3[Evidence builder]
    end
    subgraph S[Agent 4 · Curriculum scout]
        S1[Curriculum mapper] --> S2[Curriculum verifier<br/>GOV.UK word for word] --> S3[Researcher<br/>web search] --> S4[Source fetcher]
    end
    subgraph W[Agent 2 · Writer]
        W1[Evidence ranker<br/>RAG] --> W2[Question writer] --> W3[Deduplicator]
    end
    subgraph V[Agent 3 · Verifier]
        V0[Library matcher] --> V1[Maths verifier] --> V2[Blind solver] --> V3[Reviewer] --> V4[Quality gatekeeper] --> V5[Second reviewer] --> V6[Librarian]
    end
    R --> S --> V0
    V0 -->|shortfall only| W1
    W3 --> V1
```

Steps run in a fixed order; any step can be **skipped** with a recorded reason (for example "using your uploaded document, no web research",
or "nothing left that needs a person"). Every step writes one row to `agent_runs` (provider, calls, tokens, result), shown on the job page.

| Step | Model? | Why it exists |
|---|---|---|
| Router | code | Turns the request into a run configuration (year → key stage, mode, level) |
| PDF reader / Evidence builder | code | Extracts text with page numbers; the same file is never read twice (SHA-256) |
| Curriculum mapper / verifier | code | Finds official statements and checks them against the live GOV.UK text (cached) |
| Researcher | **model** | Finds teaching sources; saved per subject, year and topic and reused |
| Source fetcher | code | Downloads pages, respects robots.txt, records licence hints and a source tier |
| Library matcher | code | Serves stored questions first; only the shortfall is written |
| Evidence ranker | code | Hybrid retrieval: embedding similarity plus keywords; caps curriculum prose for non-maths subjects |
| Question writer | **model** | Small batches; told about sub-topics, level limits and the other levels' questions |
| Deduplicator | code | Drops repeats (words and meaning), questions about the curriculum, and words beyond the key stage |
| Maths verifier | code | Recomputes answers exactly; checks equal options, simplest form, format cues |
| Blind solver | **model** | A different provider answers without the key (shuffled options for word questions) |
| Reviewer | **model** | Structured verdict: exactly one correct option, explanation, objective match, year fit |
| Quality gatekeeper | code | Evidence grounding, originality, British spelling, the first decision |
| Second reviewer | **model** | Independent re-read of what still needs a person; a pass may quote a source sentence |
| Librarian | code | Stores questions, fingerprints, evidence links and the audit trail |

## 3. How one question gets its label

```mermaid
flowchart TB
    A[New question] --> B{Any code check FAILED?<br/>wrong key, equal options, bad form}
    B -- yes --> F[Failed]
    B -- no --> C{Any BLOCKER?<br/>missing or incomplete check,<br/>answer conflict, disputed key,<br/>no evidence where required,<br/>invented page or quote,<br/>content above the year}
    C -- yes --> U[Unverified<br/>a person decides]
    C -- no --> D{Any warning left?}
    D -- no --> AV[AI-verified]
    D -- yes --> E{Independent second reviewer<br/>clears it?}
    E -- yes --> AV
    E -- no --> U
    AV --> H{Person}
    U --> H
    H -- approves --> AP[Approved]
    H -- rejects --> F
    H -- reports --> RP[Reported]
```

Rules that shape this flow (`app/policy.py`):

1. **A failed check is final.** A second AI cannot overrule code.
2. **A second AI agreeing is evidence, never proof.** It can clear soft warnings (style, level wording, an objective code cannot check), never a blocker.
3. **Independence.** The checkers prefer a different provider from the writer; a second review from the writer's own provider does not count.
4. **PDF mode needs a quote** that code finds in the document, except for a **calculation proved by code**: recomputed exactly, solved to the same value by an independent model, and fully reviewed. A document teaches the method, not those exact numbers.
5. **Outside PDF mode**, a question no source sentence states (typical for skills such as grammar) can still be AI-verified, but only when every independent check agrees.
6. **Human decisions are stored apart** from the AI result and never change it. The benchmark grades the AI result only.
7. **Policy is applied when a question is read.** Change the policy and every stored question is re-judged; the version it was made under stays in its record.

## 4. Providers and failover

```mermaid
sequenceDiagram
    participant S as Step (e.g. Blind solver)
    participant P as Provider pool
    participant A as Provider A (writer)
    participant B as Provider B
    participant D as Database
    S->>P: structured(prompt, avoid=[writer])
    P->>B: request (A is avoided: it wrote the questions)
    B-->>P: 429 daily limit
    P->>D: pause B until 00:01 UTC, with the reason
    P->>P: next provider in LLM_PROVIDERS
    P-->>S: reply + which provider answered
```

- Per-minute limits pause a provider for about a minute; daily, monthly, credit and key problems pause it longer; a retired model pauses it for a day with a clear message.
- A malformed or cut-off reply is not an outage: it is retried with more room, then moved on, and the provider is not paused.
- One call budget per job covers all providers together.
- `/api/health` reports whether an **independent check** is possible right now; the interface warns before a job that could not become Ready.

## 5. Where the data lives

| Table | Holds |
|---|---|
| `jobs`, `job_groups` | Requests with exact and scope fingerprints; the Easy/Medium/Hard jobs of one request |
| `questions` | Every question as JSON (checks, verification, evidence, policy version), its decision, human status, fingerprint |
| `question_evidence` | Which source passage (document, page, excerpt) supports which question |
| `doc_extracts`, `files` | PDF text and page maps, by file fingerprint |
| `evidence_cache`, `chunk_vectors` | Saved web research and embedding vectors (a passage is embedded once) |
| `curriculum_statements` | The catalogue, with live GOV.UK verification status |
| `books`, `book_sections` | Long PDFs split into sections; resumable after a crash |
| `agent_runs`, `events` | The audit trail of every step |
| `provider_state`, `provider_usage` | Pauses and daily usage per provider |
| `gold_labels`, `benchmark_runs` | Your blind quality labels and saved benchmark results |

## 6. Design choices worth defending

- **Code before models.** Anything code can decide (arithmetic, equal options, invented quotes, repeats, level words) is decided by code, which cannot be talked round.
- **Disagreement is information.** The blind solver never sees the key, so agreement means something; a conflict blocks the question instead of being averaged away.
- **Cheap by design.** Library reuse, saved research, stored vectors and a cached model layer mean a repeated request costs zero tokens.
- **Honest labels.** "Unverified" is a normal outcome, with the reason shown. The goal is that *Ready* is trustworthy, not that everything is Ready.
- **Measured, not assumed.** The Quality page turns "AI-verified" into a precision figure with a confidence range.
