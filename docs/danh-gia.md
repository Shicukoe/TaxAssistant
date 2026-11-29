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
- **Tách câu nhiều ý:** câu tách ra chỉ dùng để tìm; tách hỏng thì tìm bằng cả câu. Bài đo tạm: tỷ lệ mảng luật cần có được ít nhất một Điều đúng, trước và sau khi tách.

## 5. Viết câu trả lời

Công đoạn rủi ro nhất: các công cụ tra cứu luật thương mại dùng RAG vẫn ảo giác 17–33% [Magesh].

### Guardrail khi chạy

| | Kiểm | Không đạt thì |
|---|---|---|
| a | Đoạn trích là **chữ gốc của khối theo mã** model ghi, code cắt từ đoạn đã lưu — vẫn kiểm lại khớp từng chữ với đoạn đã lưu trước khi hiện | Bỏ đoạn trích |
| b | Mã khối phải thuộc danh sách mã đã đưa cho câu hỏi này — grammar JSON schema ép từ đầu (`enum`); code kiểm lại | Bỏ trích dẫn |
| b2 | Dấu `[n]` trong câu trả lời phải trỏ tới căn cứ có thật (1 ≤ n ≤ số căn cứ) | Bỏ dấu sai |
| b3 | Câu đầu (`tra_loi`) trả lời thẳng theo ý định (`xac_nhan`: Đúng / Chưa đúng / Chưa đủ căn cứ; `muc_phat`, `dinh_muc`: có con số; `thoi_han`: có ngày hoặc thời hạn) | Chế độ đo: ghi `cau_dau_thang`, chưa chặn |
| b4 | Có dữ kiện khoảng (`<du_kien>`) mà câu trả lời không dẫn khối khớp khoảng | Chế độ đo |
| b5 | Model ghi mã khối vào chữ ("theo khoản 1.4.a") | Đổi thành dấu `[n]`; mã chưa có trong căn cứ thì thêm vào. Mã chỉ là một số chỉ nhận khi đứng sau "khoản / điểm / khối / mã / đoạn" |
| b6 | Đầu câu trả lời / giải thích chép dòng nguồn hoặc chỗ dẫn: "Theo / Căn cứ …,", "<loại văn bản> <số hiệu>", tên Điều có trong ngữ cảnh, "—", số khoản "3.", "a)", dấu `[n]` đứng đầu (thường do b5 đổi "Theo Điều 1.4.a," thành "[1],") | Sửa tất định: bỏ phần chép, dấu `[n]` chuyển về cuối câu đầu, viết hoa chữ đầu; ghi phần đã bỏ. Nhận diện bằng nhãn và tên Điều của chính câu hỏi đó, không theo danh sách câu cố định |
| c | **Mọi con số và ngày** trong câu trả lời phải có trong đoạn trích đã qua kiểm, câu hỏi, mốc thời gian, hoặc dữ kiện code tính. So chuỗi, rồi so **theo giá trị** các con số có đơn vị ("8 triệu" = "8.000.000 đồng"; hai đầu của "từ 5 đến 8 triệu"). Căn cứ của một điểm gồm cả câu dẫn của khoản chứa nó và phần đầu Điều (mức phạt thường nằm ở câu dẫn). Trừ dấu `[n]`, số của chỗ dẫn ("khoản 1 Điều 9", số hiệu văn bản), số thứ tự đầu dòng. Ngày đầy đủ và câu "ngày X là thứ Y" kiểm nguyên ngày | Gắn cờ "con số chưa có căn cứ" (hiện cả khi mở lại hội thoại); thứ trong tuần ghi sai cạnh một ngày đủ năm → code sửa |
| c3 | Ký tự ngoài chữ Latin / tiếng Việt (chữ Hán, Kirin…) lọt vào câu trả lời; dấu giữ chỗ `[n]` chép nguyên từ hướng dẫn | Bỏ ký tự / dấu đó, ghi lại |
| d | Không tìm được đoạn nào | Không gọi model; trả "không có căn cứ" |
| e | Nhãn hết hiệu lực, bị thay / chấm dứt, công văn, OCR, cách ly lấy theo dữ liệu, không theo lời model | — |
| f | `llama-server` quá giờ (`LLM_TIMEOUT_SECONDS`) hoặc lỗi | Báo lỗi rõ, không trả câu dở |
| g | **Mỗi câu kết luận được khoản chứa trích dẫn ủng hộ** — cách AlignScore [AlignScore] với NLI đa ngôn ngữ [mDeBERTa-NLI]: ngữ cảnh cắt đoạn ~350 token, mỗi câu lấy P(entailment) cao nhất trên 3 đoạn gần nhất, dừng sau 60 giây | Chế độ đo (`NLI_WARNINGS_VISIBLE=false`): chấm và lưu điểm, chưa hiện cảnh báo — điểm câu đúng và câu sai đối tượng còn chồng nhau, chưa có ngưỡng |

**Ba tầng, cô lập lỗi:** mỗi phép kiểm ghi một dòng cùng dạng vào `guardrail_checks` — tầng, tên, đạt hay không, hành động đã làm, chi tiết. Tầng 1 *hành vi theo ý định* (có căn cứ, b3, b4); tầng 2 *ngữ nghĩa* (g); tầng 3 *trường hợp biên* (a, b, b2, b5, c). Bộ đo đếm số câu không đạt theo từng phép kiểm (`guardrail_khong_dat`, dạng `tầng:tên`) → biết lỗi nằm ở tầng nào, sửa đúng bước đó. Quy tắc sửa: lỗi lặp lại ở nhiều câu thì sửa bằng một quy tắc đúng với mọi văn bản (cấu trúc luật, giá trị, đơn vị), không viết quy tắc chỉ khớp một câu hỏi.

### Bài đo cả luồng

`python -m app.answer.measure_answers [--out file.json]` — chạy đủ luồng trả lời (model, guardrail thật, không ghi database) trên bộ câu của mục 3. Chỉ số: câu có ít nhất một trích dẫn đạt, câu dẫn đúng văn bản cần có, trích dẫn bị bỏ, link căn cứ trỏ sai văn bản (phải bằng 0), thời gian trung bình / chậm nhất, câu lỗi. Đổi prompt, model, cách đưa ngữ cảnh → chạy lại, so với số đo hiện tại (quy tắc bất biến số 10). File `--out` để ngoài repo.

**Model trên CPU không cho cùng chữ giữa hai lần chạy**, dù seed cố định và prompt giống hệt: LFM3-1.7B, cùng code, hai lần đo → 2/22 kết luận giống từng chữ; câu có trích dẫn đạt 12 rồi 13. Vì vậy so **chỉ số**, không so từng chữ; chênh 1 câu trên bộ 22 câu là nhiễu. Thay đổi chỉ chuyển code thì kiểm bằng số token đưa vào model (phải giống hệt từng câu) cộng chỉ số nằm trong khoảng nhiễu.

### Phân loại lỗi khi câu trả lời sai

So từng bước với nhãn theo thứ tự, ghi vào **loại đầu tiên** sai:

| Loại | Nhận ra bằng | Sửa ở đâu |
|---|---|---|
| Lấy sai thông tin | Mốc / loại thuế / loại câu hỏi khác nhãn | Quy tắc, classifier |
| Tìm sai | Điều đúng không trong 5 Điều đưa model | Tìm kiếm |
| Suy luận sai | Điều đúng có trong ngữ cảnh, kết luận sai | Prompt, schema, cách đưa ngữ cảnh |
| Bịa | Mệnh đề không có trong ngữ cảnh [RAGChecker] | Prompt, guardrail |

### Thông số lấy mẫu

Theo model (`config.SAMPLING_BY_MODEL`, chọn theo `LLM_MODEL`): Qwen3.5 temperature 0,4, top_p 0,8, top_k 20; LFM3-1.7B temperature 0,1, top_p 1,0, top_k 50 (hướng dẫn của Liquid AI). Seed cố định, không phạt lặp, giới hạn `max_tokens`. Căn cứ cho Qwen: hỏi đáp trên tài liệu với 35 model mở, T=0 chỉ chính xác hơn ~2 điểm % nhưng lặp vô tận nhiều hơn hẳn; "a moderate temperature (T=0.4 or T=0.7) often provides the best balance" [Roig]. `top_p`/`top_k` theo model card Qwen3.5 (không suy luận). Không dùng `presence_penalty`: phạt lặp có thể đổi chữ trong đoạn trích. Phân loại dùng T=0. Còn phải đo T = 0 / 0,4 / 0,7 trên tập kiểm định.

### Bài đo ngoại tuyến

- **Mức mệnh đề:** faithfulness, response relevancy, context precision / recall [RAGAS]; hallucination, noise sensitivity, context utilization [RAGChecker].
- **Mức trích dẫn:** citation recall, citation precision [ALCE] (dùng công thức; việc chấm "đoạn có ủng hộ câu không" giao giám khảo).
- **Mức pháp lý — mẹ chấm** (nhãn của [Magesh], là nút trên giao diện): **Đúng** (accurate) · **Sai** (hallucinated / misgrounded) · **Chưa đủ** (incomplete / ungrounded). Chỉ số chính: tỷ lệ sai trên bộ câu hỏi kiểm tra.
- **Phụ:** BERTScore với đáp án mẹ duyệt [BERTScore] — không thay kiểm con số; tỷ lệ câu kết luận qua guardrail g, sau khi đã đo độ khớp với nhãn của mẹ.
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
| Tìm kiếm, 22 câu (recall@5 / MRR@10 / recall@20) | Từ khoá 0,364 / 0,297 / 0,455 · theo nghĩa 0,909 / 0,786 / 0,909 · **kết hợp 0,909 / 0,683 / 0,909** |
| Cả luồng, 22 câu, LFM3-1.7B, CPU 4 luồng (`measure_answers`) | Trích bằng mã khối: có trích dẫn đạt **22/22** · dẫn đúng văn bản 19/22 · trích dẫn bị bỏ 0 · câu đầu trả lời thẳng 20/20 · link căn cứ sai 0 · trung bình 58 giây, chậm nhất 79 giây. Lỗi theo tầng: g 15 câu (chưa có ngưỡng), b5 11 câu (mã khối trong chữ — đã đổi thành `[n]`), c 6 câu. Trước khi trích bằng mã: 12–13/22, 11–12/22, 62 trích dẫn bị bỏ, 35 giây |
| Cả luồng, 22 câu, Qwen3.5-4B, GPU (`measure_answers`) | Trích bằng mã khối: có trích dẫn đạt 22/22 · dẫn đúng văn bản **21/22** · trích dẫn bị bỏ 0 · câu đầu trả lời thẳng 18/20 · 10 giây trung bình. Trước khi trích bằng mã: 18/22, 16/22, 25 trích dẫn bị bỏ |
| Guardrail g, ONNX float32 so với PyTorch (51 cặp thật) | Lệch 0,0000; int8 đổi kết quả 17–35/51 cặp → không dùng |
| Guardrail g, câu đúng so với câu sai đối tượng | 0,806 so với 0,780 — chồng nhau, chưa đặt được ngưỡng |
| Tốc độ CPU 4 luồng (laptop, llama-bench) | Qwen3.5-4B đọc 46 / viết 5,7 token/giây · Qwen3.5-2B 127 / 16 |
| Một câu trên CPU 4 luồng, 4B (gửi lại request thật) | 2.128 token ngữ cảnh + 584 token viết: 130 giây · 6.397 + 1.938: 487 giây |
| RAM trên CPU | `llm` 4B (ngữ cảnh 16K) 4,5 GB · NLI 1,3 GB, đỉnh 2,0 GB · embedding 0,75 GB |
| Đoán trước trên CPU, Qwen3.5-4B (3 request thật) | `ngram-simple`: viết +29% ở câu chép nguyên văn nhiều, −8 đến −11% ở câu khác, +0,5 GB RAM · `draft-mtp` (lớp MTP tự xuất, 804 MB): viết +15 đến +52%, đoán trúng ~75%, RAM đỉnh 5,9 GB |
| Cả luồng, 22 câu, CPU, ngữ cảnh sạch (nguồn trong thuộc tính thẻ, bỏ nhãn đầu khối, ngân sách 6.500 rót nước, `y` ≤ 60 ký tự) | LFM3-1.7B: có trích dẫn đạt 21/22 · đúng văn bản 18/22 · câu đầu chép dòng nguồn 1/22 (ngữ cảnh cũ: 15/22) · token 3.240 vào / 305 ra (cũ 3.952 / 394) — nhưng vẫn chép nguyên câu luật thay vì trả lời bằng lời. **Qwen3.5-2B:** 21/22 · **20/22** · chép nguồn 1/22 · 3.058 / 323 token · câu trả lời ngắn, tự nhiên ("Bị phạt từ 8 đến 15 triệu đồng.") |
| Framework cho Qwen3.5-2B, CPU 4 luồng, 2 request viết thật (~3.300 token vào) | **llama.cpp Q4_K_M:** đọc 130 / viết 16–18 token/giây, JSON schema đúng · `-ub 2048`: không nhanh hơn · OpenVINO GenAI 2026.4 int4: đọc 35 / viết 11 token/giây (chậm 2,6–3 lần cả câu) · OpenVINO + MTP: chỉ chạy greedy → lặp tới hết 1.500 token, JSON hỏng · ONNX Runtime GenAI: chưa hỗ trợ ổn định Qwen3.5 (kiến trúc lai Gated DeltaNet) |
| LFM3-1.7B so với Qwen3.5-4B, CPU 4 luồng, cùng 3 request | Nhanh hơn 2–3,7 lần (31–133 giây so với 59–487 giây), RAM 2,05 GB so với 4,5 GB; nhưng trích nguyên văn 1/6 so với 10/14 (chép cả dòng tiêu đề đoạn vào trích dẫn, tóm tắt thay vì trích), `co_can_cu` mâu thuẫn với kết luận; bật suy luận thì hết 4.000 token chưa ra câu trả lời |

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
- **[AlignScore]** Zha và cộng sự. *AlignScore: Evaluating Factual Consistency with A Unified Alignment Function.* ACL 2023. https://github.com/yuh-zha/AlignScore
- **[mDeBERTa-NLI]** Moritz Laurer. `MoritzLaurer/mDeBERTa-v3-base-xnli-multilingual-nli-2mil7` (MIT; XNLI tiếng Việt 0,793). https://huggingface.co/MoritzLaurer/mDeBERTa-v3-base-xnli-multilingual-nli-2mil7
- **[BERTScore]** Zhang và cộng sự. *BERTScore: Evaluating Text Generation with BERT.* ICLR 2020. https://arxiv.org/abs/1904.09675
- **[Roig]** JV Roig. *How Much Do LLMs Hallucinate in Document Q&A Scenarios?* arXiv:2603.08274, 2026. https://arxiv.org/abs/2603.08274
- **[Guo]** Guo và cộng sự. *On Calibration of Modern Neural Networks.* ICML 2017. https://arxiv.org/abs/1706.04599
