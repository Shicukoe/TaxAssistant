# Kế hoạch dựng lại harness trả lời

Trạng thái: **đề xuất, chờ duyệt** (28/11/2026). Làm xong phần nào thì chuyển phần đó vào `architecture.md` / `danh-gia.md` và xoá khỏi đây; xong hết thì xoá file này.

## 1. Vì sao phải làm

Đo LFM3-1.7B trên CPU (4 luồng), cả luồng trả lời, bộ đo 22 câu, ngày 28/11/2026:

| | Khuôn cũ | Khuôn mới (`<doan>`, trích dẫn trước, bỏ dòng tên Điều) |
|---|---|---|
| Câu có ít nhất một trích dẫn đạt | 10/22 | 12/22 |
| Câu dẫn đúng văn bản cần có | 9/22 | 11/22 |
| Trích dẫn bị bỏ | 64 | 65 |
| Thời gian trung bình / chậm nhất | 57 / 83 giây | 35 / 52 giây |

Tốc độ đạt yêu cầu (mẹ chờ tối đa 1–2 phút). Ba gốc lỗi:

1. **Model phải chép lại chữ luật.** Model nhỏ chép kèm dòng nguồn, nối các khoản bằng "…", chép sai số chú thích ("01 tỷ đồng[3]") → trích dẫn bị bỏ → câu trả lời mất căn cứ.
2. **Model phải tự so và tự tính.** Câu "nộp chậm 75 ngày": model tự viết "75 ngày nằm trong khoảng 61–90" rồi vẫn ghi mức phạt 5–8 triệu của khoảng 31–60. Câu "2-11": code đã tính ngày nghỉ và đưa vào prompt, model vẫn viết sai thứ trong tuần.
3. **Không có bước quyết định.** Mọi câu đi cùng một khuôn trả lời. Chưa có chỗ quyết định "thiếu thông tin → hỏi lại", "câu khẳng định → trả lời Đúng / Sai", "hỏi bao nhiêu → phải ra một con số".

Thêm một gốc lỗi tìm thấy khi đọc code: cách đọc ngày, con số, dẫn chiếu điều khoản nằm rải ở 7 file với các biểu thức khác nhau (`find_as_of_date`, `TIME_EXPRESSION`, `SHORT_DATE`/`LONG_DATE`/`DATED`, `NUMBER_RANGE`, `NUMBER_PATTERN`, `REFERENCE`, `REFERENCE_NUMBERS`, `CLAUSE_LABEL`, `NUMBER_PREFIX`). Ví dụ: mốc thời gian chỉ đọc ngày có đủ năm, nên "2-11" không thành mốc dù bước lịch đọc được; khi câu có nhiều mốc thì chỉ lấy mốc sau cùng.

## 2. Nguyên tắc

1. **Model hiểu và chọn; code tính và chép; guardrail quyết định.** Model chọn ý định, chọn khoản làm căn cứ, viết câu kết luận. So khoảng, tính ngày, chép chữ luật, chọn cách xử lý khi kiểm không đạt là việc của code.
2. **Một bộ đọc biểu thức pháp lý dùng cho cả ba phía:** câu hỏi, chữ luật, câu trả lời. So theo **giá trị** đã chuẩn hoá, không so chuỗi: "15 triệu" = "15.000.000 đồng"; "quý III" = "quý 3".
3. **Hiểu thế nào thì hiện ra thế ấy.** Đầu câu trả lời ghi bot đã hiểu câu hỏi ra sao (mốc, con số, văn bản được nhắc). Mẹ đọc sai chỗ nào thấy ngay.
4. **Không chắc thì không đoán.** Mơ hồ → hỏi lại hoặc trả lời nếu–thì cho từng cách hiểu. Không tự sửa chữ của người hỏi.
5. **Guardrail chung trước, quy tắc cứng sau.** Tầng chung bám vào ý định và hành vi của model; quy tắc cứng chỉ cho trường hợp biên đo được.

## 3. Luồng mới

| Bước | Model | Code |
|---|---|---|
| 1. Chuẩn hoá câu hỏi | — | Mục 4: chữ, thời gian, con số, dẫn chiếu, dạng câu |
| 2. Kiểm đầu vào | (giai đoạn 5, tuỳ RAM) phân loại an toàn / prompt injection | Độ dài, phạm vi thuế Việt Nam, chào hỏi, ngày không tồn tại |
| 3. Khung câu hỏi | Một lần gọi, JSON schema: ý định, đối tượng, ý con | Điền trước mọi ô quy tắc làm được; kiểm lại ô model điền (mục 5) |
| 4. Quyết định | — | Tra bảng chính sách theo ý định (mục 6): đủ ô → đi tiếp; thiếu → hỏi lại / nếu–thì; ngoài phạm vi → từ chối |
| 5. Lấy căn cứ | — | Văn bản được nhắc trong câu hỏi → lấy thẳng Điều đó; còn lại tìm theo từng ý con. Chữ sạch, mã khoản (mục 7) |
| 6. Dữ kiện code tính | — | Khoản khớp con số trong câu hỏi, ngày cuối của thời hạn, ngày nghỉ (mục 7) |
| 7. Viết | Prompt theo ý định; ghi **mã khoản** làm căn cứ, không chép chữ | Chèn nguyên văn khoản theo mã |
| 8. Kiểm đầu ra | NLI: câu kết luận có được khoản đã dẫn ủng hộ | Mã khoản có thật; con số / ngày khớp dữ kiện code tính; kết luận lấp đúng ô ý định cần (mục 8) |
| 9. Hành động | — | Theo thang hành động của ý định (mục 8) |

Đồ thị vẫn cố định (LangGraph, không agent). Chỉ hai lời gọi model viết chữ: khung câu hỏi, viết trả lời.

## 4. Chuẩn hoá — phần trọng tâm

Một module duy nhất `app/answer/read_legal_expressions.py`. Mỗi hàm đọc trả về: **giá trị**, **đoạn chữ gốc** (vị trí), **cách hiểu** (để hiện ra), **độ chắc** (`chac` / `suy_ra` / `mo_ho`). Dùng ở: hiểu câu hỏi, chọn khoản, kiểm đầu ra, tách Điều khi nạp dữ liệu (bất biến khoảng).

### 4.1 Chữ

- Unicode NFC cho mọi chữ vào.
- **Chỉ để so khớp** (tìm kiếm, từ khoá), không đổi chữ hiển thị hay chữ trích:
  - dấu thanh kiểu cũ và kiểu mới: "hoá" = "hóa", "thuỷ" = "thủy";
  - i / y: "quí" = "quý", "kì" = "kỳ";
  - gõ không dấu ("thue tncn") khớp bản đã bỏ dấu; tìm theo nghĩa vẫn chạy trên câu gốc.
- Viết tắt: một bảng dữ liệu (GTGT, VAT, TNCN, TNDN, HKD, CNKD, MST, NNT, CQT, NĐ, TT, QĐ, NQ, VBHN, Luật QLT…), mỗi dòng có test. Viết tắt mơ hồ thì không mở rộng.

### 4.2 Thời gian

| Dạng | Ví dụ | Giá trị |
|---|---|---|
| Ngày | "02/11/2026", "2-11", "2.11", "mùng 2 tháng 11", "ngày 2 tháng 11 năm 2026" | ngày |
| Tháng, quý, năm | "tháng 7", "quý 3", "quý III", "năm 2026" | khoảng ngày |
| Kỳ tính thuế | "kỳ tháng 5/2026", "quý II năm 2026" | kỳ + khoảng ngày |
| Mốc mở | "từ 1/7/2026", "trước 1/7", "đến hết năm 2026" | khoảng một đầu mở |
| Tương đối | "hiện nay", "năm nay", "năm ngoái", "năm sau", "tháng trước", "hôm nay" | tính từ ngày hỏi |
| Thời lượng | "75 ngày", "2 tháng 15 ngày", "hơn 2 tháng", "quá 3 tháng" | số + đơn vị (không tự quy đổi) |

Quy tắc:

- Luôn hiểu ngày / tháng (kiểu Việt Nam), không bao giờ tháng / ngày.
- Thiếu năm → năm của mốc, đánh `suy_ra` và hiện ra ("2/11 → 02/11/2026").
- Ngày không tồn tại (31/2, 31/4) → hỏi lại, không sửa.
- Nhiều mốc → giữ tất cả, gán vai trò: **mốc áp dụng** (luật tại thời điểm nào), **ngày cần kiểm** ("2-11 có phải hạn cuối"), **ngày sự kiện** ("nộp ngày 15/3"). Không còn "lấy mốc sau cùng".
- Thời lượng tính theo tháng mà khoản luật tính theo ngày → không tự đổi "2 tháng" thành 60 ngày; trả lời nếu–thì cho các khoảng có thể rơi vào.
- Lịch nghỉ: thứ Bảy, Chủ nhật, lễ dương lịch cố định (đã có), cộng **bảng ngày nghỉ theo năm** (Tết âm lịch, Giỗ Tổ, nghỉ bù) lấy từ thông báo chính thức, lưu như dữ liệu có nguồn. Năm chưa có bảng → câu trả lời ghi "chưa có lịch nghỉ Tết năm X".
- Cách tính thời hạn (bắt đầu từ ngày nào, ngày cuối trùng ngày nghỉ) lấy từ chữ luật đã có trong dữ liệu (khoản 7 Điều 3 Nghị định 252/2026, đang dùng) và phần thời hạn của Bộ luật Dân sự — đọc bản gốc trước khi code.

### 4.3 Con số

- Tiền: "500 triệu", "500tr", "1,5 tỷ", "1 tỷ rưỡi", "5 trăm triệu", "300k", "15.000.000 đồng" → số nguyên đồng.
- Dấu chấm và dấu phẩy: "," là thập phân. "." theo sau đúng 3 chữ số là phân cách nghìn, còn lại là thập phân ("1.5 tỷ"). Không phân định được → `mo_ho`, hỏi lại.
- Phần trăm ("0,03%", "0.03 %"), bội số ("1,5 lần số thuế trốn"), số ngày, số người phụ thuộc.
- Mỗi số giữ **đại lượng** khi đọc ra được: số ngày quá hạn, doanh thu năm, số tiền thuế, thu nhập tháng.

### 4.4 Khoảng trong chữ luật

- Dạng: "từ A đến B", "từ trên A đến B", "dưới A", "trên A", "từ A trở xuống / trở lên", "không quá A", "tối đa A", "ít nhất A", "chưa đến A".
- Kết quả: khoảng có **biên đóng / mở**, đơn vị, đại lượng. Ví dụ Điều 13 Văn bản hợp nhất 27/2026/VBHN-NĐ-BTC: khoản 3 → [31, 60] ngày; điểm a khoản 4 → [61, 90] ngày.
- Chọn khoản: giá trị trong câu hỏi thuộc khoảng, **cùng đơn vị và cùng đại lượng**. Khác đơn vị → không chọn tự động.
- **Bất biến kiểm trên toàn bộ dữ liệu**, chạy trong pipeline: các khoảng cùng đại lượng trong một Điều không chồng, không hở. Trượt → hoặc bộ đọc sai, hoặc Điều đặc biệt → vào hàng đợi xem tay. Phép kiểm này cũng đo bộ đọc: tỷ lệ khoản có khoảng đọc được.

### 4.5 Dẫn chiếu điều khoản

- Dạng:
  - "điểm a khoản 4 Điều 13";
  - "khoản 4 Điều 13 Nghị định 125/2020/NĐ-CP";
  - "Điều 13 Nghị định 125", "NĐ125", "TT 80/2021";
  - "Luật Quản lý thuế", "Luật QLT 2019";
  - trong chữ luật còn có "Điều này", "khoản 1 Điều này".
- Kết quả: {văn bản, Điều, khoản, điểm}.
- Số hiệu chuẩn hoá: in hoa, "Đ", gạch nối đúng chỗ.
- **Tên gọi tắt tra từ bảng `documents`.** Bí danh sinh từ `so_hieu` và `tieu_de` khi nạp dữ liệu ("Nghị định 125", "NĐ 125/2020", "Luật Quản lý thuế 2019"), không viết tay. Một bí danh khớp nhiều văn bản → liệt kê và hỏi lại.
- Văn bản được nhắc đã hết hiệu lực hoặc đã bị thay → giải về văn bản có hiệu lực tại mốc, và ghi rõ: "câu hỏi nhắc Nghị định X; tại mốc, quy định này nằm ở Y".
- Câu hỏi nhắc thẳng một Điều → lấy Điều đó bằng tra bảng, trước khi tìm theo nghĩa.
- Cùng bộ đọc thay `REFERENCE` (`add_referenced_articles`), `REFERENCE_NUMBERS` (`check_citations`), `SOURCE_LABEL`.

### 4.6 Dạng câu hỏi

- **Hỏi** ("bao nhiêu", "khi nào", "thế nào", "có … không") và **khẳng định cần xác nhận** ("Ngày 2-11 là hạn cuối nộp thuế …", không có dấu hỏi) → ý định `xac_nhan`, trả lời Đúng / Sai / Chưa đủ căn cứ.
- **Phủ định:** "không phải nộp", "được miễn", "không bị phạt" — giữ trong khung, không để mất khi tách câu.
- **Nhiều ý:** liệt kê sắc thuế ("GTGT, TNCN, TNDN") → mỗi sắc thuế một ý con. "và" nối hai câu hỏi → hai ý con.
- **Hỏi nối tiếp:** "còn TNCN thì sao?" → lấy các ô từ lượt trước (checkpointer), ghi rõ phần lấy lại.

### 4.7 Guardrail của bước chuẩn hoá

1. **Bộ test dạng bảng.** Mỗi dạng ở trên có ít nhất 5 ví dụ đọc đúng và các ví dụ phải từ chối hoặc đánh `mo_ho`. Câu thật bị đọc sai → thêm test trước khi sửa (quy tắc đã có).
2. **Cặp diễn đạt.** Nhiều cách viết của cùng một câu hỏi phải ra **cùng một khung**: "2-11" / "2/11/2026" / "mùng 2 tháng 11", "500tr" / "500 triệu", "NĐ125" / "Nghị định 125/2020/NĐ-CP". Đây là chỉ số chính của bước này.
3. **Kiểm vòng.** Giá trị đọc được in lại thành chữ phải khớp đoạn chữ gốc, để chống đọc nhầm số.
4. **Model không thêm dữ kiện.** Mọi con số, ngày, số hiệu model điền vào khung phải có trong câu hỏi đã chuẩn hoá, không thì bỏ.
5. **Hiện cách hiểu** đầu câu trả lời, ví dụ: "Hiểu câu hỏi: nộp hồ sơ khai thuế chậm 75 ngày · mốc 28/11/2026 · Nghị định 125/2020 → nay ở Văn bản hợp nhất 27/2026".
6. **Bất biến khoảng** trên dữ liệu luật (mục 4.4).

## 5. Khung câu hỏi

Một lần gọi model, JSON schema, thứ tự khoá ép model viết dữ kiện trước rồi mới phân loại:

```json
{
  "du_kien": [{"dai_luong": "so_ngay_qua_han", "gia_tri": 75, "don_vi": "ngay", "chu_goc": "chậm 75 ngày"}],
  "doi_tuong": "doanh_nghiep | ho_kinh_doanh | ca_nhan | to_chuc_chi_tra | khong_ro",
  "y_dinh": "muc_phat | thoi_han | dinh_muc | ho_so_dieu_kien | xac_nhan | khai_niem | so_sanh_thoi_gian | ngoai_pham_vi",
  "y_con": [{"cau_tim": "…", "sac_thue": "TNCN"}]
}
```

- Code điền trước, model không được đổi: mốc, ngày, con số, dẫn chiếu, sắc thuế có từ khoá.
- Model chỉ điền phần quy tắc không làm được: ý định khi không có từ khoá rõ, đối tượng, câu tìm của từng ý con.
- Kiểm sau model: nhãn thuộc danh sách cố định; dữ kiện theo mục 4.7 điểm 4; ý con rỗng → dùng cả câu (như hiện nay).
- Câu một ý ngắn và quy tắc đã đủ ô → **không gọi model** (bớt một lời gọi trên CPU).

## 6. Bảng chính sách theo ý định

Một file khai báo (`app/answer/answer_policies.py`), không viết thành if/else rải rác. Thêm ý định = thêm một dòng.

| Ý định | Ô bắt buộc | Code tính trước | Khuôn trả lời | Kiểm riêng | Thiếu ô thì |
|---|---|---|---|---|---|
| `muc_phat` | hành vi; số ngày hoặc số tiền nếu khoản chia theo khoảng | khoản khớp khoảng | nếu–thì (quy tắc bất biến số 6) | số tiền thuộc khoản khớp | liệt kê theo từng khoảng |
| `thoi_han` | loại tờ khai / kỳ, năm | ngày cuối, ngày nghỉ | ngày + căn cứ | ngày bằng đúng ngày code tính | hỏi kỳ khai |
| `dinh_muc` | sắc thuế, đối tượng | khoản khớp khoảng (doanh thu…) | con số + căn cứ | con số có trong khoản dẫn | theo từng đối tượng |
| `ho_so_dieu_kien` | đối tượng | — | danh sách | mỗi mục một mã khoản | theo từng đối tượng |
| `xac_nhan` | mệnh đề cần kiểm | dữ kiện liên quan (ngày, khoảng) | Đúng / Sai / Chưa đủ căn cứ + lý do | kết luận khớp dữ kiện code tính | — |
| `so_sanh_thoi_gian` | hai mốc | căn cứ tại từng mốc | trước / sau | mỗi mốc có căn cứ riêng | hỏi mốc |
| `khai_niem` | thuật ngữ | tra định nghĩa | nguyên văn | — | — |
| `ngoai_pham_vi` | — | — | từ chối lịch sự, nói bot làm được gì | — | — |

Mỗi dòng còn ghi: khối hướng dẫn prompt riêng, schema đầu ra riêng, mức hành động khi kiểm không đạt.

## 7. Đưa căn cứ cho model

- **Chữ sạch cho model:** bỏ số chú thích của văn bản hợp nhất ("b)[85]", "01 tỷ đồng[3]"), gộp dòng. Giữ bảng vị trí từ chữ sạch về chữ gốc, để trích dẫn hiện ra vẫn là chữ gốc.
- **Mã khoản ổn định** lấy từ `chunk_positions`: `13.4.a` = điểm a khoản 4 Điều 13 của đoạn đó.

  ```
  <doan so="2">
  <nguon>Văn bản hợp nhất 27/2026/VBHN-NĐ-BTC — Điều 13. Xử phạt hành vi vi phạm về thời hạn nộp hồ sơ khai thuế</nguon>
  <khoan ma="2.3">Phạt tiền từ 5.000.000 đồng đến 8.000.000 đồng … từ 31 ngày đến 60 ngày.</khoan>
  <khoan ma="2.4.a">… từ 61 ngày đến 90 ngày;</khoan>
  </doan>
  ```

- **Dữ kiện code tính** trong một khối riêng, ghi rõ "dùng nguyên, không tự tính lại":

  ```
  <du_kien>75 ngày thuộc mã 2.4.a (từ 61 đến 90 ngày) → mức phạt theo khoản 4: 8.000.000–15.000.000 đồng</du_kien>
  ```

  Khi có dữ kiện khớp khoảng, các khoản cùng đại lượng mà không khớp được rút khỏi ngữ cảnh.

- Giữ: rút gọn theo khoản, tổng ≤ 10.000 / 16.000 ký tự, nhãn hiệu lực trong `<nguon>`.

## 8. Prompt, đọc đầu ra, guardrail

### Prompt và đọc đầu ra

- Một prompt hệ thống chung (vai trò, quy tắc nếu–thì, không kết luận vi phạm), cộng khối hướng dẫn theo ý định, cộng schema theo ý định.
- Schema đầu ra, căn cứ đứng trước (model ghi khoản đó nói gì rồi mới trả lời; `y` không hiện cho mẹ):

  ```json
  {
    "can_cu": [{"so": 1, "ma": "2.4.a", "y": "chậm 61–90 ngày: phạt 8–15 triệu"},
               {"so": 2, "ma": "2.3", "y": "chậm 31–60 ngày: phạt 5–8 triệu"}],
    "tra_loi": "Nộp hồ sơ khai thuế chậm 75 ngày bị phạt từ 8 đến 15 triệu đồng.",
    "giai_thich": "Mức này áp dụng khi nộp chậm từ 61 đến 90 ngày [1]. Nếu chỉ chậm từ 31 đến 60 ngày thì mức phạt từ 5 đến 8 triệu đồng [2].",
    "co_can_cu": true
  }
  ```

- Đọc đầu ra: grammar JSON schema của `llama-server` (đã có), rồi kiểm schema, rồi đọc mọi con số / ngày / dẫn chiếu trong `tra_loi` và `giai_thich` bằng **cùng bộ đọc mục 4**, rồi so theo giá trị.
- Mỗi câu trong `giai_thich` có con số hoặc khẳng định phải mang dấu `[n]`; dấu phải trỏ tới một căn cứ có thật. NLI chấm mỗi câu với **đúng khoản nó đánh dấu**, không phải với mọi khoản.

### Guardrail ba tầng

| Tầng | Kiểm gì | Cách kiểm |
|---|---|---|
| 1. Hành vi theo ý định | Đủ ô bắt buộc; kết luận lấp đúng ô ý định cần (hỏi "bao nhiêu" thì phải có con số, `xac_nhan` phải có Đúng / Sai); khuôn nếu–thì cho `muc_phat` | Bảng chính sách mục 6 |
| 2. Ngữ nghĩa | Mỗi câu kết luận được khoản đã dẫn ủng hộ (guardrail g, NLI); đầu vào an toàn / không phải prompt injection (giai đoạn 5) | Model nhỏ chạy trên máy |
| 3. Trường hợp biên | Mã khoản có thật và thuộc đoạn đã tìm; con số và ngày khớp khoản dẫn hoặc dữ kiện code tính; hiệu lực tại mốc; OCR, cách ly | Quy tắc, giữ các guardrail a–f hiện có |

Mọi phép kiểm có cùng một kiểu: nhận câu trả lời nháp và ngữ cảnh, trả về đạt / không đạt kèm lý do. Mỗi ý định chọn **hành động khi không đạt** theo thang (mượn cách `on_fail` của Guardrails AI, tự viết, không thêm thư viện):

1. **Sửa tất định:** chép lại đúng ngày code tính; bỏ dòng nguồn chép thừa.
2. **Gắn cờ:** ⚠ con số chưa có căn cứ (như hiện nay).
3. **Bỏ phần sai:** bỏ căn cứ có mã không tồn tại, bỏ câu kết luận NLI chấm "mâu thuẫn".
4. **Câu trả lời dự phòng:** dựng từ khoản đã xác minh và dữ kiện code tính, không cần model, theo mẫu của ý định (mục 9).
5. **Từ chối có lý do:** không có căn cứ đạt → "chưa tìm được căn cứ", kèm các văn bản đã xem.

Viết lại bằng model chỉ khi tổng thời gian còn dưới 60 giây (chờ duyệt, mục 11).

## 9. Văn phong và cách trình bày

Mục tiêu: đọc câu đầu là có câu trả lời; đọc tiếp là hiểu vì sao; bấm vào dấu `[n]` là thấy nguyên văn luật. Guardrail kiểm từng câu theo giá trị và theo khoản được đánh dấu, nên model được viết bằng lời của nó — không phải chép giọng văn luật.

### Bố cục

```
Nộp hồ sơ khai thuế chậm 75 ngày bị phạt từ 8 đến 15 triệu đồng.            ← tra_loi

Mức này áp dụng khi nộp chậm từ 61 đến 90 ngày [1]. Nếu chỉ chậm từ 31        ← giai_thich
đến 60 ngày thì mức phạt từ 5 đến 8 triệu đồng [2].

Bot hiểu: chậm 75 ngày · luật có hiệu lực tại 28/11/2026 · hiểu sai?       ← chữ nhỏ, xám

[1] điểm a khoản 4 Điều 13 · Văn bản hợp nhất 27/2026/VBHN-NĐ-BTC   ▸ nguyên văn · link
[2] khoản 3 Điều 13 · Văn bản hợp nhất 27/2026/VBHN-NĐ-BTC          ▸ nguyên văn · link
```

### Quy tắc văn phong (trong prompt chung)

- **Câu đầu trả lời thẳng**, theo ý định:

  | Ý định | Câu đầu |
  |---|---|
  | `muc_phat` | mức tiền |
  | `thoi_han` | ngày, kèm thứ |
  | `dinh_muc` | con số |
  | `xac_nhan` | "Đúng." / "Chưa đúng." / "Chưa đủ căn cứ để khẳng định." |
  | `ho_so_dieu_kien` | "Gồm …" |

- Không mở đầu bằng "Theo Điều …", "Căn cứ …". Tên văn bản và số Điều nằm trong thẻ căn cứ; trong câu văn chỉ có dấu `[n]`.
- Mỗi câu một ý, câu ngắn. Dùng từ của người hỏi. Thuật ngữ luật giữ nguyên khi không có từ thường cùng nghĩa — đổi chữ có thể đổi nghĩa pháp lý.
- Số dễ đọc: "8 đến 15 triệu đồng", "thứ Hai, 02/11/2026". Code so theo giá trị nên không cần chép "8.000.000 đồng".
- Nếu–thì: mỗi trường hợp một gạch đầu dòng; trường hợp khớp câu hỏi đứng đầu.
- Giọng trung tính, lịch sự, không xưng hô. Không "tôi nghĩ", không lời khuyên ngoài căn cứ. Không lặp lại câu hỏi. Không kết bằng câu chung chung ("hãy liên hệ cơ quan thuế") trừ khi không đủ căn cứ.
- Độ dài: câu đơn giản 1–3 câu; câu nhiều trường hợp khoảng 150 từ trước phần căn cứ.

### Câu trả lời mẫu trong prompt

- Mỗi ý định 2–3 câu mẫu ngắn; chỉ đưa mẫu của ý định đang trả lời (giữ prompt ngắn trên CPU).
- Bản đầu do Claude viết, nội dung lấy từ chữ luật, có người kiểm; thay dần bằng câu mẹ chấm **Đúng**. Mẫu chỉ là ví dụ trong prompt, không phải dữ liệu huấn luyện (quy tắc bất biến số 13). Đổi mẫu là đổi prompt → đo lại (quy tắc bất biến số 10).
- Về lâu dài: fine-tune trên câu mẹ chấm Đúng (quy tắc bất biến số 15) để có đúng văn phong mẹ thích.

### Câu trả lời dự phòng

- Mẫu theo ý định, cùng quy tắc văn phong. Ví dụ `muc_phat`: "Nộp hồ sơ khai thuế chậm 75 ngày bị phạt từ 8 đến 15 triệu đồng [1]." — con số và khoản do code chọn (mục 7), không qua model.
- Đo tỷ lệ câu phải dùng bản dự phòng. Quá 15% → sửa prompt / khung, không chấp nhận văn mẫu làm cách trả lời chính.

### Giao diện (cập nhật `ui-context.md` khi làm)

- Dấu `[n]` bấm được → mở thẻ căn cứ. Thẻ thu gọn mặc định: vị trí + tên văn bản + nhãn bắt buộc (hết hiệu lực, công văn, OCR); mở ra là nguyên văn + link tới đúng Điều.
- Dòng "Bot hiểu: …" chữ nhỏ, dưới câu trả lời; bấm "hiểu sai?" → mở ô ghi chú, lưu như chấm **Sai** kèm lý do "hiểu sai câu hỏi".
- Đang viết: `tra_loi` chạy ra trước, kèm nhãn "Đang viết — chưa kiểm căn cứ" như hiện nay.

### Bài đo văn phong

- Tỷ lệ câu có câu đầu trả lời thẳng — code kiểm theo ý định (có con số / ngày / Đúng–Sai).
- Tỷ lệ phải dùng bản dự phòng.
- Số câu mở đầu bằng "Theo" / "Căn cứ"; độ dài trung bình.
- Ghi chú "khó hiểu" của mẹ khi chấm.

## 10. Các giai đoạn

Mỗi giai đoạn: sửa tài liệu trước, code + self-check, đo lại bộ 22 câu và các câu của mẹ; chỉ số chính không được xấu đi (quy tắc bất biến số 10).

| Giai đoạn | Làm | Xong khi |
|---|---|---|
| 1 | Bộ đọc biểu thức (mục 4), thay các biểu thức rải rác; bộ test dạng bảng; bộ cặp diễn đạt; bất biến khoảng trên dữ liệu | Mọi test qua; cặp diễn đạt ra cùng giá trị; tỷ lệ khoản có khoảng đọc được được đo và ghi |
| 2 | Chữ sạch + mã khoản; model trích bằng mã, code chèn chữ; schema `tra_loi` / `giai_thich` có dấu `[n]`; quy tắc văn phong + câu mẫu | Câu có căn cứ đạt ≥ 18/22 (hiện 12/22); câu đầu trả lời thẳng ≥ 20/22; thời gian không tăng |
| 3 | Khung câu hỏi + bảng chính sách + hiện cách hiểu | Cặp diễn đạt ra cùng khung; độ chính xác ý định trên bộ có nhãn |
| 4 | Dữ kiện code tính + kiểm nhất quán + thang hành động + câu trả lời dự phòng + bảng ngày nghỉ theo năm | Câu 75 ngày và câu "2-11" đúng; bản dự phòng ≤ 15%; không câu nào xấu đi |
| 5 | Kiểm đầu vào bằng model nhỏ (sau khi thu gọn NLI), ngưỡng NLI, so LFM3-1.7B với Qwen3.5-4B trên cùng luồng | Chọn model cho máy HP bằng số đo |

Bộ đo cần thêm: cặp diễn đạt (mục 4.7), câu `xac_nhan`, câu thiếu ô (phải hỏi lại), câu ngoài phạm vi. Câu hỏi đo có thể do Claude viết vì chỉ dùng để đo, không dùng để huấn luyện (quy tắc bất biến số 13); đáp án phải lấy từ chữ luật, có người kiểm.

## 11. Chờ duyệt

1. Model trích bằng **mã khoản**, code chèn chữ (thay việc model chép chữ). Quy tắc bất biến số 1 giữ nguyên.
2. Kiểm đầu vào: giai đoạn đầu chỉ quy tắc; Qwen3Guard-Gen-0.6B (~0,6 GB RAM) chỉ thêm sau khi thu gọn NLI.
3. Kiểm đầu ra không đạt: trả câu trả lời dự phòng; chỉ viết lại bằng model khi tổng thời gian còn dưới 60 giây.
4. Bảng ngày nghỉ theo năm (Tết, Giỗ Tổ, nghỉ bù) là dữ liệu nhập từ thông báo chính thức, có nguồn — cần một bảng mới (migration).
5. Bí danh văn bản sinh khi nạp dữ liệu — thêm cột hoặc bảng (migration).
6. Văn phong (mục 9): câu đầu trả lời thẳng, căn cứ thu vào thẻ dưới câu trả lời, giọng trung tính không xưng hô. Còn mở: mẹ đọc để tự tra nhanh hay để giải thích lại cho khách — nếu để giải thích cho khách thì `giai_thich` viết như lời tư vấn, dài hơn.

## 12. Không làm

- Không chuyển sang agent tự gọi công cụ; đồ thị vẫn cố định.
- Không thêm framework guardrail nặng (NeMo Guardrails, Guardrails AI). Chỉ mượn cách tổ chức.
- Không đổi model trước khi đo xong giai đoạn 2.
- Không tự sửa chữ người hỏi; chuẩn hoá chỉ để hiểu và so khớp.
