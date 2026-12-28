# Đánh giá và guardrail

Mọi công đoạn dùng model có hai thứ:

- **Guardrail** — kiểm tra chạy **mỗi lần** trong luồng, trước khi câu trả lời tới người dùng.
- **Bài đo (đánh giá)** — chạy **ngoại tuyến** trên bộ dữ liệu có đáp án, cho ra con số để biết một thay đổi có làm hệ thống tệ đi không.

Chỉ số lấy từ nghiên cứu đã công bố (danh mục cuối file); chỉ số riêng của dự án ghi rõ.

## Nguyên tắc

1. Không đưa công đoạn nào vào dùng khi chưa có bài đo và mốc gốc (quy tắc bất biến 10). Mỗi thay đổi prompt, model, cách tìm kiếm, cách tách phải chạy lại bài đo; chỉ số chính không được xấu đi. Ngưỡng đạt do người dùng chốt sau khi thấy mốc gốc.
2. Cái gì kiểm được bằng so khớp chữ, so số thì kiểm bằng code, không giao cho model.
3. Giám khảo AI (ngoại tuyến) phải được hiệu chỉnh bằng nhãn của mẹ — báo tỷ lệ khớp và Cohen's kappa [ARES], [Magesh]. Model viết câu trả lời không tự chấm mình (thiên lệch tự khen, vị trí, độ dài [Zheng]). Điểm của giám khảo Claude không bao giờ làm dữ liệu huấn luyện (quy tắc bất biến 13).
4. Lưu kết quả mỗi lần đo (ngày, phiên bản, con số).
5. **Ba tập tách rời:** huấn luyện (nhãn từ quy tắc, câu hỏi do model mở sinh, câu mẹ sửa); kiểm định (câu thật của mẹ — dùng để chỉnh ngưỡng, temperature, prompt); bộ đo (câu thật của mẹ — chỉ để báo số, không bao giờ dùng để chỉnh). Một câu và các câu gần giống nó chỉ ở một tập; chia theo cuộc hội thoại.
6. **Dữ liệu từ lịch sử hỏi đáp:** `questions`, `model_calls` (đúng thứ model đã nhận và trả), `answers`, `answer_feedback` — chỉ của tài khoản `allow_training`. Câu model viết chỉ làm đích huấn luyện khi được chấm **đúng**; câu sai / chưa đủ vào kiểm định / bộ đo, hoặc thành đích huấn luyện sau khi sửa tay.

## 1. Tách Điều / khoản / điểm (không dùng model)

- **Guardrail:** vị trí khoản/điểm trùng ranh giới dòng; kiểm bất biến từng văn bản và cách ly (`check_document_quality.py`); bộ ca lỗi cố định (`check_golden_cases.py`, chặn trong Dagster).
- **Bài đo:** so với markup của cổng Bộ Tư pháp; văn bản không có Điều thì đo độ phủ, đề mục bị bỏ, và xem tay mẫu ngẫu nhiên. Mỗi lần sửa quy tắc tách còn so trước/sau trên toàn kho.

## 2. OCR (chưa làm)

Áp dụng khi thêm OCR cho PDF ảnh scan và công văn scan.

- **Guardrail:** chữ OCR không bao giờ được trích (đã chặn ở schema); trang có độ tin cậy thấp thì gắn cờ.
- **Bài đo:** CER, WER (Levenshtein ÷ độ dài bản đúng [Neudecker], [OCR-D]); CER bỏ dấu (tách lỗi dấu khỏi lỗi chữ — riêng của dự án); độ chính xác chữ số (mọi dãy số trong bản đúng xuất hiện y hệt trong bản OCR — riêng của dự án, rủi ro "8.000.000" thành "3.000.000"); ảnh hưởng tới tìm kiếm (recall@5 trên chữ OCR so với chữ gốc [OHRBench]). Chuẩn hoá trước khi đo: Unicode NFC, gộp khoảng trắng, bỏ số trang, đầu/chân trang. Dữ liệu: ~20 văn bản có cả chữ HTML trên cổng và file PDF.

## 3. Tìm kiếm

- **Guardrail:** luôn kết hợp từ khoá với theo nghĩa; server embedding tắt thì chỉ còn từ khoá và báo ở debug.
- **Bài đo** (`python -m app.answer.measure_search`): recall@5, MRR@10, recall@20 cho từ khoá / theo nghĩa / kết hợp; nDCG@10 khi có nhãn mức độ liên quan [BEIR]. recall@20 cao hơn recall@5 là phần một reranker có thể cứu — chỉ thêm reranker khi khoảng cách này đáng kể.
- **Bộ đo hiện tại:** `app/answer/search_eval_questions.json` — 20 câu soạn theo kiểu câu mẹ hay hỏi (chỉ để đo, không bao giờ làm dữ liệu huấn luyện) + câu thật của mẹ (`"nguon": "me"`, kèm `dap_an`). Thay dần bằng câu thật.
- **Văn bản bị thay / chấm dứt:** bài tự kiểm các mẫu câu (`--check`) và đọc tay toàn bộ quan hệ tìm được.
- **Kéo Điều dẫn chiếu:** bài tự kiểm mẫu câu dẫn chiếu; tỷ lệ tìm được Điều đích trên mẫu ngẫu nhiên.

## 4. Hiểu câu hỏi

- **Mốc thời gian** (quy tắc): luôn hiện đầu câu trả lời; mỗi mẫu câu có test; câu thật bị đọc sai thì thêm test trước khi sửa.
- **Loại thuế, loại câu hỏi** (từ khoá, model khi từ khoá không ra): nhãn phải thuộc danh sách cố định; chỉ dùng để ưu tiên. Bài đo: precision / recall từng loại thuế; độ chính xác loại câu hỏi và bảng nhầm lẫn (nhầm "vi phạm" thành "tra cứu" là lỗi nặng nhất); recall@5 có / không ưu tiên loại thuế.
- **Hướng sau:** khi đủ vài trăm câu có nhãn, thay model bằng một classifier encoder nhỏ chạy trên máy (cùng câu ra cùng nhãn, có xác suất); mốc so rẻ nhất là embedding + logistic regression; hiệu chỉnh xác suất bằng temperature scaling trên tập kiểm định, đo ECE [Guo].
- **Phân tích câu hỏi (một lời gọi: loại, hỏi tiếp, câu tìm, các ý, tiền đề, dữ kiện thiếu):** các ý tách ra chỉ dùng để tìm và để tầng viết trả lời từng ý; con số trong câu tìm phải có trong tin nhắn hoặc câu trước (có số lạ → bỏ câu viết lại đó); lời gọi lỗi → một ý là câu gốc. Bài đo tạm: tỷ lệ mảng luật cần có được ít nhất một Điều đúng, trước và sau khi tách.
- **Bài đo tầng hiểu câu hỏi** (`python -m app.answer.measure_routes`): loại tin nhắn, chữ cần có trong câu tìm, ý định (tin nhắn có nhãn `y_dinh`), số ý, phiên bản prompt. **Tầng tìm nhận đầu ra của tầng này** (`python -m app.answer.measure_search --qua-khung`): Điều đúng có trong các Điều đưa model khi tìm bằng các câu tìm của khung, so với tìm bằng câu gốc — khung không được làm tìm kém đi.

## 5. Viết câu trả lời

Công đoạn rủi ro nhất: các công cụ tra cứu luật thương mại dùng RAG vẫn ảo giác 17–33% [Magesh].

### Guardrail khi chạy

Tầng, hành động và tên của từng phép kiểm ở tầng kiểm khai báo ở một bảng trong code (`check_answer.GUARDRAILS`) — khớp với bảng này. "Chế độ đo" = `chi_do`: ghi lại, không đổi câu trả lời. Phép kiểm vá lỗi của một prompt hay model cũ thì bỏ khi hai lần chạy cả bộ 22 câu và câu của mẹ không chạm lần nào.

| | Kiểm | Không đạt thì |
|---|---|---|
| a | Đoạn trích là **chữ gốc của khối theo mã** model ghi, code cắt từ đoạn đã lưu — vẫn kiểm lại khớp từng chữ với đoạn đã lưu trước khi hiện | Bỏ đoạn trích |
| b | Mã khối phải thuộc danh sách mã đã đưa cho câu hỏi này — model trên máy: grammar JSON schema ép từ đầu (`enum`), Groq cũng ép; Cloudflare / OpenRouter: kiểm ở f2; code kiểm lại | Bỏ trích dẫn |
| b2 | Dấu `[n]` trong câu trả lời phải trỏ tới căn cứ có thật (1 ≤ n ≤ số căn cứ) | Bỏ dấu sai |
| b3 | Câu đầu (`tra_loi`) trả lời thẳng theo ý định (`xac_nhan`: Đúng / Chưa đúng / Chưa đủ căn cứ; `muc_phat`, `dinh_muc`: có con số; `thoi_han`: có ngày hoặc thời hạn) | Chế độ đo: ghi `cau_dau_thang`, chưa chặn |
| b4 | Có dữ kiện khoảng (`<du_kien>`) mà câu trả lời không dẫn khối khớp khoảng | Chế độ đo |
| b5 | Mã khối có dấu chấm nằm ngoài ngoặc vuông trong chữ ("theo khoản 1.4.a") — mã trong ngoặc là cách dẫn đúng, tầng viết đã đổi thành `[n]` | Đổi thành dấu `[n]`; mã chưa có trong căn cứ thì thêm vào. Mã chỉ là một số ("khoản 2") để nguyên: thường là chỗ dẫn của luật, đổi thành dấu thì ra chữ hỏng ("[2] Nghị định này") |
| c (ngoại lệ) | Số thứ tự ý model tự đánh giữa đoạn ("… [3]. 4. Ngày …") là số đầu dòng như "4." đầu dòng — không kiểm như dữ kiện | — |
| b6 | Đầu câu trả lời / giải thích chép dòng nguồn hoặc chỗ dẫn: "Theo / Căn cứ …,", "<loại văn bản> <số hiệu>", tên Điều có trong ngữ cảnh, "—", số khoản "3.", "a)" | Chế độ đo: ghi phần chép, không sửa chữ (đầu vào sạch đã đưa lỗi này về 1/22 với Qwen 2B; sửa chữ dễ làm câu cụt) |
| c | **Mọi con số và ngày** trong câu trả lời phải có trong đoạn trích đã qua kiểm, câu hỏi (kể cả câu trước khi hỏi nối tiếp), mốc thời gian, hoặc dữ kiện code tính. So chuỗi, rồi so **theo giá trị** các con số có đơn vị ("8 triệu" = "8.000.000 đồng"; hai đầu của "từ 5 đến 8 triệu"). Căn cứ của một điểm gồm cả câu dẫn của khoản chứa nó và phần đầu Điều (mức phạt thường nằm ở câu dẫn). Trừ dấu `[n]`, số của chỗ dẫn ("khoản 1 Điều 9", số hiệu văn bản), số thứ tự đầu dòng. Ngày đầy đủ và câu "ngày X là thứ Y" kiểm nguyên ngày | Gắn cờ "con số chưa có căn cứ" (hiện cả khi mở lại hội thoại); thứ trong tuần ghi sai cạnh một ngày đủ năm → code sửa |
| c3 | Ký tự ngoài chữ Latin / tiếng Việt (chữ Hán, Kirin…) lọt vào câu trả lời; dấu giữ chỗ `[n]` chép nguyên từ hướng dẫn; dấu căn cứ trong ngoặc lồng `[[2]]` (gộp thành `[2]`) | Bỏ ký tự / dấu đó, ghi lại |
| d | Không tìm được đoạn nào, hoặc không trích dẫn nào đối chiếu đạt (cờ `co_can_cu` của model không quyết: model 2B ghi false ở 5/22 câu có trích dẫn đạt) | Không tìm được thì không gọi model. Kết luận là câu mẫu "Chưa tìm thấy quy định khớp…" kèm gợi ý hỏi rõ hơn; không hiện chữ model đoán, không hiện trích dẫn |
| h | Tin nhắn không phải câu hỏi thuế (lời gọi phân tích: `chao`, `ung_dung`, `khac`) | Câu trả lời mẫu theo loại, không tìm, không gọi model viết. Lời gọi phân tích lỗi → coi là câu hỏi thuế, một ý là câu gốc |
| e | Nhãn hết hiệu lực, bị thay / chấm dứt, công văn, OCR, cách ly lấy theo dữ liệu, không theo lời model | — |
| f | Model quá giờ hoặc lỗi — Cloudflare / Groq / OpenRouter (mạng, hết lượt miễn phí, token, quá tốc độ, máy chủ, bộ lọc nội dung, không còn nhà cung cấp hợp chính sách dữ liệu) hoặc `llama-server` (`LLM_TIMEOUT_SECONDS`) | Cloudflare lỗi → Groq → OpenRouter, câu trả lời ghi rõ; mọi nơi lỗi → báo người hỏi tầng nào lỗi, không trả câu dở (`thanh-phan/luong-tra-loi.md`, Gọi model) |
| f2 | Đầu ra của model ngoài sai JSON schema (kiểu, `required`, `enum` mã khối, số phần tử) hoặc bị cắt vì `max_tokens` — Workers AI / OpenRouter chỉ "cố gắng" theo schema | Thử lại 1 lần trên cùng nơi — không stream để nhà cung cấp ép JSON, kèm lỗi lần trước — rồi nơi kế tiếp |

**Ba tầng, cô lập lỗi:** mỗi phép kiểm ghi một dòng cùng dạng vào `guardrail_checks` — tầng, tên, đạt hay không, hành động đã làm, chi tiết. Tầng 1 *hành vi theo ý định* (có căn cứ, b3, b4); tầng 3 *trường hợp biên* (a, b, b2, b5, c). Bộ đo đếm số câu không đạt theo từng phép kiểm (`guardrail_khong_dat`, dạng `tầng:tên`) → biết lỗi nằm ở tầng nào, sửa đúng bước đó. Quy tắc sửa: lỗi lặp lại ở nhiều câu thì sửa bằng một quy tắc đúng với mọi văn bản (cấu trúc luật, giá trị, đơn vị), không viết quy tắc chỉ khớp một câu hỏi.

### Kiểm ủng hộ bằng model (chỉ ghi lại)

Câu có dấu `[n]` và khối nó dẫn đưa cho một model khác model viết: khối có nói điều đó không (`check_support.py`) — bắt lỗi *misgrounded* [Magesh] mà so chữ, so số không thấy. Chưa có nhãn của người nên chưa được chặn hay gắn cờ; kết quả dùng để chọn câu cho người đọc lại. Đo trên gói đã lưu: `python -m app.answer.check_support <thư mục của --luu-goi>`.

### Bài đo cả luồng

`python -m app.answer.measure_answers [--out file.json] [--luu-goi thư_mục]` — chạy đủ luồng trả lời (model, guardrail thật, không ghi database) trên bộ câu của mục 3. Chỉ số: câu có ít nhất một trích dẫn đạt, câu dẫn đúng văn bản cần có, trích dẫn bị bỏ, link căn cứ trỏ sai văn bản (phải bằng 0), câu đầu trả lời thẳng, câu đầu còn chép dòng nguồn / chỗ dẫn (sau mọi guardrail), số từ, token vào / ra của lần gọi viết, giây tới khi kết luận bắt đầu hiện, thời gian trung bình / chậm nhất, câu lỗi. Đo tốc độ thì tắt bộ nhớ đệm prompt của `llama-server` (`--cache-ram 0`): chạy lại cùng ngữ cảnh thì server lấy prompt từ bộ nhớ, số giây không thật. Đổi prompt, model, cách đưa ngữ cảnh → chạy lại, so với số đo hiện tại (quy tắc bất biến số 10). File `--out` để ngoài repo.

### Bài đo theo tầng

Mỗi tầng dùng model có bài đo riêng trên **đầu vào cố định**, để sửa prompt một tầng không lẫn với thay đổi ở tầng khác:

- `measure_answers --luu-goi <thư mục>` ghi khung, gói ngữ cảnh (`ContextPackage`) và bản nháp của từng câu.
- `python -m app.answer.measure_writing <thư mục>` chạy lại tầng viết + tầng kiểm trên các gói đó (không hiểu lại, không tìm lại) — cùng chỉ số với bài đo cả luồng. `--chi-kiem`: chỉ tầng kiểm trên bản nháp đã lưu, không gọi model (đổi guardrail). `--ngan-sach N`: đóng gói lại với N ký tự ngữ cảnh rồi viết.
- **Lượt đo dùng chung lượt miễn phí với người hỏi.** Một lượt đủ bộ (22 câu, câu mẹ đã chấm, 16 tin nhắn) khoảng 4.600 trong 10.000 neuron một ngày; quá lượt thì cả app có thể mất Cloudflare tới khoảng một ngày. Trong 24 giờ chỉ đo tối đa nửa số lượt; đổi một tầng thì đo riêng tầng đó trên gói đã lưu.
- Mọi bài đo ghi **phiên bản prompt** của từng lời gọi (`call_model.prompt_version`: băm prompt hệ thống + `response_format` lấy từ request) — prompt nằm nguyên trong `model_calls.request`, không có cột phiên bản riêng.

**Chọn model ở mỗi nơi gọi:** đo trên máy chủ (database đầy đủ), mỗi lần một nơi gọi (`LLM_PROVIDERS=cloudflare`, `groq` hoặc `openrouter`) để lỗi không bị nơi dự phòng che: `measure_routes`, `measure_answers` trên 22 câu, cùng bộ câu mẹ đã chấm Sai / Chưa đủ (file riêng, không lên git — câu thật của người dùng). Thử lần lượt từ model rẻ nhất (nhiều lượt miễn phí nhất); model đầu tiên đạt thì dừng. Đạt khi không xấu hơn mốc Qwen3.5-2B quá nhiễu (1 câu): trích dẫn đạt ≥ 20/22, dẫn đúng văn bản ≥ 20/22, link sai 0, câu lỗi 0, định tuyến ≥ 15/16, f2 không đạt ≤ 1/22; câu của mẹ do người đọc chấm. Cột `model` của mỗi câu cho biết câu nào đã chuyển sang model dự phòng. Model dự phòng đo cùng ngưỡng. Groq: 200.000 token/ngày vừa một bộ 22 câu (~120.000 token), câu của mẹ đo ngày khác. OpenRouter: gói miễn phí 50 lượt/ngày nên bộ 22 câu (~60 lượt) phải chia hai ngày, hoặc đo nửa bộ.

**Model trên CPU không cho cùng chữ giữa hai lần chạy**, dù seed cố định và prompt giống hệt: cùng code, hai lần đo → 2/22 kết luận giống từng chữ; câu có trích dẫn đạt 12 rồi 13. Vì vậy so **chỉ số**, không so từng chữ; chênh 1 câu trên bộ 22 câu là nhiễu. Thay đổi chỉ chuyển code thì kiểm bằng số token đưa vào model (phải giống hệt từng câu) cộng chỉ số nằm trong khoảng nhiễu.

### Phân loại lỗi khi câu trả lời sai

So từng bước với nhãn theo thứ tự, ghi vào **loại đầu tiên** sai:

| Loại | Nhận ra bằng | Sửa ở đâu |
|---|---|---|
| Lấy sai thông tin | Mốc / loại thuế / loại câu hỏi khác nhãn | Quy tắc, classifier |
| Tìm sai | Điều đúng không trong 5 Điều đưa model | Tìm kiếm |
| Suy luận sai | Điều đúng có trong ngữ cảnh, kết luận sai | Prompt, schema, cách đưa ngữ cảnh |
| Bịa | Mệnh đề không có trong ngữ cảnh [RAGChecker] | Prompt, guardrail |

### Thông số lấy mẫu

Theo model (`config.SAMPLING_BY_MODEL`, chọn theo model sẽ gọi): Qwen3.5 temperature 0,4, top_p 0,8, top_k 20. Model trên Cloudflare theo model card, tắt suy luận khi tắt được (`config.CLOUDFLARE_EXTRA_BODY_BY_MODEL`): Gemma 4 26B 1,0 / 0,95 (`enable_thinking: false`); gpt-oss-120b (cả trên Groq) 1,0 / 1,0, suy luận không tắt được → `reasoning_effort: low` và thêm 1.024 token vào `max_tokens` cho phần suy luận; Qwen3.8 27B 0,7 / 0,8 (`enable_thinking: false`). Workers AI không nhận `top_k` cho Gemma 4 / Qwen3.8. OpenRouter: Gemma 4 26B `:free` 1,0 / 0,95 (suy luận mặc định tắt — trang models của OpenRouter; nhà cung cấp Google AI Studio không nhận `top_k`). Seed cố định, không phạt lặp, giới hạn `max_tokens`. Căn cứ cho Qwen: hỏi đáp trên tài liệu với 35 model mở, T=0 chỉ chính xác hơn ~2 điểm % nhưng lặp vô tận nhiều hơn hẳn; "a moderate temperature (T=0.4 or T=0.7) often provides the best balance" [Roig]. `top_p`/`top_k` theo model card Qwen3.5 (không suy luận). Không dùng `presence_penalty`: phạt lặp có thể đổi chữ trong đoạn trích. Phân loại dùng T=0. Còn phải đo T = 0 / 0,4 / 0,7 trên tập kiểm định.

### Bài đo ngoại tuyến

- **Mức mệnh đề:** faithfulness, response relevancy, context precision / recall [RAGAS]; hallucination, noise sensitivity, context utilization [RAGChecker].
- **Mức trích dẫn:** citation recall, citation precision [ALCE] (dùng công thức; việc chấm "đoạn có ủng hộ câu không" giao giám khảo).
- **Mức pháp lý — mẹ chấm** (nhãn của [Magesh], là nút trên giao diện): **Đúng** (accurate) · **Sai** (hallucinated / misgrounded) · **Chưa đủ** (incomplete / ungrounded). Chỉ số chính: tỷ lệ sai trên bộ câu hỏi kiểm tra.
- **Phụ:** BERTScore với đáp án mẹ duyệt [BERTScore] — không thay kiểm con số.
- **Dữ liệu:** bộ câu hỏi kiểm tra từ câu thật của mẹ, có câu trả lời tham chiếu và Điều đúng do mẹ duyệt, gồm cả câu kho không có căn cứ.
- **Công cụ:** `ragas`, RAGChecker (Apache-2.0) — prompt viết cho tiếng Anh, phải thử trên tiếng Việt trước; cài nhóm phụ thuộc riêng, không lẫn vào app, khi người dùng đồng ý.

## Số đo hiện tại

| Đo gì | Kết quả |
|---|---|
| Bộ tách so với markup cổng | Điều 99,8% · khoản 98,1% · điểm 98,0% |
| Cắt theo đề mục (văn bản không có Điều) | Độ phủ 96,4%; nhãn mục có thể sai ở 35/571 văn bản (số La Mã hai cấp, đánh trùng số) |
| Model phân loại dòng (lớp 4) so với regex | F1 trung bình 0,961 so với 0,982 → giữ regex |
| Tika so với pypdf (PDF) | Chữ hợp lệ 95,0% so với 90,4% |
| Văn bản cách ly | 84 |
| Bộ ca lỗi cố định | 16/16 đạt |
| Quan hệ thay thế đọc từ chữ, so với ngày hết hiệu lực của cổng | Khớp ngày 108/113 (96%) |
| Kéo Điều dẫn chiếu (mẫu 300 đoạn) | Tìm được Điều đích 98% |
| Đọc khoảng số trong chữ luật (`find_ranges`, 17.024 Điều chữ gốc, 28/12/2026) | 0 khoảng vô lý (đầu dưới ≥ đầu trên) trên 5.689 khoảng; văn bản từ 2019: đọc 359 khoảng hai đầu, sót 3 dòng, đều không phải khoảng tiền / ngày ("từ 10 đến 100 lao động") |
| Câu gọi tên văn bản bằng số hiệu (7 câu thử, tầng tìm, máy chủ, 28/12/2026) | Ra đúng văn bản, Điều hoặc khoản tuyên bố hết hiệu lực 7/7 (chỉ tìm theo nội dung: 1/7) |
| Tìm kiếm, 22 câu (recall@5 / MRR@10 / recall@20; máy chủ, 27/12/2026, bộ câu đã nhận Điều tương ứng của 162/2026/VBHN-LQ-VPQH) | Từ khoá 0,364 / 0,305 / 0,500 · theo nghĩa 0,909 / 0,786 / 0,909 · **kết hợp 0,909 / 0,661 / 0,909** (lần đo trước, trên database cũ hơn: kết hợp MRR@10 0,683, từ khoá 0,297 / recall@20 0,455 — chưa tìm nguyên nhân MRR kết hợp giảm) |
| Tìm bằng nhiều cách viết, câu một ý (34 câu: bộ 22 câu, câu thật, câu thử hạn nộp; máy chủ, 28/12/2026) | Câu có Điều đúng trong các Điều đưa model: chỉ câu viết lại 24/34 → thêm câu gốc và câu tìm ngắn đã bỏ cụm thời gian **30/34**, không câu nào mất Điều đúng. Cách gộp được chọn trên chính các câu này nên con số lạc quan |
| Chọn khối và chia ngân sách (24 khối luật cần có của 11 câu, đối chiếu tay; tầng đóng gói, không gọi model, 28/12/2026) | Đếm từ chung, chia đều, 6.500 ký tự: 7/24 · chia đều, 9.000: 12/24 · BM25 + cộng khoản 1, chia theo 1/√r, 6.500: 13/24, **9.000: 17/24**, 12.000: 17/24. Sáu khối còn thiếu thuộc một Điều liệt kê dài ở hạng 5, một khối do tìm kiếm không ra Điều. Chọn trên chính các câu này |
| Cả luồng, 22 câu, Qwen3.5-2B (`measure_answers`, 29/11/2026) | Có trích dẫn đạt 21/22 · dẫn đúng văn bản **21/22** · trích dẫn bị bỏ 0 · link căn cứ sai 0 · token 3.009 vào / 288 ra (prompt hệ thống ~480 token lấy từ bộ nhớ đệm của llama-server). Ngân sách 5.000 ký tự: 17/22; bỏ `y` của căn cứ: 16–17/22 → giữ 6.500 và `y` |
| Cả luồng, 22 câu, Gemma 4 26B trên Cloudflare Workers AI (`LLM_PROVIDERS=cloudflare`, máy chủ, 27/12/2026) | Có trích dẫn đạt **21/22** · dẫn đúng văn bản **20/22** (bộ câu đã nhận Điều tương ứng của bản hợp nhất 162/2026/VBHN-LQ-VPQH là đúng — cùng số và tên Điều với Luật 108/2025/QH15; bản hợp nhất nạp 30/11/2026, sau mốc đo Qwen) · câu lỗi 0 · link căn cứ sai 0 · trung bình **13,8 giây** một câu, kết luận hiện ở giây 12,5 (Qwen3.5-2B trên CPU: ~100 giây) · token 3.547 vào / 244 ra. Lần đo đầu: 2 câu lỗi vì model trả lại chính JSON Schema → thêm đối tượng mẫu và thử lại không stream (Gọi model). Hai câu sai thật: gia hạn nộp thuế (dẫn văn bản OCR, bị bỏ), tiền lương (dẫn 03/VBHN-VPQH — bản hợp nhất Luật Thuế TNCN cũ chưa mang nhãn hết hiệu lực). 7 câu người dùng đã chấm Sai / Chưa đủ: 0 lỗi, 6/7 có trích dẫn đạt — người đọc chấm |
| Lời gọi phân tích của Gemma 4 26B, 16 tin nhắn, bật so với tắt suy nghĩ (28/12/2026) | Đúng loại 16/16 cả hai; trung bình 27,3 giây (chậm nhất 74,5) so với 6,4 giây → tắt |
| Định tuyến, 16 tin nhắn, Gemma 4 26B trên Cloudflare (27/12/2026) | Đúng loại 16/16 · trung bình 4,5 giây |
| Định tuyến, 16 tin nhắn (`measure_routes`: than phiền, chào, ngoài thuế, viết tắt, hỏi nối tiếp, 3 câu thật) | Đúng loại 16/16 · câu viết lại đủ chữ cần có 16/16 · ~2 giây trên laptop. Model tự thêm con số ("hkd nộp thuế ntn" → "…100 triệu đồng") → code bỏ bản viết lại. Recall@5 tìm bằng câu viết lại = câu gốc (20/22) |
| Đầu vào sạch so với ngữ cảnh cũ (cùng model nhỏ, cùng 22 câu) | Câu đầu chép dòng nguồn / mã khối 15/22 → 1/22 · token −18% vào, −23% ra · kết luận hiện sớm hơn ~20%. Thay đổi: nguồn trong thuộc tính thẻ thay cho dòng `<nguon>` dạng câu (có ghi chú, dấu `[4]` giả), bỏ nhãn "3." / "a)" / "Điều 13." đầu khối, ngân sách 6.500 ký tự chia kiểu rót nước, `y` của căn cứ ≤ 60 ký tự, giải thích ≤ 500 ký tự, b6 |
| Framework cho Qwen3.5-2B, CPU 4 luồng, 2 request viết thật (~3.300 token vào) | **llama.cpp Q4_K_M:** đọc 130 / viết 16–18 token/giây, JSON schema đúng · `-ub 2048`: không nhanh hơn · OpenVINO GenAI 2026.4 int4: đọc 35 / viết 11 token/giây (chậm 2,6–3 lần cả câu) · OpenVINO + MTP: chỉ chạy greedy → lặp tới hết 1.500 token, JSON hỏng · ONNX Runtime GenAI: chưa hỗ trợ ổn định Qwen3.5 (kiến trúc lai Gated DeltaNet) |
| Đoán trước trong llama.cpp (Qwen3.5, CPU) | `ngram-simple`: viết +29% ở câu chép nguyên văn nhiều, −8 đến −11% ở câu khác → không chắc có lợi · `draft-mtp`: viết nhanh hơn 15–52% nhưng thêm ~1,4 GB RAM → không vừa máy 8 GB |
| RAM trên CPU | embedding 0,75 GB |

## Nguồn

- **[RAGAS]** Es và cộng sự. *Ragas: Automated Evaluation of Retrieval Augmented Generation.* arXiv:2309.15217. https://arxiv.org/abs/2309.15217
- **[ALCE]** Gao và cộng sự. *Enabling Large Language Models to Generate Text with Citations.* EMNLP 2023. https://arxiv.org/abs/2305.14627
- **[RAGChecker]** Ru và cộng sự. *RAGChecker: A Fine-grained Framework for Diagnosing Retrieval-Augmented Generation.* https://arxiv.org/abs/2408.08067
- **[ARES]** Saad-Falcon và cộng sự. *ARES: An Automated Evaluation Framework for RAG Systems.* NAACL 2024. https://arxiv.org/abs/2311.09476
- **[Magesh]** Magesh và cộng sự. *Hallucination-Free? Assessing the Reliability of Leading AI Legal Research Tools.* https://arxiv.org/abs/2405.20362
- **[Zheng]** Zheng và cộng sự. *Judging LLM-as-a-Judge with MT-Bench and Chatbot Arena.* NeurIPS 2023. https://arxiv.org/abs/2306.05685
- **[OHRBench]** Zhang và cộng sự. *OCR Hinders RAG.* ICCV 2025. https://arxiv.org/abs/2412.02592
- **[Neudecker]** Neudecker và cộng sự. *A survey of OCR evaluation tools and metrics.* HIP '21. https://doi.org/10.1145/3476887.3476888
- **[OCR-D]** Đặc tả đánh giá OCR-D. https://ocr-d.de/en/spec/ocrd_eval
- **[BEIR]** Thakur và cộng sự. *BEIR: A Heterogenous Benchmark for Zero-shot Evaluation of Information Retrieval Models.* NeurIPS 2021. https://arxiv.org/abs/2104.08663
- **[BERTScore]** Zhang và cộng sự. *BERTScore: Evaluating Text Generation with BERT.* ICLR 2020. https://arxiv.org/abs/1904.09675
- **[Roig]** JV Roig. *How Much Do LLMs Hallucinate in Document Q&A Scenarios?* arXiv:2603.08274, 2026. https://arxiv.org/abs/2603.08274
- **[Guo]** Guo và cộng sự. *On Calibration of Modern Neural Networks.* ICML 2017. https://arxiv.org/abs/1706.04599
