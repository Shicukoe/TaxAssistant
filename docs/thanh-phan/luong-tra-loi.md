# Luồng trả lời (`app/answer/`)

Nhận một câu hỏi tiếng Việt, trả một câu trả lời có căn cứ trích nguyên văn, gắn với một mốc thời gian. Tổng quan và quy tắc bất biến: `../architecture.md`. Guardrail và bài đo: `../danh-gia.md`.

## Nguyên tắc

1. **Luồng cố định, không phải agent:** các tầng nối tiếp trong một hàm async (`answer_question.py`) — thời gian dự đoán được, bước kiểm luôn chạy, lỗi truy được về đúng tầng.
2. **Mỗi tầng một hợp đồng:** hàm nhận tham số rõ ràng và trả một dataclass; không có state chung. Prompt của tầng nằm trong module của tầng đó. Sửa một tầng không đụng tầng khác, và mỗi tầng đo được riêng (`../danh-gia.md`).
3. **Model hiểu và chọn; code tính và chép; guardrail quyết định.** Model chọn khối luật làm căn cứ và viết câu trả lời. So khoảng, tính ngày, chép chữ luật, chọn cách xử lý khi kiểm không đạt là việc của code.
4. **Mỗi việc một chỗ:** đọc biểu thức trong chữ ở `read_legal_expressions.py`; đọc chữ luật từ database ở `load_articles.py`; gọi model ở `call_model.py`; dựng câu trả lời để hiện ở `present_answer.py`.
5. **Sửa bằng quy tắc chung**, đúng với mọi văn bản (cấu trúc luật, giá trị, đơn vị) — không viết quy tắc chỉ khớp một câu hỏi.

## Sơ đồ

```
câu hỏi + lượt trước (questions.khung)
  │
  ▼
understand_question ──┬─ chào / nói về app / ngoài thuế ─► câu mẫu ───────────────────┐
(frame_question)      ├─ khái niệm ─► look_up_definition ─(thấy)─► check_citations ───┤
                      │                      └─(không thấy)─► search_articles         │
                      └─ còn lại (1–5 câu tìm) ─────► search_articles                 │
                                                        │                             │
                          use_text_in_force ◄───────────┘                             │
                                    │                                                 │
                          add_referenced_articles                                     │
                                    │                                                 │
                          add_deadline_rule (compute_facts)                           │
                                    │                                                 │
                          pack_context ─► write_answer ─► check_citations             │
                                                               │                      │
                                                               └────► save_answer ◄───┘
```

## Các bước

| Bước | File | Nhận | Trả | Gọi model |
|---|---|---|---|---|
| `understand_question` | `frame_question.py` | câu hỏi, lượt trước (`PreviousTurn`: câu tìm, mốc) | `QuestionFrame`: mốc (+ nguồn), loại thuế (từ khoá), loại tin nhắn, thuật ngữ khái niệm, câu tìm viết lại, 1–5 câu tìm (câu nhiều ý), cách viết khác của câu một ý, hỏi tiếp hay không, ý định; ghi lại các ý model tách, tiền đề, dữ kiện thiếu | Một lời gọi phân tích (T=0, JSON schema) — trừ câu chào, câu khái niệm nhận bằng quy tắc |
| câu mẫu | `answer_simple_questions.py` | loại tin nhắn | câu mẫu theo loại (chào, nói về app, ngoài thuế) | Không |
| `look_up_definition` | `answer_simple_questions.py` | thuật ngữ, mốc | Điều định nghĩa + bản nháp = câu định nghĩa nguyên văn; không thấy → tìm thường | Không |
| `search_articles` | `search_articles.py`, `find_named_documents.py` | các câu tìm, cách viết khác, mốc, câu gốc (đọc số hiệu văn bản) | `SearchResult`: ≤ 5 Điều (câu nhiều ý ≤ 8), hiệu lực của văn bản được gọi tên, chỗ tuyên bố hết hiệu lực / chấm dứt khoản thu, cảnh báo tìm theo nghĩa, các ý phải trả lời (đã gộp ý cùng một quy định) | Embedding |
| `use_text_in_force` | `use_text_in_force.py` | Điều, mốc | các Điều với chữ đang áp dụng tại mốc: đổi sang bản cũ, hoặc đánh dấu phần chưa tới ngày áp dụng; dòng "Từ … thay đổi" cho người đọc | Không |
| `add_referenced_articles` | `add_referenced_articles.py` | Điều, chỗ chấm dứt, mốc | thêm ≤ 2 Điều được dẫn chiếu trong cùng văn bản, khoản chấm dứt khoản thu | Không |
| `add_deadline_rule` | `compute_facts.py` | câu hỏi, Điều, mốc | thêm Điều quy tắc ngày nghỉ, Điều thời hạn nộp hồ sơ khai thuế; hạn của kỳ và lịch đã tính | Không |
| `pack_context` | `pack_context.py` | khung, Điều, lịch | `ContextPackage`: ngữ cảnh `<doan>`, bảng mã khối, dữ kiện khoảng, lời dặn thêm — đúng thứ model viết sẽ đọc | Không |
| `write_answer` | `write_answer.py` | gói ngữ cảnh | `Draft`: bản nháp JSON, lời gọi model | Có |
| `check_citations` | `check_answer.py` | bản nháp, gói ngữ cảnh | `CheckedAnswer`: căn cứ đã kiểm, con số chưa có căn cứ, có căn cứ hay không, kết quả guardrail | Không |
| `save_answer` | `answer_question.py` | kết quả mọi tầng | `questions` (kèm `khung`), `answers`, `usage_log`, `model_calls` | Không |

Hàm điều phối `answer_question` nối các tầng và trả `AnsweredQuestion` (kết quả mọi tầng, bản chữ, id đã lưu); `answer_in_conversation` đọc lượt trước của cuộc hội thoại, trả lời, lưu. Mỗi tầng chỉ nhận đúng thứ nó cần. Kết quả tầng không chứa chữ luật (chỉ id và thông tin Điều; tầng nào cần chữ thì đọc lại bằng `load_articles`), trừ gói ngữ cảnh — đúng chữ đưa model. Sau mỗi bước, hàm gọi lại `on_step(tên bước, kết quả)` báo tiến độ (web hiện tên bước; khung debug của quản trị hiện vài ô của kết quả); chữ đang viết đi qua `on_text`. Lỗi kết nối (Postgres, embedding, model trên máy) thử lại tối đa 3 lần; mỗi bước có giới hạn thời gian (`run_step`).

## Hiểu câu hỏi

- **Mốc thời gian** (quy tắc): ngày đủ năm → ngày đó; tháng, quý, năm ("tháng 7/2025", "quý I năm 2025", "năm 2025") → ngày cuối của kỳ đó, kỳ đang chứa hôm nay → hôm nay; "hiện nay" hoặc không nhắc → hôm nay. Nhiều mốc → mốc viết sau cùng ("quý 3, 4/2025" → hết quý 4). "Trước ngày 1/7/2025" → ngày 30/6/2025; "6 tháng đầu năm 2025" → 30/6/2025. Bốn chữ số trong số hiệu văn bản ("Thông tư 80/2021/TT-BTC", "nghị định 123/2020"), ngày ban hành viết kèm số hiệu ("… ngày 19/10/2020") và số lượng ("2000 triệu", "2000 m2") không phải mốc.
- **Phân tích** (một lời gọi, không stream, JSON schema, không persona): model đọc câu tìm kiếm của lượt trước (nếu có) và tin nhắn, trả theo thứ tự:
  - `loai`: `thue` (hỏi về thuế, phí, lệ phí, hoá đơn, kê khai, xử phạt, đất đai, hải quan); `chao` (chào, cảm ơn); `ung_dung` (nói về chính trợ lý: chậm, lỗi, khen chê, cách dùng); `khac` (không liên quan thuế).
  - `hoi_tiep`: tin nhắn có hỏi tiếp câu trước không. Chỉ tính khi có lượt trước; hỏi tiếp mới mang mốc của lượt trước sang.
  - `cau_tim`: câu hỏi viết lại đầy đủ — viết đủ chữ viết tắt ("bn" → "bao nhiêu"), ghép ý của câu trước khi hỏi tiếp, dùng thuật ngữ luật, không thêm dữ kiện. Dùng để tìm Điều (câu một ý), để nhận ý định, làm "câu trước" của lượt sau; model viết vẫn đọc câu gốc.
  - `cac_y` (≤ 5): mỗi việc cần tra ở một mảng quy định khác nhau một phần tử — `cau_tim` (câu tìm ngắn, mở đầu bằng cách luật gọi điều cần tìm rồi tới đối tượng, con số: "Thu nhập được miễn thuế thu nhập doanh nghiệp đối với doanh nghiệp có tổng doanh thu năm 950 triệu đồng" — tên Điều luật viết như vậy; viết "phải nộp … hay được miễn" thì Điều đúng rơi từ hạng 1 xuống ngoài 5), `y_dinh`, `doi_tuong`, `sac_thue`. Từ hai ý trở lên thì mỗi ý tìm riêng và tầng viết trả lời từng ý. Câu hỏi phân tích ("khoản chi nào được trừ, khoản nào bị loại, rủi ro truy thu, xử phạt") cần 5–6 mảng luật; tìm một lần với cả câu chỉ ra vài Điều của một hai mảng.
  - `tien_de`: điều tin nhắn coi là đúng mà cần kiểm theo luật hiện hành; `thieu`: dữ kiện cần mà tin nhắn chưa nêu. Hiện chỉ ghi lại trong khung.
  - Câu chào rõ ràng ("alo", "xin chào") và câu khái niệm ("thuế là gì", "thuế môn bài là gì vậy") nhận bằng quy tắc, không gọi model.
- **Guardrail của tầng phân tích** (code, trên đầu ra model): nhãn ngoài danh sách → schema từ chối; con số trong câu tìm (cả câu và từng ý) phải có trong tin nhắn hoặc câu trước — có số lạ thì bỏ câu viết lại đó (cả câu → tìm bằng câu gốc; một ý → bỏ ý đó); ý rỗng, trùng → bỏ; quá 5 ý → giữ 5; lời gọi lỗi → khung mặc định: câu hỏi thuế, một ý là câu gốc (guardrail h).
- **Loại thuế** (từ khoá): chỉ để ghi lại và hiện ngữ cảnh, không lọc tìm kiếm. `sac_thue` của model cũng chỉ ghi lại.
- **Hỏi nối tiếp:** mỗi cuộc hội thoại là một `thread_id`; câu tìm kiếm của lượt trước (đọc từ `questions.khung` của câu hỏi trước trong cùng cuộc hội thoại) đi vào lời gọi phân tích, model quyết định tin nhắn có hỏi tiếp không — không đưa cả lịch sử vào model. Hỏi tiếp mà tin nhắn không nêu mốc → dùng mốc của lượt trước; nêu kỳ khác không kèm năm ("còn quý 4 thì sao" sau câu về quý 1/2026) → mốc của kỳ đó, cùng năm với lượt trước. Tin nhắn không phải câu hỏi thuế không làm "câu trước" của lượt sau.
- **Ý định** (`answer_policies.py`, quy tắc theo dạng câu, tính trên `cau_tim`): `xac_nhan`, `muc_phat`, `thoi_han`, `ho_so_dieu_kien`, `dinh_muc`, `dinh_nghia`, `khac`. Mỗi ý định có một dòng gợi ý mềm cho câu đầu trong prompt và một phép kiểm câu đầu (chế độ đo). Câu không có từ để hỏi không bị ép thành `xac_nhan`. Ý định model ghi cho từng ý (`y_dinh`) chỉ được ghi lại; quy tắc vẫn là đường chính cho tới khi có bộ câu có nhãn ý định và model không kém quy tắc (quy tắc bất biến 12).

## Tìm Điều

- Hai đường: từ khoá (full-text trên chữ đã bỏ dấu, AND rồi nới ra OR) và theo nghĩa (BGE-M3, pgvector, tìm chính xác). Gộp bằng reciprocal rank fusion (k = 60), nhân trọng số thứ bậc văn bản (luật, nghị quyết, văn bản hợp nhất > nghị định > thông tư > công văn) và hạ trọng số chữ OCR.
- **Câu một ý tìm bằng nhiều cách viết:** câu viết lại (giữ nguyên năm, quý), câu gốc và câu tìm ngắn của model. Hai câu sau bỏ cụm chỉ thời gian: hiệu lực tại mốc đã lọc ở SQL, để "năm 2027" lại thì kéo về văn bản chỉ áp dụng một năm. Mỗi cách viết thêm một danh sách từ khoá và một danh sách theo nghĩa vào phép gộp hạng. Lý do: model viết lại mỗi lần một khác, chỉ tìm bằng một cách viết thì lệch chữ của luật là hụt Điều đúng. Hỏi tiếp thì không dùng câu gốc (thiếu nửa câu trước). Câu nhiều ý: mỗi ý một câu tìm.
- Lọc theo hiệu lực tại mốc (câu SQL chung trong `load_articles.py`, trang Tra cứu dùng cùng câu):
  - văn bản gốc đã có bản hợp nhất có chữ → dùng bản hợp nhất mới nhất ban hành không sau mốc;
  - văn bản bị tuyên bố hết hiệu lực / thay thế / bãi bỏ, hoặc khoản thu bị chấm dứt → vẫn tìm được nhưng xếp sau mọi văn bản khác, luôn mang nhãn ghi văn bản và khoản tuyên bố;
  - ngày hết hiệu lực: lời tuyên bố thay thế / bãi bỏ trong văn bản mới thắng ngày ghi trên cổng — cổng ghi Thông tư 78/2014/TT-BTC hết hiệu lực từ 2012, văn bản thay nó có hiệu lực từ 10/03/2026, nên câu hỏi về năm 2024 vẫn tìm được Thông tư 78/2014;
  - văn bản "… trong năm YYYY" mà nguồn không ghi ngày hết hiệu lực → hết hiệu lực từ 01/01 năm sau;
  - văn bản cũ hơn mốc 10 năm mà nguồn vẫn ghi còn hiệu lực → nhãn "cần kiểm hiệu lực", xếp sau;
  - văn bản mà JSON chứa nhầm văn bản khác không bao giờ làm căn cứ.
- Câu nhiều ý: mỗi ý tìm riêng, lần lượt lấy Điều chưa có của từng ý. Các ý chỉ khác nhau tên sắc thuế mà cùng tìm ra một văn bản đứng đầu (một nghị định gia hạn cho ba sắc thuế) thì code gộp thành một ý — không trả lời ba lần cùng một câu.
- **Văn bản được gọi tên** (`find_named_documents.py`, quy tắc, không gọi model): câu hỏi ghi số hiệu ("Thông tư 80/2021/TT-BTC", "nghị định 123/2020") → tra thẳng văn bản đó trong kho.
  - So số hiệu chỉ theo chữ cái, chữ số và "/": "80/2021/TT BTC", "NĐ123/2020", "Nghị định 123 năm 2020" đều nhận. Mẫu biểu ("05/QTT-TNCN"), hợp đồng ("45/2024"), niên độ ("2024/2025") không phải số hiệu văn bản.
  - Số hiệu bị bỏ khỏi câu tìm: để lại thì "123", "2020" khớp bừa vào các văn bản sửa đổi.
  - Còn hiệu lực tại mốc → Điều được nêu số ("Điều 13 Nghị định 125/2020"; mỗi số Điều gắn với văn bản viết cạnh nó) và 3 Điều hợp nhất trong chính văn bản đó (hoặc bản hợp nhất đang dùng) đứng trước, tìm chung lấp chỗ còn lại. Đã hết hiệu lực → tìm trong văn bản thay nó, kèm khoản tuyên bố thay thế / bãi bỏ làm căn cứ.
  - Câu chỉ hỏi hiệu lực ("còn hiệu lực không", "bị thay thế chưa") → không tìm chung: chỉ khoản tuyên bố, hoặc Điều hiệu lực thi hành của văn bản.
  - Câu chỉ hỏi hiệu lực mà không có khoản nào để dẫn (văn bản không có trong kho, cổng chỉ ghi ngày) → dòng "Hiệu lực: …" là câu trả lời, không kèm câu "chưa tìm thấy". Câu hỏi nội dung của văn bản đã hết hiệu lực → dặn model vẫn trả lời theo quy định thay thế.
  - Dòng "Hiệu lực: …" do code viết từ dữ liệu của cổng Bộ Tư pháp và câu tuyên bố trong văn bản mới, đưa vào `<du_kien>` và luôn hiện cuối câu trả lời. Hỏi về mốc đã qua → dòng này nói cả tình trạng tại mốc lẫn ngày hết hiệu lực về sau; cổng không ghi ngày thì nói là chưa rõ.
  - Số hiệu không có trong kho → nói rõ là không có. Ghi loại này mà kho chỉ có loại khác cùng số ("Nghị định 80/2021" — Thông tư 80/2021/TT-BTC) → nói ra, không tự coi là một. Số hiệu văn bản hợp nhất dùng lại mỗi năm ("15/VBHN-BTC") → bản mới nhất tại mốc, kèm ngày ban hành.
- **Chữ đang áp dụng tại mốc** (`use_text_in_force.py`, quy tắc, không gọi model; chạy trước bước dẫn chiếu để dẫn chiếu được đọc từ chữ đang áp dụng, rồi chạy lại cho các Điều vừa kéo thêm): văn bản hợp nhất gộp cả sửa đổi chưa tới ngày áp dụng — bản hợp nhất Luật Thuế TNDN ban hành 21/12/2026 đã chứa ngưỡng doanh thu 10 tỷ đồng chỉ áp dụng từ kỳ tính thuế 2027. Điều tìm được có khoản, điểm mang ngày áp dụng sau mốc (bảng `amendments`, đọc từ chú thích của văn bản hợp nhất):
  - thay cả Điều bằng chính Điều đó trong bản hợp nhất trước, hoặc văn bản gốc, khi bản cũ có đủ mọi phần đang áp dụng của bản mới (so chữ từng dòng, bỏ số chú thích);
  - không có bản cũ như vậy → giữ Điều của bản mới, bỏ các phần chưa tới ngày khỏi ngữ cảnh; Điều mới hoàn toàn thì bỏ cả Điều;
  - căn cứ hiện ra kèm dòng "Từ 01/01/2027, điểm b khoản 2, khoản 3 Điều 11 thay đổi theo Luật số 33/2026/QH16 (Văn bản hợp nhất 191/2026/VBHN-LQ-VPQH)" — do code viết, để người đọc biết trước thay đổi.
  - Hỏi về năm 2027 thì mốc là năm 2027, nên dùng thẳng chữ mới.
- Kéo Điều được dẫn chiếu ("khoản 2 Điều 9 Luật này") trong cùng văn bản; bỏ dẫn chiếu sang văn bản khác và dẫn chiếu trong văn bản sửa đổi.

## Đưa căn cứ cho model

- **Khối có mã** (`load_articles.split_into_units`): phần đầu Điều `N`, khoản `N.k`, câu dẫn của khoản có điểm `N.k`, điểm `N.k.d` (điểm nằm thẳng trong Điều: `N.d`). `N` là số đoạn trong ngữ cảnh.
- **Chữ sạch:** bỏ số chú thích của văn bản hợp nhất ("b)[85]"), gộp khoảng trắng — chỉ để model đọc. Trích dẫn hiện ra là chữ gốc.
- **Ngân sách:** trần cứng, tính cả phần đầu Điều: tổng ≤ 9.000 ký tự (câu nhiều ý ≤ 13.000). Chia theo thứ hạng: Điều hạng r được phần tỉ lệ 1/√r; Điều cần ít lấy đủ, phần dư chia tiếp. Chia đều cho 7–8 Điều thì Điều đúng, đứng đầu mà dài, chỉ được khoảng 900 ký tự và mất khoản cần. Không bớt số Điều: model dẫn từ mọi thứ hạng tìm kiếm.
- **Chọn khối trong Điều dài** (`score_units`): phần đầu Điều, khối khớp dữ kiện khoảng hoặc hạn đã tính, rồi các khối điểm cao nhất. Điểm là BM25 với các khối của chính Điều đó, có trừ hao độ dài — đếm từ chung thì khoản dài luôn thắng khoản ngắn chứa đúng quy tắc. Điểm (a, b…) được chấm cùng câu dẫn của khoản chứa nó và được chọn thì kéo theo câu dẫn đó. Khoản 1 được cộng thêm vì thường là quy tắc chung.
- **Mức đã điều chỉnh** (`adjusted_level_notes`): Điều ghi "Điều chỉnh mức … quy định tại khoản … Luật … như sau" (nghị quyết nâng mức giảm trừ gia cảnh) → dặn model dùng mức ở đó, vì Luật và bản hợp nhất vẫn in mức cũ.
- **Dữ kiện code tính** (`compute_facts.py`, khối `<du_kien>`): con số trong câu hỏi thuộc khoảng của khối nào (so theo giá trị và đơn vị, `read_legal_expressions.find_ranges`); khi khớp, các khối khác cùng Điều có khoảng cùng đơn vị mà không chứa con số bị rút khỏi ngữ cảnh. Thời hạn rơi vào ngày nghỉ: lịch đã lùi sang ngày làm việc.
- **Lịch ngày nghỉ:** thứ Bảy, Chủ nhật, ngày lễ dương lịch cố định (1/1, 30/4, 1/5, 2/9, và 24/11 từ năm 2026 theo Nghị quyết 28/2026/QH16), cộng ngày nghỉ riêng của từng năm trong bảng `public_holidays` (lịch của cơ quan nhà nước, theo thông báo của Bộ Nội vụ). Năm chưa có trong bảng → dòng lịch ghi rõ là chưa tính Tết Âm lịch, Giỗ Tổ, nghỉ bù; ngày trong tuần từ 19/1 đến 27/2 của năm đó có dòng nói có thể rơi vào kỳ nghỉ Tết.
- **Ngày không ghi năm** ("31/1", "ngày 31 tháng 10"): câu hỏi có nêu năm → năm của mốc; không nêu → lần gần mốc nhất (hỏi ngày 28/12/2026 về hạn 31/1 → 31/1/2027). Luật ghi "ngày 31 tháng 01 năm sau", "… của năm dương lịch tiếp theo" → năm liền sau kỳ năm người dùng hỏi; câu hỏi không nêu kỳ năm → lần kế tiếp tính từ mốc (kỳ năm 2025 → 31/1/2026). Dòng lịch luôn ghi đủ năm để người đọc thấy code hiểu là năm nào.
- **Hạn theo kỳ khai thuế:** câu hỏi về thời hạn có nêu kỳ ("tờ khai quý 4/2026", "tháng 12", "quyết toán năm 2026") và đoạn luật tìm được ghi hạn theo kỳ đó thì code tính ra ngày, rồi lùi qua ngày nghỉ. Ví dụ quý 4/2026, "ngày cuối cùng của tháng đầu của quý tiếp theo" → 31/01/2027 là Chủ nhật → thứ Hai 01/02/2027. Code chỉ đổi chữ của luật thành ngày: mỗi dòng dữ kiện ghi kỳ, Điều nào, nguyên cụm chữ và ngày; hạn nào áp dụng cho loại hồ sơ được hỏi thì model chọn theo khối nó dẫn. Bước này tự thêm Điều quy định hạn nộp hồ sơ khai thuế chung đang hiệu lực tại mốc (từ 01/7/2026 là Điều 10 Nghị định 252/2026/NĐ-CP), kể cả khi tìm kiếm không thấy.
  - Cụm được nhận: ngày N hoặc ngày cuối của tháng tiếp theo (kỳ tháng); của tháng đầu quý tiếp theo (kỳ quý); của tháng đầu năm dương lịch tiếp theo, của tháng thứ N kể từ ngày kết thúc năm / kỳ quyết toán / kỳ kế toán, và "ngày D tháng M của năm tiếp theo" (kỳ năm).
  - Không tính: hạn đếm ngày từ một sự kiện ("ngày thứ 10 kể từ ngày phát sinh", "ngày thứ 45 kể từ ngày có quyết định"); "tháng đầu tiên của năm dương lịch" không ghi "tiếp theo"; hạn trong văn bản đã bị thay, quá cũ (nhãn "cần kiểm hiệu lực"), chữ OCR hoặc bị cách ly; hạn của việc khác không phải khai, nộp thuế (báo cáo kho ngoại quan, lập hoá đơn); câu hỏi về gia hạn (hạn mới nằm ở nghị định gia hạn). Dòng nào mà khối luật chứa cụm chữ không vào được ngữ cảnh thì bỏ: model không có gì để dẫn.
  - Kỳ không ghi năm lấy năm theo thứ tự: kỳ nối với nó ("tháng 12 và quý 4/2026"), năm viết riêng trong câu, rồi kỳ kết thúc gần mốc nhất. Ngày nộp ghi đủ ("nộp ngày 2/2/2027") không quyết định năm của kỳ. "Năm ngoái", "năm nay" tính theo hôm nay. Ngày người dùng nêu mà không ghi năm ("nộp quý 4/2026 ngày 1/2") → lần gần hạn của kỳ nhất. Nhận cả khoảng ("tháng 11/2026 đến tháng 2/2027"), tối đa 12 kỳ. Kỳ năm tính theo năm dương lịch và dòng dữ kiện nói rõ điều đó, vì doanh nghiệp có thể dùng năm tài chính khác.
  - Kết luận chỉ chép cụm chữ mà không ghi ngày, hoặc hạn rơi vào ngày nghỉ, hoặc câu hỏi nêu ngày nộp ("nộp ngày 2/2 có quá hạn không") mà kết luận không ghi hạn → dòng "Lịch: …" ở cuối ghi ngày đã tính.

- **Không để mồi chép:** model nhỏ hay chép nguyên chữ ở gần chỗ nó đang viết. Nguồn đi trong thuộc tính của thẻ (`van_ban`, `dieu`, `ghi_chu`, `hieu_luc`), không viết thành câu; không có dấu `[n]` nào trong ngữ cảnh; chữ của khối bỏ nhãn đầu ("4.", "a)", "Điều 13.") vì mã đã nói vị trí. Trích dẫn hiện ra vẫn là chữ gốc cắt từ Điều đã lưu.

```
<doan so="1" van_ban="Văn bản hợp nhất 27/2026/VBHN-NĐ-BTC" dieu="Điều 13">
<khoan ma="1">Xử phạt hành vi vi phạm về thời hạn nộp hồ sơ khai thuế</khoan>
<khoan ma="1.4">Phạt tiền từ 8.000.000 đồng đến 15.000.000 đồng đối với một trong các hành vi sau:</khoan>
<khoan ma="1.4.a">Nộp hồ sơ khai thuế quá thời hạn từ 61 ngày đến 90 ngày;</khoan>
</doan>

<du_kien>
- 75 ngày trong câu hỏi thuộc khối 1.4.a: từ 61 đến 90 ngày
</du_kien>
```

## Viết

- JSON schema, căn cứ trước — thứ tự khoá là thứ tự grammar của llama.cpp ép model viết:
  ```json
  {"can_cu": [{"ma": "1.4.a", "y": "chậm 61–90 ngày"}],
   "tra_loi": "Bị phạt từ 8 đến 15 triệu đồng.",
   "giai_thich": "Mức này áp dụng khi nộp chậm từ 61 đến 90 ngày [1.4.a].",
   "co_can_cu": true}
  ```
- `ma` là `enum` các mã đã đưa: model trên máy và trên Groq không ghi được chỗ trích không có (ép theo schema khi sinh chữ); model trên Cloudflare / OpenRouter chỉ "cố gắng" theo schema nên code kiểm lại trước khi dùng (Gọi model). `y` không hiện cho người đọc — một cụm ngắn (≤ 60 ký tự) để model ghi khối nói gì trước khi trả lời. Bỏ `y` cho kết luận hiện sớm hơn nhưng model chọn khối kém đi (đo: dẫn đúng văn bản 17/22), nên giữ.
- **Dẫn trong câu bằng mã khối:** câu có con số hay quy định kết thúc bằng mã trong ngoặc vuông (`[1.4.a]`); tầng viết đổi thành dấu `[n]` theo thứ tự căn cứ (`write_answer.codes_to_marks`), cả khi chữ đang chạy ra; khối được dẫn mà chưa có trong `can_cu` thì thêm vào. Không bắt model tự đếm thứ tự: Gemma 4 vẫn ghi mã ở 15–17/22 câu.
- Độ dài: `tra_loi` một câu (≤ 300 ký tự); `giai_thich` 1–2 câu (≤ 350 ký tự). Chuỗi chạm giới hạn thì grammar cắt giữa câu → code bỏ câu dở, giữ tới dấu kết câu cuối. Model ngoài không cắt theo độ dài — giới hạn chỉ nằm trong prompt.
- Câu nhiều ý: `tung_y` (một câu trả lời cho mỗi ý) thay cho `tra_loi` + `giai_thich`.
- **Persona chỉ ở tầng này**, tả người đọc chứ không tả model: kế toán tra nhanh để trả lời khách — cần kết luận trước, rồi căn cứ để tự kiểm; đã biết nghiệp vụ nên không giảng kiến thức nền; chưa đủ căn cứ thì nói rõ, không đoán. Câu trả lời có thể được chép gửi khách nên giọng trung tính, không xưng hô (cả câu mẫu ở `answer_simple_questions.py`).
- Prompt hệ thống chung + một dòng hướng dẫn theo ý định. Mỗi quy tắc kèm lý do để model áp dụng đúng cả ở trường hợp prompt không nêu. Không có câu trả lời ví dụ trong prompt: ngữ cảnh thiếu câu trả lời thì model dễ chép ví dụ. Văn phong do prompt dẫn, không do khuôn trong code; guardrail không sửa câu chữ, chỉ bỏ thứ không phải chữ của câu trả lời (ký tự lạ, dấu giữ chỗ, mã khối có dấu chấm). Thông số lấy mẫu theo model (`config.SAMPLING_BY_MODEL`).
- Câu trả lời chạy ra từng chữ qua hàm gọi lại `on_text` của luồng, luôn mang nhãn "Đang viết — chưa kiểm căn cứ"; bản đã kiểm thay thế khi xong.

## Gọi model

Một chỗ: `call_model.py` (quy tắc bất biến số 7). Tầng chỉ gọi `ask_model_for_json` / `stream_model_json`, không biết model ở đâu.

- **Thứ tự thử** (`LLM_PROVIDERS`, danh sách cách nhau bằng dấu phẩy): `cloudflare` (Workers AI, `CLOUDFLARE_MODEL`) → `groq` (gói Free, `GROQ_MODEL`) → `openrouter` (`OPENROUTER_MODEL`, chỉ model `:free`). Không ghi thì tự lấy những nơi đã có khoá theo thứ tự đó; chưa có khoá nào thì dùng `local` (Qwen3.5-2B trên `llm`) và ghi cảnh báo vào log. `local` không nằm sau nơi gọi khác — không dùng model nhỏ làm dự phòng. Đo một nơi riêng: `LLM_PROVIDERS=cloudflare` (hoặc `groq`, `openrouter`) để lỗi lộ ra thay vì bị che.
- **Groq:** gpt-oss-120b, `reasoning_effort: low`, không xin phần suy luận. Ép đúng schema (`json_schema`, `strict: true`) nên không cần viết schema vào prompt; đổi lại không stream được — chữ hiện một lần khi viết xong. Schema gửi đi chỉ giữ phần chế độ `strict` nhận (bỏ giới hạn độ dài, số phần tử; code vẫn kiểm đủ). Giới hạn 8.000 token/phút: một câu hỏi gần chạm, nên bị 429 mà Groq báo chờ không quá 40 giây thì chờ rồi gọi lại tại chỗ, thay vì bỏ sang nơi kế tiếp; lời gọi lớn hơn cả giới hạn (413) → nơi kế tiếp, không ngắt.
- **OpenRouter chỉ miễn phí:** tên model phải tận cùng `:free` (config từ chối tên khác lúc khởi động) và không gửi danh sách model dự phòng — OpenRouter tính tiền nếu chuyển sang model trả phí. Mặc định gửi `provider.data_collection: deny` (`OPENROUTER_DATA_COLLECTION`): chỉ đi tới nhà cung cấp không thu dữ liệu; không còn nhà cung cấp nào phù hợp thì OpenRouter trả 404 → ghi lỗi cấu hình, email quản trị.
- **Đầu ra của model ngoài được kiểm như dữ liệu ngoài:** schema viết vào prompt hệ thống kèm một đối tượng mẫu dựng từ schema và lời dặn không chép lại khuôn (đo 27/12/2026: Gemma 4 có lúc trả lại chính schema, khoá `type` / `properties`). Đầu ra: bỏ thẻ suy nghĩ và rào ```` ```json ````, parse, kiểm theo đúng schema đã gửi (kiểu, `required`, `enum`, số phần tử; không kiểm độ dài). Không đạt → thử lại một lần trên cùng nơi, **không stream** (nhà cung cấp ép JSON theo schema chỉ khi không stream) và kèm lỗi của lần trước → nơi kế tiếp. Bị cắt vì `max_tokens` cũng thử lại như vậy (không kèm lỗi). Lỗi giữa dòng stream (OpenRouter gửi mẩu có `error` sau khi đã trả 200) xếp lý do như lỗi HTTP.
- **Ngắt có thời hạn từng nơi gọi** (giữ trong bộ nhớ của web, ghi log khi ngắt và khi dùng lại): hết lượt miễn phí → OpenRouter tới mốc `X-RateLimit-Reset` nó báo, Groq hết `retry-after`; Cloudflare không báo mốc → 15 phút rồi thử lại (tài liệu ghi đặt lại lúc 00:00 UTC, nhưng ngày hôm trước dùng quá lượt thì có thể còn bị chặn tới khoảng 24 giờ sau lần dùng cuối — mã 4006, nhiều người dùng báo, Cloudflare chưa trả lời; lần gọi bị từ chối không tốn lượt); quá tốc độ (OpenRouter 20 lượt/phút; Groq khi phải chờ lâu hơn 40 giây) → tới mốc đó; token sai / thiếu quyền / sai tên model / không còn nhà cung cấp hợp chính sách dữ liệu → 10 phút, email quản trị một lần; 3 lỗi mạng / máy chủ liên tiếp → 2 phút. Bộ lọc nội dung từ chối một câu → chuyển nơi kế tiếp, không ngắt. Trong lúc ngắt, câu hỏi đi thẳng nơi kế tiếp, không mất thời gian chờ.
- **Ghi lại:** mỗi lần gọi một dòng log `goi_model` (bước, nơi gọi, model, lần thử, kết quả, ms, token; không ghi nội dung). Lời gọi thành công ghi `usage_log` / `model_calls` với đúng tên model đã viết (`@cf/…`, `openai/gpt-oss-120b`, `…:free` hoặc tên model trên máy); `answers.model` là model đã viết câu trả lời. Không phải nơi đầu tiên viết → câu trả lời mang dòng "Viết bằng model dự phòng … (Cloudflare: lý do)", ghi tên nơi đã viết.
- **Mọi nơi lỗi** → người hỏi nhận câu nói rõ tầng lỗi và việc họ làm được; không trả câu dở.
- **Sẵn sàng nhận câu hỏi** khi có ít nhất một nơi gọi đã cấu hình và không đang ngắt (`local`: model trên máy trả `/health`).

## Kiểm

Chi tiết từng guardrail: `../danh-gia.md`, mục 5. Thứ tự trong `check_answer.py`:

1. Mã khối còn sót ngoài ngoặc vuông ("theo khoản 1.4.a") → dấu `[n]` (b5); đầu câu chép dòng nguồn / chỗ dẫn → chỉ ghi lại (b6, chế độ đo).
2. Mỗi căn cứ: mã → chữ gốc của khối (code cắt từ Điều đã lưu) → kiểm lại khớp từng chữ (a); mã không có (b); chữ OCR, văn bản cách ly → chỉ số hiệu + link (e).
3. Đánh lại dấu `[n]` theo thứ tự căn cứ hiện ra, bỏ dấu trỏ tới căn cứ không có (b2).
4. Sửa thứ trong tuần ghi sai cạnh một ngày đủ năm.
5. Con số và ngày có căn cứ — căn cứ của một điểm gồm câu dẫn của khoản chứa nó (c).
6. Câu đầu trả lời thẳng theo ý định (b3), dẫn khối khớp khoảng (b4).
7. **Không có căn cứ** (không có Điều, không trích dẫn nào đối chiếu đạt; cờ `co_can_cu` của model chỉ ghi lại, không quyết) → kết luận là câu mẫu "Chưa tìm thấy quy định khớp…" kèm gợi ý hỏi rõ hơn; không hiện chữ model đoán, không hiện trích dẫn.

Tầng và hành động của từng phép kiểm khai báo ở một bảng (`GUARDRAILS`). Mỗi phép kiểm ghi một dòng cùng dạng vào `guardrail_checks`: `{tang, ten, dat, hanh_dong, chi_tiet}`. Tầng 1 hành vi theo ý định, tầng 3 trường hợp biên.

### Kiểm ủng hộ (sau khi đã hiện, chỉ ghi lại)

Guardrail ở trên kiểm được con số, ngày, chữ trích; không kiểm được câu dẫn đúng chữ luật nhưng luật không nói điều đó. `check_support.py` hỏi một model **khác model viết** (`SUPPORT_CHECK_MODEL`, mặc định `@cf/openai/gpt-oss-120b`; để trống = tắt — model viết không tự chấm mình, `../danh-gia.md`): từng câu có `[n]` cùng các khối nó dẫn → `co` / `mot_phan` / `khong` và một lý do ngắn. Chạy nền sau khi người hỏi đã nhận câu trả lời (`run_answer_jobs.py`), một lần gọi, không dự phòng, lỗi thì chỉ ghi log và không ngắt nơi gọi của luồng trả lời. Kết quả nằm ở `model_calls` (bước `check_support`); xem các câu bị nghi: `python -m app.answer.check_support --xem`. Không đổi câu trả lời, không hiện cho người hỏi; cho chặn chỉ khi có bộ câu có nhãn ủng hộ và người dùng chốt ngưỡng.

## Hiện ra

`present_answer.py` dựng cả bản chữ lưu vào `answers.text` lẫn dữ liệu gửi trình duyệt — cho câu vừa trả lời (`answer_view`) và lượt đã lưu (`turn_view`) cùng một dạng. Link căn cứ: `/van-ban/<mã văn bản>?so_hieu=<số hiệu>#<địa chỉ khoản>` — địa chỉ dựng từ nhãn vị trí (`load_articles.provision_anchor`), không đổi khi văn bản được nạp lại.

## Lưu

Chỉ bước cuối (`save_answer`) ghi database, trong một transaction: `questions` (kèm `khung` — khung câu hỏi của lượt này: lượt sau đọc để hỏi nối tiếp, bộ đo đọc để chấm tầng hiểu câu hỏi), `answers` (bản chính thức, đã kiểm), `usage_log`, `model_calls` (đúng request gửi model và chữ model trả). Lý do: thử lại chạy lại bước từ đầu — ghi giữa chừng sẽ bị lặp; câu bị dừng giữa chừng không để lại bản ghi nửa vời. Đo (`measure_answers`) thì không lưu: bộ đo không được lẫn vào lịch sử hỏi đáp thật.

## Thêm hoặc đổi

| Muốn | Sửa ở |
|---|---|
| Thêm một ý định | một dòng trong `POLICIES` (`answer_policies.py`) + một ca trong bài tự kiểm |
| Đọc thêm một dạng biểu thức (ngày, tiền, dẫn chiếu) | `read_legal_expressions.py` + bài tự kiểm (cả cặp diễn đạt) |
| Thêm một dữ kiện code tính | `compute_facts.py`, đưa vào `<du_kien>` trong `write_answer.facts_block` |
| Thêm một guardrail | một dòng trong `GUARDRAILS` (`check_answer.py`: tầng, hành động) + `guardrail_result` trong `check_citations`; thêm dòng vào `../danh-gia.md` |
| Đổi prompt của một tầng | hằng số prompt trong module của tầng đó (`frame_question.py`, `write_answer.py`); đo lại tầng đó và cả luồng |
| Đổi cách hiện câu trả lời | `present_answer.py` + `app/web/static/hoi.js` |
| Đổi model | Cloudflare: `CLOUDFLARE_MODEL`; Groq: `GROQ_MODEL`; OpenRouter: `OPENROUTER_MODEL` (chỉ `:free`); trên máy: `LLM_MODEL_FILE`, `LLM_MODEL`. Model mới thì thêm vào `config.SAMPLING_BY_MODEL` (thông số theo model card), đo lại |

Sau mỗi thay đổi: bài tự kiểm của file đã sửa (`python -m app.answer.<file> --check`), rồi `python -m app.answer.measure_search` và `python -m app.answer.measure_answers` — chỉ số chính không được xấu đi.

## Chạy thử

- `bash scripts/chat_demo.sh` — chat trong terminal, in kết quả sau từng bước (`/moi`, `/lichsu` — khung các câu đã lưu của cuộc hội thoại, `/thoat`).
- Web: khung debug sau mỗi bước, chỉ cho tài khoản quản trị (`ung-dung-web.md`).
