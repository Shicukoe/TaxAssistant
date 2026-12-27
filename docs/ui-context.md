# Giao diện

## Người dùng và thiết bị

- Mẹ: kế toán có kinh nghiệm, đọc nhiều chữ, cần kiểm lại căn cứ. Giao diện phục vụ **đọc và đối chiếu**. Hỏi nối tiếp được trong một cuộc hội thoại, nhưng mỗi câu trả lời vẫn đủ căn cứ như câu đầu.
- Máy tính là chính; điện thoại phải dùng được.
- Toàn bộ chữ trên giao diện bằng tiếng Việt.

## Phong cách

Bố cục kiểu ChatGPT cho dễ dùng; chữ kiểu Claude: lời trả lời font có chân, giao diện font không chân. Gọn, chuyên nghiệp: không chữ nhỏ nào không có việc — mỗi dòng chữ phụ phải giúp đọc hoặc là thành phần bắt buộc.

- **Thanh bên trái** (260px; điện thoại: ẩn, mở bằng nút ☰; máy tính: thu gọn được), cùng tông với nền: tên **Tax Assistant** + nút thu gọn; **Cuộc hội thoại mới**; **Gần đây** (câu hỏi đầu làm tên, mỗi mục có nút xoá — chỉ ẩn); dưới cùng: **Hiệu năng**, **Duyệt tài khoản** (chỉ quản trị), nút **sáng / tối**, tên người đăng nhập + **Đăng xuất** (không dòng chú thích dưới cùng; nguồn dữ liệu ghi ở trang Tra cứu).
- **Thanh trên cùng** mọi trang: nút thanh bên, hai tab **Hỏi đáp · Tra cứu**.
- **Hỏi đáp:** cột giữa rộng tối đa 768px. Màn hình trống: lời chào (một dòng, không đoạn mô tả) + ô nhập giữa màn hình + câu hỏi mẫu; hỏi câu đầu thì ô nhập xuống dính đáy. Câu hỏi: bong bóng bo tròn bên phải, nền xanh nhạt. Câu trả lời: chữ chạy hết cột, không avatar. Đang chờ: ba chấm + tên bước đang chạy; khi model viết, kết luận chạy ra từng chữ kèm nhãn "Đang viết — chưa kiểm căn cứ", rồi được thay bằng bản đã kiểm. Các bước thu gọn trong một khối ("Đã kiểm căn cứ · X giây"; mở ra thấy từng bước); khung debug trong đó chỉ hiện cho tài khoản quản trị.
- **Câu trả lời đọc nhanh** (mẹ tra trong lúc làm việc): dòng mốc thời gian chữ nhỏ ở trên; câu đầu trả lời thẳng, rồi giải thích ngắn, chữ to, dòng thoáng — dấu `[n]` trong câu là link nhỏ (chỉ số trên) tới thẻ căn cứ n, thẻ đó sáng viền khi tới; dưới là **Căn cứ (n)**, mỗi căn cứ một thẻ gọn đánh số [1], [2]: dòng đầu là vị trí (điểm/khoản/Điều) + văn bản, link tới **đúng khoản/điểm** trong trang văn bản; tên văn bản chữ nhỏ, một dòng (dài thì cắt "…", rê chuột thấy đủ); nhãn; trích dẫn một điểm thì câu dẫn của khoản chứa nó hiện chữ nhỏ ngay trên (mức phạt thường nằm ở câu dẫn); đoạn trích nguyên văn hiện 4 dòng đầu, nút **Xem đủ** mở cả đoạn (chỉ hiện khi đoạn dài hơn). Nút **Sao chép** giữ dấu `[n]` và đánh cùng số cho danh sách căn cứ.
- **Dưới mỗi câu trả lời:** nút **Sao chép** (kết luận + căn cứ); **Đúng · Sai · Chưa đủ** — bấm Sai / Chưa đủ mở ô ghi chú, **Lưu ghi chú** thì ô đóng và ghi chú hiện thành một dòng nhỏ dưới các nút; đã chấm thì nút đó sáng.
- **Đang trả lời** (như ChatGPT, Claude, Gemini): nút gửi thành nút **Dừng** (ô vuông) — bấm là dừng, không lưu gì, hiện "Đã dừng."; chưa xong thì không gửi câu mới. Đang chờ câu của người khác → dòng trạng thái "Đang chờ — còn N câu trước". F5 hoặc chuyển trang rồi quay lại → trang tự nối lại câu đang chạy (câu hỏi, các bước, chữ đang viết); mất kết nối giữa chừng → tự nối lại.
- **Ô nhập:** khung bo tròn lớn, nút gửi tròn màu nhấn bên phải; Enter gửi, Shift+Enter xuống dòng (không ghi chữ hướng dẫn phím). Dòng nhắc dưới ô: "Không nêu tên khách hàng".
- **Tra cứu, Hiệu năng, trang văn bản:** cùng thanh trên, cột giữa, thẻ và màu.
- **Sáng / tối:** mặc định theo máy (`prefers-color-scheme`); bấm nút thì nhớ trên máy đó (localStorage — chỉ là tiện ích). Đặt chế độ trước khi trang hiện để không chớp.
- **Màu chủ đạo xanh dương** ở cả hai chế độ. Chế độ tối kiểu synthwave: nền chàm đêm, xanh dương điện, vòng sáng xanh neon khi focus; hồng chỉ ở logo. Chữ thân 17px; tương phản chữ thường ≥ 4,5:1.

## Màu

Mọi màu khai báo một lần bằng biến CSS (`app/web/static/app.css`): sáng trên `:root`, tối ghi đè trong `[data-theme="dark"]`; thành phần chỉ dùng biến.

| Vai trò | Biến CSS | Sáng | Tối |
|---|---|---|---|
| Nền trang | `--bg-base` | `#ffffff` | `#0e0b24` |
| Nền khối, ô nhập | `--bg-surface` | `#ffffff` | `#17133a` |
| Nền phụ (trích dẫn, bảng) | `--bg-subtle` | `#f4f7fd` | `#1d1847` |
| Nền thanh bên | `--bg-sidebar` | `#f3f6fc` | `#0a081b` |
| Mục thanh bên khi rê / đang chọn | `--bg-sidebar-hover` | `#e3ebfa` | `#221c52` |
| Chữ chính | `--text-primary` | `#14213d` | `#ece9ff` |
| Chữ phụ | `--text-muted` | `#5b6782` | `#a59fd0` |
| Nhấn (nút, tab đang chọn) | `--accent-primary` | `#1f5fd1` | `#2f6bff` |
| Nhấn đậm (hover) | `--accent-strong` | `#1747a6` | `#4d82ff` |
| Link | `--link` | `#1f5fd1` | `#8ab8ff` |
| Nền nhấn nhạt (cũng là nền vùng bôi đen) | `--accent-soft` | `#e8effd` | `#1f2766` |
| Bong bóng câu hỏi | `--bubble-user` | `#e8effd` | `#232d75` |
| Viền | `--border-default` | `#dbe3f0` | `#2e2866` |
| Vòng sáng focus | `--focus-ring` | `#bcd2fb` | `#36e2ff` |
| Nhãn hết hiệu lực / không có căn cứ | `--label-expired`, `--label-no-basis` | `#b42318` | `#ff8a98` |
| Nhãn công văn | `--label-guidance` | `#8a5300` | `#ffc46b` |
| Nhãn OCR | `--label-ocr` | `#5a4fb3` | `#c0b2ff` |
| Nhãn cần kiểm | `--label-check` | `#9a5b00` | `#ffb35c` |
| Vùng bôi đen: nền / chữ | `--selection-bg`, `--selection-text` | `#1f5fd1` / `#ffffff` | `#36e2ff` / `#0e0b24` |

Vùng bôi đen đặt **cả nền lẫn chữ**, màu đậm khác hẳn mọi nền khối (bong bóng, trích dẫn, thẻ) — bôi đen ở đâu cũng thấy rõ chữ đang chọn.

## Chữ và bo góc

| Vai trò | Giá trị | Biến |
|---|---|---|
| Chữ giao diện (nút, thanh bên, nhãn, bảng, trích dẫn) | **Inter** (variable) | `--font-sans` |
| Lời trả lời, tiêu đề trang, chữ luật trên trang văn bản | **Source Serif 4** (variable) | `--font-reading` |
| Trích dẫn nguyên văn trong câu trả lời | Inter, nhỏ hơn lời trả lời, khối nền nhạt có vạch trái — phân biệt rõ với lời bot (font có chân) | `--font-sans` |
| Bo góc | 8 / 14 / 22px; ô nhập 28px | `--radius-small`, `--radius`, `--radius-large`, `--radius-composer` |

Font: giấy phép SIL OFL 1.1, file `woff2` đặt trong `app/web/static/fonts/` (kèm giấy phép) — CSP chỉ cho tải từ chính app, không dùng Google Fonts. Mỗi font ba phần (latin, latin-ext, vietnamese) theo `unicode-range`, lấy từ gói Fontsource; trình duyệt chỉ tải phần cần. Font của claude.ai là font thương mại — không dùng. Dự phòng: font hệ thống có đủ chữ Việt (Segoe UI, Noto…; không Georgia — thiếu chữ Việt dựng sẵn, dấu bị ghép rời).

## Thư viện thành phần

Không dùng. HTML/CSS/JS thuần, Jinja2 render từ server, không bước build.

## Màn hình

1. **Hỏi đáp** — các lượt hỏi–đáp của cuộc hội thoại đang mở; câu hỏi nối tiếp mang ngữ cảnh lượt trước thì hiện rõ ngữ cảnh đã dùng.
2. **Tra cứu** — đọc thẳng, không qua model:
   - **Danh sách:** xếp theo thứ bậc văn bản (`thu-bac-van-ban.md`), văn bản hợp nhất trước văn bản gốc; tìm theo số hiệu / tên; lọc còn hiệu lực. Cuối trang một dòng nguồn dữ liệu (cổng Bộ Tư pháp, congbao.chinhphu.vn, chinhphu.vn).
   - **Trang văn bản:** HTML dựng từ database, một khuôn cho mọi văn bản: mục lục, mỗi Điều/khoản/điểm có địa chỉ riêng theo vị trí trong văn bản (`#dieu-13`, `#khoan-4-dieu-13`, `#diem-a-khoan-4-dieu-13` — không theo mã đoạn, nên không đổi khi pipeline nạp lại văn bản; link trích dẫn trỏ vào đây và khoản được trích sáng viền), nhãn hiệu lực và chất lượng, văn bản liên quan (hợp nhất, sửa đổi, thay thế, bãi bỏ, chấm dứt), tải bản gốc và link trang nguồn. Văn bản scan: chỉ file gốc + nhãn OCR.
3. **Hiệu năng** — lần cập nhật dữ liệu gần nhất (ngày giờ, đạt / lỗi, công đoạn hỏng, bài kiểm không qua); số câu (tổng, hôm nay, 7 ngày); thời gian trả lời trung vị và chậm nhất 10% theo nhánh; tốc độ đọc / viết của model; bộ nhớ GPU khi có; 20 câu gần nhất của người đang xem.
4. **Tài khoản** — trang đơn, không thanh bên: đăng nhập (email, mật khẩu, link Đăng ký, Quên mật khẩu); đăng ký / quên mật khẩu hai bước (nhập email → nhập mã 6 số + mật khẩu mới). Đăng ký xong về trang đăng nhập với dòng báo tài khoản đang chờ duyệt.
5. **Duyệt tài khoản** — chỉ quản trị thấy mục này ở cuối thanh bên (kèm số tài khoản đang chờ). Bảng: tên, email, lúc đăng ký, nút **Duyệt** và **Từ chối** trên mỗi dòng; không có ai chờ thì một dòng báo trống.

Chưa có: nút báo sai trên trang văn bản, lọc theo loại thuế.

## Thành phần bắt buộc

- Dòng nhắc dưới ô nhập: không nêu tên khách.
- Mốc thời gian của câu trả lời, ở đầu câu trả lời.
- Khối căn cứ: tên văn bản, Điều/khoản/điểm, đoạn trích nguyên văn, link tới đúng Điều.
- Nhãn: hết hiệu lực · hết hiệu lực một phần · bị thay thế / bãi bỏ / chấm dứt (ghi văn bản và khoản tuyên bố) · cần kiểm hiệu lực · công văn · OCR · không có căn cứ · đang cách ly · con số chưa có căn cứ.
- Khối nếu–thì cho câu hỏi vi phạm: điều kiện và cách xử lý cùng một khối, đủ mọi trường hợp.
- Thông báo rõ khi không gọi được model nào (lý do: mạng, hết lượt trong ngày, model trên máy chủ không chạy, quá giờ), thay cho câu trả lời.
- Khi câu trả lời được viết bằng model dự phòng trên máy chủ: thêm một nhãn nhỏ cạnh mốc thời gian, nói lý do và rằng bản này chậm, kém hơn.

## Icon

SVG nội tuyến (không thư viện, không phông icon), nét 2px, theo màu chữ (`currentColor`). Nút chỉ có icon phải có `aria-label` và `title`. Nhãn hiệu lực / căn cứ luôn có chữ.
