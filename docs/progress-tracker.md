# Tiến độ

Nơi duy nhất ghi trạng thái. Cập nhật sau mỗi thay đổi đáng kể. Quá trình thay đổi chi tiết xem lịch sử git.

Cập nhật: 28/11/2026

## Hiện trạng

**Chạy được** (trên laptop; máy chủ HP đang dựng):
- **Dữ liệu:** 3.096 văn bản thuế trung ương (gồm lệ phí môn bài, trước bạ, phí và lệ phí, tiền sử dụng / thuê đất), 95.301 Điều/khoản/điểm, 18.688 đoạn tìm kiếm đủ vector, 131 văn bản hợp nhất, 84 văn bản cách ly. Quan hệ đọc từ chữ: hợp nhất 70, sửa đổi 409, thay thế 132, bãi bỏ 37, chấm dứt khoản thu 5. Pipeline Dagster tải lại hằng tuần, bộ ca lỗi 16/16 đạt.
- **Trả lời:** đồ thị LangGraph đầy đủ (hiểu câu hỏi, tách câu nhiều ý, tìm kết hợp, kéo Điều dẫn chiếu, thời hạn ngày nghỉ, viết có stream, guardrail a–g, lưu). Tìm kiếm 22 câu: kết hợp recall@5 0,909, MRR@10 0,683.
- **Web:** Hỏi đáp + Tra cứu + Hiệu năng; đăng nhập email + OTP; lịch sử theo người; chấm Đúng / Sai / Chưa đủ + ghi chú; giao diện sáng / tối, dùng được trên điện thoại. Mẹ dùng qua Tailscale.
- **Đóng gói:** Docker Compose chạy thử được trên laptop ở chế độ CPU (restore database, web, vector khớp). Hướng dẫn dựng máy chủ: `dung-may-chu.md`.

**Giới hạn đã biết:**
- Trên CPU, câu sát ngưỡng ra "không có căn cứ" trong khi GPU trả lời đúng: schema bắt model kết luận `co_can_cu` **trước khi** trích dẫn, sai số tính toán CPU/GPU đảo kết quả. Cho trích dẫn đứng trước thì cả CPU và GPU cùng đúng (thử trên 3 server).
- Model 4B trên CPU 4 luồng: 2–8 phút một câu, chiếm 4,5 GB RAM — vượt mức mẹ chấp nhận (1–2 phút) và sát RAM của máy chủ (`danh-gia.md`, Số đo).
- Tìm kiếm phụ thuộc cách hỏi: "Ngày 2-11 là hạn cuối …" đúng, "Ngày 2/11/2026 có phải hạn cuối …" không tìm ra Điều 21 NĐ 252/2026 → kết luận sai. Câu của mẹ thường có Điều đúng ở hạng 4–5.
- Model viết thêm ý không có trích dẫn (câu chậm 75 ngày: khung "quá 90 ngày 15–25 triệu") — guardrail c gắn cờ số, câu vẫn hiện.
- `model_calls.request` là `jsonb` → Postgres sắp lại thứ tự khoá; schema lưu lại khác thứ tự đã gửi, nên bản lưu không phải đúng từng byte model đã nhận.
- Lịch ngày nghỉ chưa có Tết âm lịch, Giỗ Tổ, nghỉ bù.

## Đang làm

- **Dựng máy chủ HP** theo `dung-may-chu.md` (người dùng + Claude Code trên máy đó). Bước chưa ai thử trên Windows 10: cài Ubuntu vào E:, systemd, tự chạy khi bật máy, `tailscale serve` qua WSL.
- **Giảm thời gian trả lời trên CPU, giữ Qwen3.5-4B:** đo trên laptop, 4 luồng CPU, gửi lại 3 request viết thật.
  - `ngram-simple`: câu chép nguyên văn nhiều viết nhanh hơn 29%, câu khác chậm hơn 8–11%, thêm ~0,5 GB RAM → không phải lợi ích chắc chắn.
  - `draft-mtp`: file GGUF của unsloth không có lớp MTP; đã xuất lớp MTP từ trọng số gốc (`convert_hf_to_gguf.py --mtp`, 804 MB) — đang đo, cùng bản Q4_0.
  - Đo chính trên máy HP bằng `scripts/measure_model_speed.ps1`.
- **Model thay thế để so:** LFM3-1.7B (Liquid AI) — có tiếng Việt trong 16 ngôn ngữ chính thức, kiến trúc lai (tích chập + attention), 256K ngữ cảnh, GGUF chính chủ, cần llama.cpp ≥ b11960; giấy phép LFM Open License v1.0 (miễn phí dưới 10 triệu USD doanh thu/năm). Model card: IFEval 96,7 (Qwen3.5-4B 92,5), nhưng kiến thức và GPQA thấp hơn, khuyên dùng kèm truy xuất — hợp kiểu RAG. Chưa đo trên câu hỏi tiếng Việt của dự án.

## Đề xuất chờ duyệt

1. **Trích dẫn trước, kết luận sau:** đổi thứ tự schema thành `can_cu` → `ket_luan` → `co_can_cu` (và schema nhiều ý). Đổi mọi câu trả lời và cách stream (kết luận hiện sau trích dẫn) → đo trên bộ đo cả GPU và CPU trước khi đổi.
2. **Lưu request đúng từng byte:** migration đổi `model_calls.request` sang `json` hoặc thêm cột chữ gốc.
3. **Rút gọn ngữ cảnh:** Điều dài chỉ đưa khoản khớp câu hỏi thay vì cả Điều — đòn bẩy lớn nhất cho thời gian trên CPU.
4. **Guardrail trên máy chủ 8 GB:**
   - NLI giữ nguyên model mDeBERTa, **cắt bớt từ vựng** (post-training vocabulary trimming [Ushio, EMNLP 2023]) chỉ giữ token có trong kho luật + câu hỏi → ước tính RAM 2,0 → 0,6–0,8 GB, điểm phải trùng tuyệt đối với bản hiện tại trên 51 cặp; dự phòng: `multilingual-MiniLMv2-L12-mnli-xnli` (XNLI tiếng Việt 0,762 so với 0,793).
   - Gom guardrail thành chuỗi validator chung, cấu hình bật/tắt, hành động khi không đạt, ghi log.
   - Kiểm đầu vào an toàn / prompt injection bằng Qwen3Guard-Gen-0.6B (Apache-2.0, chưa có số đo tiếng Việt — phải tự đo, ưu tiên không chặn nhầm câu của mẹ).
   - Thêm luật kiểm khoảng và điều kiện (câu hỏi có "75 ngày" → khung được chọn phải chứa 75).
5. **Từ khoá đã ra loại thuế thì không nhận nhãn `ngoai_pham_vi`** từ model.
6. **Sửa từ demo:** bộ tách cắt vùng chú thích `____ … ↩`; không đưa chữ văn bản cách ly cho model; không có căn cứ đạt thì không hiện kết luận; gộp thẻ căn cứ theo văn bản.
7. **Áp dụng thứ bậc văn bản vào bot** — 5 đề xuất cuối `thu-bac-van-ban.md`.

## Tiếp theo

1. Dựng xong máy chủ, đo 4B trên máy thật, chọn cấu hình (sau các đề xuất 1, 3, 4).
2. Thêm câu "Ngày 2/11/2026 …" vào bộ đo rồi sửa tìm kiếm cho câu của mẹ (chuẩn hoá cách gọi quen như "thuế môn bài" → "lệ phí môn bài"; tìm theo khoản cho Điều dài).
3. Mẹ dùng thật, gom câu hỏi thật có nhãn → thay bộ đo tạm; nút báo sai cho văn bản; lọc theo loại thuế.
4. Xem tay hàng đợi cách ly.
5. Nạp văn bản từ nguồn khác (`data/raw/vanban_chinhphu/`, `data/raw/congbao/new/`) — ưu tiên VBHN 162/2026 Luật Quản lý thuế.
6. **Công văn:** danh sách công văn trung ương → tải → PDF scan thì OCR (chỉ để tìm). Xong khi tìm được công văn và chữ OCR không lọt vào trích dẫn.
7. **Đánh giá vi phạm và so sánh theo thời gian:** câu xử phạt ra đủ mọi trường hợp nếu–thì, mỗi cách xử lý và thời hạn có căn cứ.
8. **Cảnh báo khi cập nhật lỗi** (cổng sập, văn bản mới không tải được).
9. **Bộ đo câu trả lời** chạy định kỳ (RAGAS / citation / nhãn của mẹ — `danh-gia.md`).
10. **Fine-tune** (chỉ khi bộ đo chỉ ra điểm yếu cụ thể; không dùng đầu ra của Claude): SFT nhỏ trên câu được chấm đúng / câu mẹ sửa; RLVR (GRPO) với phần thưởng là các guardrail tất định; KTO / DPO từ nút đúng/sai; công văn trả lời doanh nghiệp làm bộ hỏi–đáp có căn cứ.

## Câu hỏi còn mở

- Ngưỡng các bài kiểm pipeline (lỗi tải ≤ 5%, nạp ≤ 1%, sitemap ≥ 90%) là tạm.
- OCR cho PDF ảnh scan: Tika + Tesseract, hay `pdftoppm` (poppler); PyMuPDF là AGPL.
- `ragas` dùng giám khảo không phải OpenAI được không — đọc mã nguồn trước khi viết code đo.
- Mẹ có hay tư vấn chuyển nhượng nhà đất không — nếu có thì cần bảng giá đất, lệ phí trước bạ TP.HCM (văn bản địa phương).
- 03/VBHN-VPQH (bản hợp nhất Luật Thuế TNCN cũ) chưa mang nhãn hết hiệu lực — văn bản gốc không có trong kho, bản hợp nhất chưa nối được.
- Nối bản hợp nhất nhầm văn bản gốc: 14/VBHN-BTC → NĐ 126/2020, 15/VBHN-BTC → NĐ 83/2013 (lấy số hiệu đầu tiên trong tiêu đề "Hướng dẫn … Nghị định số …").
- Văn bản hướng dẫn hết hiệu lực theo văn bản gốc (Luật 64/2025) — chưa suy.
- 313 "Công văn" bị xếp `doc_group = 'UNKNOWN'` (cổng không trả `docGroup`) → không được gắn nhãn công văn.
- Nhãn mục sai ở văn bản đánh số La Mã hai cấp / đánh trùng số (35 văn bản) — sửa bằng quy tắc hay chấp nhận.
- 456 đoạn dài hơn 8.000 ký tự (dài nhất 473.833 ký tự, 39/2018/TT-BTC).
- Guardrail g: cần tập kiểm định có nhãn "câu được căn cứ ủng hộ không"; nếu điểm vẫn chồng: model NLI lớn hơn hoặc fine-tune trên cặp (khoản, câu).
- Bật chế độ suy luận (`-rea on`) có sửa được lỗi "áp nhầm khoản" không, chậm thêm bao nhiêu.
- Hàm dọn checkpoint cũ của `PostgresSaver` — chưa kiểm tên hàm.
- Link dự phòng cho mỗi văn bản (`fallback_urls`) — khi viết bộ đọc congbao / Cổng Chính phủ thành nguồn link.
- gdt.gov.vn chặn script; công văn Bộ Tài chính trên vanban.chinhphu.vn — độ phủ chưa đo.
- Giấy phép BamiBERT có thêm "Qualcomm responsible AI license" — đọc trước khi thử làm classifier.
- `ruff` cấu hình 100 ký tự nhưng code viết tới 120 và `ruff` chưa cài.
- Mô hình kinh doanh khi mở rộng.

## Quyết định

Mỗi dòng một quyết định đang có hiệu lực. Nội dung đầy đủ ở `project-overview.md`, `architecture.md`, `danh-gia.md`.

| Quyết định | Ngày |
|---|---|
| PostgreSQL + pgvector; cắt theo Điều kèm vị trí khoản/điểm; đồ thị cố định, không agent | 09/2026 |
| Chỉ văn bản trung ương; văn bản không có Điều cắt theo đề mục; chữ từ PDF là OCR | 02/10/2026 |
| Tên thống nhất `taxassistant` (package, database, user riêng) | 02/10/2026 |
| Công văn cũ phải tìm được | 12/10/2026 |
| Mọi công đoạn dùng model có guardrail và bài đo trước khi dùng | 13/10/2026 |
| Pipeline Dagster; giữ bản cũ khi nguồn sửa; một văn bản lỗi không hỏng công đoạn | 15/10/2026 |
| Mốc thời gian bằng quy tắc; thông tin quyết định đúng sai lấy tất định khi làm được | 18/10/2026 |
| Tự host (llama.cpp `llama-server`, Qwen3.5-4B); không dùng đầu ra của Claude làm dữ liệu huấn luyện | 21/10/2026 |
| LangGraph + checkpointer Postgres; hội thoại nhiều lượt mang ô có cấu trúc | 21/10/2026 |
| Ba tập dữ liệu tách rời; thông số lấy mẫu T=0,4 / top_p 0,8 / top_k 20 / seed cố định | 22/10/2026 |
| Bốn lớp giữ dữ liệu sạch; Apache Tika; nhãn "cần kiểm hiệu lực"; web Hỏi + Tra cứu bằng FastAPI | 22/10/2026 |
| BGE-M3 trên `llama-server` thứ hai, tìm kết hợp RRF; reranker chỉ khi recall@20 > recall@5 | 23/10/2026 |
| Văn bản bị thay / bãi bỏ / chấm dứt khoản thu: vẫn tìm được, xếp sau, luôn mang nhãn | 23/10/2026 |
| Mở rộng sang lệ phí môn bài, trước bạ, phí và lệ phí, tiền sử dụng / thuê đất | 23/10/2026 |
| Đăng nhập email + OTP, Tailscale `serve`, lịch sử theo người, dữ liệu fine-tune chỉ từ câu được chấm đúng | 23/10/2026 |
| Guardrail g chạy bằng ONNX Runtime float32 | 23/10/2026 |
| Docker Compose, mặc định CPU | 17/11/2026 |
| Máy chủ là máy HP cũ (Windows 10 + WSL2 trên E:), giữ nguyên dữ liệu; bắt buộc tự host; mẹ chờ tối đa 1–2 phút; giữ Qwen3.5-4B nếu đạt | 28/11/2026 |

## Ghi chú cho phiên sau

- **Laptop:** Postgres lưu ở `D:\Posgres Data`; model ở `D:\models` (`HF_HOME` = `D:\models\hf-cache`); Java + Tika ở `D:\tools`; môi trường chuyển đổi model `D:\tools\convert-venv` + mã nguồn llama.cpp b11796 ở `D:\tools\llama.cpp-src`. Ổ C còn ít chỗ — đừng tải gì lớn vào C.
- **pgvector trên laptop tự build:** tải mã nguồn bản phát hành → `vcvars64.bat` (Visual Studio Build Tools) → `set PGROOT=C:\Program Files\PostgreSQL\18` → `nmake /F Makefile.win` → chép `vector.dll`, `vector.control`, `sql\vector--*.sql` vào `lib\` và `share\extension\` của PostgreSQL (cần admin). Nâng PostgreSQL lên bản chính mới thì phải build lại. Trên máy chủ dùng image Docker có sẵn pgvector.
- File model đã có trên laptop: Qwen3.5-4B `Q4_K_M`, `Q4_0`; Qwen3.5-2B `Q4_K_M`; lớp MTP của 4B (`D:\models\qwen3.5-4b-mtp`); trọng số gốc Qwen3.5-4B (`D:\models\hf-src`, 9,3 GB — xoá được khi không cần xuất lại).
- Người dùng tự commit; nhắc dùng `git add -A` để git nhận file đổi tên / xoá.
