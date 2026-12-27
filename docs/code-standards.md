# Quy tắc viết code

## Chung

- **Viết ít nhất có thể.** Trước khi viết: việc này có cần không? Code sẵn trong dự án làm được chưa? Thư viện chuẩn Python làm được chưa? Database (ràng buộc `CHECK`, index) làm được chưa? Chỉ khi cả bốn câu là "không" mới viết mới.
- **Không thêm thư viện** nếu vài dòng code làm được. Thêm thư viện phải được người dùng đồng ý (xem `ai-workflow-rules.md`).
- **Không trừu tượng hóa trước.** Không interface cho một cách cài đặt, không cấu hình cho giá trị không bao giờ đổi, không khung sườn "để sau dùng".
- **Sửa lỗi ở gốc.** Lỗi nằm trong hàm dùng chung thì sửa trong hàm đó, không vá ở từng chỗ gọi.
- **Dữ liệu thật: bộ đo cố định** (`python -m app.ingest.check_golden_cases`, cũng chạy trong Dagster — bài kiểm `bo_do_co_dinh`). Sửa bộ tách, bộ đọc file, phép kiểm chất lượng → chạy lại cả bộ. Gặp lỗi dữ liệu mới → **thêm ca vào bộ đo trước** (ca phải trượt), rồi mới sửa code (ca đạt). Không sửa một ca bằng quy tắc chỉ khớp đúng văn bản đó: quy tắc phải nói được điều đúng với mọi văn bản (khuôn đề mục, thứ tự đánh số…), và phải so trước/sau trên toàn kho xem có văn bản đúng nào bị hỏng không.
- **Kiểm bất biến, không nhận dạng từng lỗi:** phép kiểm mới thêm vào `check_document_quality.py` dưới dạng "văn bản đúng phải thoả điều này", kèm mức nặng (`cach_ly` / `canh_bao`).
- **Mỗi logic không tầm thường có đúng một bài tự kiểm chạy được** — hàm `self_check()` dùng `assert`, gọi bằng `python -m app.<module> --check`, không gọi mạng. Không dùng framework test, không fixture.

## Đặt tên

- **Tên file là động từ nói việc nó làm:** `download_moj_documents.py`, `split_articles.py`, `save_to_database.py`, `setup_database.py`. Không đặt theo tên nguồn hay danh từ mơ hồ (`vbpl.py`, `parse.py`, `load.py`).
- **Hàm, biến: tiếng Anh đầy đủ, không viết tắt:** `is_tax_document`, `has_text_content`, `ARTICLE_HEADING`. Không `t`, `cur`, `run`, `ART`.
- **Thuật ngữ luật trong code:** Điều = article, khoản = clause, điểm = point. Giá trị lưu trong DB giữ như schema: `'dieu'`, `'khoan'`, `'diem'`.
- **Điểm vào là `main()`**, bài tự kiểm là `self_check()` sau cờ `--check`.

## Python

- Python 3.12. Ghi kiểu dữ liệu ở chữ ký hàm, dùng cú pháp mới (`str | None`, `list[str]`).
- Dữ liệu có cấu trúc dùng `@dataclass`, không dùng dict tự do giữa các hàm.
- Đường dẫn dùng `pathlib.Path`, không ghép chuỗi.
- Mọi cấu hình lấy từ `app/config.py`. Không gọi `os.getenv` ở chỗ khác. Biến bắt buộc dùng `config.require_env(...)` để báo lỗi kèm cách sửa.
- Dòng tối đa 120 ký tự (`[tool.ruff]` trong `pyproject.toml`).
- **Kiểm lỗi trước khi commit** (CI chạy lại, đỏ thì máy chủ không cập nhật): `ruff check app` cho Python — chỉ bật luật bắt lỗi (tên chưa định nghĩa, import/biến thừa, mẫu dễ sinh bug), không ép phong cách; `shellcheck -S warning scripts/*.sh docker/initdb/*.sh` cho bash. Cài: `pip install ".[dev]"`. Báo nhầm thì tắt đúng dòng đó bằng `# noqa: <mã>` kèm lý do, không tắt luật cho cả dự án.
- **Biểu thức đọc chữ** (ngày, con số, khoảng, dẫn chiếu, nhãn khoản, bỏ dấu) chỉ viết trong `app/answer/read_legal_expressions.py`; câu SQL đọc chữ luật dùng chung chỉ trong `app/answer/load_articles.py`; cách hiện câu trả lời chỉ trong `app/answer/present_answer.py`. Cần biểu thức mới thì thêm vào đó, kèm một dòng trong bài tự kiểm.
- Chú thích và docstring viết **tiếng Việt**, giải thích *vì sao*, không lặp lại code. Module mở đầu bằng docstring nói nó làm gì và cách chạy.
- Chú thích mô tả **cách hoạt động và lý do kỹ thuật**, khách quan — không ghi nhật ký: không ngày tháng, không "người dùng chốt", không "gặp lỗi khi…", không "tạm, chưa đo" (việc còn mở ghi ở `noi-bo/progress-tracker.md`). Số đo làm căn cứ cho một lựa chọn thì ghi ngắn kèm nơi có chi tiết (`docs/danh-gia.md`). Lịch sử thay đổi nằm trong git.
- Chạy trên Windows console: đặt `PYTHONIOENCODING=utf-8` khi in tiếng Việt.

## Database

- **psycopg 3, SQL viết tay.** Giá trị luôn truyền bằng tham số `%s`, không bao giờ ghép chuỗi. Tên bảng/database cần động thì dùng `psycopg.sql.Identifier`.
- **Migration chỉ đi tiến:** file mới `app/db/migrations/NNN_<việc làm>.sql` (ví dụ `002_add_amendment_index.sql`). **Không sửa file migration đã chạy** — muốn đổi thì thêm file mới. Migration phải chạy được với code bản trước (thêm cột/bảng; xoá hay đổi tên để commit sau): máy chủ tự cập nhật hỏng thì quay về code cũ nhưng giữ schema mới (`thanh-phan/trien-khai.md`, Tự cập nhật code).
- **Ràng buộc đặt ở database** (`CHECK`, `NOT NULL`, khóa ngoại) thay vì kiểm trong Python. Mỗi ràng buộc mới có một dòng trong `check_database.py` chứng minh nó chặn dữ liệu sai.
- **Một văn bản = một transaction.** Lỗi giữa chừng thì không để lại văn bản nửa vời.
- Kết nối bằng `config.DATABASE_CONNECTION` (user `taxassistant`).

## Thu thập dữ liệu

- Mọi lần tải đi qua `download_and_save` trong `download_moj_documents.py`: nghỉ `FETCH_DELAY_SECONDS` giữa các lần gọi, dùng `FETCH_USER_AGENT`.
- **Ghi file nguyên tử:** ghi ra `.tmp` rồi đổi tên — bị ngắt giữa chừng không để lại file hỏng.
- **Chạy lại được bất cứ lúc nào:** thứ đã có trên đĩa thì bỏ qua — trừ văn bản còn hiệu lực: tải lại, so dấu vân tay (`document_fingerprint` — chỉ các trường có ý nghĩa, bỏ khoá null), khác thì bản cũ vào `history/`. Không bao giờ ghi đè bản gốc.
- **Lỗi mạng phải nói rõ trang nào:** log và thông báo lỗi mở đầu bằng `[tên nguồn]` (`check_sources.source_name_for_url`). Thêm nguồn mới = thêm vào bảng nguồn trong `check_sources.py` kèm hàm kiểm sống có **kiểm nội dung**.
- **Lỗi mạng tạm thời tự thử lại** trong `http_request` (lỗi mạng, 429, 5xx; chờ 5 rồi 15 giây). Lỗi 4xx khác là lỗi thật, không thử lại.
- File máy chủ báo không có (404) ghi vào `missing.txt` **của nguồn đó** và không thử lại.
- **Cô lập lỗi:** mỗi văn bản tự bắt lỗi, ghi vào `StageReport` (id + lý do), công đoạn chạy tiếp. Chỉ khi lỗi liên tiếp `MAX_CONSECUTIVE_FAILURES` lần mới dừng, bằng `SourceUnavailableError`. Không dùng `sys.exit` trong hàm của công đoạn.
- **Mỗi công đoạn là một hàm trả về `StageReport`** (`update_document_list`, `download_documents`, …). `main()` chỉ gọi hàm đó; Dagster cũng gọi đúng hàm đó.
- **Log bằng `logging.getLogger(__name__)`**, không `print` trong code của công đoạn. Logger tên `app.…` được Dagster thu riêng cho từng công đoạn (`dagster_home/dagster.yaml`).
- **Dữ liệu từ ngoài là không tin được:** ID văn bản phải khớp mẫu (`VALID_DOCUMENT_ID`), tên file đính kèm không được chứa ký tự đường dẫn (`safe_attachment_names`), link tải chỉ chấp nhận http/https của tên miền đã biết — trước khi dùng làm đường dẫn trên đĩa hay gọi mạng.
- Chữ tiếng Việt chuẩn hóa NFC trước khi so khớp.

## Web và API

- FastAPI + template Jinja2 render từ server; JS thuần chỉ khi cần tương tác trên trình duyệt. Không bước build.
- Route chỉ nhận yêu cầu, kiểm đầu vào, gọi xuống tầng tìm kiếm/trả lời, rồi render. Không gọi model hay viết SQL trong route.
- **Luồng trả lời là các tầng nối tiếp** (`app/answer/answer_question.py`, `thanh-phan/luong-tra-loi.md`): mỗi tầng là một hàm **async** nhận tham số rõ ràng và trả một dataclass — hợp đồng của tầng, đặt trong module của tầng sinh ra nó. Tầng không đọc / ghi state chung, không nhận kết quả của mọi tầng trước, chỉ nhận đúng thứ nó cần. Async vì giới hạn thời gian mỗi bước dựa vào huỷ asyncio (`asyncio.timeout`); hàm đồng bộ bị chặn thì không huỷ được.
- **Prompt của tầng nào nằm trong module của tầng đó.** Không module nào import chữ prompt của tầng khác; guardrail không so với chữ trong prompt. Sửa prompt một tầng thì chỉ bộ đo của tầng đó và bộ đo cả luồng phải chạy lại.
- Các tầng không ghi database; chỉ bước lưu cuối cùng ghi `questions` / `answers` / `usage_log` / `model_calls` trong một transaction. Lý do: thử lại chạy lại tầng từ đầu — ghi giữa chừng sẽ bị lặp; câu bị dừng giữa chừng không để lại bản ghi nửa vời.
- Kết quả của tầng không chứa cả văn bản luật (chỉ id và thông tin Điều; tầng nào cần chữ thì đọc lại bằng `load_articles`) — trừ gói ngữ cảnh, vốn là đúng chữ đưa model. Usage của mỗi lời gọi model mang theo `request` (đúng body gửi model) và `output` (chữ model trả) để bước lưu ghi `model_calls` — đường duy nhất giữ được đúng ngữ cảnh model đã nhận. Debug không hiện hai ô này.
- Thử lại chỉ cho lỗi kết nối (Postgres, embedding, model trên máy) — tối đa 3 lần (`answer_question.run_step`); không thử lại khi model trả lời kém.
- **Mọi lời gọi model gửi rõ thông số lấy mẫu** — không dựa vào mặc định của server. Viết câu trả lời: `config.LLM_ANSWER_TEMPERATURE` + `LLM_TOP_P`, `LLM_TOP_K` (chọn theo model trong `config.SAMPLING_BY_MODEL`, `.env` ghi đè được), `LLM_SEED`, `LLM_ANSWER_MAX_TOKENS`; phân loại: `config.LLM_CLASSIFY_TEMPERATURE` (0). Không bật phạt lặp (`presence_penalty`, `repeat_penalty`) — làm sai chữ trong đoạn trích. Lý do và nguồn: `danh-gia.md`.
- **Async trên Windows:** psycopg async không chạy với `ProactorEventLoop` mặc định của Windows (tài liệu psycopg) → chạy bằng `asyncio.run(..., loop_factory=asyncio.SelectorEventLoop)`.
- Gọi model bằng `httpx.AsyncClient` (async, có timeout); usage của từng lời gọi giữ trong kết quả của tầng, bước lưu mới ghi `usage_log`.
- **uvicorn trên Windows tự chọn `ProactorEventLoop`** (mã nguồn uvicorn 0.54, `loops/asyncio.py`) → không chạy `uvicorn` bằng dòng lệnh; chạy `uvicorn.Server(config).serve()` trong `asyncio.run(..., loop_factory=SelectorEventLoop)` (`app/web/server.py`).
- Mỗi lúc chỉ chạy một câu hỏi (hàng đợi `run_answer_jobs.py`): gói miễn phí của model ngoài giới hạn số lượt gọi mỗi phút; model trên máy chạy một slot.
- Template Jinja2 tự thoát HTML (`autoescape`) — chữ văn bản luật và câu hỏi không bao giờ được chèn bằng `|safe`.
- **Đăng nhập và phiên** (`architecture.md`, Truy cập và phân quyền):
  - Route mới mặc định cần đăng nhập (middleware). Thêm đường dẫn công khai = sửa `PUBLIC_PATHS` trong `server.py`, có lý do. Đường dẫn chỉ cho quản trị = thêm vào `ADMIN_PATHS` — không kiểm quyền rải rác trong route.
  - Route lấy người dùng từ `request.state.user`, không đọc cookie phiên trực tiếp.
  - Mọi hàm đọc / ghi dữ liệu của người dùng nhận `user_id` và đặt nó vào `where` của câu SQL — không đọc rồi mới kiểm chủ trong Python.
  - Form POST có ô ẩn `csrf`; `fetch` gửi header `X-CSRF-Token` (đọc từ `<meta name="csrf">`). Form đọc bằng `urllib.parse.parse_qs` của thư viện chuẩn — không thêm `python-multipart`.
  - So mã bí mật bằng `hmac.compare_digest`. Sinh mã bằng `secrets`, không dùng `random`.
  - Thông báo lỗi đăng nhập / đăng ký / OTP không cho biết email có tài khoản hay không.
  - Không script / style nội tuyến trong template (CSP `'self'`): script để ở `static/`, dữ liệu cho JS đi qua `<script type="application/json">`.

## Tài liệu

- Tiếng Việt đơn giản, câu ngắn, đọc một lần hiểu ngay.
- Không dùng mã kiểu M1, DEC-049, ADR-0003. Gọi tên sự vật: "bước Tìm kiếm", "quy tắc trích dẫn".
- **Tả hiện trạng**, không kể quá trình thay đổi; không rải ngày "chốt …" trong bài. Ngày quyết định chỉ ở bảng Quyết định của `noi-bo/progress-tracker.md`; số đo mới nhất ở `danh-gia.md` (Số đo hiện tại).
- Điều chưa kiểm chứng ghi rõ **chưa kiểm**. Đề xuất chưa duyệt chỉ nằm ở `noi-bo/progress-tracker.md`.

## Tổ chức file

- `app/config.py` — cấu hình duy nhất
- `app/db/` — schema, migration, tạo user, bài tự kiểm database
- `app/ingest/` — tải, tách, nạp văn bản; mỗi file một việc, tên là việc đó
- `app/pipeline/definitions.py` — nối công đoạn thành pipeline Dagster; không chứa logic
- `scripts/chat_demo.sh` — demo chat trong terminal, in kết quả sau từng tầng; lệnh `/moi`, `/lichsu`, `/thoat`
- `scripts/run_model_server.sh` — chạy `llama-server`; mỗi cờ có chú thích lý do, lấy từ README của đúng bản llama.cpp đang dùng
- `scripts/run_pipeline.sh` — chạy pipeline / mở giao diện Dagster. Script viết bằng bash (chạy trên Git Bash và Linux); PowerShell chỉ cho việc phải chạy trên Windows của máy host (`scripts/measure_model_speed.ps1`)
- `data/raw/` — bản gốc tải về, không commit
- `docs/` — tài liệu; `CLAUDE.md` ở gốc là điểm vào
