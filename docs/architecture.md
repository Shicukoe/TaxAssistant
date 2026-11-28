# Kiến trúc

Muốn đổi một lựa chọn ở đây thì đề xuất với người dùng, sửa file này trước, rồi mới sửa code.

## Công nghệ

| Lớp | Dùng | Vai trò |
|---|---|---|
| Ngôn ngữ | Python 3.12 | Pipeline, luồng trả lời, web |
| Web | FastAPI + uvicorn, HTML/CSS/JS thuần render bằng Jinja2 | Không bước build, không framework frontend |
| Database | PostgreSQL 18 + `pgvector`, `unaccent`; psycopg 3, SQL viết tay | Chữ, vị trí trích dẫn, quan hệ văn bản, vector, lịch sử hỏi đáp ở một chỗ |
| Tìm kiếm | Từ khoá (full-text, bỏ dấu) + theo nghĩa (vector), gộp bằng reciprocal rank fusion (k = 60) | Mỗi cách bắt được câu cách kia bỏ sót |
| Embedding | BGE-M3 (MIT, 1.024 chiều, 8.192 token), GGUF f16 tự chuyển từ trọng số gốc, chạy trên `llama-server` thứ hai (cổng 9932) | Mỗi đoạn gắn ngữ cảnh (loại, số hiệu, tên văn bản, tên Điều) trước khi tính |
| Model viết | Qwen3.5-4B GGUF `Q4_K_M` (unsloth, Apache-2.0) trên `llama-server` (cổng 9931), đổi bằng `LLM_MODEL_FILE` / `LLM_MODEL` | Viết câu trả lời; tách câu nhiều ý; phân loại câu hỏi khi từ khoá không ra |
| Chạy model | llama.cpp `llama-server` (b11796 trên laptop; trong Docker: model viết image b12352, embedding image b11804) | API kiểu OpenAI, ép đầu ra theo JSON schema, tham số là cờ lệnh rõ ràng |
| Kiểm câu kết luận | NLI đa ngôn ngữ `mDeBERTa-v3-base-xnli-multilingual-nli-2mil7`, ONNX Runtime float32 trên CPU (cách AlignScore) | Guardrail g — `danh-gia.md` |
| Đọc file đính kèm | Apache Tika 4.1.0 (Tika Pipes) trên Java 21 | `.doc`, RTF, PDF → XHTML → dòng chữ; chữ từ PDF coi là OCR |
| Điều phối trả lời | LangGraph `StateGraph` + checkpointer Postgres | Đồ thị cố định, hội thoại nhiều lượt, stream tiến độ và chữ |
| Điều phối pipeline | Dagster | Mỗi công đoạn một asset, log riêng, bài kiểm chất lượng dữ liệu |
| Đóng gói | Docker Compose: `db`, `llm`, `embed`, `web` (+ `pipeline` khi cần); mặc định CPU, `docker-compose.gpu.yml` cho GPU NVIDIA | Một lệnh dựng đủ trên máy chủ |
| Truy cập | Tailscale `serve` (HTTPS trong mạng riêng) | Không mở gì ra internet |
| Đăng nhập | Email + mật khẩu (Argon2id, `argon2-cffi`), mã OTP qua Gmail SMTP | Theo các cheat sheet OWASP |
| Cấu hình | python-dotenv, `.env` | Bí mật không nằm trong code |

## Chạy ở đâu

- **Máy chủ (24/7): máy HP cũ** — all-in-one (không lắp được card rời), i5-6400T 4 nhân, 8 GB RAM, Windows 10 Home; giữ nguyên Windows và dữ liệu trên các ổ. Ubuntu 24.04 trong WSL2 (ổ đĩa ảo trên E:), Docker Engine trong Ubuntu chạy `docker-compose.yml` ở chế độ CPU. Tailscale cài trên Windows (không cài trong WSL2); `tailscale serve` trỏ vào `localhost:8000`. Quản trị từ xa bằng OpenSSH của Windows qua tailnet. Các bước dựng: `dung-may-chu.md`.
- **Laptop** (RTX 3060 6 GB): nơi viết code; chạy thẳng bằng `scripts/run_*.sh` trên GPU khi cần.
- **Bắt buộc tự host** — không dùng API model bên ngoài.
- Trong Docker chỉ `web` mở cổng, và chỉ trên `127.0.0.1`; các dịch vụ khác gọi nhau trong mạng của Compose. Model, `data/` và database nằm ngoài image (thư mục gắn vào / volume).

## Thư mục

- `app/config.py` — nơi duy nhất đọc biến môi trường; mọi hằng số cấu hình.
- `app/db/` — `create_app_user.sql` (một lần, tài khoản quản trị), `setup_database.py` (tạo database, chạy migration), `check_database.py` (bài tự kiểm), `migrations/` (file `.sql` đánh số, chỉ đi tiến, không sửa file đã chạy).
- `app/ingest/` — lấy văn bản và đưa vào database; chỉ ghi các bảng văn bản; không gọi model (trừ `embed_chunks.py`).
  - `download_moj_documents.py` — sitemap vbpl.vn → JSON cổng Bộ Tư pháp + file đính kèm → `data/raw/moj/`
  - `download_from_congbao.py` — nguồn dự phòng cho văn bản cổng Bộ Tư pháp không có
  - `discover_from_other_sources.py` — RSS congbao + vanban.chinhphu.vn → văn bản thuế mới
  - `check_sources.py` — kiểm sống từng nguồn, có kiểm nội dung
  - `read_attachments.py` — Tika đọc file đính kèm; sửa mã TCVN3 còn sót
  - `split_articles.py` — chữ → Điều / khoản / điểm kèm vị trí ký tự; văn bản không có Điều → mục / đoạn
  - `save_to_database.py` — bản gốc trên đĩa → database (chỉ nạp lại văn bản đổi)
  - `check_document_quality.py` — kiểm bất biến từng văn bản, cách ly, hàng đợi xem tay
  - `check_golden_cases.py` — bộ ca lỗi cố định trên văn bản thật
  - `link_consolidated_documents.py` — văn bản hợp nhất → văn bản gốc (`hop_nhat`, `sua_doi`); kiểm JSON có đúng văn bản không
  - `link_replaced_documents.py` — câu "… hết hiệu lực / thay thế / bãi bỏ / chấm dứt thu …" → `thay_the`, `bai_bo`, `cham_dut`
  - `embed_chunks.py` — vector BGE-M3 cho đoạn chưa có
  - `stage_report.py` — báo cáo của một công đoạn
- `app/pipeline/definitions.py` — nối các công đoạn thành job Dagster; không chứa logic tải hay tách.
- `app/answer/` — luồng trả lời:
  - `answer_graph.py` — đồ thị LangGraph, state, bước cuối ghi bản ghi chính thức
  - `understand_question.py` — mốc thời gian (quy tắc), loại thuế và loại câu hỏi
  - `answer_simple_questions.py` — chào hỏi, tra định nghĩa (không gọi model)
  - `split_question.py` — câu nhiều ý → 2–5 câu tìm kiếm
  - `search_articles.py` — tìm kết hợp, lọc hiệu lực, RRF
  - `add_referenced_articles.py` — kéo Điều được dẫn chiếu trong cùng văn bản và khoản tuyên bố chấm dứt khoản thu
  - `add_deadline_rule.py` — quy tắc ngày nghỉ và lịch tính sẵn
  - `write_answer.py` — model viết theo JSON schema, stream chữ
  - `check_citations.py` — guardrail a–f
  - `check_claim_support.py` — guardrail g
  - `call_local_model.py` — **chỗ duy nhất gọi model**
  - `measure_search.py` + `search_eval_questions.json` — đo tìm kiếm
  - `chat_in_terminal.py` — chat trong terminal, in state sau từng bước
- `app/web/` — FastAPI; route không gọi model hay viết SQL trực tiếp:
  - `server.py` — route, middleware đăng nhập + CSRF, header bảo mật
  - `authenticate_users.py`, `send_email_codes.py` — tài khoản, phiên, mã OTP
  - `manage_conversations.py` — hội thoại theo người, ẩn, đánh giá
  - `manage_users.py` — lệnh quản trị tài khoản trên máy chủ
  - `read_library.py`, `read_performance.py` — dữ liệu trang Tra cứu, Hiệu năng
  - `templates/`, `static/`
- `scripts/` — chạy server model, web, pipeline; `convert_nli_to_onnx.sh`; `measure_model_speed.ps1` (đo tốc độ model trên CPU máy host).
- `Dockerfile`, `docker-compose.yml`, `docker-compose.gpu.yml`, `.dockerignore`, `docker/initdb/` — đóng gói.
- `data/raw/` (không commit) — bản gốc theo nguồn: `moj/`, `congbao/`, `vanban_chinhphu/`; bản bị nguồn sửa giữ ở `moj/history/`. `data/converted/` — XHTML của Tika (tạo lại được).
- `dagster_home/` — lịch sử chạy, log (chỉ commit `dagster.yaml`).

## Lưu trữ

**PostgreSQL** (database `taxassistant`, user `taxassistant`):

- **Văn bản:** `documents` (số hiệu, loại, ngày, hiệu lực, link, `text_origin` = `native`/`ocr`/`none`, `raw_sha256`, `parser_version`, `content_matches_number`), `provisions` (Điều / khoản / điểm / mục), `chunks` (một Điều = một đoạn tìm kiếm), `chunk_positions` (vị trí khoản/điểm — dùng kiểm trích dẫn), `embeddings`, `document_relations` (`hop_nhat`, `sua_doi`, `thay_the`, `bai_bo`, `cham_dut` kèm ngày, khoản, nguyên văn), view `document_replacements`, `document_checks` / `document_reviews` / view `quarantined_documents`.
- **Hỏi đáp (bản ghi chính thức):** `questions`, `answers` (gồm `ket_luan`, `citations`, `duration_ms`), `usage_log` (token, thời gian), `model_calls` (request gửi model và chữ model trả — nguyên liệu fine-tune), `answer_feedback` (`dung` / `sai` / `chua_du` + ghi chú).
- **Tài khoản:** `users` (`is_admin`, `allow_training`, `disabled_at`), `sessions` (chỉ SHA-256 của mã phiên), `email_codes` (chỉ HMAC của mã OTP), `login_attempts`, `conversations` (chủ sở hữu, `hidden_at`).
- **Checkpoint LangGraph** (`checkpoints`, `checkpoint_blobs`, `checkpoint_writes`, `checkpoint_migrations`) — trạng thái lúc chạy, gồm bản nháp trước guardrail; không hiển thị câu trả lời từ đây.

**Đĩa** (`data/raw/`): JSON gốc, file đính kèm, file congbao. Database dựng lại được hoàn toàn từ đây. Cổng Bộ Tư pháp có sửa văn bản sau khi đăng → mỗi lần chạy tải lại văn bản còn hiệu lực, bản cũ giữ trong `history/`.

## Dữ liệu luật

- **Nguồn:** cổng JSON Bộ Tư pháp (chính), congbao.chinhphu.vn và vanban.chinhphu.vn (dự phòng, phát hiện văn bản mới). Không dùng thuvienphapluat.vn, luatvietnam.vn (điều khoản cấm thu thập tự động). Chi tiết, bẫy của từng cổng: `nguon-du-lieu.md`.
- **Ba lớp văn bản:** văn bản hợp nhất, văn bản gốc, văn bản sửa đổi.
- **Cắt theo Điều**, kèm vị trí từng khoản/điểm. Văn bản không có Điều: mỗi mục La Mã là một đoạn (phần chữ "A.", "Phần B" ghi vào số mục: `B.II`); không có thì mục số "1."; không có cả hai thì cắt theo độ dài (≤ 6.000 ký tự, cấp `doan`). Đề mục chỉ được nhận khi đúng thứ tự.
- **Văn bản chỉ có file đính kèm** → tải file, đọc bằng Tika. **Mọi chữ từ PDF là OCR**: chỉ để tìm, không trích.
- **Bốn lớp giữ dữ liệu sạch:**
  1. Định dạng file do công cụ chuẩn đọc (Tika), không tự viết bộ đọc.
  2. Kiểm bất biến chung cho từng văn bản (mã chữ, thứ tự đề mục, độ phủ, độ dài đoạn, số hiệu khớp chữ). Trượt phép kiểm nặng → **cách ly**: tìm được, không trích, vào hàng đợi xem tay. Văn bản hợp nhất trượt thứ tự đề mục chỉ bị cảnh báo.
  3. Mỗi lỗi gặp thật thành một ca trong bộ đo cố định; sửa bộ tách / bộ đọc thì chạy lại cả bộ.
  4. Markup `prov-*` của cổng làm đáp án đo bộ tách (regex hiện tốt hơn model phân loại dòng).
- **Hiệu lực trên cổng không đáng tin ở văn bản cũ:** văn bản ghi còn hiệu lực, không có ngày hết hiệu lực, ban hành trước mốc hỏi hơn 10 năm → nhãn **"cần kiểm hiệu lực"**, xếp sau.
- **Cập nhật** hằng tuần (Dagster trên laptop; cron trong WSL trên máy chủ — `dung-may-chu.md`).

## Truy cập và phân quyền

- **Mạng:** mọi server nghe `127.0.0.1`; máy khác vào qua `tailscale serve` (HTTPS). Không Funnel, không mở cổng ra internet.
- **Đăng nhập:** ai vào được tailnet thì tự đăng ký bằng email + mã OTP.
  - Mật khẩu 12–128 ký tự, Argon2id, băm lại khi thông số đổi. Không ghi mật khẩu, mã OTP, mã phiên ra log.
  - Sai 5 lần trong 15 phút với một email → khoá email đó 15 phút; email không có tài khoản vẫn chạy băm giả (thời gian như nhau).
  - Phiên: mã 256 bit, database chỉ giữ SHA-256; mới mỗi lần đăng nhập; hết hạn sau 7 ngày không dùng, tối đa 30 ngày; đăng xuất / đặt lại mật khẩu xoá phiên trên server.
  - Cookie `__Host-phien; Secure; HttpOnly; SameSite=Lax; Path=/`.
  - CSRF: `Sec-Fetch-Site` phải là `same-origin`/`none`, không có thì `Origin` phải bằng `WEB_PUBLIC_ORIGIN`; thêm mã CSRF theo phiên ở mọi form và `fetch`.
  - OTP: 6 số, 10 phút, dùng một lần, sai 5 lần huỷ; mỗi email cách nhau ≥ 60 giây, ≤ 5 mã/giờ; cả app ≤ 30 email/giờ; mọi trường hợp trả cùng một câu.
  - Header: CSP `default-src 'self'`, không script nội tuyến; `frame-ancestors 'none'`; `nosniff`; `Referrer-Policy: same-origin`.
  - Khung debug chỉ cho tài khoản `is_admin`.
- **Lịch sử theo người:** mọi câu SQL đọc / ghi hội thoại, câu trả lời, đánh giá có điều kiện chủ sở hữu. Nút xoá chỉ ẩn; xoá hẳn bằng `manage_users.py`.
- **Database:** app dùng user `taxassistant`, chỉ có quyền trên database của nó.
- **Bí mật** (`PGPASSWORD`, `AUTH_SECRET`, `SMTP_PASSWORD`, `POSTGRES_ADMIN_PASSWORD`) chỉ trong `.env`.
- **Dữ liệu của khách:** câu hỏi trả lời bằng model trên máy chủ, không ra khỏi máy; giao diện nhắc không nêu tên khách.

## Luồng trả lời

Đồ thị LangGraph cố định — không phải agent: thời gian dự đoán được, bước kiểm luôn chạy, lỗi truy được về đúng bước.

```
hiểu câu hỏi ─┬─ chào hỏi → câu mẫu ───────────────────────────────────────────┐
              ├─ khái niệm → tra định nghĩa ─(thấy)→ kiểm trích dẫn ...         │
              └─ còn lại → tách câu nhiều ý → tìm Điều → kéo Điều dẫn chiếu      │
                 → thời hạn ngày nghỉ → viết trả lời → kiểm trích dẫn (a–f)     │
                 → kiểm câu kết luận (g) → lưu ←───────────────────────────────┘
```

- **Hiểu câu hỏi:** mốc thời gian bằng quy tắc ("năm YYYY" đã qua → 31/12/YYYY; năm hiện tại → hôm nay; ngày đầy đủ → ngày đó; không có → hôm nay). Loại thuế và loại câu hỏi bằng từ khoá trước, model (T=0, JSON schema) khi từ khoá không ra. Loại thuế chỉ dùng để ưu tiên, không lọc cứng.
- **Hội thoại nhiều lượt:** mỗi cuộc là một `thread_id`; lượt sau mang các ô có cấu trúc của lượt trước, không đưa cả lịch sử vào model.
- **Tách câu nhiều ý:** câu ngắn một ý hoặc câu nối tiếp → giữ nguyên; câu dài → model tách 2–5 câu tìm kiếm, mỗi câu tìm riêng, tối đa 8 Điều. Câu tách chỉ dùng để tìm.
- **Tìm:** từ khoá + theo nghĩa, RRF, nhân trọng số thứ bậc văn bản. **Đưa model 5 Điều.** Lọc theo hiệu lực tại mốc:
  - Văn bản gốc đã có bản hợp nhất có chữ → dùng bản hợp nhất mới nhất ban hành không sau mốc.
  - Văn bản bị văn bản mới tuyên bố hết hiệu lực / thay thế / bãi bỏ, hoặc khoản thu bị chấm dứt (`cham_dut`, ví dụ khoản 7 Điều 10 NQ 198/2025/QH15 chấm dứt lệ phí môn bài từ 01/01/2026) → vẫn tìm được nhưng xếp sau mọi văn bản khác, luôn mang nhãn ghi văn bản và khoản tuyên bố.
  - Văn bản "… trong năm YYYY" mà cổng không ghi ngày hết hiệu lực → hết hiệu lực từ 01/01 năm sau.
  - Văn bản JSON chứa nhầm văn bản khác (`content_matches_number = false`) không bao giờ làm căn cứ.
- **Kéo Điều dẫn chiếu:** "khoản 2 Điều 9 Luật này" trong cùng văn bản (bằng quy tắc; bỏ dẫn chiếu sang văn bản khác và trong văn bản sửa đổi), tối đa 2 Điều. Văn bản bị chấm dứt có trong ứng viên → kéo khoản tuyên bố chấm dứt vào ngữ cảnh.
- **Thời hạn ngày nghỉ:** câu hỏi về thời hạn → thêm Điều quy tắc ngày nghỉ còn hiệu lực (hiện Điều 3 NĐ 252/2026) và lịch do code tính (thứ Bảy, Chủ nhật, lễ dương lịch cố định); kết luận nhắc ngày nghỉ mà chưa lùi ngày thì code thêm dòng lịch. Chưa tính Tết âm lịch, Giỗ Tổ, nghỉ bù.
- **Ngữ cảnh đưa model:** mỗi đoạn là một khối `<doan so="N">` gồm `<nguon>` (loại, số hiệu, Điều/khoản, nhãn hiệu lực) và `<noi_dung>` (chỉ chữ luật) — model trích từ `<noi_dung>`, không chép dòng nguồn. Điều dài chỉ đưa phần đầu Điều và các khoản khớp câu hỏi nhất (từ chung với câu hỏi; khoản có khoảng "từ A đến B" chứa con số trong câu hỏi được ưu tiên), giữ thứ tự gốc, ghi rõ đã lược. Tổng ≤ 10.000 ký tự cho câu một ý, ≤ 16.000 cho câu nhiều ý.
- **Viết:** JSON schema theo thứ tự **căn cứ trước** (số đoạn + trích nguyên văn ≤ 400 ký tự), rồi kết luận (câu nhiều ý: một câu trả lời cho mỗi ý), cuối cùng `co_can_cu` — model đọc lại căn cứ đã chép trước khi kết luận. Thông số: T=0,4, top_p 0,8, top_k 20, seed 42, không phạt lặp, giới hạn `max_tokens` (`danh-gia.md`).
- **Stream:** kết luận chạy ra từng chữ, luôn mang nhãn "Đang viết — chưa kiểm căn cứ"; bản đã kiểm thay thế khi xong. Bản chính thức là bản đã kiểm trong `answers`.
- **Quy tắc dùng LangGraph:** `answers` là bản ghi chính thức, checkpoint chỉ là trạng thái lúc chạy; `questions.thread_id` nối hai nơi; `durability="async"`; `LANGGRAPH_STRICT_MSGPACK=true`; ghim phiên bản LangGraph; xoá lịch sử phải xoá cả hai nơi; kết nối checkpointer `autocommit=True`, `row_factory=dict_row`.

## Quy tắc bất biến

Code không bao giờ được phá các quy tắc này. Thấy cần phá → dừng lại, hỏi người dùng.

1. **Không trích dẫn nào hiện ra nếu không khớp từng chữ** với một đoạn đã lưu. Không khớp thì bỏ, không "sửa cho gần đúng".
2. **Chữ OCR không bao giờ được trích** (`text_origin = 'ocr'`, gồm mọi chữ từ PDF); căn cứ từ đó chỉ hiện số hiệu + link.
3. **Luôn lưu bản gốc ra `data/raw/` trước khi xử lý**, không sửa bản gốc; bản bị nguồn sửa giữ trong `history/`.
4. **Tôn trọng nguồn dữ liệu:** mọi lần tải qua `download_and_save` với khoảng nghỉ `FETCH_DELAY_SECONDS`; tuân thủ robots.txt; không vượt CAPTCHA; ghi nguồn.
5. **Mọi câu trả lời gắn với một mốc thời gian** và chỉ dùng căn cứ có hiệu lực tại mốc (hoặc gắn nhãn).
6. **Bot không kết luận vi phạm** — trả lời dạng nếu–thì, đủ mọi trường hợp, mỗi cách xử lý có căn cứ.
7. **Mọi lời gọi model đi qua một chỗ duy nhất** và ghi `usage_log`.
8. **Bí mật không vào code, log hay git.**
9. **App dùng user `taxassistant`**, không dùng `postgres`.
10. **Không công đoạn dùng model nào được đưa vào dùng khi chưa có bài đo** trong `danh-gia.md` và kết quả mốc gốc; mỗi lần đổi prompt, model, cách tìm kiếm phải đo lại, chỉ số chính không được xấu đi.
11. **Một văn bản lỗi không làm hỏng cả công đoạn** — ghi lỗi kèm id, chạy tiếp; chỉ dừng khi nguồn có dấu hiệu sập, báo lỗi rõ.
12. **Thông tin quyết định đúng sai lấy tất định khi làm được** (quy tắc, so khớp, tra bảng). Model chỉ dùng ở chỗ quy tắc không làm được, phải đo được trên bộ có nhãn, không dùng để lọc cứng căn cứ.
13. **Không dùng đầu ra của Claude** (câu trả lời, nhãn, điểm chấm, câu hỏi sinh ra) **làm dữ liệu huấn luyện bất kỳ model nào** (Usage Policy của Anthropic: "model distillation"; Commercial Terms mục D.4). Dữ liệu huấn luyện chỉ từ mẹ, quy tắc, dữ liệu luật, model có giấy phép mở.
14. **Mọi đường dẫn cần phiên đăng nhập, trừ danh sách công khai** — chặn ở một middleware; mọi câu SQL trên dữ liệu người dùng có điều kiện chủ sở hữu; mật khẩu, mã OTP, mã phiên không lưu dạng gốc, không ghi log.
15. **Câu trả lời của model không tự thành dữ liệu huấn luyện:** chỉ tài khoản `allow_training`; chỉ câu được chấm `dung` làm đích huấn luyện; `sai` / `chua_du` chỉ làm dữ liệu đánh giá hoặc phải sửa tay trước; tập đánh giá chia theo cuộc hội thoại và cố định.

## Rủi ro đã biết

1. **Cổng JSON Bộ Tư pháp có thể tắt bất cứ lúc nào** (không có tài liệu công bố) → luôn lưu bản gốc, có nguồn dự phòng.
2. **Lịch sử sửa đổi không đầy đủ** — chỉ có trong chú thích văn bản hợp nhất, rất không đều.
3. **Luật bị sửa tới từng cụm từ** — theo dõi theo Điều/khoản chỉ là gần đúng.
4. **Mẹ có thể đọc "cách xử lý" như kết luận** dù bot trình bày nếu–thì.
5. **Bộ tách có giới hạn:** ngoặc kép không đóng trong văn bản sửa đổi làm các Điều sau nhập vào Điều đang mở; một số Điều rất dài (`nguon-du-lieu.md`).
6. **Máy chủ chạy CPU, 8 GB RAM:** model 4B mất vài phút mỗi câu và chiếm phần lớn RAM; trên CPU, câu sát ngưỡng có thể cho kết luận khác GPU (`progress-tracker.md`).
