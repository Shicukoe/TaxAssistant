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
# Kết quả lần cập nhật dữ liệu gần nhất (app/pipeline/run_weekly_update.py) — trang Hiệu năng đọc file này.
PIPELINE_STATUS_FILE = PROJECT_ROOT / os.getenv("PIPELINE_STATUS_FILE", "./data/pipeline_status.json")
JAVA_EXE = Path(os.getenv("JAVA_EXE", "D:/tools/java/jdk-21.0.12.1+1-jre/bin/java.exe"))
TIKA_APP_JAR = Path(os.getenv("TIKA_APP_JAR", "D:/tools/tika/tika-app-4.1.0.jar"))

# --- Web app (app/web) — nghe 127.0.0.1; máy khác vào qua tailscale serve (HTTPS, docs/architecture.md) ---
WEB_HOST = os.getenv("WEB_HOST", "127.0.0.1")
WEB_PORT = int(os.getenv("WEB_PORT", "8000"))
# Địa chỉ trình duyệt dùng để mở app — so với header Origin khi trình duyệt không gửi Sec-Fetch-Site (chống CSRF)
WEB_PUBLIC_ORIGIN = os.getenv("WEB_PUBLIC_ORIGIN", "")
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
EMBEDDING_DIM = 1024

# --- Model tự host trên laptop (xem docs/thanh-phan/luong-tra-loi.md) ---
# llama-server nói API kiểu OpenAI; đổi sang vLLM/SGLang trên VPS chỉ đổi địa chỉ này.
# Khởi động server: bash scripts/run_model_server.sh (cổng mặc định của llama-server là 9931).
LLM_BASE_URL = os.getenv("LLM_BASE_URL", "http://127.0.0.1:9931/v1")
LLM_MODEL = os.getenv("LLM_MODEL", "qwen3.5-4b")  # tên đặt bằng cờ -a của llama-server
# Mọi lời gọi model gửi rõ thông số lấy mẫu — không dựa vào mặc định của server (giá trị trong yêu cầu luôn thắng).
# Lý do và nguồn nghiên cứu: docs/danh-gia.md, mục "Thông số lấy mẫu khi viết câu trả lời".
# Thông số viết câu trả lời theo model (chọn theo LLM_MODEL) — đổi model chỉ sửa LLM_MODEL_FILE + LLM_MODEL;
# biến LLM_ANSWER_TEMPERATURE / LLM_TOP_P / LLM_TOP_K trong .env vẫn ghi đè được.
#   Qwen3.5: T=0,4 (T=0 làm model nhỏ dễ lặp vô tận — danh-gia.md); top_p, top_k theo model card, không suy luận.
#   LFM3: hướng dẫn của Liquid AI (T=0,1, top_k 50).
SAMPLING_BY_MODEL = {
    "qwen3.5-4b": {"temperature": 0.4, "top_p": 0.8, "top_k": 20},
    "qwen3.5-2b": {"temperature": 0.4, "top_p": 0.8, "top_k": 20},
    "lfm3-1.7b": {"temperature": 0.1, "top_p": 1.0, "top_k": 50},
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
LLM_SEED = int(os.getenv("LLM_SEED", "42"))  # cố định → cùng câu hỏi ra cùng câu trả lời (để debug)
LLM_ANSWER_MAX_TOKENS = int(os.getenv("LLM_ANSWER_MAX_TOKENS", "1500"))  # chặn lặp vô tận
LLM_TIMEOUT_SECONDS = float(os.getenv("LLM_TIMEOUT_SECONDS", "120"))

# Guardrail g: mỗi câu kết luận phải được căn cứ ủng hộ (docs/danh-gia.md). Model NLI đa ngôn ngữ, chạy CPU.
NLI_MODEL = os.getenv("NLI_MODEL", "MoritzLaurer/mDeBERTa-v3-base-xnli-multilingual-nli-2mil7")
# Bản ONNX float32 của NLI_MODEL (scripts/convert_nli_to_onnx.sh) — app chạy bằng onnxruntime, không cần torch
NLI_ONNX_DIR = os.getenv("NLI_ONNX_DIR", "D:/models/nli-onnx/mdeberta-fp32")
NLI_SUPPORT_THRESHOLD = float(os.getenv("NLI_SUPPORT_THRESHOLD", "0.5"))  # hiệu chỉnh trên tập kiểm định
# Chế độ đo (shadow): luôn chấm và lưu điểm, chỉ hiện cảnh báo khi bật. Ngưỡng chưa tách được câu áp sai đối tượng
# khỏi câu đúng (docs/danh-gia.md, guardrail g).
NLI_WARNINGS_VISIBLE = os.getenv("NLI_WARNINGS_VISIBLE", "false").lower() == "true"

# README của langgraph-checkpoint-postgres: đọc lại checkpoint không giới hạn kiểu có thể bị lợi dụng chạy code.
os.environ.setdefault("LANGGRAPH_STRICT_MSGPACK", "true")
