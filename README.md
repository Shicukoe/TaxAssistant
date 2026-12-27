# TaxAssistant

TaxAssistant answers questions about Vietnamese tax law and shows the exact clause each answer rests on. The quotes are copied from the law by code, never typed by the model, so they can't be made up. I built it for my mother, an accountant who looks up tax rules every day, and it runs on an old office PC at home with no GPU and no cloud API.

<p align="center">
  <img src="docs/images/answer-penalty-light.png" width="49%" alt="Answer: fined 8 to 15 million, with point a, clause 4, Article 13 quoted under it">
  <img src="docs/images/answer-deadline-dark.png" width="49%" alt="Answer: deadline moved from Saturday 31/10 to Monday 2/11, with the calendar computed by code">
</p>

## What it does

- **Quotes the law word for word.** Every article is split into numbered blocks (`1.4.a` is point a, clause 4). The model only picks block codes, and a JSON schema stops it from inventing one. Code then inserts the original text and checks it character by character.
- **Knows which version of the law applies.** Each question is answered as of a date. Repealed documents and abolished charges are labelled, along with the clause that ended them.
- **Leaves exact work to code.** Code works out which bracket a number falls in ("75 days late" → the 61–90 day bracket), moves deadlines past weekends and holidays, and checks every amount in the answer against the quoted text ("8 triệu" = "8.000.000 đồng").
- **Handles real questions.** People type abbreviations, follow-ups, small talk and complaints. A short routing step rewrites the question in full before searching and gives a plain reply when the message isn't a tax question. If nothing in the law fits, it says so instead of guessing.
- **Keeps up with new laws.** A weekly pipeline pulls new and amended documents from the national legal database, splits them into articles, and links consolidated, replaced and amending texts.
- **Copes with a slow server.** Answers stream as they are written. Questions wait in a server-side queue, so refreshing the page picks the answer back up, and a Stop button cancels it.

## How an answer is made

```mermaid
flowchart TD
    Q(["Question"]) --> R["Understand<br/>route and rewrite"]
    R -- "greeting, off-topic" --> S(["Short reply"])
    R -- "tax question" --> F["Find articles<br/>full text + vectors"]
    DB[("Law database<br/>updated weekly")] -.-> F
    F --> C["Compute facts<br/>brackets, deadlines"]
    C --> W["Write answer<br/>model cites block codes"]
    W --> G["Check<br/>quotes, numbers, dates"]
    G --> A(["Answer with quoted clauses"])

    classDef model fill:#e8f0fe,stroke:#4a6fd8,color:#1a2b5f
    classDef code fill:#e9f6ec,stroke:#3c9a5f,color:#173d24
    classDef io fill:#f4f4f5,stroke:#8a8a92,color:#222
    class R,W model
    class F,C,G code
    class Q,S,A,DB io
```

Blue steps use the language model; green steps are plain code. The path is a fixed graph rather than an agent, so every answer goes through the same checks and the time per answer stays predictable. The checks and the reasoning behind each one are in [`docs/danh-gia.md`](docs/danh-gia.md).

<p align="center">
  <img src="docs/images/library-light.png" width="40%" alt="Library: documents with validity labels">
  <img src="docs/images/mobile-answer-dark.png" width="17%" alt="Answer on a phone, dark theme">
  <img src="docs/images/steps-dark.png" width="40%" alt="Admin view: time and state of every step">
</p>

## Results

On 22 questions with known correct articles (`python -m app.answer.measure_answers`):

| | |
|---|---|
| Answers with at least one verified quote | 21 / 22 |
| Answers citing the right document | 19–21 / 22 across runs |
| Quotes dropped or links broken | 0 |
| Loose messages routed correctly (`measure_routes`) | 16 / 16 |
| Search recall@5 (`measure_search`) | 0.91 |
| Time per answer on the home server | about 100 s; the conclusion appears after about 80 s |

The law database holds about 2,850 central-government tax documents split into roughly 18,000 searchable articles.

## Tech stack

| | |
|---|---|
| Models | Writing: a model on Cloudflare Workers AI, with a free (`:free`) model on OpenRouter as automatic fallback; search, quoting and every check stay on the server. BGE-M3 for search on llama.cpp `llama-server`, CPU only. Qwen3.5-2B (Q4_K_M) on `llama-server` writes only when no cloud key is set |
| Orchestration | LangGraph for answers, Dagster for the data pipeline |
| Data | PostgreSQL 18 with pgvector and `unaccent`; Apache Tika for Word and PDF files |
| Web | FastAPI, Jinja2 and plain JavaScript; streamed NDJSON, strict CSP, no build step |
| Accounts | Argon2id passwords, one-time email codes, OWASP session and CSRF rules |
| Deployment | Docker Compose; Tailscale for private HTTPS; GitHub Actions checks every push (ruff, shellcheck, self-checks, migrations on an empty database, image build) and the server pulls only commits that pass |

## Running it

```bash
cp .env.example .env                       # database password, model keys, MODELS_DIR, AUTH_SECRET, SMTP_*, WEB_PUBLIC_ORIGIN
docker compose up -d                       # db, embed, web  (NVIDIA GPU: add -f docker-compose.gpu.yml)
docker compose run --rm web python -m app.db.setup_database
docker compose --profile pipeline run --rm pipeline   # first full download takes a few hours
tailscale serve --bg 8000                  # private HTTPS address for devices on your tailnet
```

`MODELS_DIR` needs `bge-m3/bge-m3-f16.gguf` (about 1.1 GB). With no cloud key, also put `qwen3.5-2b/Qwen3.5-2B-Q4_K_M.gguf` there and start with `docker compose --profile model-tren-may up -d`. Moving an existing database, running without Docker and managing accounts are covered in [`docs/thanh-phan/trien-khai.md`](docs/thanh-phan/trien-khai.md) and [`docs/thanh-phan/ung-dung-web.md`](docs/thanh-phan/ung-dung-web.md).

```bash
python -m app.answer.measure_search        # search recall@5 and MRR@10
python -m app.answer.measure_routes        # routing of loose messages
python -m app.answer.measure_answers       # full answer path, nothing written to the database
python -m app.<package>.<module> --check   # self-checks for each module, no network or model needed
ruff check app                             # lint (pip install ".[dev]")
```

## Known limitations

- **Depends on a free cloud quota.** Answers take about 14 seconds with the cloud model. When Cloudflare's free daily quota runs out, the free OpenRouter fallback is rate-limited (50 calls a day, and popular free models are often busy upstream). The local model on a 2016 CPU needs about 100 seconds and is used only when no cloud key is set.
- **The model sometimes picks the wrong case** when several clauses look alike, for example the monthly filing deadline instead of the quarterly one. The quoted clause is always genuine, so the mistake is visible.
- **Search depends on wording.** Some ways of phrasing a question miss the right article.
- **Lunar-calendar holidays** are not in the deadline calendar yet.

## Repository layout

```
app/ingest/      data pipeline: download, parse, quality checks, links between documents, embeddings
app/pipeline/    Dagster assets and the weekly run
app/answer/      answer graph: routing, search, facts, writing, checks, evaluation
app/web/         FastAPI app, question queue, accounts, templates, static files
app/db/          schema migrations and checks
scripts/         helper scripts, including the server's auto-deploy (deploy_new_commits.sh)
docs/            design notes in Vietnamese: architecture, components, evaluation, UI, coding rules
```

---

*TaxAssistant helps with research and is not legal advice. Check the quoted provisions before relying on an answer.*
