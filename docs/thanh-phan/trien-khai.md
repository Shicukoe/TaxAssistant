# Triển khai và cấu hình

Docker Compose dựng đủ app trên một máy chủ; mặc định chạy CPU. Lệnh chạy, cài đặt: `../../README.md`.

## Dịch vụ (`docker-compose.yml`)

| Dịch vụ | Image | Việc | Cổng |
|---|---|---|---|
| `db` | `pgvector/pgvector` (Postgres 18) | Database; dữ liệu trong volume `pgdata` | chỉ trong mạng Compose |
| `llm` | llama.cpp `llama-server` | Model viết câu trả lời (`LLM_MODEL_FILE` trong `MODELS_DIR`) | 9931, trong mạng Compose |
| `embed` | llama.cpp `llama-server` | BGE-M3 tính vector | 9932, trong mạng Compose |
| `web` | `taxassistant-web` (Dockerfile, đích `web`) | `python -m app.web.server` | `127.0.0.1:8000` trên máy chủ |
| `pipeline` | `taxassistant-pipeline` (đích `pipeline`, thêm Java 21) | `python -m app.pipeline.run_weekly_update`; chỉ chạy khi gọi (`--profile pipeline`) | — |

- Chỉ `web` mở cổng, và chỉ trên `127.0.0.1`; máy khác vào qua `tailscale serve --bg 8000` (HTTPS trong mạng riêng).
- Model, `data/`, Tika, `dagster_home/` gắn từ máy chủ vào container, không nằm trong image. `web` gắn `data/` chỉ đọc.
- `docker-compose.gpu.yml` ghép thêm để `llm` và `embed` chạy trên GPU NVIDIA.

## Lệnh thường dùng

```bash
docker compose up -d                                           # bật app
docker compose run --rm web python -m app.db.setup_database    # dựng / nâng schema
docker compose --profile pipeline run --rm pipeline            # cập nhật dữ liệu một lần
docker compose logs -f web                                     # log
docker compose exec -T db pg_dump -U taxassistant -Fc taxassistant > sao-luu.dump
```

**Chuyển database sang máy mới** (khôi phục trước khi web chạy — web tự tạo bảng khi khởi động):

```bash
pg_dump -Fc -h 127.0.0.1 -U taxassistant -f taxassistant.dump taxassistant      # máy cũ
docker compose up -d --wait db                                                   # máy mới
docker compose cp taxassistant.dump db:/tmp/taxassistant.dump
docker compose exec db pg_restore -U taxassistant -d taxassistant --no-owner --no-comments /tmp/taxassistant.dump
docker compose run --rm web python -m app.db.setup_database                     # migration mới hơn bản dump
docker compose up -d
```

Git Bash: thêm `MSYS_NO_PATHCONV=1` trước các dòng `docker compose exec` (không thì `/tmp/...` bị đổi thành đường dẫn Windows). Ngoài database, máy mới cần `MODELS_DIR` (kiểm SHA-256 sau khi chép), `data/raw` + `data/converted` (khi pipeline đọc lại bản gốc), `TIKA_DIR` (chỉ pipeline), `.env` viết tại máy với bí mật mới. Thư mục `data/` do Docker tạo thuộc `root` → trả cho uid 1000 trước khi giải nén.

Lịch trên máy chủ (cron): sao lưu database hằng đêm, cập nhật dữ liệu hằng tuần lúc không ai hỏi. Cập nhật lỗi → email cho tài khoản quản trị và hiện ở trang Hiệu năng (`../pipeline-du-lieu.md`, Báo khi cập nhật lỗi).

## Chạy không qua Docker (máy viết code)

Cần Python 3.12, PostgreSQL 18 + pgvector (bản cài Windows không kèm pgvector — build bằng Visual Studio Build Tools, `nmake /F Makefile.win`), `llama-server` với hai file GGUF; Java 21 + Tika 4.1 chỉ cho pipeline.

```bash
python -m venv .venv && source .venv/Scripts/activate      # Linux / macOS: .venv/bin/activate
pip install -e ".[answer,ingest,pipeline]"
cp .env.example .env
psql -U postgres -h 127.0.0.1 -f app/db/create_app_user.sql   # một lần, quyền superuser (chạy psql trong cmd)
python -m app.db.setup_database && python -m app.db.check_database
```

| Script | Việc |
|---|---|
| `scripts/run_model_server.sh` | `llama-server` model viết (GPU); mỗi cờ có chú thích lý do |
| `scripts/run_embedding_server.sh` | `llama-server` BGE-M3 |
| `scripts/run_web_demo.sh` | Web app |
| `scripts/run_pipeline.sh [ui]` | Pipeline một lần, hoặc giao diện Dagster |
| `scripts/chat_demo.sh` | Chat trong terminal, in state sau từng bước |
| `scripts/measure_model_speed.ps1` | Đo tốc độ các model viết trên CPU của máy chủ Windows |

## Cấu hình (`.env`, đọc ở `app/config.py`)

`app/config.py` là nơi duy nhất đọc biến môi trường. Bí mật chỉ nằm trong `.env`, không vào code, log hay git.

| Nhóm | Biến |
|---|---|
| Database | `PGHOST`, `PGPORT`, `PGUSER`, `PGPASSWORD` (bí mật), `PGDATABASE`; Docker thêm `POSTGRES_ADMIN_PASSWORD` (bí mật) |
| Model viết | `LLM_BASE_URL`, `LLM_MODEL`, `LLM_MODEL_FILE` (Docker), `LLM_SEED`, `LLM_ANSWER_MAX_TOKENS`, `LLM_TIMEOUT_SECONDS`. Thông số lấy mẫu tự chọn theo `LLM_MODEL` (`SAMPLING_BY_MODEL`); `LLM_ANSWER_TEMPERATURE`, `LLM_TOP_P`, `LLM_TOP_K` chỉ ghi khi muốn ghi đè |
| Embedding | `EMBEDDING_BASE_URL`, `EMBEDDING_MODEL`, `EMBEDDING_MODEL_VERSION` (đổi → tính lại mọi vector) |
| Web | `WEB_HOST`, `WEB_PORT`, `WEB_PUBLIC_ORIGIN` (chống CSRF), `AUTH_SECRET` (bí mật), `SMTP_HOST`, `SMTP_PORT`, `SMTP_USER`, `SMTP_PASSWORD` (bí mật), `ACCOUNT_APPROVER_EMAIL` (người duyệt tài khoản mới) |
| Dữ liệu | `RAW_DATA_DIR`, `CONVERTED_DATA_DIR`, `FETCH_DELAY_SECONDS`, `FETCH_USER_AGENT`, `JAVA_EXE`, `TIKA_APP_JAR`, `PIPELINE_STATUS_FILE` |
| Docker | `MODELS_DIR`, `TIKA_DIR`, `WEB_HOST_PORT` |

Mẫu đầy đủ, có chú thích: `.env.example`.
