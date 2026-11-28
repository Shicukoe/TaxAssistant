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
| a | Mỗi đoạn trích khớp **từng chữ** với đoạn đã lưu (chỉ khác khoảng trắng). Model chép thêm dòng nguồn của đoạn ("[1] Thông tư … — Điều …:") hoặc dòng tên Điều ("Điều 13. Xử phạt …:", kèm nhãn "1." / "a)" ngay sau) vào đầu trích dẫn thì bỏ phần đó trước khi so; phần chữ luật còn lại vẫn phải khớp từng chữ, liền một mạch | Bỏ đoạn trích |
| b | Đoạn được dẫn phải thuộc các đoạn đã tìm cho câu hỏi; ghi nhầm số đoạn mà chữ khớp đúng một đoạn khác → đổi về đoạn đó | Bỏ trích dẫn |
| c | **Mọi con số và ngày** trong kết luận phải có trong đoạn trích đã qua kiểm, câu hỏi, mốc thời gian, hoặc lịch do code tính. Trừ số của chỗ dẫn ("khoản 1 Điều 9", số hiệu văn bản) và số thứ tự đầu dòng. Ngày đầy đủ và câu "ngày X là thứ Y" kiểm nguyên ngày | Gắn cờ "con số chưa có căn cứ" (hiện cả khi mở lại hội thoại) |
| d | Không tìm được đoạn nào | Không gọi model; trả "không có căn cứ" |
| e | Nhãn hết hiệu lực, bị thay / chấm dứt, công văn, OCR, cách ly lấy theo dữ liệu, không theo lời model | — |
| f | `llama-server` quá giờ (`LLM_TIMEOUT_SECONDS`) hoặc lỗi | Báo lỗi rõ, không trả câu dở |
| g | **Mỗi câu kết luận được khoản chứa trích dẫn ủng hộ** — cách AlignScore [AlignScore] với NLI đa ngôn ngữ [mDeBERTa-NLI]: ngữ cảnh cắt đoạn ~350 token, mỗi câu lấy P(entailment) cao nhất trên 3 đoạn gần nhất, dừng sau 60 giây | Chế độ đo (`NLI_WARNINGS_VISIBLE=false`): chấm và lưu điểm, chưa hiện cảnh báo — điểm câu đúng và câu sai đối tượng còn chồng nhau, chưa có ngưỡng |

### Phân loại lỗi khi câu trả lời sai

So từng bước với nhãn theo thứ tự, ghi vào **loại đầu tiên** sai:

| Loại | Nhận ra bằng | Sửa ở đâu |
|---|---|---|
| Lấy sai thông tin | Mốc / loại thuế / loại câu hỏi khác nhãn | Quy tắc, classifier |
| Tìm sai | Điều đúng không trong 5 Điều đưa model | Tìm kiếm |
| Suy luận sai | Điều đúng có trong ngữ cảnh, kết luận sai | Prompt, schema, cách đưa ngữ cảnh |
| Bịa | Mệnh đề không có trong ngữ cảnh [RAGChecker] | Prompt, guardrail |

### Thông số lấy mẫu

Temperature 0,4, top_p 0,8, top_k 20, seed cố định, không phạt lặp, giới hạn `max_tokens`. Căn cứ: hỏi đáp trên tài liệu với 35 model mở, T=0 chỉ chính xác hơn ~2 điểm % nhưng lặp vô tận nhiều hơn hẳn; "a moderate temperature (T=0.4 or T=0.7) often provides the best balance" [Roig]. `top_p`/`top_k` theo model card Qwen3.5 (không suy luận). Không dùng `presence_penalty`: phạt lặp có thể đổi chữ trong đoạn trích. Phân loại dùng T=0. Còn phải đo T = 0 / 0,4 / 0,7 trên tập kiểm định.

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
| Guardrail g, ONNX float32 so với PyTorch (51 cặp thật) | Lệch 0,0000; int8 đổi kết quả 17–35/51 cặp → không dùng |
| Guardrail g, câu đúng so với câu sai đối tượng | 0,806 so với 0,780 — chồng nhau, chưa đặt được ngưỡng |
| Tốc độ CPU 4 luồng (laptop, llama-bench) | Qwen3.5-4B đọc 46 / viết 5,7 token/giây · Qwen3.5-2B 127 / 16 |
| Một câu trên CPU 4 luồng, 4B (gửi lại request thật) | 2.128 token ngữ cảnh + 584 token viết: 130 giây · 6.397 + 1.938: 487 giây |
| RAM trên CPU | `llm` 4B (ngữ cảnh 16K) 4,5 GB · NLI 1,3 GB, đỉnh 2,0 GB · embedding 0,75 GB |
| Đoán trước trên CPU, Qwen3.5-4B (3 request thật) | `ngram-simple`: viết +29% ở câu chép nguyên văn nhiều, −8 đến −11% ở câu khác, +0,5 GB RAM · `draft-mtp` (lớp MTP tự xuất, 804 MB): viết +15 đến +52%, đoán trúng ~75%, RAM đỉnh 5,9 GB |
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
