# Triển khai và cấu hình

Docker Compose dựng đủ app trên một máy chủ; mặc định chạy CPU. Lệnh chạy, cài đặt: `../../README.md`.

## Dịch vụ (`docker-compose.yml`)

| Dịch vụ | Image | Việc | Cổng |
|---|---|---|---|
| `db` | `pgvector/pgvector` (Postgres 18) | Database; dữ liệu trong volume `pgdata` | chỉ trong mạng Compose |
| `llm` | llama.cpp `llama-server` | Qwen3.5-2B — chỉ chạy khi gọi (`--profile model-tren-may`), cho máy chưa có khoá model ngoài nào (`LLM_PROVIDERS=local`); có khoá thì không bật, đỡ ~2 GB RAM (`LLM_MODEL_FILE` trong `MODELS_DIR`) | 9931, trong mạng Compose |
| `embed` | llama.cpp `llama-server` | BGE-M3 tính vector | 9932, trong mạng Compose |
| `web` | `taxassistant-web` (Dockerfile, đích `web`) | `python -m app.web.server` | `127.0.0.1:8000` (mạng riêng), `127.0.0.1:8001` (internet, chỉ mở khi có `INTERNET_PROXY_SECRET`) trên máy chủ |
| `pipeline` | `taxassistant-pipeline` (đích `pipeline`, thêm Java 21) | `python -m app.pipeline.run_weekly_update`; chỉ chạy khi gọi (`--profile pipeline`) | — |

- Chỉ `web` mở cổng, và chỉ trên `127.0.0.1`; máy khác vào qua `tailscale serve --bg 8000` (HTTPS trong mạng riêng), người ngoài mạng riêng qua Vercel + Funnel (dưới đây).
- Model, `data/`, Tika, `dagster_home/` gắn từ máy chủ vào container, không nằm trong image. `web` gắn `data/` chỉ đọc.
- `docker-compose.gpu.yml` ghép thêm để `embed` (và `llm` khi bật) chạy trên GPU NVIDIA.

## Lệnh thường dùng

```bash
docker compose up -d                                           # bật app (db, embed, web)
docker compose --profile model-tren-may up -d                  # bật cả model viết trên máy (chỉ khi chưa có khoá)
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

Git Bash: thêm `MSYS_NO_PATHCONV=1` trước các dòng `docker compose exec` (không thì `/tmp/...` bị đổi thành đường dẫn Windows). Ngoài database, máy mới cần `MODELS_DIR` (kiểm SHA-256 sau khi chép; `qwen3.5-2b/` chỉ cần khi bật `model-tren-may`), `data/raw` + `data/converted` (khi pipeline đọc lại bản gốc), `TIKA_DIR` (chỉ pipeline), `.env` viết tại máy với bí mật mới. Thư mục `data/` do Docker tạo thuộc `root` → trả cho uid 1000 trước khi giải nén.

Lịch trên máy chủ (cron): sao lưu database hằng đêm, cập nhật dữ liệu hằng tuần lúc không ai hỏi, tự cập nhật code 5 phút một lần (dưới đây). Cập nhật lỗi → email cho tài khoản quản trị (`../pipeline-du-lieu.md`, Báo khi cập nhật lỗi).

## Mở ra internet (Vercel + Tailscale Funnel)

```
trình duyệt ──► <tên>.vercel.app ──(Vercel gắn X-Proxy-Secret)──► https://<máy>.<tailnet>.ts.net:8443 (Funnel) ──► 127.0.0.1:8001 ──► web
```

Không cần tên miền. Mạng riêng (`tailscale serve`, cổng 443) giữ nguyên. Web chặn mọi yêu cầu vào cổng internet thiếu mã (`ung-dung-web.md`, Bảo mật).

1. **Mã bí mật:** sinh một lần (`openssl rand -hex 32`), ghi `INTERNET_PROXY_SECRET` vào `.env` máy chủ, `docker compose up -d web`. Log web có dòng "mở cổng internet". Mã không đi qua chat, log hay git.
2. **Funnel** (trên máy chạy Tailscale, ở đây là Windows): `tailscale funnel --bg --https=8443 http://127.0.0.1:8001`. Lần đầu Tailscale đưa link để quản trị tailnet duyệt Funnel. Funnel chỉ nghe được cổng 443, 8443, 10000; 443 đang dùng cho `serve` nên dùng 8443. Xem: `tailscale funnel status`. Tắt: `tailscale funnel --https=8443 off`.
3. **Vercel:** thư mục `vercel/` (không lên git vì có tên máy) chỉ có `vercel.json`:

   ```json
   {
     "$schema": "https://openapi.vercel.sh/vercel.json",
     "framework": null,
     "routes": [{
       "src": "/(.*)",
       "dest": "https://<máy>.<tailnet>.ts.net:8443/$1",
       "transforms": [{"type": "request.headers", "op": "set", "target": {"key": "x-proxy-secret"},
                       "args": "$INTERNET_PROXY_SECRET", "env": ["INTERNET_PROXY_SECRET"]}]
     }]
   }
   ```

   Mã đưa vào Vercel qua stdin (không vào lịch sử lệnh): `vercel env add INTERNET_PROXY_SECRET --environment production < <file mã>`, rồi `vercel deploy --prod --yes` trong `vercel/`. Thiếu biến này thì Vercel gửi nguyên chữ `$INTERNET_PROXY_SECRET` → web trả 403.
4. **Web:** ghi `WEB_INTERNET_ORIGIN=https://<tên>.vercel.app` vào `.env` (chống CSRF, link trong email) → `docker compose up -d web`.
5. **Kiểm:** gọi thẳng `https://<máy>.<tailnet>.ts.net:8443/dang-nhap` → 403; qua `vercel.app` → trang đăng nhập; đăng nhập, hỏi một câu, xem stream.

Vercel cắt yêu cầu chuyển tiếp sau 120 giây — trang Hỏi đáp tự nối lại. Tắt đường internet: tắt Funnel (bước 2); xoá `INTERNET_PROXY_SECRET` thì web không mở cổng 8001.

## Tự cập nhật code

Push lên nhánh `main` → GitHub Actions kiểm → máy chủ tự kéo về. Không mở cổng nào cho GitHub: máy chủ tự hỏi.

**Bài kiểm** (`.github/workflows/kiem-tra.yml`, chạy mọi push kể cả commit chỉ đổi tài liệu):

| Việc | Đạt khi |
|---|---|
| Kiểm lỗi code | `ruff check app` và `shellcheck` không báo gì (`../code-standards.md`, Python) |
| Bài tự kiểm | mọi module có `self_check()` in `PASS` |
| Database trống | dựng user như máy chủ (`docker/initdb`), chạy mọi migration, `check_database` `PASS` |
| Build image | build được đích `web` và `pipeline`; code trong image chạy được |

**Máy chủ** (`scripts/deploy_new_commits.sh`, cron `*/5 * * * *`; log `logs/tu-cap-nhat.log`): mỗi lượt lấy `origin/main`, lên bản mới chỉ khi đủ cả:

1. mọi bài kiểm của commit đó đạt (API công khai `check-runs` của GitHub, không cần token);
2. không ai hỏi trong 10 phút (bật lại web huỷ câu đang trả lời);
3. pipeline không chạy;
4. code trên máy không bị sửa tay, và commit mới đi tiếp từ commit đang chạy.

Lên bản mới = **build image** (gắn commit vào image: `APP_VERSION`, web trả trong header `X-App-Version`; web đang chạy không bị đụng) → kiểm lại không ai vừa hỏi → có migration mới thì sao lưu database (`taxassistant-truoc-cap-nhat-*.dump` trong thư mục sao lưu) → migration → bật lại → chờ `/dang-nhap` trả 200 trong 2 phút → **kiểm qua internet:** `.env` có `WEB_INTERNET_ORIGIN` thì gọi `/dang-nhap` qua địa chỉ đó (Vercel → Funnel → web), header `X-App-Version` phải đúng commit vừa lên trong 2 phút; không đạt → log + email quản trị kèm mã lỗi Vercel (không quay về — bản mới chạy đúng trên máy, lỗi nằm ở Vercel / Funnel) → dọn image treo (`docker image prune`) và giữ cache build tối đa 3 GB. Build hỏng (thường do mạng nghẽn khi tải thư viện) → web vẫn chạy bản cũ, lượt sau build lại; hỏng 3 lần thì đánh dấu commit hỏng. Build xong mà không lên được → quay về commit cũ, đánh dấu commit hỏng. Commit hỏng không thử lại, chờ commit sửa; email quản trị kèm 40 dòng log cuối. Migration đã chạy không lùi được — migration luôn phải tương thích với code cũ (thêm cột/bảng, không xoá/đổi tên trong cùng commit).

Trạng thái trong `logs/`: `tu-cap-nhat-da-len.txt` (commit đang chạy), `tu-cap-nhat-hong.txt` (commit bỏ qua), `tu-cap-nhat-build-hong.txt` (mỗi lần build hỏng một dòng), `tu-cap-nhat-build.log` (log lần lên gần nhất). Log chỉ ghi khi trạng thái đổi. Xem trước không đổi gì: `bash scripts/deploy_new_commits.sh --chi-xem`.

Dockerfile cài thư viện trước khi chép code: đổi code chỉ build lại lớp code (vài giây); đổi `pyproject.toml` mới cài lại thư viện.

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
| `scripts/deploy_new_commits.sh [--chi-xem]` | Máy chủ tự lên commit mới đã qua bài kiểm (Tự cập nhật code) |

## Cấu hình (`.env`, đọc ở `app/config.py`)

`app/config.py` là nơi duy nhất đọc biến môi trường. Bí mật chỉ nằm trong `.env`, không vào code, log hay git.

| Nhóm | Biến |
|---|---|
| Database | `PGHOST`, `PGPORT`, `PGUSER`, `PGPASSWORD` (bí mật), `PGDATABASE`; Docker thêm `POSTGRES_ADMIN_PASSWORD` (bí mật) |
| Model kiểm ủng hộ (chỉ ghi lại) | `SUPPORT_CHECK_MODEL` (một model Workers AI có trong `config.SAMPLING_BY_MODEL`; để trống = tắt) |
| Thứ tự gọi model | `LLM_PROVIDERS` (vd. `cloudflare,groq,openrouter`; bỏ trống = những nơi đã có khoá, chưa có khoá nào thì `local`) |
| Model viết — Cloudflare | `CLOUDFLARE_ACCOUNT_ID`, `CLOUDFLARE_API_TOKEN` (bí mật; token chỉ quyền Workers AI), `CLOUDFLARE_MODEL`, `CLOUDFLARE_TIMEOUT_SECONDS` |
| Model viết — Groq (dự phòng) | `GROQ_API_KEY` (bí mật; tài khoản gói Free, không gắn thẻ), `GROQ_MODEL`, `GROQ_TIMEOUT_SECONDS` |
| Model viết — OpenRouter (dự phòng sau Groq) | `OPENROUTER_API_KEY` (bí mật), `OPENROUTER_MODEL` (phải tận cùng `:free`), `OPENROUTER_DATA_COLLECTION` (`deny` mặc định / `allow`), `OPENROUTER_TIMEOUT_SECONDS` |
| Model viết — trên máy (khi chưa có khoá) | `LLM_BASE_URL`, `LLM_MODEL`, `LLM_MODEL_FILE` (Docker), `LLM_SEED`, `LLM_ANSWER_MAX_TOKENS`, `LLM_TIMEOUT_SECONDS`. Thông số lấy mẫu tự chọn theo `LLM_MODEL` (`SAMPLING_BY_MODEL`); `LLM_ANSWER_TEMPERATURE`, `LLM_TOP_P`, `LLM_TOP_K` chỉ ghi khi muốn ghi đè |
| Embedding | `EMBEDDING_BASE_URL`, `EMBEDDING_MODEL`, `EMBEDDING_MODEL_VERSION` (đổi → tính lại mọi vector) |
| Web | `WEB_HOST`, `WEB_PORT`, `WEB_PUBLIC_ORIGIN` (chống CSRF), `WEB_INTERNET_PORT` (0 = tắt), `WEB_INTERNET_ORIGIN`, `INTERNET_PROXY_SECRET` (bí mật, ≥ 32 ký tự), `AUTH_SECRET` (bí mật), `SMTP_HOST`, `SMTP_PORT`, `SMTP_USER`, `SMTP_PASSWORD` (bí mật) |
| Dữ liệu | `RAW_DATA_DIR`, `CONVERTED_DATA_DIR`, `FETCH_DELAY_SECONDS`, `FETCH_USER_AGENT`, `JAVA_EXE`, `TIKA_APP_JAR`, `PIPELINE_STATUS_FILE` |
| Docker | `MODELS_DIR`, `TIKA_DIR`, `WEB_HOST_PORT`, `WEB_INTERNET_HOST_PORT` |

Mẫu đầy đủ, có chú thích: `.env.example`.
