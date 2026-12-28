# Kiến trúc

Tổng quan cả hệ thống. Chi tiết từng phần ở `thanh-phan/`. Muốn đổi một lựa chọn ở đây thì đề xuất với người dùng, sửa tài liệu trước, rồi mới sửa code.

## Hệ thống làm gì

Chatbot tra cứu pháp luật thuế Việt Nam chạy trên một máy chủ của gia đình. Người dùng hỏi bằng tiếng Việt; hệ thống tìm Điều luật có hiệu lực tại mốc thời gian của câu hỏi, model trên Cloudflare Workers AI viết câu trả lời (dự phòng: gói miễn phí của Groq, rồi model miễn phí trên OpenRouter), code kiểm từng trích dẫn và con số trước khi hiện. Phạm vi, người dùng, tiêu chí thành công: `project-overview.md`.

## Thành phần

```
                                                             Cloudflare Workers AI · lỗi thì Groq → OpenRouter (đều miễn phí)
                                                                                          ▲ (model viết)
                    ┌────────────────────────── máy chủ (Docker Compose) ─────────────────┼─────────┐
 trình duyệt ──HTTPS──► tailscale serve ──► web (FastAPI) ──► luồng trả lời (các tầng) ───┘         │
 (mạng riêng)       │                        │      ▲                │        │                      │
                    │                        │      │                │        └──► embed (BGE-M3)    │
                    │                        ▼      │                ▼                               │
                    │                      PostgreSQL + pgvector ◄────┘                               │
                    │                        ▲                                                       │
                    │  cron ──► pipeline (Dagster) ──► data/raw/ (bản gốc) ──► Tika ──► tách Điều     │
                    └────────────────────────────────────────────────────────────────────────────────┘
                                 ▲
                    cổng JSON Bộ Tư pháp · congbao.chinhphu.vn · vanban.chinhphu.vn
```

Hai đường vào `web`, mỗi đường một cổng của web:

```
mạng riêng:  trình duyệt ──HTTPS──► tailscale serve :443 ─────────────────────────────────────► web :8000
internet:    trình duyệt ──HTTPS──► <tên>.vercel.app ──(gắn mã bí mật)──► Tailscale Funnel :8443 ──► web :8001
```

| Thành phần | Thư mục | Việc | Tài liệu |
|---|---|---|---|
| Dữ liệu luật | `app/ingest/` | Tải văn bản, giữ bản gốc, tách Điều / khoản / điểm, kiểm chất lượng, nạp database, tính vector | `thanh-phan/du-lieu-luat.md` |
| Pipeline | `app/pipeline/` | Nối các công đoạn thành job Dagster, bài kiểm, lịch, báo khi lỗi | `pipeline-du-lieu.md` |
| Luồng trả lời | `app/answer/` | Hiểu câu hỏi, tìm Điều, đưa căn cứ, model viết, guardrail, lưu | `thanh-phan/luong-tra-loi.md` |
| Guardrail và bài đo | `app/answer/` | Từng phép kiểm, cách đo, số đo hiện tại | `danh-gia.md` |
| Ứng dụng web | `app/web/` | Đăng nhập, Hỏi đáp (stream), Tra cứu, Duyệt tài khoản | `thanh-phan/ung-dung-web.md`, `ui-context.md` |
| Cơ sở dữ liệu | `app/db/` | Schema, migration, quyền | `thanh-phan/co-so-du-lieu.md` |
| Triển khai, cấu hình | `docker-compose*.yml`, `Dockerfile`, `scripts/`, `app/config.py` | Dịch vụ, cổng, biến môi trường, lệnh | `thanh-phan/trien-khai.md` |

## Một câu hỏi đi qua hệ thống

1. Trình duyệt gửi `POST /api/hoi` (đã đăng nhập, có mã CSRF). `web` nhận chủ cuộc hội thoại, xếp câu hỏi vào hàng đợi (mỗi lúc một câu; việc chạy tách khỏi kết nối của trình duyệt, F5 không huỷ).
2. **Hiểu câu hỏi:** mốc thời gian, loại thuế, loại câu hỏi, ý định — quy tắc trước, model khi quy tắc không ra.
3. **Tìm:** từ khoá + theo nghĩa (vector từ `embed`), câu một ý tìm bằng nhiều cách viết, gộp RRF, lọc theo hiệu lực tại mốc → tối đa 5 Điều; kéo thêm Điều được dẫn chiếu.
4. **Dữ kiện code tính:** con số trong câu hỏi thuộc khoảng nào của luật; thời hạn rơi vào ngày nghỉ.
5. **Viết:** mỗi Điều chia thành khối có mã; model (Cloudflare Workers AI; lỗi thì Groq, rồi OpenRouter) ghi mã khối làm căn cứ rồi viết câu trả lời có dấu `[n]`. Chữ chạy ra trình duyệt từng phần, mang nhãn "chưa kiểm căn cứ".
6. **Kiểm:** code chèn nguyên văn theo mã và kiểm khớp từng chữ, kiểm con số theo giá trị, câu đầu theo ý định; không có căn cứ thì nói thật thay cho câu model đoán. Mỗi phép kiểm ghi một dòng theo tầng.
7. **Lưu** bản đã kiểm (`answers`) cùng request và chữ của mọi lời gọi model; trả bản đã kiểm về trình duyệt.

## Dữ liệu đi qua hệ thống

1. Pipeline tải danh sách và văn bản từ các nguồn (nhịp 2 giây/lần), lưu **bản gốc** vào `data/raw/` trước khi xử lý.
2. File đính kèm đọc bằng Apache Tika; chữ từ PDF là OCR (chỉ để tìm).
3. Tách Điều / khoản / điểm kèm vị trí ký tự; kiểm bất biến từng văn bản — trượt thì cách ly.
4. Nạp database (chỉ văn bản đổi), nối quan hệ hợp nhất / sửa đổi / thay thế / chấm dứt, tính vector đoạn mới.
5. Ghi kết quả lần chạy; lỗi → email cho quản trị.

## Công nghệ

| Lớp | Dùng | Vai trò |
|---|---|---|
| Ngôn ngữ | Python 3.12 | Pipeline, luồng trả lời, web |
| Web | FastAPI + uvicorn, HTML/CSS/JS thuần render bằng Jinja2 | Không bước build, không framework frontend |
| Database | PostgreSQL 18 + `pgvector`, `unaccent`; psycopg 3, SQL viết tay | Chữ, vị trí trích dẫn, quan hệ văn bản, vector, lịch sử hỏi đáp ở một chỗ |
| Tìm kiếm | Từ khoá (full-text, bỏ dấu) + theo nghĩa (vector), gộp bằng reciprocal rank fusion (k = 60) | Mỗi cách bắt được câu cách kia bỏ sót |
| Embedding | BGE-M3 (MIT, 1.024 chiều, 8.192 token), GGUF f16 tự chuyển từ trọng số gốc, `llama-server` riêng | Mỗi đoạn gắn ngữ cảnh (loại, số hiệu, tên văn bản, tên Điều) trước khi tính |
| Model viết | Cloudflare Workers AI, model chọn bằng bài đo (`CLOUDFLARE_MODEL`, `danh-gia.md` mục 5); dự phòng: gpt-oss-120b trên Groq gói miễn phí (`GROQ_MODEL`), rồi model miễn phí (`:free`) trên OpenRouter (`OPENROUTER_MODEL`). Qwen3.5-2B (Apache-2.0, GGUF `Q4_K_M`, `llama-server`) chỉ chạy khi chưa có khoá model ngoài nào, hoặc trên máy viết code | Viết câu trả lời; tách câu nhiều ý; phân loại câu hỏi khi từ khoá không ra |
| Chạy model | Workers AI, Groq, OpenRouter (đều API kiểu OpenAI; Groq ép đúng JSON schema, hai nơi kia chỉ "cố gắng"; code kiểm lại đầu ra của cả ba); llama.cpp `llama-server` cho Qwen3.5-2B | `llama-server`: API kiểu OpenAI, ép đầu ra theo JSON schema (grammar), tham số là cờ lệnh rõ ràng. Trên CPU nhanh hơn OpenVINO GenAI; ONNX Runtime GenAI chưa chạy được Qwen3.5 (`danh-gia.md`, Số đo) |
| Đọc file đính kèm | Apache Tika 4.1.0 trên Java 21 | `.doc`, RTF, PDF → XHTML → dòng chữ |
| Điều phối trả lời | Hàm async tuần tự, không thư viện điều phối | Mỗi tầng một hàm có hợp đồng vào / ra (dataclass); luồng cố định, không agent; lượt trước đọc từ khung câu hỏi đã lưu; tiến độ và chữ đang viết đi qua hàm gọi lại |
| Điều phối pipeline | Dagster | Mỗi công đoạn một asset, log riêng, bài kiểm chất lượng dữ liệu |
| Đóng gói | Docker Compose: `db`, `embed`, `web` (+ `pipeline` khi cập nhật dữ liệu, `llm` khi chưa có khoá model ngoài); mặc định CPU, `docker-compose.gpu.yml` cho GPU NVIDIA | Một lệnh dựng đủ trên máy chủ |
| Truy cập | Mạng riêng: Tailscale `serve`. Internet: Vercel (chỉ cấu hình chuyển tiếp, gắn mã bí mật) → Tailscale Funnel → cổng internet riêng của web | Không cần tên miền; trình duyệt chỉ thấy địa chỉ `vercel.app`; cổng internet chặn mọi yêu cầu thiếu mã bí mật trước cả bước đăng nhập; tắt bằng một lệnh |
| Đăng nhập | Email + mật khẩu (Argon2id), mã OTP qua SMTP; tài khoản mới chờ quản trị duyệt; hai vai trò: người dùng, quản trị | Theo các cheat sheet OWASP |
| Cấu hình | python-dotenv, `.env` | Bí mật không nằm trong code |

## Chạy ở đâu

- **Máy chủ (24/7):** một máy chỉ có CPU (4 nhân, 8 GB RAM) chạy Windows; Ubuntu trong WSL2; Docker Engine chạy `docker-compose.yml` ở chế độ CPU. Quản trị từ xa bằng SSH qua mạng riêng Tailscale.
- **Máy viết code** có GPU 6 GB: chạy thẳng bằng `scripts/run_*.sh` khi cần.
- **Chỉ model viết ở ngoài:** hai lời gọi model (phân tích câu hỏi, viết) tới Cloudflare Workers AI, gửi câu hỏi (kèm câu trước khi hỏi nối tiếp) và đoạn luật làm ngữ cảnh — không gửi email, tên, lịch sử khác. Gọi thẳng Workers AI, không qua AI Gateway: Workers AI không giữ đầu vào / đầu ra, không dùng để huấn luyện (trang Data usage của Cloudflare). Dự phòng Groq: hợp đồng dịch vụ cấm Groq dùng đầu vào / đầu ra để huấn luyện (mục 4.2), mặc định không lưu, chỉ có thể ghi tạm tới 30 ngày khi điều tra lỗi hoặc lạm dụng — tắt được bằng Zero Data Retention trong Data Controls; dùng gói Free không gắn thẻ nên không phát sinh tiền. Dự phòng OpenRouter chỉ dùng model `:free` (code từ chối tên model khác — không phát sinh tiền) và mặc định chỉ đi tới nhà cung cấp không thu dữ liệu (`provider.data_collection: deny`); nhà cung cấp của bản miễn phí có thể giữ hoặc dùng dữ liệu để huấn luyện, nên nới thiết lập này là quyết định của người dùng. Database, BGE-M3, tìm kiếm, chèn nguyên văn, mọi guardrail, prompt ở lại máy chủ.
- **Cloudflare lỗi thì vẫn trả lời:** mạng, hết lượt miễn phí, token sai, JSON sai → Groq viết, Groq lỗi thì OpenRouter, giao diện ghi rõ; mọi nơi lỗi → báo người hỏi tầng nào lỗi (`thanh-phan/luong-tra-loi.md`, Gọi model). Không dùng model nhỏ trên máy chủ làm dự phòng.

## Thư mục

```
app/config.py   nơi duy nhất đọc biến môi trường
app/db/         schema, migration, bài tự kiểm database
app/ingest/     tải, tách, nạp văn bản — mỗi file một việc, tên là việc đó
app/pipeline/   job Dagster (definitions.py), lệnh chạy + báo lỗi (run_weekly_update.py)
app/answer/     luồng trả lời
app/web/        web app, templates/, static/
scripts/        chạy server model, web, pipeline; đo tốc độ
docker/         khởi tạo database trong Docker
data/raw/       bản gốc tải về (không commit); data/converted/ chữ Tika đọc (tạo lại được)
dagster_home/   lịch sử chạy pipeline (chỉ commit dagster.yaml)
docs/           tài liệu
```

## Quy tắc bất biến

Code không bao giờ được phá các quy tắc này. Thấy cần phá → dừng lại, hỏi người dùng.

1. **Không trích dẫn nào hiện ra nếu không khớp từng chữ** với một đoạn đã lưu. Không khớp thì bỏ, không "sửa cho gần đúng".
2. **Chữ OCR không bao giờ được trích** (`text_origin = 'ocr'`, gồm mọi chữ từ PDF); căn cứ từ đó chỉ hiện số hiệu + link.
3. **Luôn lưu bản gốc ra `data/raw/` trước khi xử lý**, không sửa bản gốc; bản bị nguồn sửa giữ trong `history/`.
4. **Tôn trọng nguồn dữ liệu:** mọi lần tải qua `download_and_save` với khoảng nghỉ `FETCH_DELAY_SECONDS`; tuân thủ robots.txt; không vượt CAPTCHA; ghi nguồn.
5. **Mọi câu trả lời gắn với một mốc thời gian** và chỉ dùng căn cứ có hiệu lực tại mốc (hoặc gắn nhãn).
6. **Bot không kết luận vi phạm** — trả lời dạng nếu–thì, đủ mọi trường hợp, mỗi cách xử lý có căn cứ.
7. **Mọi lời gọi model đi qua một chỗ duy nhất** và ghi `usage_log`.
8. **Bí mật không vào code, log hay git.**
9. **App dùng user `taxassistant`**, không dùng `postgres`.
10. **Không công đoạn dùng model nào được đưa vào dùng khi chưa có bài đo** trong `danh-gia.md` và kết quả mốc gốc; mỗi lần đổi prompt, model, cách tìm kiếm phải đo lại, chỉ số chính không được xấu đi.
11. **Một văn bản lỗi không làm hỏng cả công đoạn** — ghi lỗi kèm id, chạy tiếp; chỉ dừng khi nguồn có dấu hiệu sập, báo lỗi rõ.
12. **Thông tin quyết định đúng sai lấy tất định khi làm được** (quy tắc, so khớp, tra bảng). Model chỉ dùng ở chỗ quy tắc không làm được, phải đo được trên bộ có nhãn, không dùng để lọc cứng căn cứ.
13. **Không dùng đầu ra của Claude** (câu trả lời, nhãn, điểm chấm, câu hỏi sinh ra) **làm dữ liệu huấn luyện bất kỳ model nào** (Usage Policy của Anthropic: "model distillation"; Commercial Terms mục D.4). Dữ liệu huấn luyện chỉ từ người dùng thật, quy tắc, dữ liệu luật, model có giấy phép mở.
14. **Mọi đường dẫn cần phiên đăng nhập, trừ danh sách công khai; đường dẫn quản trị chỉ cho tài khoản quản trị** — cả hai chặn ở một middleware; mọi câu SQL trên dữ liệu người dùng có điều kiện chủ sở hữu; mật khẩu, mã OTP, mã phiên không lưu dạng gốc, không ghi log.
15. **Câu trả lời của model không tự thành dữ liệu huấn luyện:** chỉ tài khoản `allow_training`; chỉ câu được chấm `dung` làm đích huấn luyện; `sai` / `chua_du` chỉ làm dữ liệu đánh giá hoặc phải sửa tay trước; tập đánh giá chia theo cuộc hội thoại và cố định.

## Rủi ro đã biết

1. **Cổng JSON Bộ Tư pháp có thể tắt bất cứ lúc nào** (không có tài liệu công bố) → luôn lưu bản gốc, có nguồn dự phòng.
2. **Lịch sử sửa đổi không đầy đủ** — chỉ có trong chú thích văn bản hợp nhất, rất không đều.
3. **Luật bị sửa tới từng cụm từ** — theo dõi theo Điều/khoản chỉ là gần đúng.
4. **Người dùng có thể đọc "cách xử lý" như kết luận** dù bot trình bày nếu–thì.
5. **Bộ tách có giới hạn:** ngoặc kép không đóng trong văn bản sửa đổi làm các Điều sau nhập vào Điều đang mở; một số Điều rất dài (`nguon-du-lieu.md`).
6. **Máy chủ chạy CPU, 8 GB RAM (một thanh, kênh đơn):** đọc ngữ cảnh chiếm phần lớn thời gian một câu, sinh chữ chạm trần băng thông RAM → ngữ cảnh giữ gọn, kết luận chạy ra trước giải thích. Model trên CPU không cho cùng chữ giữa hai lần chạy (`danh-gia.md`, Bài đo cả luồng).
7. **Model nhỏ đôi khi chọn sai trường hợp** (hỏi khai theo quý, trả lời mốc khai theo tháng) dù căn cứ đúng có trong ngữ cảnh — trích dẫn vẫn là nguyên văn và kiểm được, nhưng người đọc phải xem thẻ căn cứ.
8. **Cloudflare đổi giá, gỡ model, hết lượt miễn phí** (10.000 neuron/ngày, đặt lại 7:00 sáng giờ Việt Nam; dùng quá lượt thì có thể bị chặn tới khoảng 24 giờ sau lần dùng cuối) → dự phòng Groq (10 lượt gọi/phút, 100 lượt/ngày, 8.000 token/phút, 200.000 token/ngày → khoảng 35 câu/ngày), rồi OpenRouter (model `:free`: 20 lượt gọi/phút, 50 lượt/ngày khi tài khoản chưa từng nạp tiền; thường bị 429 vì nhà cung cấp quá tải, hay gỡ / đổi model). Mọi nơi hết lượt → báo người hỏi, chờ có lượt lại. Đổi model = đổi `CLOUDFLARE_MODEL` / `GROQ_MODEL` / `OPENROUTER_MODEL` và đo lại.
9. **Đường internet phụ thuộc hai gói miễn phí:** Vercel cắt yêu cầu chuyển tiếp sau 120 giây (trang Hỏi đáp tự nối lại) và lưu đệm theo `Cache-Control` của app (web gửi `no-store` cho mọi trang trừ `/static/`); Tailscale Funnel còn là bản thử nghiệm, có giới hạn băng thông không công bố. Hai gói đều dành cho dùng cá nhân — mở cho khách hàng thì phải xem lại điều khoản. Hỏng thì vẫn vào được qua mạng riêng.
