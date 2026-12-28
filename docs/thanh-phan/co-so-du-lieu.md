# Cơ sở dữ liệu (`app/db/`)

PostgreSQL 18 + `pgvector` + `unaccent`. psycopg 3, SQL viết tay, giá trị luôn truyền bằng tham số. Một database `taxassistant`, app dùng user `taxassistant` chỉ có quyền trên database của nó (quy tắc bất biến số 9).

## Các file

| File | Việc |
|---|---|
| `create_app_user.sql` | Chạy một lần bằng tài khoản quản trị Postgres: tạo user `taxassistant`, extension |
| `setup_database.py` | Tạo database nếu chưa có, chạy các migration chưa chạy |
| `migrations/NNN_<việc>.sql` | Schema, chỉ đi tiến — không sửa file đã chạy; muốn đổi thì thêm file mới |
| `check_database.py` | Bài tự kiểm: mỗi ràng buộc có một dòng chứng minh nó chặn dữ liệu sai |

Trong Docker, `docker/initdb/` tạo user và extension khi volume database còn mới.

## Bảng

**Văn bản** (chỉ `app/ingest/` ghi):

| Bảng | Giữ gì |
|---|---|
| `documents` | Số hiệu, loại, nhóm, cơ quan, ngày ban hành, hiệu lực (từ / đến, mã trạng thái), link nguồn, `text_origin` (`native` / `ocr` / `none`), `raw_sha256`, `parser_version`, `content_matches_number` |
| `provisions` | Điều / khoản / điểm / mục / đoạn, số, tên, cha, thứ tự |
| `chunks` | Một Điều = một đoạn tìm kiếm: chữ, cột full-text đã bỏ dấu |
| `chunk_positions` | Vị trí ký tự của Điều / khoản / điểm trong đoạn — trích dẫn, nhãn vị trí, khối có mã, địa chỉ trên trang văn bản |
| `embeddings` | Vector BGE-M3 theo tên + phiên bản model |
| `document_relations` | `hop_nhat`, `sua_doi`, `thay_the`, `bai_bo`, `cham_dut` kèm ngày, khoản tuyên bố, nguyên văn |
| `amendments` | Sửa đổi ghi trong chú thích của văn bản hợp nhất: phần chữ nào của Điều, từ ngày nào, theo văn bản nào |
| view `document_replacements` | Văn bản bị tuyên bố hết hiệu lực / chấm dứt tại một ngày |
| `document_checks`, `document_reviews`, view `quarantined_documents` | Kết quả kiểm chất lượng từng văn bản, xem tay, danh sách cách ly |

**Lịch nghỉ** (chỉ migration ghi):

| Bảng | Giữ gì |
|---|---|
| `public_holidays` | Ngày khác lịch thường của từng năm: ngày trong tuần được nghỉ (Tết Âm lịch, Giỗ Tổ, nghỉ bù, ngày hoán đổi) hoặc ngày cuối tuần đi làm bù; tên, văn bản công bố. Ngày lễ dương lịch cố định nằm trong code (`compute_facts.py`). Mỗi năm, khi Bộ Nội vụ ra thông báo lịch nghỉ (thường tháng 10–12), thêm một migration cho năm sau |

**Hỏi đáp** — bản ghi chính thức, chỉ bước cuối của luồng trả lời ghi:

| Bảng | Giữ gì |
|---|---|
| `questions` | Câu hỏi, loại, loại thuế, mốc, `thread_id`, khung câu hỏi (`khung`, JSON: câu tìm, các ý, ý định… — lượt sau đọc để hỏi nối tiếp) |
| `answers` | Bản chữ đã kiểm, kết luận (`ket_luan`), căn cứ (`citations`, JSON), có căn cứ không, thời gian (`duration_ms`) |
| `usage_log` | Token, thời gian từng lời gọi model |
| `model_calls` | Đúng request gửi model và chữ model trả — dữ liệu đánh giá / fine-tune (quy tắc bất biến số 15) |
| `answer_feedback` | `dung` / `sai` / `chua_du` + ghi chú |

**Tài khoản:** `users` (`is_admin`, `allow_training`, `approved_at` — trống là đang chờ duyệt, `disabled_at`), `sessions` (chỉ SHA-256 của mã phiên), `email_codes` (chỉ HMAC của mã OTP), `login_attempts`, `conversations` (chủ sở hữu, `hidden_at`).

**Bảng checkpoint cũ** (`checkpoints`, `checkpoint_blobs`, `checkpoint_writes`, `checkpoint_migrations` — của thư viện LangGraph, luồng trả lời không còn dùng): không đọc, không ghi; còn trên máy chủ cho tới migration xoá. Xoá hẳn một cuộc hội thoại (`manage_users --xoa-hoi-thoai`) vẫn xoá cả dòng trong các bảng này nếu còn.

## Quy tắc

- Ràng buộc đặt ở database (`CHECK`, `NOT NULL`, khoá ngoại) thay vì kiểm trong Python.
- Một văn bản = một transaction: lỗi giữa chừng không để lại văn bản nửa vời.
- Mọi câu SQL trên dữ liệu người dùng có điều kiện chủ sở hữu.
- Nạp lại một văn bản đã đổi hiện xoá rồi thêm lại → mã văn bản, mã đoạn đổi. Link căn cứ không dựa vào hai mã này (`luong-tra-loi.md`, Hiện ra).
- `data/raw/` là nguồn gốc: database dựng lại được hoàn toàn từ đó (`du-lieu-luat.md`).
