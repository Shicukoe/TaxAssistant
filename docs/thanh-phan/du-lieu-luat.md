# Dữ liệu luật (`app/ingest/`)

Lấy văn bản luật thuế về, giữ bản gốc, tách thành Điều / khoản / điểm kèm vị trí, kiểm chất lượng, nạp database. Điều phối, lịch chạy, cách xem lỗi: `../pipeline-du-lieu.md`. Bẫy của từng nguồn: `../nguon-du-lieu.md`. Thứ bậc, hiệu lực văn bản: `../thu-bac-van-ban.md`.

## Ranh giới

- Chỉ ghi các bảng văn bản (`co-so-du-lieu.md`); không đọc, không ghi dữ liệu người dùng.
- Không gọi model, trừ `embed_chunks.py` (vector BGE-M3).
- Mỗi công đoạn là một hàm trả `StageReport` (`stage_report.py`); `main()` của file và Dagster gọi đúng hàm đó — chạy riêng được: `python -m app.ingest.<file>`.

## Nguồn

| Nguồn | Vai trò |
|---|---|
| Cổng JSON Bộ Tư pháp (sitemap vbpl.vn + API văn bản) | Nguồn chính: danh sách, chữ, hiệu lực, file đính kèm |
| congbao.chinhphu.vn | Dự phòng cho văn bản cổng chính không có; RSS phát hiện văn bản mới |
| vanban.chinhphu.vn | Phát hiện văn bản mới (docid tăng dần) |

Không dùng thuvienphapluat.vn, luatvietnam.vn (điều khoản cấm thu thập tự động).

## Các file

| File | Việc |
|---|---|
| `check_sources.py` | Kiểm sống từng nguồn, có kiểm **nội dung** mong đợi (không chỉ mã 200); bảng nguồn |
| `download_moj_documents.py` | Sitemap → danh sách; tải JSON + file đính kèm → `data/raw/moj/`. Mọi lần tải đi qua `download_and_save` (nhịp `FETCH_DELAY_SECONDS`, User-Agent, thử lại lỗi tạm) |
| `download_from_congbao.py` | Tìm bù trên congbao văn bản cổng chính không có chữ |
| `discover_from_other_sources.py` | RSS congbao + docid mới của vanban.chinhphu.vn → văn bản thuế mới |
| `read_attachments.py` | Apache Tika đọc `.doc`, RTF, PDF → XHTML → dòng chữ; sửa mã TCVN3 còn sót. Chữ từ PDF là OCR |
| `split_articles.py` | Chữ → Điều / khoản / điểm kèm vị trí ký tự; văn bản không có Điều → mục / đoạn |
| `save_to_database.py` | Bản gốc trên đĩa → database; chỉ nạp lại văn bản đổi (dấu vân tay bản gốc + phiên bản bộ tách) |
| `check_document_quality.py` | Kiểm bất biến từng văn bản; cách ly; hàng đợi xem tay |
| `check_golden_cases.py` | Bộ ca lỗi cố định trên văn bản thật |
| `link_consolidated_documents.py` | Văn bản hợp nhất → văn bản gốc (`hop_nhat`, `sua_doi`); kiểm JSON có đúng văn bản không |
| `link_replaced_documents.py` | Câu "… hết hiệu lực / thay thế / bãi bỏ / chấm dứt thu …" → quan hệ `thay_the`, `bai_bo`, `cham_dut` kèm ngày, khoản tuyên bố, nguyên văn |
| `embed_chunks.py` | Vector BGE-M3 cho đoạn chưa có; mỗi đoạn gắn ngữ cảnh (loại, số hiệu, tên văn bản, tên Điều) trước khi tính |
| `stage_report.py` | Báo cáo của một công đoạn: đếm kết quả, danh sách lỗi kèm id |

## Mô hình văn bản

- **Ba lớp văn bản:** văn bản hợp nhất, văn bản gốc, văn bản sửa đổi.
- **Cắt theo Điều** — một Điều là một đoạn tìm kiếm — kèm vị trí ký tự của từng khoản / điểm (`chunk_positions`): trích dẫn, nhãn vị trí ("điểm a khoản 4 Điều 13"), khối có mã của luồng trả lời và địa chỉ trên trang văn bản đều dựa vào đây.
- Văn bản không có Điều: mỗi mục La Mã là một đoạn (phần chữ "A.", "Phần B" ghi vào số mục: `B.II`); không có thì mục số "1."; không có cả hai thì cắt theo độ dài (≤ 6.000 ký tự, cấp `doan`). Đề mục chỉ được nhận khi đúng thứ tự.
- **Mọi chữ từ PDF là OCR:** chỉ để tìm, không bao giờ trích (quy tắc bất biến số 2).
- **Hiệu lực trên nguồn không đáng tin ở văn bản cũ** → nhãn "cần kiểm hiệu lực" (`load_articles.NEEDS_VALIDITY_CHECK_SQL`).

## Bốn lớp giữ dữ liệu sạch

1. Định dạng file do công cụ chuẩn đọc (Tika), không tự viết bộ đọc.
2. Kiểm bất biến chung cho từng văn bản (mã chữ, thứ tự đề mục, độ phủ, độ dài đoạn, số hiệu khớp chữ). Trượt phép kiểm nặng → **cách ly**: tìm được, không trích, vào hàng đợi xem tay. Văn bản hợp nhất trượt thứ tự đề mục chỉ bị cảnh báo.
3. Mỗi lỗi gặp thật thành một ca trong bộ đo cố định; sửa bộ tách / bộ đọc thì chạy lại cả bộ.
4. Markup `prov-*` của cổng làm đáp án đo bộ tách.

## Chống lỗi

- **Bản gốc trước, xử lý sau:** mọi thứ tải về lưu ở `data/raw/` trước khi xử lý, không sửa bản gốc; văn bản còn hiệu lực tải lại mỗi lần chạy, bản cũ bị nguồn sửa giữ ở `history/`. Database dựng lại được hoàn toàn từ `data/raw/`.
- **Ghi file nguyên tử** (`.tmp` rồi đổi tên); chạy lại được bất cứ lúc nào.
- **Một văn bản lỗi không làm hỏng công đoạn:** ghi id + lý do vào `StageReport`, chạy tiếp; lỗi liên tiếp `MAX_CONSECUTIVE_FAILURES` lần → `SourceUnavailableError`.
- **Lỗi mạng tạm thời tự thử lại** (lỗi mạng, 429, 5xx); 404 ghi vào `missing.txt` của nguồn, không thử lại. Log lỗi mạng mở đầu bằng `[tên nguồn]`.
- **Dữ liệu từ ngoài là không tin được:** ID văn bản khớp mẫu, tên file đính kèm không chứa ký tự đường dẫn, link chỉ http/https của tên miền đã biết.
