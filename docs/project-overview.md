# TaxAssistant — Tổng quan sản phẩm

Muốn đổi một điều ở đây thì sửa file này trước, rồi mới sửa code.

## Sản phẩm

Chatbot tra cứu pháp luật thuế Việt Nam. Người dùng hỏi bằng tiếng Việt; bot trả lời kèm **căn cứ trích nguyên văn** từ văn bản luật đã lưu, biết văn bản nào còn hiệu lực, và trả lời theo một mốc thời gian (kể cả trong quá khứ).

**Cho ai.** Mẹ của người làm — cựu kế toán, tư vấn thuế cho hộ kinh doanh và doanh nghiệp nhỏ ở TP.HCM. Bà có nghiệp vụ, nên bot không cần giải thích từ đầu, nhưng phải tiện và đáng tin hơn việc tự tra trên trang cơ quan thuế.

**Người chịu hậu quả khi bot sai** là khách của mẹ — người không dùng hệ thống. Vì vậy độ đúng của căn cứ quan trọng hơn mọi tính năng khác.

**Quy mô.** Hiện chỉ mẹ và người làm dùng. Mục tiêu sau: khoảng 50 tài khoản, 1–5 người hỏi cùng lúc.

**Người làm.** Một người, 9–16 giờ/tuần, không deadline.

## Mục tiêu

1. **Không có trích dẫn sai.** Mọi trích dẫn hiện ra khớp từng chữ với đoạn đã lưu; không khớp thì không hiện.
2. **Tìm đúng Điều.** Với câu hỏi thật của mẹ, Điều đúng nằm trong 5 kết quả đầu (recall@5, MRR@10 — `danh-gia.md`).
3. **Đúng theo thời gian.** Hỏi "ngưỡng doanh thu miễn thuế của hộ kinh doanh năm 2025 và năm 2026" ra đúng 500 triệu và 1 tỷ.
4. **Dữ liệu ở nhà, trả lời đủ nhanh.** Database, tìm kiếm, kiểm trích dẫn chạy trên máy của gia đình; chỉ câu hỏi và đoạn luật được gửi tới model trên Cloudflare Workers AI (không lưu, không huấn luyện); dự phòng là model miễn phí trên OpenRouter. Mẹ chờ tối đa **1–2 phút** một câu.
5. **Được dùng thật** ít nhất 4 tuần.

## Luồng sử dụng

1. Mẹ mở web app (máy tính hoặc điện thoại) qua địa chỉ `vercel.app` từ bất kỳ đâu, hoặc qua mạng riêng Tailscale; đăng nhập bằng email + mật khẩu.
2. Mẹ gõ câu hỏi (dòng nhắc: không nêu tên khách), hỏi nối tiếp được trong cùng cuộc hội thoại — lượt sau mang loại thuế, mốc thời gian, văn bản đang bàn từ lượt trước.
3. Câu hỏi nhắc năm / ngày thì đó là **mốc thời gian**; không nhắc thì mốc là hôm nay.
4. Hệ thống tìm các Điều liên quan (từ khoá + theo nghĩa), lọc theo hiệu lực tại mốc, model viết câu trả lời, code kiểm từng trích dẫn và con số.
5. Mẹ đọc kết luận kèm căn cứ (tên văn bản, Điều/khoản/điểm, đoạn trích nguyên văn, link tới đúng Điều) và nhãn bắt buộc; chấm **Đúng / Sai / Chưa đủ** kèm ghi chú.
6. Mẹ xem lại các cuộc hội thoại cũ.
7. **Hoặc đọc thẳng** (Tra cứu): duyệt văn bản theo thứ bậc, tìm theo số hiệu / tên, lọc còn hiệu lực; trang văn bản có mục lục, nhãn hiệu lực, văn bản liên quan, bản gốc.

## Tính năng

**Trả lời có căn cứ**
- Trích dẫn nguyên văn, đã so với đoạn lưu trong database; model không tự ghi số hiệu văn bản.
- Văn bản luật trước, công văn sau, gắn nhãn rõ.
- Chữ đọc từ PDF chỉ để tìm, không trích — căn cứ chỉ hiện số hiệu + link.
- Không có căn cứ thì nói rõ "không có căn cứ", không bịa.

**Thời gian và hiệu lực**
- Nhãn hiệu lực trên mỗi căn cứ: hết hiệu lực, bị văn bản mới thay thế / bãi bỏ, khoản thu bị chấm dứt, cần kiểm hiệu lực (văn bản cũ).
- Trả lời theo mốc thời gian; thời hạn rơi vào ngày nghỉ được tính lùi sang ngày làm việc.

**Tính toán và vi phạm**
- Tính toán hiện từng bước, mỗi bước có căn cứ.
- Vi phạm trả lời dạng *nếu … thì …*, đủ mọi trường hợp. Bot **không kết luận** khách đã vi phạm.

**Vận hành**
- Trang Hiệu năng: số câu, thời gian trả lời, tốc độ model.
- Dữ liệu tự cập nhật hằng tuần.
- Lịch sử hỏi đáp và nhãn của người hỏi được lưu làm dữ liệu đánh giá / fine-tune (chỉ tài khoản cho phép).

## Phạm vi

**Trong phạm vi**
- Pháp luật thuế trung ương, đủ loại văn bản (luật, nghị quyết, nghị định, thông tư, quyết định, công văn), gồm xử phạt thuế và hoá đơn.
- Các khoản thu kế toán hay gặp cùng thuế: lệ phí môn bài, lệ phí trước bạ, phí và lệ phí, tiền sử dụng đất, tiền thuê đất và mặt nước.
- Công văn cũ phải tìm được, kể cả khi văn bản nó hướng dẫn đã hết hiệu lực (kỳ thuế cũ, truy thu tới 10 năm — `thu-bac-van-ban.md`).
- Web app có đăng nhập, tài khoản mới chờ quản trị duyệt; vào qua mạng riêng Tailscale hoặc qua Vercel (không cần tên miền); hai chế độ Hỏi và Tra cứu.

**Ngoài phạm vi**
- Luật ngoài thuế; văn bản của UBND, HĐND tỉnh (bảng giá riêng từng tỉnh chưa có); công văn Cục Thuế tỉnh.
- Làm thay người dùng: nộp hồ sơ, xuất tờ khai. Kết luận một tình huống thật là vi phạm.
- Tên miền riêng.
- Dữ liệu của thuvienphapluat.vn, luatvietnam.vn, hoặc bộ dữ liệu có sẵn trên mạng.

## Tiêu chí thành công

Trước khi mở cho nhiều người dùng, phải đạt cả ba:

1. Mẹ dùng thật ít nhất 4 tuần.
2. Bộ câu hỏi kiểm tra (lấy từ câu hỏi thật của mẹ) cho kết quả ổn định giữa các lần chạy.
3. Trên máy chủ, câu trả lời xong trong thời gian mẹ chấp nhận (≤ 1–2 phút).
