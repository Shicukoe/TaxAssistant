# TaxAssistant

**A self-hosted, citation-grounded RAG assistant for Vietnamese tax law.** Every answer quotes the law verbatim, every quote is checked against the stored text, and every answer is resolved *as of a date*, so the assistant knows which law was in force when.

Everything runs on one small home server with no GPU (4-core CPU, 8 GB RAM, Docker in WSL2): the answer model, embeddings and guardrails are local, and questions never leave the machine. Built for a practising accountant who advises household businesses and small companies and looks things up quickly while she works.

<p align="center">
  <img src="docs/images/answer-ceased-light.png" width="49%" alt="Answer: the business licence fee was abolished from 2026, citing the resolution clause">
  <img src="docs/images/answer-deadline-dark.png" width="49%" alt="Answer: deadline moved from Saturday 31/10 to Monday 2/11, with the calendar computed by code">
</p>

---

## Contents

- [What it does](#what-it-does) — three real questions
- [Highlights](#highlights)
- [System overview](#system-overview)
- [Data](#data) — sources, pipeline, quality layers, data model
- [AI](#ai) — answer graph, retrieval, models, guardrails, evaluation
- [Software](#software) — runtime, web app, tech stack
- [Deploy with Docker](#deploy-with-docker)
- [Getting started](#getting-started) — running directly on a development machine
- [Accounts and remote access](#accounts-and-remote-access)
- [Known limitations](#known-limitations)
- [Repository layout](#repository-layout)
- [Roadmap](#roadmap)
- [Documentation](#documentation)

---

## What it does

The first user, a practising accountant, asked the first two questions below. The third is from the evaluation set. All three were answered wrongly at first. Each failure led to a fix in the data or the code, not in the prompt.

| Question (Vietnamese, as asked) | First answer | Why it failed | Fix |
|---|---|---|---|
| *"2026 còn phải nộp thuế môn bài ko"* (is the business licence fee still due in 2026?) | Cited a "Law on Licence Tax" that does not exist | Resolution 198/2025/QH15, which abolished the fee from 1 Jan 2026, was not in the corpus, and the collector skipped fee and land documents | Wider collection filter (+166 documents); a new **`cham_dut` (ceased)** relation read from *"Chấm dứt việc thu, nộp lệ phí môn bài từ ngày 01 tháng 01 năm 2026"*; the declaring clause is pulled into context automatically |
| *"Ngày 2-11 là hạn cuối nộp thuế sử dụng đất phi nông nghiệp"* (is 2 November the deadline for non-agricultural land tax?) | "No legal basis found" | The law says *31 October*. In 2026 that is a Saturday, so the deadline moves to Monday, and a small model does not work out weekdays reliably | **Deterministic deadline rule**: when a question is about a deadline, code adds the holiday rule (Decree 252/2026, Art. 3(7)) and a computed calendar line. A date or weekday the model writes in the conclusion must match that line |
| *"Nộp hồ sơ khai thuế chậm 75 ngày thì bị phạt bao nhiêu?"* (filed 75 days late: what is the fine?) | 5–8 million (the 31–60-day bracket) | The 61–90-day clause ranked 5th, but only 4 articles were sent to the model | 5 articles sent, to match the recall@5 the search is measured on. The conclusion is now 8–15 million |

<p align="center">
  <img src="docs/images/answer-penalty-light.png" width="80%" alt="Penalty answer: fined 8 to 15 million, with point a, clause 4, Article 13 quoted under it">
</p>

The third question today. The first sentence is the answer (*"Bị phạt từ 8 đến 15 triệu đồng."*), the next one says why, and its **[1]** links to the quoted clause. The quote is the original text, inserted by code from the block code the model wrote: point a holds the 61–90-day case, and the fine sits in the lead-in of clause 4, which is shown above it. Under each answer, *Đúng / Sai / Chưa đủ* (correct / wrong / incomplete) with an optional note are stored for evaluation.

The deadline screenshot at the top shows both sides of the system. The date is right (Saturday 31/10 → Monday 2/11), and the calendar line under the answer is computed by code. The model still ties that date to the wrong case: it names *adjusted declarations*, while the 31 October deadline is for the yearly payment. The quotes underneath show the reader which case applies. See [Known limitations](#known-limitations).

---

## Highlights

| | |
|---|---|
| **Verified citations** | Each article is split into coded blocks (`1.4.a` = point a, clause 4 of passage 1). The model only writes block codes (a JSON-schema `enum`, so it cannot invent one); code inserts the original text and still checks it character for character before showing it. |
| **Short, direct answers** | One direct first sentence (the fine, the date, the number, or Yes / No), then 1–2 sentences of why with `[n]` marks pointing to the quoted clauses. The model writes in its own words; the context it reads carries no copyable source lines. |
| **Point-in-time answers** | Each answer is resolved at an as-of date read from the question by rules ("năm 2025", "1/7/2026", "hiện nay"; questions about the current year use today). Laws repealed by a newer law, and charges that have ceased, are labelled with the exact clause that ended them. |
| **Hybrid retrieval** | PostgreSQL full-text search and BGE-M3 vectors (pgvector), fused with reciprocal rank fusion and filtered by validity at the as-of date. |
| **Deterministic where it matters** | As-of date, cross-references, deadline calendar, numbers and dates in the conclusion: all checked by code, not by the model. |
| **Multi-part questions** | Long analytical questions are split into focused sub-queries. Each is retrieved separately and answered point by point. |
| **Guardrails in layers** | Behaviour by question intent, edge cases (verbatim text, numbers compared by value, dates, stray scripts, OCR, quarantine), and an honest fallback when nothing in the law fits. Every check writes one record with its layer, so a failure points to the step that caused it. |
| **Streaming UI** | Answers stream token by token, marked *"not yet verified"* until the checks finish and the verified version replaces the draft. |
| **Answers survive a refresh** | Questions run in a server-side queue, detached from the browser connection: refreshing the page or switching tabs resumes the answer where it is, a dropped connection reconnects, and a Stop button replaces Send while an answer is running. Several users are served one at a time, with their place in the queue shown. |
| **Training data, collected safely** | The exact request and raw output of every model call are stored, together with the asker's rating. Only answers rated correct can become training targets. |
| **Understands loose questions** | A short routing call reads the message (and the previous question) and rewrites it in legal terms: abbreviations spelled out, follow-ups merged. Greetings, comments about the assistant and off-topic messages get a short fixed reply instead of a forced legal answer. |
| **Fully local** | llama.cpp for generation and embeddings. No external API at runtime. |

---

## System overview

```mermaid
flowchart LR
    subgraph DATA["① Data"]
        direction TB
        S1["Ministry of Justice<br/>legal database"] --> P["Dagster pipeline<br/>download · parse · check · link"]
        S2["Official Gazette<br/>congbao · chinhphu.vn"] --> P
        P --> DB[("PostgreSQL + pgvector<br/>documents · articles · clauses<br/>relations · embeddings")]
    end

    subgraph AI["② AI"]
        direction TB
        G["LangGraph answer graph"]
        LLM["Qwen3.5-2B<br/>llama-server"]
        EMB["BGE-M3<br/>llama-server"]
        G --- LLM
        G --- EMB
    end

    subgraph SW["③ Software"]
        direction TB
        WEB["FastAPI web app<br/>Ask · Library · Performance"]
        UI["Browser<br/>any device in the tailnet"]
        UI <-->|"NDJSON stream"| WEB
    end

    DB <--> G
    WEB <--> G
    WEB <--> DB
```

---

## Data

### Sources and compliance

No source in this domain publishes an explicit reuse licence. The project only uses publicly available data and collects it without breaking any published rule: `robots.txt` is honoured per host, every request is rate-limited, CAPTCHA-protected search is never automated, and the UI names its sources.

| Source | Used for |
|---|---|
| Ministry of Justice legal database (vbpl.vn, JSON API) | Full text, validity status, article markup, attachments |
| Official Gazette (congbao.chinhphu.vn), chinhphu.vn | Fallback text and discovery of new documents |

**Scope.** Taxes, invoices, tax administration and penalties, plus the charges an accountant meets alongside them: the business licence fee, registration fees, fees and charges, land-use levy, land and water-surface rent. A survey of all 57,788 central documents on the portal found that whole groups of fee and land documents were being missed, because their titles do not contain the word "thuế" (tax). The collector now matches them by URL and title.

### Pipeline

The pipeline is a set of [Dagster](https://dagster.io) assets with data-quality checks. It runs weekly, and each stage reports per-document failures without stopping the run.

```mermaid
flowchart LR
    A["source_health<br/>live probe per site"] --> B["moj_document_list<br/>sitemap → tax documents"]
    B --> C["moj_documents<br/>JSON, raw copy kept"]
    C --> D["moj_attachments<br/>.doc / .pdf"]
    C --> E["congbao_documents<br/>fallback text"]
    D --> F["converted_attachments<br/>Apache Tika → XHTML"]
    C --> G["database_documents<br/>split + quality checks"]
    E --> G
    F --> G
    G --> H["consolidated_links<br/>consolidated ↔ base"]
    G --> I["replaced_links<br/>replaced · repealed · ceased"]
    G --> J["chunk_embeddings<br/>BGE-M3 vectors"]
```

**Parsing.** HTML and converted attachments are split into *Article → clause → point* with character spans, so a citation can be labelled "point a, clause 4, Article 13". Documents without articles fall back to Roman-numbered sections, then numbered sections, then fixed-length passages. Legacy TCVN3-encoded text is converted to Unicode. Text from PDFs is marked as OCR: it is searchable but never quoted.

**Relations rebuilt from the text.** The source API returns no amendment graph, so relations are reconstructed from the documents themselves:

| Relation | Read from | Count |
|---|---|---|
| consolidated → base, amending → base | preamble of consolidated documents | 70 · 409 |
| replaced / repealed | effect articles: *"Luật Quản lý thuế số 38/2019/QH14 … hết hiệu lực kể từ ngày Luật này có hiệu lực"*, *"Nghị định này thay thế: a) …"* | 132 · 37 |
| ceased charge | *"Chấm dứt việc thu, nộp lệ phí môn bài từ ngày 01 tháng 01 năm 2026"*. No document number is given, so the targets are the earlier documents named after that charge. | 5 |

<p align="center"><img src="docs/images/document-ceased-light.png" width="70%" alt="Decree 139/2016 labelled 'no longer applies from 01/01/2026' with the quoted clause"></p>

### Four layers that keep the data clean

| Layer | What it does |
|---|---|
| 1. Standard tools for file formats | Apache Tika reads Word, RTF and PDF; there are no hand-written format parsers. |
| 2. Invariant checks + quarantine | Every document is checked for encoding, heading order, coverage and passage length. A document that fails a hard check is **quarantined**: searchable, never quoted, and listed for manual review (84 at present). |
| 3. Golden cases | Every real defect found becomes a fixed regression case, run on the real document (16/16 pass). |
| 4. Markup-learned structure | Where the portal provides article markup, it is the ground truth for the splitter. |

### Data model

```mermaid
erDiagram
    documents ||--o{ provisions : "Article / clause / point"
    documents ||--o{ chunks : "one per Article"
    chunks ||--o{ chunk_positions : "clause & point spans"
    chunks ||--o{ embeddings : "vector per model version"
    documents ||--o{ document_relations : "consolidates / amends / replaces / ceases"
    documents ||--o{ document_checks : "quality invariants"
    users ||--o{ conversations : "owns"
    conversations ||--o{ questions : "turns"
    questions ||--|| answers : "answered by"
    questions ||--o{ model_calls : "exact request + raw output"
    answers ||--o| answer_feedback : "rating + note"
```

**Current corpus:**
- 3,096 tax documents, 131 of them consolidated texts
- 95,301 articles, clauses and points
- 18,688 searchable passages, all embedded

---

## AI

### Answer graph

The answer graph is a fixed [LangGraph](https://langchain-ai.github.io/langgraph/) `StateGraph`, not an agent. That keeps latency predictable, makes sure the citation check always runs, and lets every failure be traced to one step. A Postgres checkpointer keeps multi-turn conversations.

```mermaid
flowchart TD
    Q([Question]) --> U["understand_question<br/>as-of date by rules · routing call: kind + rewritten query"]
    U -->|"greeting · about the app · off-topic"| ST["reply_small_talk<br/>fixed reply per kind"]
    U -->|"'X là gì?'"| DEF["look_up_definition<br/>'Giải thích từ ngữ' articles"]
    U -->|other| SP["split_question<br/>long question → 2–5 sub-queries"]
    DEF -->|not found| SA
    SP --> SA["search_articles<br/>hybrid search per sub-query"]
    SA --> RA["add_referenced_articles<br/>follow 'khoản 2 Điều 9' · ceasing clause"]
    RA --> DL["add_deadline_rule<br/>holiday rule + computed calendar"]
    DL --> WA["write_answer<br/>Qwen3.5-2B · cites block codes · JSON schema · streamed"]
    DEF -->|found| CC
    WA --> CC["check_citations<br/>code → verbatim text · numbers & dates · copied sources · OCR · quarantine"]
    CC --> SV["save_answer<br/>answer · model calls · usage"]
    ST --> SV
    SV --> A([Verified answer])
```

Administrators can open every answer's steps: time per step and the state each step produced.

<p align="center"><img src="docs/images/steps-dark.png" width="80%" alt="Per-step debug panel with timings and state"></p>

### Retrieval

1. **Keyword**: PostgreSQL full-text search on accent-stripped text (`unaccent`), with a length-normalised rank and a boost for matching article titles.
2. **Semantic**: BGE-M3 vectors with exact cosine search in pgvector, so filters never cause missed results.
3. **Fusion**: reciprocal rank fusion (k = 60), weighted by legal authority (laws and consolidated texts above decrees, guidance letters last). The top 5 articles go to the model.
4. **Validity at the as-of date**: documents not yet in force, or already expired, are filtered out. A document titled for one year only ("…trong năm 2025") counts as expired after that year when the portal gives no end date. Base laws are hidden when a consolidated version exists. Repealed laws, ceased charges and old documents with unreliable status are ranked last and labelled.
5. **Context**: each passage is embedded together with its document type, number, title and article heading (contextual retrieval).

### Models

| Role | Model | Runtime | Licence |
|---|---|---|---|
| Routing, answer generation, question splitting | Qwen3.5-2B, Q4_K_M | llama.cpp `llama-server`, CPU | Apache-2.0 |
| Embeddings | BGE-M3, f16 GGUF (converted locally from the BAAI weights) | second `llama-server`, CPU | MIT |

### Guardrails

Each check writes `{layer, name, passed, action, detail}`. Layer 1 is behaviour by question intent, layer 3 is edge cases.

| | Layer | Check | On failure |
|---|---|---|---|
| a | 3 | The text inserted for a block code matches the stored article verbatim | Quote dropped |
| b | 3 | The block code belongs to this question's context (the JSON-schema `enum` already forces it) | Quote dropped |
| b2 | 3 | Every `[n]` mark points to a shown citation; marks are renumbered in display order | Mark removed |
| b3 | 1 | The first sentence answers directly for the intent (a fine, a date, a number, Yes / No) | Measured |
| b4 | 1 | When code computed which clause a number falls in ("75 days → 61–90 days"), that clause is cited | Measured |
| b5 | 3 | Dotted block codes written into the text ("under 1.4.a"); plain "khoản 2" is left alone, as it is usually the law's own cross-reference | Turned into `[n]` marks |
| b6 | 1 | The answer starts by copying a source line ("Decree 252/2026/NĐ-CP — 3. …") | Measured; the text is not edited |
| c | 3 | Every number in the answer is in a verified quote, compared by value ("8 triệu" = "8.000.000 đồng"), except numbers from the question, the as-of date and citation labels; full dates and weekdays against quotes and the computed calendar | Number flagged |
| c2 | 3 | A weekday written next to a full date is wrong | Fixed by code |
| c3 | 3 | Stray characters from another script (Chinese, Cyrillic…) or a literal `[n]` placeholder | Removed, logged |
| d | — | No passage retrieved, the model reports no basis, or no quote verifies | A fixed "no matching provision found" reply with a hint to ask more precisely; the model's guess and the quotes are not shown |
| e | 3 | OCR text is never quoted | Document number + link only |
| f | 3 | Quarantined documents are never quoted | Document number + link only |
| h | — | The message is not a tax question (routing: greeting, about the assistant, off-topic) | Fixed reply per kind; a routing failure falls back to treating it as a tax question. A rewritten query that adds a number not in the message is discarded |

### Evaluation

Search is measured on 22 questions with labelled correct articles: 20 written to match the user's style, plus 2 of her real questions (`python -m app.answer.measure_search`, 23 Oct 2026):

| Method | recall@5 | MRR@10 | recall@20 |
|---|---|---|---|
| Keyword | 0.36 | 0.30 | 0.45 |
| Semantic (BGE-M3) | 0.91 | 0.79 | 0.91 |
| **Hybrid (RRF)** | **0.91** | 0.68 | 0.91 |

recall@5 equals recall@20, so a reranker would not recover any missed article on this set, and none is used yet. Hybrid ranks the right article lower than semantic search alone (MRR 0.68 vs 0.79): the user's real questions find the right article at rank 4–5.

The **full pipeline** is measured on the same 22 questions with the real model and guardrails, without writing to the database (`python -m app.answer.measure_answers`; Qwen3.5-2B, 4 CPU threads):

| Metric | Result |
|---|---|
| Questions with at least one verified citation | 21/22 |
| Questions citing the expected document | 20/22 |
| Dropped quotes · broken citation links | 0 · 0 |
| First sentence answers directly | 18/18 |
| First sentence copies a source line | 1/22 |
| Tokens per answer (context in / written out) | ~3,060 / ~320 |

Other measurements:
- **Cross-references**: 98% of in-document references resolve to the target article.
- **Speed on CPU (4 threads)**: Qwen3.5-2B reads the context at about 130 tokens/s and writes at 16–18 tokens/s with llama.cpp. Reading the context is most of the time, so the context is kept to about 6,500 characters of law, shared between articles so that short ones take only what they need. OpenVINO GenAI (int4) was 2.6–3× slower on the same requests, its MTP speculative decoding only works with greedy decoding (the small model then loops and breaks the JSON), and ONNX Runtime GenAI does not support Qwen3.5 yet.
- **CPU runs are not repeatable token for token**: the same code gives different wording between runs, so runs are compared by these metrics, not by text.

The evaluation method, with sources for every metric, is in [`docs/danh-gia.md`](docs/danh-gia.md).

---

## Software

### Runtime

```mermaid
flowchart LR
    subgraph Server["Home server · Windows 10 + WSL2 (Ubuntu) · 4-core CPU, 8 GB, no GPU"]
        direction LR
        TS["tailscale serve<br/>HTTPS (on Windows)"]
        subgraph Docker["Docker Compose"]
            W["web · FastAPI + uvicorn<br/>127.0.0.1:8000"]
            L1["llm · llama-server<br/>Qwen3.5-2B"]
            L2["embed · llama-server<br/>BGE-M3"]
            PG[("db · PostgreSQL 18<br/>+ pgvector")]
            Dag["pipeline · Dagster<br/>weekly, by cron"]
        end
        TS --> W
        W --> L1
        W --> L2
        W --> PG
        Dag --> PG
        Dag --> L2
    end
    Phone["Phone / PC<br/>in the tailnet"] -->|"https://machine.tailnet.ts.net"| TS
    Dev["Development laptop<br/>(GPU, SSH over Tailscale)"] -.->|ssh| Server
```

Only the web app publishes a port, and only on `127.0.0.1`. Other devices reach it through `tailscale serve` (HTTPS, private tailnet). The server is administered over SSH inside the tailnet; the database is backed up every night to a Windows drive, and the data pipeline runs every Monday.

### Web app

- **Accounts**: email and password. Registration and password reset are confirmed with a 6-digit email code. Each person sees only their own conversations.
- **Ask** (*Hỏi đáp*): ChatGPT-style layout with conversation history and streamed answers. Each answer has its as-of date, verified citations linking to the exact article, a copy button, and a *Correct / Wrong / Incomplete* rating with an optional note.
- **Library** (*Tra cứu*): browse and search documents by number, title and legal rank. Each document page shows its articles, validity labels, related documents (consolidated, amended, replaced, ceased) and the original file.
- **Performance** (*Hiệu năng*): questions asked, answer time by question type, model throughput, GPU memory when there is a GPU, the last data update, and the viewer's own recent questions.
- **Design**: light and dark themes (dark uses a synthwave palette), and it works on phones. Answers are set in Source Serif 4 and the interface in Inter, both self-hosted (SIL OFL) with full Vietnamese glyphs. Pages are plain HTML, CSS and JS rendered by Jinja2, with no frontend build step and no inline script, so a strict CSP is possible.

<p align="center">
  <img src="docs/images/library-light.png" width="49%" alt="Library search for 'lệ phí môn bài' with ceased labels">
  <img src="docs/images/performance-dark.png" width="49%" alt="Performance page, dark theme">
</p>
<p align="center">
  <img src="docs/images/mobile-answer-dark.png" width="28%" alt="Answer on a phone, dark theme">
  <img src="docs/images/ask-light.png" width="62%" alt="Empty Ask screen with sample questions">
</p>

### Tech stack

Versions are the ones installed and running.

| Layer | Choice |
|---|---|
| Language | Python 3.12 |
| Web | FastAPI 0.158, uvicorn 0.54, Jinja2 3.1; vanilla JS with NDJSON streaming |
| Answer orchestration | LangGraph 1.2.16 with `langgraph-checkpoint-postgres` 3.2.0 (pinned exactly, since checkpoints are stored serialised) |
| Data orchestration | Dagster 1.13 |
| Database | PostgreSQL 18.3, pgvector 0.8.7, `unaccent`; psycopg 3.3 |
| Model serving | llama.cpp `llama-server` (Docker images below; a CUDA build on the development laptop) |
| HTTP client | httpx 0.28 (model servers) |
| Document conversion | Apache Tika 4.1 on Java 21, outside Python |
| Accounts | argon2-cffi 25.1, standard-library `smtplib` (Gmail SMTP), Tailscale `serve` for HTTPS |
| Packaging | Docker Compose: `pgvector/pgvector:0.8.7-pg18-trixie`, `ghcr.io/ggml-org/llama.cpp:server-b12352` for the answer model and `server-b11804` for embeddings (CPU), or the `server-cuda-*` builds of the same versions (GPU), `python:3.12-slim-trixie` |

---

## Deploy with Docker

One command starts the database, both model servers and the web app on any machine. **CPU is the default**, so a machine without a suitable NVIDIA GPU still runs it; a GPU is added with one extra file.

| | CPU (default) | GPU (NVIDIA ≥ 6 GB VRAM) |
|---|---|---|
| Start | `docker compose up -d` | `docker compose -f docker-compose.yml -f docker-compose.gpu.yml up -d` |
| Answer time (Qwen3.5-2B, measured) | 40–50 s per question on a recent laptop CPU (4 threads); slower on the 2016 server CPU | a few seconds |
| Needs | Docker | Docker, NVIDIA driver, NVIDIA Container Toolkit (Linux) or Docker Desktop with WSL2 (Windows) |

**What the new machine needs besides the code** (none of it is in git or in the images):

| Item | From | Size |
|---|---|---|
| `MODELS_DIR` with `qwen3.5-2b/Qwen3.5-2B-Q4_K_M.gguf`, `bge-m3/bge-m3-f16.gguf` | copy from the running machine (check SHA-256 after copying) | ~2.4 GB |
| `data/raw`, `data/converted` (original documents) | copy; needed when the pipeline re-parses | ~1.1 GB |
| Database (documents, vectors, accounts, history) | `pg_dump` / `pg_restore`, below | ~120 MB dump |
| `TIKA_DIR`: unzipped `tika-app-4.1.0.zip` (jar + `lib/` + `plugins/`) | copy; only for the pipeline | ~60 MB |
| `.env` | write on the machine from `.env.example`; generate new secrets there; set `MODELS_DIR`, `WEB_PUBLIC_ORIGIN`, `SMTP_USER` / `SMTP_PASSWORD` (the web app does not start without them) | — |

**First start, moving the database from the old machine:**

```bash
# old machine
pg_dump -Fc -h 127.0.0.1 -U taxassistant -f taxassistant.dump taxassistant

# new machine — restore before the web app starts (it creates its own tables on start)
docker compose up -d --wait db
docker compose cp taxassistant.dump db:/tmp/taxassistant.dump
docker compose exec db pg_restore -U taxassistant -d taxassistant --no-owner --no-comments /tmp/taxassistant.dump
docker compose exec db rm /tmp/taxassistant.dump
docker compose run --rm web python -m app.db.setup_database   # applies migrations newer than the dump
docker compose up -d
tailscale serve --bg 8000                                       # on the host (Windows side when Docker runs in WSL2)
```

On Git Bash, prefix the `docker compose exec` lines with `MSYS_NO_PATHCONV=1` so `/tmp/...` is not rewritten to a Windows path. The vectors in the dump were computed by llama.cpp b11796; the image is b11804 (the nearest build published as an image), and the two give cosine similarity ≥ 0.99998 on the same passages, so they are reused as they are.

Fresh start instead of a dump: `docker compose up -d`, then `docker compose run --rm web python -m app.db.setup_database`, then load data with `docker compose --profile pipeline run --rm pipeline` (needs `TIKA_DIR`; the first full download takes hours).

Only the web app publishes a port, and only on `127.0.0.1`. The database and model servers talk over the Compose network. Tailscale sharing is per machine: share the new machine with other people's Tailscale accounts, and everyone signs in once more because the address changes. Renaming the machine in Tailscale changes the address too, so `WEB_PUBLIC_ORIGIN` must follow (the web app rejects requests from any other origin).

If Docker created `data/` before you copied the original documents into it, it belongs to `root`; give it back to uid 1000 (the app user in the image) before extracting.

---

## Getting started

### Prerequisites

- Python 3.12+, and Git Bash (on Windows) or a POSIX shell
- PostgreSQL 18 with `pgvector`. The Windows installer does not ship pgvector; build it with Visual Studio Build Tools (`nmake /F Makefile.win`, see the pgvector README).
- llama.cpp `llama-server` (a CUDA build if there is a GPU) with the Qwen3.5-2B GGUF and the BGE-M3 GGUF
- Java 21 and the Apache Tika 4.1 jar, needed only for the data pipeline

### Install

```bash
python -m venv .venv
source .venv/Scripts/activate            # Linux / macOS: source .venv/bin/activate
pip install -e ".[answer,ingest,pipeline]"
cp .env.example .env                     # set PGUSER / PGPASSWORD, model paths, AUTH_SECRET, SMTP_*

psql -U postgres -h 127.0.0.1 -f app/db/create_app_user.sql   # once, as superuser (run psql in cmd, not Git Bash)
python -m app.db.setup_database          # create schema, apply migrations
python -m app.db.check_database          # prints PASS
```

### Load data

```bash
bash scripts/run_embedding_server.sh     # the pipeline's last stage needs it for vectors
bash scripts/run_pipeline.sh             # whole pipeline once (about 1.5 h on a full refresh)
bash scripts/run_pipeline.sh ui          # Dagster UI + weekly schedule
python -m app.ingest.embed_chunks        # only vectors, if the embedding server was down during a run
```

### Run

Use three terminals:

```bash
bash scripts/run_model_server.sh         # answer model   → 127.0.0.1:9931
bash scripts/run_embedding_server.sh     # embeddings     → 127.0.0.1:9932 (without it: keyword search only)
bash scripts/run_web_demo.sh             # web app        → 127.0.0.1:8000, open via https://<machine>.<tailnet>.ts.net
```

`bash scripts/chat_demo.sh` runs the same graph in the terminal and prints the state after every step.

### Checks

```bash
python -m app.db.check_database              # schema, constraints, migrations
python -m app.ingest.check_golden_cases      # regression cases on real documents
python -m app.answer.measure_search          # recall@5 / MRR@10 per search method
python -m app.answer.measure_answers         # full pipeline on the same questions (model + embedding servers)
python -m app.<package>.<module> --check     # per-module self-checks (no network, no model)
```

---

## Accounts and remote access

Every server listens on `127.0.0.1`. Other devices reach the web app through **Tailscale**: `tailscale serve` publishes it to the private tailnet over HTTPS. Nothing is exposed to the internet, and no port is opened on the router.

<p align="center"><img src="docs/images/login-light.png" width="50%" alt="Sign-in page"></p>

1. **Install Tailscale** on the server and on each phone or PC that should have access, and sign in to the same tailnet. Another person's device can be added by [sharing the server](https://tailscale.com/kb/1084/sharing) with their Tailscale account; sharing covers every device signed in to that account. Enable **HTTPS certificates** in the Tailscale admin console (DNS page); `tailscale serve` asks for this on first use.
2. **Publish the web app** once (the setting survives restarts):
   ```bash
   tailscale serve --bg 8000
   ```
   This prints `https://<machine>.<tailnet>.ts.net`. Put that address in `.env` as `WEB_PUBLIC_ORIGIN`.
3. **Set up email codes** in `.env`:
   - `AUTH_SECRET`: generate it with `python -c "import secrets; print(secrets.token_hex(32))"`.
   - `SMTP_USER` and `SMTP_PASSWORD`: a Gmail account with 2-Step Verification and an [App Password](https://support.google.com/mail/answer/185833).
4. **Start the app** (`docker compose up -d`, or the three servers in [Run](#run)) and open the `ts.net` address on any device in the tailnet. The session cookie is `Secure`, so plain `http://<LAN-IP>` cannot sign in.
5. **Register** with an email and the 6-digit code sent to it. Manage accounts on the server (prefix each line with `docker compose exec web` when running in Docker):
   ```bash
   python -m app.web.manage_users                              # accounts, conversations without an owner
   python -m app.web.manage_users --quan-tri <email> bat       # admin: sees the per-step debug panel
   python -m app.web.manage_users --huan-luyen <email> bat     # questions may be used for fine-tuning / evaluation
   python -m app.web.manage_users --khoa <email> bat           # lock an account and end its sessions
   python -m app.web.manage_users --nhan-hoi-thoai-cu <email>  # assign conversations from before accounts existed
   ```

**Security model** (based on the OWASP cheat sheets for password storage, sessions, forgot-password and CSRF):

| Part | How |
|---|---|
| Passwords | Argon2id (`argon2-cffi` defaults: RFC 9106 low-memory profile), 12–128 characters, rehashed when parameters change |
| Login | 5 failures per email in 15 minutes lock that email for 15 minutes. Unknown emails take the same time (dummy hash) and get the same message. |
| Sessions | 256-bit random token, of which only the SHA-256 is stored. A new token on every login. Expiry after 7 days idle or 30 days in total. Logout and password reset delete sessions on the server. |
| Cookie | `__Host-phien; Secure; HttpOnly; SameSite=Lax; Path=/` |
| CSRF | `Sec-Fetch-Site` must be same-origin (fallback: `Origin` must match `WEB_PUBLIC_ORIGIN`), plus a per-session token in every form and `fetch` |
| Email codes | 6 digits, valid 10 minutes, single use, 5 wrong tries. Only an HMAC is stored. Sending is limited to once per 60 s, 5 per email per hour, 30 per hour overall. The response is identical whether or not the email exists. |
| Data access | One middleware denies by default. Every query on user data filters by owner in SQL. SQL is parameterised everywhere. |
| Headers | CSP `default-src 'self'` with no inline script, `frame-ancestors 'none'`, `nosniff`, `Referrer-Policy: same-origin` |

**History for fine-tuning and evaluation.**
- Each answer stores the exact request sent to the model and its raw output (`model_calls`).
- The person who asked can rate it with a note (`answer_feedback`).
- Only accounts with `allow_training` contribute.
- A model answer becomes a training target only when rated correct. Wrong or incomplete answers go to evaluation, or are corrected by hand first.
- The evaluation split is by conversation and stays fixed.
- Deleting a conversation in the UI only hides it.

---

## Known limitations

These are cases found by testing, not hypothetical ones:

- **Retrieval depends on phrasing.** The user's wording *"Ngày 2-11 là hạn cuối…"* is answered correctly. The rephrased *"Ngày 2/11/2026 có phải hạn cuối…"* does not retrieve Decree 252/2026, Art. 21, so the answer quotes a filing deadline instead of the payment deadline and concludes wrongly. The citations are genuine; the conclusion is not. This is the main open problem.
- **Speed on the server CPU.** Reading about 3,000 tokens of context is most of the time per question, and writing is limited by memory bandwidth (one RAM stick, single channel). The conclusion streams before the explanation, but a full answer still takes well over half a minute.
- **The small model sometimes picks the wrong case** even when the right clause is in its context (asked for the quarterly filing deadline, answered with the monthly one). The quoted clause is genuine and shown under the answer, so the reader can catch it.
- **Answers can go beyond their quotes.** The guardrails flag unsupported numbers, but they do not remove the sentence.
- **Lunar holidays** (Tết, Hùng Kings' day) and substitute days off are not in the deadline calendar yet. Only weekends and the four fixed solar holidays are.
- **The entailment guardrail runs in shadow mode.** Scores are logged, but the threshold has not been calibrated, so no warning is shown.
- **The question-type label** can be wrong when the model assigns it. It is only stored for statistics and does not change the answer path.

---

## Repository layout

```
app/
  config.py                     settings from .env
  db/                           schema migrations, setup and integrity checks
  ingest/                       data pipeline stages
    download_moj_documents.py     sitemap → JSON + attachments (raw copies kept)
    download_from_congbao.py      fallback source
    discover_from_other_sources.py  new documents from the Gazette / chinhphu.vn
    check_sources.py              live health probe per source
    read_attachments.py           Apache Tika → text; TCVN3 → Unicode
    split_articles.py             text → article / clause / point with spans
    save_to_database.py           load documents, provisions, chunks
    check_document_quality.py     invariant checks, quarantine, review queue
    check_golden_cases.py         regression cases on real documents
    link_consolidated_documents.py  consolidated / amending → base relations
    link_replaced_documents.py    replaced / repealed / ceased relations from the text
    embed_chunks.py               BGE-M3 vectors with document context
  pipeline/definitions.py       Dagster assets, checks, weekly schedule
  pipeline/run_weekly_update.py one run: status file + email to admins on failure
  answer/                       answer graph
    answer_graph.py               LangGraph wiring, state, saving the official record
    read_legal_expressions.py     the only place with patterns for dates, numbers, ranges, references
    load_articles.py              shared SQL: validity filters, labels; article text, clause spans
    frame_question.py             as-of date (rules), routing call (message kind, rewritten query); multi-part → sub-queries
    answer_policies.py            question intent (rules) → first-sentence hint and check
    answer_simple_questions.py    fixed replies (greeting, about the app, off-topic, no basis), definition look-up
    search_articles.py            hybrid search, RRF
    add_referenced_articles.py    in-document cross-references, ceasing clauses
    compute_facts.py              facts computed by code: which clause a number falls in, holiday rule, deadline calendar
    write_answer.py               context of coded blocks, generation with JSON schema, streaming
    check_answer.py               deterministic guardrails (a–f, b2–b6, c2–c3)
    present_answer.py             the only place that shapes an answer for display (saved text, browser data)
    call_local_model.py           the only place that calls a model
    measure_search.py             retrieval evaluation
    measure_answers.py            full-pipeline evaluation, no database writes
    measure_routes.py             routing evaluation (message kind, rewritten query)
  web/                          FastAPI app, templates, static assets
    server.py                     routes; login + CSRF middleware; security headers
    run_answer_jobs.py            question queue: one worker; follow, resume, stop
    authenticate_users.py         passwords (Argon2id), sessions, login lockout
    send_email_codes.py           one-time email codes for registration and password reset
    manage_conversations.py       per-owner conversations, hide, answer ratings
    manage_users.py               account administration from the command line
    read_library.py               Library pages, validity labels, per-owner history
    read_performance.py           Performance page
scripts/                        run model servers, web app, pipeline
docker/initdb/                  creates the app user and extensions when the db volume is new
Dockerfile                      images: web, pipeline (+ Java 21)
docker-compose.yml              db, llm, embed, web (CPU); pipeline on demand
docker-compose.gpu.yml          switch llm and embed to CUDA
docs/                           design documents (Vietnamese)
```

---

## Roadmap

- [x] Data pipeline: 3,096 documents, quality layers, weekly schedule
- [x] Point-in-time validity: consolidated versions, replaced and repealed laws, ceased charges, year-only documents
- [x] Hybrid retrieval with BGE-M3, cross-reference expansion, multi-part questions
- [x] Answer generation with verified citations, number and date check, deadline calendar
- [x] Web app: Ask, Library, Performance; streaming; light and dark themes; phones
- [x] Accounts with email codes, per-person history, ratings with notes; access through Tailscale
- [x] Citations by block code with text inserted by code; guardrails in layers; full-pipeline evaluation
- [x] Home server with no GPU: Docker in WSL2, nightly backups, weekly data update with email on failure
- [ ] Retrieval that is robust to rephrasing (the "2/11/2026" case above), measured on more of the user's real questions
- [ ] Evaluation set built from the user's rated questions
- [ ] Lunar holidays and substitute days off in the deadline calendar
- [ ] Reviewed procedures (checklists) for common case types, such as "expenses missing invoices"
- [ ] Recent guidance letters (công văn)

---

## Documentation

The design documents are in [`docs/`](docs/), in Vietnamese:

| File | Contents |
|---|---|
| [project-overview.md](docs/project-overview.md) | Product, scope, success criteria |
| [architecture.md](docs/architecture.md) | System overview: components, request and data flow, stack, invariants |
| [thanh-phan/luong-tra-loi.md](docs/thanh-phan/luong-tra-loi.md) | Answer pipeline: graph nodes, state, context format, schema, guardrail order, extension points |
| [thanh-phan/du-lieu-luat.md](docs/thanh-phan/du-lieu-luat.md) | Legal data ingestion: sources, modules, document model, data-cleaning layers |
| [thanh-phan/ung-dung-web.md](docs/thanh-phan/ung-dung-web.md) | Web app: routes, streaming API, security, admin commands |
| [thanh-phan/co-so-du-lieu.md](docs/thanh-phan/co-so-du-lieu.md) | Database: tables, migrations, rules |
| [thanh-phan/trien-khai.md](docs/thanh-phan/trien-khai.md) | Deployment: Compose services, scripts, configuration variables |
| [danh-gia.md](docs/danh-gia.md) | Guardrails and evaluation for every model stage, with sources |
| [pipeline-du-lieu.md](docs/pipeline-du-lieu.md) | Data pipeline stages, checks, how to run and debug |
| [nguon-du-lieu.md](docs/nguon-du-lieu.md) | Data-source research and scope survey |
| [thu-bac-van-ban.md](docs/thu-bac-van-ban.md) | Legal hierarchy and conflict rules |
| [thuat-ngu.md](docs/thuat-ngu.md) | Glossary of legal terms |
| [ui-context.md](docs/ui-context.md) | UI layout, colours, components |
| [code-standards.md](docs/code-standards.md) | Coding conventions |
| [ai-workflow-rules.md](docs/ai-workflow-rules.md) | How AI assistants work on this repository |

Progress notes, decisions, plans and the host setup guide are internal (`docs/noi-bo/`, not in this repository).

---

*This tool assists research and does not give legal advice. Always check the cited provisions before relying on an answer.*
