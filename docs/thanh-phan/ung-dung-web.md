# Ứng dụng web (`app/web/`)

FastAPI + uvicorn, HTML render bằng Jinja2 từ server, JS thuần chỉ ở chỗ cần tương tác. Không bước build, không framework frontend. Giao diện (bố cục, màu, thành phần): `../ui-context.md`.

## Ranh giới

- Route chỉ nhận yêu cầu, kiểm đầu vào, gọi xuống `app/answer/` hoặc các file đọc / ghi của `app/web/`, rồi render. Route không gọi model, không viết SQL.
- **Hàng đợi câu hỏi** (`run_answer_jobs.py`): mỗi câu hỏi là một việc; một worker chạy lần lượt từng việc (gói miễn phí của model ngoài giới hạn số lượt gọi mỗi phút, model trên máy chỉ chạy một slot). Việc chạy tách khỏi kết nối của trình duyệt: F5, chuyển trang, điện thoại khoá màn hình không huỷ việc; trình duyệt chỉ theo dõi. Mỗi người tối đa một việc đang chờ / đang chạy (như ChatGPT, Claude: đang trả lời thì nút Gửi thành nút Dừng). Hàng đợi nằm trong bộ nhớ của web: khởi động lại web thì mất việc đang chờ; việc xong giữ 10 phút để trình duyệt nối lại lấy kết quả.
- Server nghe `127.0.0.1` trên hai cổng: `WEB_PORT` cho mạng riêng (`tailscale serve`), `WEB_INTERNET_PORT` cho đường internet (Vercel → Tailscale Funnel). Cổng internet chỉ mở khi có `INTERNET_PROXY_SECRET` (≥ 32 ký tự); `WEB_INTERNET_PORT=0` (mặc định) thì không mở.

## Các file

| File | Việc |
|---|---|
| `server.py` | Route, middleware đăng nhập + CSRF, header bảo mật; dựng hàng đợi câu hỏi lúc khởi động |
| `run_answer_jobs.py` | Hàng đợi câu hỏi: việc, worker chạy luồng trả lời (`answer_question.answer_in_conversation`), ghi lại các dòng NDJSON để trình duyệt theo dõi / nối lại, dừng việc |
| `authenticate_users.py` | Mật khẩu (Argon2id), phiên, khoá sau nhiều lần sai |
| `send_email_codes.py` | Mã OTP qua email (đăng ký, quên mật khẩu); hàm gửi email dùng chung (cả email báo lỗi pipeline) |
| `approve_accounts.py` | Tài khoản mới chờ duyệt: danh sách chờ, duyệt / từ chối, email báo quản trị và người được duyệt |
| `email_admins.py` | Email cho mọi tài khoản quản trị — dùng chung cho đăng ký mới, pipeline lỗi, tự cập nhật lỗi (có lệnh dòng lệnh cho script) |
| `manage_conversations.py` | Nhận chủ cuộc hội thoại, ẩn, lưu đánh giá |
| `read_library.py` | Dữ liệu trang Tra cứu và trang văn bản (địa chỉ Điều / khoản / điểm), các lượt đã lưu, danh sách hội thoại; tìm lại văn bản theo số hiệu |
| `read_performance.py` | Dữ liệu trang Hiệu năng: số câu, thời gian, tốc độ model, bộ nhớ GPU, lần cập nhật dữ liệu gần nhất |
| `manage_users.py` | Lệnh quản trị tài khoản trên máy chủ. Trang web chỉ có cho việc duyệt tài khoản mới |
| `templates/`, `static/` | Jinja2 (tự thoát HTML), CSS, JS (`hoi.js` — trang Hỏi đáp; `theme.js` — sáng / tối) |

## Đường dẫn

| Đường dẫn | Việc |
|---|---|
| `GET /dang-nhap`, `POST /dang-nhap`, `POST /dang-xuat` | Đăng nhập, đăng xuất |
| `GET/POST /dang-ky`, `POST /dang-ky/xac-nhan` | Đăng ký: nhập email → mã OTP + mật khẩu → tài khoản chờ duyệt |
| `GET/POST /duyet-tai-khoan` | Danh sách tài khoản chờ duyệt, nút Duyệt / Từ chối. Chỉ quản trị |
| `GET/POST /quen-mat-khau`, `POST /quen-mat-khau/xac-nhan` | Đặt lại mật khẩu bằng mã OTP |
| `GET /hoi` | Trang Hỏi đáp: các lượt của cuộc hội thoại đang mở (`?hoi_thoai=` chọn cuộc khác) |
| `POST /hoi/moi`, `POST /hoi/an` | Cuộc hội thoại mới; ẩn một cuộc |
| `POST /api/hoi` | Hỏi — tạo việc, trả NDJSON từng dòng (dưới đây) |
| `GET /api/hoi/dang-chay` | Việc của người này trong cuộc hội thoại đang mở (đang chờ, đang chạy, hoặc vừa xong) — trang Hỏi đáp gọi khi tải để nối lại |
| `GET /api/hoi/{việc}/theo-doi` | Theo dõi một việc: phát lại mọi dòng từ đầu rồi chạy tiếp tới khi xong |
| `POST /api/hoi/{việc}/dung` | Dừng: việc đang chờ bị bỏ khỏi hàng, việc đang chạy bị huỷ; không lưu gì |
| `POST /api/danh-gia` | Chấm Đúng / Sai / Chưa đủ + ghi chú |
| `GET /tra-cuu` | Danh sách văn bản theo thứ bậc; tìm theo số hiệu / tên; lọc còn hiệu lực |
| `GET /van-ban/{mã}` | Trang văn bản; mã không còn (văn bản đã nạp lại) mà có `?so_hieu=` → chuyển sang văn bản cùng số hiệu |
| `GET /ban-goc/{mã}` | Tải file gốc |
| `GET /hieu-nang` | Trang Hiệu năng |

Công khai (không cần phiên) chỉ các đường dẫn tài khoản trong `PUBLIC_PATHS` và `/static/`. Chỉ cho quản trị: các đường dẫn trong `ADMIN_PATHS` — người khác nhận 404 như đường dẫn không có (không lộ là trang tồn tại).

## Vai trò

| Vai trò | Được làm |
|---|---|
| Người dùng (đã duyệt) | Hỏi đáp, Tra cứu, Hiệu năng, chấm câu trả lời; chỉ thấy hội thoại của mình |
| Quản trị (`users.is_admin`) | Thêm: duyệt / từ chối tài khoản mới, khung debug trong câu trả lời, nhận email (người đăng ký mới, pipeline lỗi, tự cập nhật lỗi) |

Quyền chỉ đổi bằng `manage_users.py` trên máy chủ, không có trang web đổi quyền. Tài khoản chờ duyệt hoặc bị khoá không có phiên, không có quyền gì.

## `POST /api/hoi`

Gửi `{"cau_hoi": "…"}` kèm header `X-CSRF-Token`. Trả về `application/x-ndjson`, mỗi dòng một JSON:

| Dòng | Khi nào |
|---|---|
| `{"viec": "<mã việc>"}` | Dòng đầu: mã việc (để dừng, để nối lại) |
| `{"cho": 2}` | Đang chờ — còn 2 câu của người khác trước |
| `{"buoc": "<node>", "ten": "<tên bước>", "ms": 1234, "debug": {…}}` | Xong một bước; `debug` chỉ cho tài khoản quản trị |
| `{"viet_them": "…"}` / `{"dang_viet": "…"}` | Câu trả lời đang viết — phần chữ mới thêm / cả bản (chưa kiểm căn cứ) |
| `{"loi": "…"}` | Câu hỏi trống, model chưa chạy hoặc không gọi được model nào (lý do ghi rõ), đang có câu khác của người này, lỗi khi trả lời |
| `{"da_dung": true}` | Người hỏi bấm Dừng |
| `{"ket_qua": {…}, "giay": 12.3}` | Bản đã kiểm — dạng của `present_answer.answer_view` |

`ket_qua`: `moc`, `ngu_canh` (ô mang từ câu trước), `co_can_cu`, `ket_luan` (có dấu `[n]`), `con_so_chua_can_cu`, `can_cu` (mỗi căn cứ: `trang_thai`, `vi_tri`, `loai`, `so_hieu`, `tieu_de`, `trich_dan`, `cau_dan`, `link`, nhãn hiệu lực), `so_trich_dan_bi_bo`, `answer_id`, `danh_gia`. Trang Hỏi đáp dựng lượt đã lưu bằng đúng dạng này (`present_answer.turn_view`).

## Bảo mật

- **Mật khẩu** 12–128 ký tự, Argon2id, băm lại khi thông số đổi. Sai 5 lần trong 15 phút với một email → khoá email đó 15 phút; email không có tài khoản vẫn chạy băm giả (thời gian như nhau).
- **Phiên:** mã 256 bit, database chỉ giữ SHA-256; mới mỗi lần đăng nhập; hết hạn sau 7 ngày không dùng, tối đa 30 ngày; đăng xuất / đặt lại mật khẩu xoá phiên trên server. Cookie `__Host-phien; Secure; HttpOnly; SameSite=Lax; Path=/`.
- **Cổng internet:** yêu cầu nào vào `WEB_INTERNET_PORT` mà header `X-Proxy-Secret` không khớp `INTERNET_PROXY_SECRET` (so thời gian hằng) → 403 ngay, trước mọi bước khác. Vercel gắn header này bằng `transforms` (`set` — người ngoài tự gửi header cũng bị ghi đè); mã nằm trong biến môi trường của Vercel và `.env` máy chủ, không vào git.
- **CSRF:** `Sec-Fetch-Site` phải là `same-origin` / `none`, không có thì `Origin` phải bằng `WEB_PUBLIC_ORIGIN` hoặc `WEB_INTERNET_ORIGIN`; thêm mã CSRF theo phiên ở mọi form và `fetch`.
- **Lưu đệm:** mọi trang trừ `/static/` gửi `Cache-Control: no-store` (Vercel lưu đệm theo header của app — trang đã đăng nhập không được nằm trong bộ đệm dùng chung); `/static/` gửi `no-cache` (hỏi lại bằng ETag).
- **Link trong email** (duyệt tài khoản, báo đã duyệt) dùng `WEB_INTERNET_ORIGIN` khi có, không thì `WEB_PUBLIC_ORIGIN`.
- **OTP:** 6 số, 10 phút, dùng một lần, sai 5 lần huỷ; mỗi email cách nhau ≥ 60 giây, ≤ 5 mã/giờ; cả app ≤ 30 email/giờ; mọi trường hợp trả cùng một câu (không lộ email có tài khoản hay không).
- **Tài khoản mới chờ duyệt:** đăng ký xong thì tài khoản chưa dùng được (`users.approved_at` trống) và mọi quản trị nhận email kèm link trang duyệt (không có quản trị nào → chỉ ghi log cảnh báo). Duyệt → người đăng ký nhận email báo đã dùng được. Từ chối → tài khoản bị khoá (`disabled_at`), không gửi email; email đó không đăng ký lại được. Đăng nhập đúng mật khẩu khi còn chờ → báo đang chờ duyệt, không tạo phiên; phiên chỉ hợp lệ khi tài khoản đã duyệt. Lý do: app mở ra internet thì ai cũng đăng ký được, mỗi câu hỏi tốn hàng đợi và lượt model.
- **Phiên bản:** mọi trang gửi `X-App-Version` = commit đang chạy (`APP_VERSION`, gắn lúc build; chạy tay không qua script tự cập nhật thì là `dev`) — script tự cập nhật dùng để kiểm đường qua internet.
- **Header:** CSP `default-src 'self'` (không script / style nội tuyến; dữ liệu cho JS đi qua `<script type="application/json">`), `frame-ancestors 'none'`, `nosniff`, `Referrer-Policy: same-origin`.
- **Dữ liệu theo người:** mọi câu SQL đọc / ghi hội thoại, câu trả lời, đánh giá có điều kiện chủ sở hữu trong `where`. Nút xoá chỉ ẩn; xoá hẳn bằng `manage_users.py`.
- Chữ luật, câu hỏi và câu trả lời chèn vào trang bằng `textContent` / Jinja2 tự thoát — không bao giờ `innerHTML` hay `|safe`.

## Quản trị tài khoản

```
python -m app.web.manage_users                                  danh sách tài khoản
python -m app.web.manage_users --quan-tri <email> bat|tat       quyền quản trị (duyệt tài khoản, khung debug, email báo)
python -m app.web.manage_users --huan-luyen <email> bat|tat     cho phép dùng câu hỏi để fine-tune / đánh giá
python -m app.web.manage_users --khoa <email> bat|tat           khoá tài khoản (huỷ mọi phiên) / mở khoá
python -m app.web.manage_users --duyet <email>                  duyệt tài khoản chờ duyệt (không gửi email)
python -m app.web.manage_users --xoa-hoi-thoai <thread_id>      xoá hẳn một cuộc hội thoại
```

`--duyet` dùng khi trang duyệt không vào được, ví dụ máy chủ dựng mới và chính tài khoản quản trị còn đang chờ.

## Chạy trên Windows

psycopg async không chạy với `ProactorEventLoop` mặc định của Windows, và uvicorn tự chọn loop đó → `server.py` chạy `uvicorn.Server(config).serve()` trong `asyncio.run(..., loop_factory=SelectorEventLoop)`. Chạy: `bash scripts/run_web_demo.sh`.
