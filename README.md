# TaxAssistant

**A self-hosted, citation-grounded RAG assistant for Vietnamese tax law.** Every answer quotes the law verbatim, every quote is checked against the stored text, and every answer is resolved *as of a date*, so it knows which law was in force when.

It runs on one small home server with no GPU (4-core CPU, 8 GB RAM, Docker in WSL2). The models are local, and questions never leave the machine. It was built for a practising accountant who looks things up while she works.

<p align="center">
  <img src="docs/images/answer-penalty-light.png" width="49%" alt="Answer: fined 8 to 15 million, with point a, clause 4, Article 13 quoted under it">
  <img src="docs/images/answer-deadline-dark.png" width="49%" alt="Answer: deadline moved from Saturday 31/10 to Monday 2/11, with the calendar computed by code">
</p>

## Highlights

- **Citations that cannot be invented.** Each article is split into coded blocks (`1.4.a` = point a, clause 4). The model writes only block codes, constrained by a JSON-schema `enum`. Code then inserts the original text and checks it character by character before showing it.
- **Point-in-time answers.** The as-of date is read from the question by rules. Repealed laws and abolished charges are labelled with the exact clause that ended them.
- **Code decides what must be exact.** These are computed by code, not by the model:
  - which clause a number falls in ("75 days → 61–90 days");
  - deadline shifts for weekends and holidays;
  - weekdays;
  - every number in the answer, checked against the quotes by value ("8 triệu" = "8.000.000 đồng").
- **Understands loose questions.** A short routing call spells out abbreviations, merges follow-ups with the previous question, and recognises greetings, complaints and off-topic messages. Those get a short fixed reply instead of a forced legal answer. When nothing in the law fits, it says so instead of guessing.
- **Hybrid retrieval.** PostgreSQL full-text search plus BGE-M3 vectors (pgvector), fused with reciprocal rank fusion and filtered by validity at the as-of date.
- **Reliable on a slow server.** Answers stream as they are written. Questions run in a server-side queue, so a page refresh resumes the answer instead of losing it. A Stop button cancels a running answer.
- **Measured, not guessed.** Retrieval, routing and the full pipeline each have an evaluation script. Every model call is stored with its exact request, and users rate answers *Correct / Wrong / Incomplete*.

## How it works

```mermaid
flowchart LR
    subgraph DATA["Data · weekly Dagster pipeline"]
        S["Ministry of Justice database<br/>Official Gazette · chinhphu.vn"] --> P["download · parse into<br/>Article / clause / point · quality checks<br/>· link replaced & consolidated texts"]
        P --> DB[("PostgreSQL + pgvector<br/>3,096 documents · 18,688 passages")]
    end
    subgraph ANSWER["Answer · fixed LangGraph graph"]
        R["route + rewrite<br/>(Qwen3.5-2B)"] --> SE["hybrid search<br/>(BGE-M3 + full text)"]
        SE --> F["facts by code<br/>ranges · deadline calendar"]
        F --> W["write answer<br/>cites block codes · JSON schema"]
        W --> C["guardrails<br/>verbatim quotes · numbers · dates"]
    end
    DB <--> SE
    C --> UI["FastAPI web app<br/>streaming · queue · Tailscale HTTPS"]
```

<p align="center">
  <img src="docs/images/library-light.png" width="40%" alt="Library: documents with validity labels">
  <img src="docs/images/mobile-answer-dark.png" width="17%" alt="Answer on a phone, dark theme">
  <img src="docs/images/steps-dark.png" width="40%" alt="Admin view: time and state of every step">
</p>

The answer path is a fixed graph, not an agent. Latency stays predictable, the citation check always runs, and each failure traces back to one step. The guardrails, and the reason for each, are listed in [`docs/danh-gia.md`](docs/danh-gia.md).

## Results

Measured on 22 questions with labelled correct articles (`python -m app.answer.measure_answers`, Qwen3.5-2B):

| Metric | Result |
|---|---|
| Answers with at least one verified citation | 21/22 |
| Answers citing the expected document | 19–21/22 across runs |
| Dropped quotes · broken citation links | 0 · 0 |
| Routing: complaints, greetings, off-topic, abbreviations, follow-ups (`measure_routes`) | 16/16 |
| Retrieval recall@5, hybrid (`measure_search`) | 0.91 |
| Time per answer on the home server (CPU only) | ~100 s; conclusion starts streaming at ~80 s |

What the measurements changed:
- Removing an NLI entailment guardrail saved 1.3 GB of RAM and up to 60 s per answer. Its scores could not separate right from wrong answers.
- Cutting the legal context below ~6,500 characters made answers faster but cited the wrong document more often. The context was kept.

## Tech stack

| Layer | Choice |
|---|---|
| Models | Qwen3.5-2B (Q4_K_M) and BGE-M3 on llama.cpp `llama-server`, CPU |
| Orchestration | LangGraph (answers, Postgres checkpointer), Dagster (data pipeline) |
| Data | PostgreSQL 18, pgvector, `unaccent`; Apache Tika for Word / PDF |
| Web | FastAPI, Jinja2, vanilla JS (NDJSON streaming), strict CSP, no build step |
| Accounts | Argon2id passwords, email one-time codes, OWASP session and CSRF rules |
| Deploy | Docker Compose (CPU by default, `docker-compose.gpu.yml` for CUDA), Tailscale `serve` for HTTPS on a private network |

## Run it

```bash
cp .env.example .env                       # database password, MODELS_DIR, AUTH_SECRET, SMTP_*, WEB_PUBLIC_ORIGIN
docker compose up -d                       # db, llm, embed, web  (GPU: add -f docker-compose.gpu.yml)
docker compose run --rm web python -m app.db.setup_database
docker compose --profile pipeline run --rm pipeline   # load the law (first full download takes hours)
tailscale serve --bg 8000                  # private HTTPS address for phones and PCs in the tailnet
```

`MODELS_DIR` must hold `qwen3.5-2b/Qwen3.5-2B-Q4_K_M.gguf` and `bge-m3/bge-m3-f16.gguf` (~2.4 GB). For moving an existing database, local development without Docker, and account management, see [`docs/thanh-phan/trien-khai.md`](docs/thanh-phan/trien-khai.md) and [`docs/thanh-phan/ung-dung-web.md`](docs/thanh-phan/ung-dung-web.md).

Checks:

```bash
python -m app.answer.measure_search        # retrieval recall@5 / MRR@10
python -m app.answer.measure_routes        # routing of loose messages
python -m app.answer.measure_answers       # full pipeline, no database writes
python -m app.<package>.<module> --check   # per-module self-checks (no network, no model)
```

## Known limitations

- **Speed.** On a 2016 CPU with single-channel RAM, an answer takes about 100 seconds. Most of that time goes to reading ~2,500 tokens of law, and the rest to writing, which is limited by memory bandwidth.
- **The small model sometimes picks the wrong case** when several clauses look alike, for example the monthly deadline instead of the quarterly one. The quoted clause underneath is genuine, so the reader can catch it.
- **Retrieval depends on phrasing.** Some rewordings of a question miss the right article.
- **Lunar holidays** are not in the deadline calendar yet.

## Repository layout

```
app/ingest/      data pipeline stages: download, parse, quality checks, relations, embeddings
app/pipeline/    Dagster assets and the weekly run
app/answer/      answer graph: routing, search, facts by code, writing, guardrails, evaluation
app/web/         FastAPI app, question queue, accounts, templates, static files
app/db/          schema migrations and checks
docs/            design documents (Vietnamese): architecture, components, evaluation, UI, standards
```

---

*This tool assists research and does not give legal advice. Always check the cited provisions before relying on an answer.*
