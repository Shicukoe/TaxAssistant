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

Lịch trên máy chủ (cron): sao lưu database hằng đêm, cập nhật dữ liệu hằng tuần lúc không ai hỏi. Cập nhật lỗi → email cho tài khoản quản trị và hiện ở trang Hiệu năng (`../pipeline-du-lieu.md`, Báo khi cập nhật lỗi).

## Chạy không qua Docker (máy viết code)

| Script | Việc |
|---|---|
| `scripts/run_model_server.sh` | `llama-server` model viết (GPU); mỗi cờ có chú thích lý do |
| `scripts/run_embedding_server.sh` | `llama-server` BGE-M3 |
| `scripts/run_web_demo.sh` | Web app |
| `scripts/run_pipeline.sh [ui]` | Pipeline một lần, hoặc giao diện Dagster |
| `scripts/chat_demo.sh` | Chat trong terminal, in state sau từng bước |
| `scripts/convert_nli_to_onnx.sh` | Chuyển model NLI sang ONNX (một lần, môi trường riêng) |
| `scripts/measure_model_speed.ps1` | Đo tốc độ các model viết trên CPU của máy chủ Windows |

## Cấu hình (`.env`, đọc ở `app/config.py`)

`app/config.py` là nơi duy nhất đọc biến môi trường. Bí mật chỉ nằm trong `.env`, không vào code, log hay git.

| Nhóm | Biến |
|---|---|
| Database | `PGHOST`, `PGPORT`, `PGUSER`, `PGPASSWORD` (bí mật), `PGDATABASE`; Docker thêm `POSTGRES_ADMIN_PASSWORD` (bí mật) |
| Model viết | `LLM_BASE_URL`, `LLM_MODEL`, `LLM_MODEL_FILE` (Docker), `LLM_SEED`, `LLM_ANSWER_MAX_TOKENS`, `LLM_TIMEOUT_SECONDS`. Thông số lấy mẫu tự chọn theo `LLM_MODEL` (`SAMPLING_BY_MODEL`); `LLM_ANSWER_TEMPERATURE`, `LLM_TOP_P`, `LLM_TOP_K` chỉ ghi khi muốn ghi đè |
| Embedding | `EMBEDDING_BASE_URL`, `EMBEDDING_MODEL`, `EMBEDDING_MODEL_VERSION` (đổi → tính lại mọi vector) |
| Guardrail g | `NLI_MODEL`, `NLI_ONNX_DIR`, `NLI_SUPPORT_THRESHOLD`, `NLI_WARNINGS_VISIBLE` |
| Web | `WEB_HOST`, `WEB_PORT`, `WEB_PUBLIC_ORIGIN` (chống CSRF), `AUTH_SECRET` (bí mật), `SMTP_HOST`, `SMTP_PORT`, `SMTP_USER`, `SMTP_PASSWORD` (bí mật) |
| Dữ liệu | `RAW_DATA_DIR`, `CONVERTED_DATA_DIR`, `FETCH_DELAY_SECONDS`, `FETCH_USER_AGENT`, `JAVA_EXE`, `TIKA_APP_JAR`, `PIPELINE_STATUS_FILE` |
| Docker | `MODELS_DIR`, `TIKA_DIR`, `WEB_HOST_PORT` |

Mẫu đầy đủ, có chú thích: `.env.example`.
