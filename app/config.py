"""Cấu hình đọc từ .env. Không có giá trị bí mật nào hard-code ở đây."""

import os
from pathlib import Path

from dotenv import load_dotenv

PROJECT_ROOT = Path(__file__).resolve().parent.parent
load_dotenv(PROJECT_ROOT / ".env")


def require_env(name: str) -> str:
    """Giá trị bắt buộc trong .env — thiếu thì báo lỗi kèm cách sửa."""
    value = os.getenv(name)
    if not value:
        raise RuntimeError(f"Thiếu {name} trong .env — copy .env.example thành .env rồi điền.")
    return value


# --- PostgreSQL (tên biến theo chuẩn của Postgres) ---
# Mật khẩu chỉ bắt buộc khi kết nối (xem setup_database.create_database_if_missing) —
# để bộ tải văn bản chạy được mà không cần database.
PGHOST = os.getenv("PGHOST", "localhost")
PGPORT = int(os.getenv("PGPORT", "5432"))
PGUSER = os.getenv("PGUSER", "postgres")
PGPASSWORD = os.getenv("PGPASSWORD", "")
PGDATABASE = os.getenv("PGDATABASE", "taxassistant")

# Kết nối tới database quản trị "postgres" — chỉ dùng để tạo database của app lần đầu.
ADMIN_DATABASE_CONNECTION = (
    f"host={PGHOST} port={PGPORT} user={PGUSER} password={PGPASSWORD} dbname=postgres"
)
# Kết nối tới database của app.
DATABASE_CONNECTION = (
    f"host={PGHOST} port={PGPORT} user={PGUSER} password={PGPASSWORD} dbname={PGDATABASE}"
)

# --- Thu thập dữ liệu (xem docs/nguon-du-lieu.md) ---
# vbpl.vn trả 403 với User-Agent mặc định của curl → cần UA kiểu browser.
FETCH_USER_AGENT = os.getenv("FETCH_USER_AGENT", "Mozilla/5.0")
# Gọi chậm, có nhịp. Tốc độ tối đa các trang cho phép chưa được kiểm chứng.
FETCH_DELAY_SECONDS = float(os.getenv("FETCH_DELAY_SECONDS", "2"))
# Quy tắc: luôn lưu bản gốc ra đĩa trước khi xử lý — nguồn chính có thể tắt bất cứ lúc nào.
RAW_DATA_DIR = PROJECT_ROOT / os.getenv("RAW_DATA_DIR", "./data/raw")
# XHTML Tika đọc từ file đính kèm (app/ingest/read_attachments.py) — tạo lại được từ bản gốc.
CONVERTED_DATA_DIR = PROJECT_ROOT / os.getenv("CONVERTED_DATA_DIR", "./data/converted")
# Apache Tika 4.1.0 cần Java 17 trở lên; cả hai để ở ổ D, ngoài repo (docs/thanh-phan/du-lieu-luat.md).
# Kết quả lần cập nhật dữ liệu gần nhất (app/pipeline/run_weekly_update.py ghi).
PIPELINE_STATUS_FILE = PROJECT_ROOT / os.getenv("PIPELINE_STATUS_FILE", "./data/pipeline_status.json")
JAVA_EXE = Path(os.getenv("JAVA_EXE", "D:/tools/java/jdk-21.0.12.1+1-jre/bin/java.exe"))
TIKA_APP_JAR = Path(os.getenv("TIKA_APP_JAR", "D:/tools/tika/tika-app-4.1.0.jar"))

# Commit đang chạy (Dockerfile gắn lúc build, scripts/deploy_new_commits.sh đặt) — header X-App-Version
APP_VERSION = os.getenv("APP_VERSION", "dev")

# --- Web app (app/web) — nghe 127.0.0.1; máy khác vào qua tailscale serve (HTTPS, docs/architecture.md) ---
WEB_HOST = os.getenv("WEB_HOST", "127.0.0.1")
WEB_PORT = int(os.getenv("WEB_PORT", "8000"))
# Địa chỉ trình duyệt dùng để mở app — so với header Origin khi trình duyệt không gửi Sec-Fetch-Site (chống CSRF)
WEB_PUBLIC_ORIGIN = os.getenv("WEB_PUBLIC_ORIGIN", "")
# Đường internet: Vercel → Tailscale Funnel → cổng thứ hai của web (docs/thanh-phan/trien-khai.md, Mở ra internet).
# 0 = tắt. Cổng chỉ mở khi có INTERNET_PROXY_SECRET đủ dài; mọi yêu cầu vào cổng này phải mang đúng mã trong header
# X-Proxy-Secret (Vercel gắn), không thì 403.
WEB_INTERNET_PORT = int(os.getenv("WEB_INTERNET_PORT", "0"))
INTERNET_PROXY_SECRET = os.getenv("INTERNET_PROXY_SECRET", "")
# Địa chỉ app trên Vercel (https://<tên>.vercel.app): thêm vào danh sách Origin hợp lệ, và là link trong email khi có
WEB_INTERNET_ORIGIN = os.getenv("WEB_INTERNET_ORIGIN", "")
# Bí mật đọc bằng require_env lúc dùng (app/web/send_email_codes.py), không giữ ở đây:
#   AUTH_SECRET    khoá HMAC cho mã OTP. Sinh: python -c "import secrets; print(secrets.token_hex(32))"
#   SMTP_PASSWORD  App Password của tài khoản Gmail gửi mã (tài khoản phải bật xác minh 2 bước)
# Gửi mã OTP qua SMTP
SMTP_HOST = os.getenv("SMTP_HOST", "smtp.gmail.com")
SMTP_PORT = int(os.getenv("SMTP_PORT", "465"))  # 465: TLS ngay từ đầu (smtplib.SMTP_SSL)
SMTP_USER = os.getenv("SMTP_USER", "")

# --- Embedding (tìm theo nghĩa) — BGE-M3 qua llama-server thứ hai: bash scripts/run_embedding_server.sh ---
EMBEDDING_BASE_URL = os.getenv("EMBEDDING_BASE_URL", "http://127.0.0.1:9932/v1")
EMBEDDING_MODEL = os.getenv("EMBEDDING_MODEL", "bge-m3")
# Đổi file GGUF / cách gắn ngữ cảnh → đổi phiên bản này để tính lại mọi vector.
EMBEDDING_MODEL_VERSION = os.getenv("EMBEDDING_MODEL_VERSION", "f16-b11796-ctx1")

# --- Model viết: Cloudflare Workers AI, dự phòng Groq rồi OpenRouter (docs/thanh-phan/luong-tra-loi.md, Gọi model) ---
CLOUD_PROVIDERS = ("cloudflare", "groq", "openrouter")
CLOUDFLARE_ACCOUNT_ID = os.getenv("CLOUDFLARE_ACCOUNT_ID", "")
CLOUDFLARE_API_TOKEN = os.getenv("CLOUDFLARE_API_TOKEN", "")  # bí mật — token chỉ có quyền Workers AI
CLOUDFLARE_MODEL = os.getenv("CLOUDFLARE_MODEL", "@cf/google/gemma-4-26b-a4b-it")
CLOUDFLARE_TIMEOUT_SECONDS = float(os.getenv("CLOUDFLARE_TIMEOUT_SECONDS", "60"))
CLOUDFLARE_BASE_URL = f"https://api.cloudflare.com/client/v4/accounts/{CLOUDFLARE_ACCOUNT_ID}/ai/v1"
# Thêm vào request theo model: tắt suy luận (Gemma 4, Qwen3.8: chat_template_kwargs.enable_thinking); gpt-oss không
# tắt được, chỉ hạ xuống "low" — trang model của Workers AI (docs/danh-gia.md, Thông số lấy mẫu).
CLOUDFLARE_EXTRA_BODY_BY_MODEL: dict[str, dict] = {
    "@cf/google/gemma-4-26b-a4b-it": {"chat_template_kwargs": {"enable_thinking": False}},
    "@cf/qwen/qwen3.8-27b": {"chat_template_kwargs": {"enable_thinking": False}},
    "@cf/openai/gpt-oss-120b": {"reasoning_effort": "low"},
}
# Token suy luận tính vào max_tokens: model không tắt được suy luận cần thêm chỗ, không thì bị cắt trước khi viết JSON
REASONING_TOKENS_BY_MODEL = {"@cf/openai/gpt-oss-120b": 1024, "openai/gpt-oss-120b": 1024}
# Kiểm ủng hộ (app/answer/check_support.py): model khác model viết, chạy sau khi đã hiện câu trả lời, chỉ ghi lại.
# Để trống = tắt.
SUPPORT_CHECK_MODEL = os.getenv("SUPPORT_CHECK_MODEL", "@cf/openai/gpt-oss-120b")
if SUPPORT_CHECK_MODEL == CLOUDFLARE_MODEL:
    raise RuntimeError("SUPPORT_CHECK_MODEL phải khác CLOUDFLARE_MODEL — model viết không tự chấm mình (docs/danh-gia.md)")
# Lỗi hết lượt miễn phí trong ngày: mã 3036 "You have used up your daily free allocation of 10,000 neurons"
CLOUDFLARE_QUOTA_MARKERS = ("daily free allocation", "3036")

# Groq — gói Free, không gắn thẻ nên không phát sinh tiền: 10 lượt/phút, 100 lượt/ngày, 8.000 token/phút, 200.000
# token/ngày cho gpt-oss-120b (console.groq.com/docs/rate-limits). Hợp đồng dịch vụ mục 4.2: không dùng câu hỏi / câu
# trả lời để huấn luyện.
GROQ_API_KEY = os.getenv("GROQ_API_KEY", "")  # bí mật
GROQ_MODEL = os.getenv("GROQ_MODEL", "openai/gpt-oss-120b")
GROQ_TIMEOUT_SECONDS = float(os.getenv("GROQ_TIMEOUT_SECONDS", "60"))
GROQ_BASE_URL = "https://api.groq.com/openai/v1"
# Chữ trong lỗi 429 khi hết lượt / token trong NGÀY ("… on tokens per day (TPD): Limit …") — khác quá mức mỗi phút
GROQ_QUOTA_MARKERS = ("per day",)

# OpenRouter — chỉ model miễn phí (":free"): tên khác bị từ chối ngay khi khởi động, vì OpenRouter tính tiền theo model
# thật sự trả lời (trang Free Variant). Gói free: 20 lượt/phút, 50 lượt/ngày khi chưa từng nạp tiền (trang Limits).
OPENROUTER_API_KEY = os.getenv("OPENROUTER_API_KEY", "")  # bí mật
OPENROUTER_MODEL = os.getenv("OPENROUTER_MODEL", "google/gemma-4-26b-a4b-it:free")
if not OPENROUTER_MODEL.endswith(":free"):
    raise RuntimeError(f"OPENROUTER_MODEL={OPENROUTER_MODEL} không phải model miễn phí — tên phải tận cùng :free")
# deny: chỉ đi tới nhà cung cấp không thu dữ liệu (provider.data_collection — trang Provider Routing). Nhà cung cấp của
# bản miễn phí có thể giữ / dùng câu hỏi để huấn luyện; đổi sang allow là quyết định của người dùng.
OPENROUTER_DATA_COLLECTION = os.getenv("OPENROUTER_DATA_COLLECTION", "deny")
if OPENROUTER_DATA_COLLECTION not in ("deny", "allow"):
    raise RuntimeError(f"OPENROUTER_DATA_COLLECTION={OPENROUTER_DATA_COLLECTION} không hợp lệ — ghi deny hoặc allow")
OPENROUTER_TIMEOUT_SECONDS = float(os.getenv("OPENROUTER_TIMEOUT_SECONDS", "60"))
OPENROUTER_BASE_URL = "https://openrouter.ai/api/v1"
# Lỗi 429 vì hết lượt free trong ngày (chữ trong thân lỗi) — khác 429 vì gọi quá 20 lượt/phút
OPENROUTER_QUOTA_MARKERS = ("free-models-per-day",)


def provider_order() -> tuple[str, ...]:
    """Thứ tự gọi model viết. LLM_PROVIDERS ghi rõ (vd. "cloudflare,openrouter", hoặc "openrouter" khi đo riêng); bỏ
    trống → những nơi đã có khoá theo thứ tự CLOUD_PROVIDERS; chưa có khoá nào → "local" (Qwen trên máy). local chỉ
    đứng một mình: không làm dự phòng cho nơi khác."""
    if written := os.getenv("LLM_PROVIDERS", "").strip():
        order = tuple(name.strip() for name in written.split(",") if name.strip())
    else:
        has_key = {"cloudflare": bool(CLOUDFLARE_ACCOUNT_ID and CLOUDFLARE_API_TOKEN), "groq": bool(GROQ_API_KEY),
                   "openrouter": bool(OPENROUTER_API_KEY)}
        order = tuple(name for name in CLOUD_PROVIDERS if has_key[name]) or ("local",)
    if order != ("local",) and not all(name in CLOUD_PROVIDERS for name in order):
        raise RuntimeError(f"LLM_PROVIDERS={written} không hợp lệ — ghi cloudflare, groq, openrouter (theo thứ tự thử) hoặc "
                           "chỉ local")
    return order


LLM_PROVIDERS = provider_order()

# --- Model trên máy: container llm trên máy chủ, hoặc llama-server trên máy viết code (docs/thanh-phan/luong-tra-loi.md) ---
# llama-server nói API kiểu OpenAI; đổi sang vLLM/SGLang trên VPS chỉ đổi địa chỉ này.
# Khởi động server: bash scripts/run_model_server.sh (cổng mặc định của llama-server là 9931).
LLM_BASE_URL = os.getenv("LLM_BASE_URL", "http://127.0.0.1:9931/v1")
LLM_MODEL = os.getenv("LLM_MODEL", "qwen3.5-2b")  # tên đặt bằng cờ -a của llama-server
# Mọi lời gọi model gửi rõ thông số lấy mẫu — không dựa vào mặc định của server (giá trị trong yêu cầu luôn thắng).
# Lý do và nguồn nghiên cứu: docs/danh-gia.md, mục "Thông số lấy mẫu khi viết câu trả lời".
# Thông số viết câu trả lời theo model (chọn theo LLM_MODEL) — đổi model chỉ sửa LLM_MODEL_FILE + LLM_MODEL;
# biến LLM_ANSWER_TEMPERATURE / LLM_TOP_P / LLM_TOP_K trong .env vẫn ghi đè được.
#   Qwen3.5: T=0,4 (T=0 làm model nhỏ dễ lặp vô tận — danh-gia.md); top_p, top_k theo model card, không suy luận.
SAMPLING_BY_MODEL = {
    "qwen3.5-2b": {"temperature": 0.4, "top_p": 0.8, "top_k": 20},
    "lfm3-1.7b": {"temperature": 0.1, "top_p": 1.0, "top_k": 50},  # dự phòng trên máy chủ, theo hướng dẫn của hãng
    # Cloudflare Workers AI — theo model card; Workers AI không nhận top_k cho Gemma 4 / Qwen3.8 nên không gửi.
    # Gemma 4: một bộ cho mọi chế độ. gpt-oss: README của OpenAI. Qwen3.8 khi tắt suy luận: 0,7 / 0,8 (model card còn
    # khuyên presence_penalty 1,5 — không dùng, như mọi model: danh-gia.md, Thông số lấy mẫu).
    "@cf/google/gemma-4-26b-a4b-it": {"temperature": 1.0, "top_p": 0.95, "top_k": None},
    "@cf/openai/gpt-oss-120b": {"temperature": 1.0, "top_p": 1.0, "top_k": None},
    "@cf/qwen/qwen3.8-27b": {"temperature": 0.7, "top_p": 0.8, "top_k": None},
    "openai/gpt-oss-120b": {"temperature": 1.0, "top_p": 1.0, "top_k": None},  # Groq — như trên Cloudflare
    # OpenRouter — default_parameters ở /api/v1/models; nhà cung cấp Google AI Studio không nhận top_k. Suy luận của
    # Gemma 4 mặc định tắt trên OpenRouter (reasoning.default_enabled = false) nên không cần gửi gì thêm.
    "google/gemma-4-26b-a4b-it:free": {"temperature": 1.0, "top_p": 0.95, "top_k": None},
    "google/gemma-4-31b-it:free": {"temperature": 1.0, "top_p": 0.95, "top_k": None},
}


def sampling_setting(name: str, env_name: str) -> str:
    """Thông số lấy mẫu: .env nếu có, không thì theo SAMPLING_BY_MODEL. Model lạ mà .env không ghi → báo lỗi, không
    tự dùng thông số của model khác."""
    if value := os.getenv(env_name):
        return value
    if LLM_MODEL not in SAMPLING_BY_MODEL:
        raise RuntimeError(f"Model {LLM_MODEL} chưa có trong SAMPLING_BY_MODEL (app/config.py) — thêm vào đó, hoặc "
                           f"ghi {env_name} trong .env.")
    return str(SAMPLING_BY_MODEL[LLM_MODEL][name])


LLM_ANSWER_TEMPERATURE = float(sampling_setting("temperature", "LLM_ANSWER_TEMPERATURE"))
LLM_CLASSIFY_TEMPERATURE = float(os.getenv("LLM_CLASSIFY_TEMPERATURE", "0"))  # đầu ra ngắn, bị schema ép
LLM_TOP_P = float(sampling_setting("top_p", "LLM_TOP_P"))
LLM_TOP_K = int(sampling_setting("top_k", "LLM_TOP_K"))


def sampling_of(model: str) -> dict:
    """Thông số viết câu trả lời của model sẽ gọi. Model trên máy: như trên (.env ghi đè được). Model ngoài (Cloudflare,
    OpenRouter): chỉ theo SAMPLING_BY_MODEL — model lạ thì báo lỗi, không tự dùng thông số của model khác."""
    if model == LLM_MODEL:
        return {"temperature": LLM_ANSWER_TEMPERATURE, "top_p": LLM_TOP_P, "top_k": LLM_TOP_K}
    if model not in SAMPLING_BY_MODEL:
        raise RuntimeError(f"Model {model} chưa có trong SAMPLING_BY_MODEL (app/config.py) — thêm thông số theo model "
                           "card rồi đo lại (docs/danh-gia.md, Thông số lấy mẫu).")
    return SAMPLING_BY_MODEL[model]


LLM_SEED = int(os.getenv("LLM_SEED", "42"))  # cố định → cùng câu hỏi ra cùng câu trả lời (để debug)
LLM_ANSWER_MAX_TOKENS = int(os.getenv("LLM_ANSWER_MAX_TOKENS", "1500"))  # chặn lặp vô tận
LLM_TIMEOUT_SECONDS = float(os.getenv("LLM_TIMEOUT_SECONDS", "120"))
