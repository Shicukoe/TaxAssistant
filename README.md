# TaxAssistant

**Grounded question answering over Vietnamese tax law, with every quote verified against the source text.**

TaxAssistant answers an accountant's tax questions and shows the exact clause each answer rests on. A language model decides *which* clauses support the answer; code copies their text from the law database and checks it character by character, so a quote cannot be invented. Every answer is tied to a date and only uses law in force on that date.

**Live:** [taxassistantvn.vercel.app](https://taxassistantvn.vercel.app) — sign-up is open; new accounts wait for admin approval.

<p align="center">
  <img src="docs/images/answer-penalty-light.png" width="49%" alt="Answer: fined 8 to 15 million, with point a, clause 4, Article 13 quoted under it">
  <img src="docs/images/answer-deadline-dark.png" width="49%" alt="Answer: deadline moved from Saturday 31/10 to Monday 2/11, with the calendar computed by code">
</p>

## Method

```mermaid
flowchart LR
    Q(["Question"]) --> R["Understand<br/>route, rewrite, split, date"]
    R -- "small talk, off-topic" --> S(["Short reply"])
    R -- "tax question" --> F["Retrieve<br/>keyword + vector"]
    DB[("Law database<br/>updated weekly")] -.-> F
    F --> C["Compute<br/>brackets, deadlines"]
    C --> W["Write<br/>cites block codes"]
    W --> G["Verify<br/>quotes, numbers, dates"]
    G --> A(["Answer + quoted clauses"])

    classDef model fill:#e8f0fe,stroke:#4a6fd8,color:#1a2b5f
    classDef code fill:#e9f6ec,stroke:#3c9a5f,color:#173d24
    classDef io fill:#f4f4f5,stroke:#8a8a92,color:#222
    class R,W model
    class F,C,G code
    class Q,S,A,DB io
```

- **Citations by reference, not by generation.** Articles are stored as numbered blocks (`1.4.a` = point a, clause 4). The model returns block codes under a JSON schema; code inserts the original text. A quote that does not match the stored text is dropped.
- **Time-aware retrieval.** Documents carry validity dates and links (consolidates, replaces, amends, repeals). Search returns only provisions in force at the question's date, or labels them.
- **Deterministic facts.** Code, not the model, maps numbers to brackets ("75 days late" → 61–90 days), shifts deadlines past weekends and holidays, and checks each amount in the answer against the quoted text.
- **Fixed layers, not an agent.** Every answer passes the same steps and checks; each layer is a plain async function with a typed input and output, and owns its own prompt. Blue steps call the model; green steps are plain code. Checks and their rationale: [`docs/danh-gia.md`](docs/danh-gia.md).

**Data.** About 2,850 central-government tax documents (laws, decrees, circulars, official letters) split into ~18,000 articles, pulled weekly from the national legal database by a Dagster pipeline that keeps every original file.

## Results

22 questions with known correct articles; writing model Gemma 4 26B on Cloudflare Workers AI.

| Metric | Result |
|---|---|
| Answers with at least one verified quote | 21 / 22 |
| Answers citing the right document | 20 / 22 |
| Failed answers · dropped quotes · broken links | 0 · 0 · 0 |
| Messages routed correctly (small talk, follow-ups, abbreviations) | 16 / 16 |
| Retrieval recall@5 · MRR@10 (hybrid) | 0.91 · 0.66 |
| Time per answer · time to the conclusion | 13.8 s · 12.5 s |

## System

| | |
|---|---|
| Writing model | Gemma 4 26B on Cloudflare Workers AI; gpt-oss-120b on Groq's free plan, then free Gemma 4 on OpenRouter, as automatic fallbacks. Only the question and law excerpts leave the server |
| Retrieval | PostgreSQL 18 full-text (`unaccent`) + pgvector; BGE-M3 embeddings on llama.cpp, CPU |
| Orchestration | Plain async functions (answers), Dagster (data pipeline), Apache Tika (Word / PDF) |
| Web | FastAPI, Jinja2, plain JavaScript; streamed answers in a server-side queue; strict CSP |
| Accounts | Argon2id, email one-time codes, admin approval for new accounts |
| Hosting | Docker Compose on a CPU-only home server. Private access over Tailscale; public access through Vercel → Tailscale Funnel, gated by a shared secret. GitHub Actions checks every push; the server deploys only passing commits |

## Quick start

```bash
cp .env.example .env              # database, model keys, AUTH_SECRET, SMTP_*, WEB_PUBLIC_ORIGIN
docker compose up -d              # db, embed, web
docker compose run --rm web python -m app.db.setup_database
docker compose --profile pipeline run --rm pipeline    # first full download takes a few hours
```

`MODELS_DIR` must contain `bge-m3/bge-m3-f16.gguf`. Access setup (Tailscale, Vercel), backups and accounts: [`docs/thanh-phan/trien-khai.md`](docs/thanh-phan/trien-khai.md).

## Evaluation

```bash
python -m app.answer.measure_answers      # full answer path on the question set
python -m app.answer.measure_search       # recall@5, MRR@10
python -m app.answer.measure_routes       # routing of loose messages
python -m app.<package>.<module> --check  # per-module self-checks, no network or model
```

## Limitations

- **Free quotas.** When Cloudflare's daily free quota and both free fallbacks (Groq, OpenRouter) are used up, questions wait until a quota comes back.
- **Validity labels depend on the source.** A consolidated text that the source never marks as expired can still be cited.
- **Retrieval depends on wording.** Some phrasings miss the right article. Scanned (OCR) documents are searchable but never quoted, so an answer built on one shows only a link.
- **Lunar-calendar holidays** are not in the deadline calendar.

## Layout

```
app/answer/   answer graph: routing, retrieval, facts, writing, verification, evaluation
app/ingest/   download, parse, quality checks, document links, embeddings
app/pipeline/ Dagster assets and the weekly run
app/web/      web app, question queue, accounts
app/db/       schema migrations and checks
docs/         design docs (Vietnamese)
```

---

*TaxAssistant supports research and is not legal advice. Check the quoted provisions before relying on an answer.*
