"""Web app: Hỏi (luồng trả lời LangGraph) + Tra cứu (đọc thẳng văn bản), có đăng nhập. docs/ui-context.md

Chạy:  bash scripts/run_web_demo.sh      (cần bash scripts/run_model_server.sh đang chạy)
Nghe 127.0.0.1; máy khác vào qua `tailscale serve` (HTTPS) — docs/thanh-phan/ung-dung-web.md, Bảo mật.

Middleware chặn mặc định: mọi đường dẫn cần phiên đăng nhập trừ PUBLIC_PATHS và /static/; mọi POST qua kiểm CSRF.
Route chỉ kiểm đầu vào và gọi xuống app/answer, app/web — không gọi model, không viết SQL ở đây.
"""

import asyncio
import hmac
import logging
import socket
import sys
import uuid
from contextlib import asynccontextmanager
from pathlib import Path
from urllib.parse import parse_qs

import uvicorn
from fastapi import FastAPI, Request
from fastapi.responses import FileResponse, JSONResponse, PlainTextResponse, RedirectResponse, StreamingResponse
from fastapi.staticfiles import StaticFiles
from fastapi.templating import Jinja2Templates
from langgraph.checkpoint.postgres.aio import AsyncPostgresSaver

from app import config
from app.answer.answer_graph import build_answer_graph
from app.answer.call_model import model_is_ready
from app.answer.present_answer import turn_view
from app.web import (approve_accounts, authenticate_users, manage_conversations, read_library, read_performance,
                     send_email_codes)
from app.web.run_answer_jobs import AnswerJobs, ndjson_line

log = logging.getLogger(__name__)

WEB_DIR = Path(__file__).parent
THREAD_COOKIE = "hoi_thoai"
MAX_QUESTION_CHARS = 2000
MAX_FORM_BYTES = 10_000
# Trang không cần đăng nhập. Thêm đường dẫn vào đây phải có lý do (docs/code-standards.md, Web và API).
PUBLIC_PATHS = {"/dang-nhap", "/dang-ky", "/dang-ky/xac-nhan", "/quen-mat-khau", "/quen-mat-khau/xac-nhan"}
# Trang chỉ cho tài khoản quản trị (docs/thanh-phan/ung-dung-web.md, Vai trò). Người khác nhận 404 như đường dẫn không có.
ADMIN_PATHS = {"/duyet-tai-khoan"}
NOT_FOUND = "Không có trang này."
SAFE_METHODS = {"GET", "HEAD", "OPTIONS"}
SECURITY_HEADERS = {
    # Chỉ script / style / ảnh từ chính app; ảnh data: cho favicon. Không script nội tuyến.
    "Content-Security-Policy": "default-src 'self'; img-src 'self' data:; object-src 'none'; base-uri 'none'; "
                               "form-action 'self'; frame-ancestors 'none'",
    "X-Content-Type-Options": "nosniff",
    "Referrer-Policy": "same-origin",
}
# Đường internet (docs/thanh-phan/ung-dung-web.md, Bảo mật): Vercel gắn mã vào header này; cổng internet chỉ mở khi
# mã đủ dài.
PROXY_SECRET_HEADER = "x-proxy-secret"
MINIMUM_PROXY_SECRET_LENGTH = 32
CODE_SENT = "Nếu email hợp lệ, mã xác nhận đã được gửi — xem hộp thư (cả mục Spam). Mã hết hạn sau 10 phút."
# Câu hỏi mẫu trên màn hình trống — bấm là hỏi.
SAMPLE_QUESTIONS = [
    "Nộp hồ sơ khai thuế quá thời hạn từ 61 đến 90 ngày thì bị phạt bao nhiêu?",
    "Thuế suất thuế thu nhập doanh nghiệp năm 2026 là bao nhiêu?",
    "Hộ kinh doanh có doanh thu bao nhiêu thì không phải nộp thuế?",
    "Năm 2026 còn phải nộp lệ phí môn bài không?",
]

@asynccontextmanager
async def lifespan(app: FastAPI):
    # Đăng ký / quên mật khẩu cần gửi mã — thiếu cấu hình thì dừng ngay, kèm cách sửa, thay vì lỗi 500 lúc đăng ký
    for name in ("AUTH_SECRET", "SMTP_USER", "SMTP_PASSWORD"):
        config.require_env(name)
    async with AsyncPostgresSaver.from_conn_string(config.DATABASE_CONNECTION) as checkpointer:
        await checkpointer.setup()
        # Mỗi lúc một câu hỏi: llama-server chạy -np 1, checkpointer dùng một kết nối (docs/code-standards.md) —
        # hàng đợi chạy lần lượt, tách khỏi kết nối của trình duyệt (run_answer_jobs)
        app.state.jobs = AnswerJobs(build_answer_graph(checkpointer))
        app.state.jobs.start()
        log.info("Sẵn sàng.")
        yield
        await app.state.jobs.stop()


app = FastAPI(lifespan=lifespan, docs_url=None, redoc_url=None, openapi_url=None)
app.mount("/static", StaticFiles(directory=WEB_DIR / "static"), name="static")
templates = Jinja2Templates(directory=WEB_DIR / "templates")


# ---------------------------------------------------------------- Đăng nhập, CSRF (OWASP)


def is_same_origin_request(request: Request) -> bool:
    """Sec-Fetch-Site là tín hiệu chính; trình duyệt không gửi thì Origin phải là địa chỉ của app. Thiếu cả hai → không
    tin (OWASP CSRF Prevention cheat sheet)."""
    site = request.headers.get("sec-fetch-site")
    if site is not None:
        return site in ("same-origin", "none")
    allowed = {config.WEB_PUBLIC_ORIGIN, config.WEB_INTERNET_ORIGIN, f"http://127.0.0.1:{config.WEB_PORT}",
               f"http://localhost:{config.WEB_PORT}"}
    return request.headers.get("origin") in allowed - {""}


async def form_fields(request: Request) -> dict[str, str]:
    """Form urlencoded → dict (thư viện chuẩn, không cần python-multipart). Body quá lớn → rỗng."""
    body = await request.body()
    if len(body) > MAX_FORM_BYTES:
        return {}
    return {key: values[0] for key, values in parse_qs(body.decode("utf-8", "replace"), keep_blank_values=True).items()}


async def submitted_csrf_token(request: Request) -> str:
    """Mã CSRF gửi kèm: header X-CSRF-Token (fetch) hoặc ô ẩn csrf (form). Body đọc ở đây vẫn tới được route —
    BaseHTTPMiddleware của Starlette giữ lại body đã đọc (_CachedRequest)."""
    if token := request.headers.get("x-csrf-token"):
        return token
    if request.headers.get("content-type", "").startswith("application/x-www-form-urlencoded"):
        return (await form_fields(request)).get("csrf", "")
    return ""


def internet_port_enabled() -> bool:
    return config.WEB_INTERNET_PORT > 0 and len(config.INTERNET_PROXY_SECRET) >= MINIMUM_PROXY_SECRET_LENGTH


def came_through_internet_port(request: Request) -> bool:
    """Cổng của socket đã nhận kết nối (scope["server"] của uvicorn), không phải header — người ngoài không giả được."""
    server = request.scope.get("server")
    return config.WEB_INTERNET_PORT > 0 and server is not None and server[1] == config.WEB_INTERNET_PORT


def has_proxy_secret(request: Request) -> bool:
    return internet_port_enabled() and hmac.compare_digest(
        request.headers.get(PROXY_SECRET_HEADER, "").encode(), config.INTERNET_PROXY_SECRET.encode())


def with_security_headers(response):
    response.headers.update(SECURITY_HEADERS)
    response.headers["X-App-Version"] = config.APP_VERSION  # script tự cập nhật kiểm qua địa chỉ internet
    # Vercel lưu đệm theo header của app — trang đã đăng nhập không bao giờ được nằm trong bộ đệm dùng chung
    response.headers.setdefault("Cache-Control", "no-store")
    return response


@app.middleware("http")
async def require_login(request: Request, call_next):
    if came_through_internet_port(request) and not has_proxy_secret(request):
        return with_security_headers(PlainTextResponse("Không có quyền.", 403))
    path = request.url.path
    unsafe = request.method not in SAFE_METHODS
    if unsafe and not is_same_origin_request(request):
        return with_security_headers(PlainTextResponse("Yêu cầu bị chặn: không đến từ trang của app.", 403))
    request.state.session = None
    if path not in PUBLIC_PATHS and not path.startswith("/static/"):
        session = await authenticate_users.find_session(request.cookies.get(authenticate_users.SESSION_COOKIE, ""))
        if session is None:
            if path.startswith("/api/"):
                return with_security_headers(JSONResponse({"loi": "Phiên đăng nhập đã hết. Tải lại trang."}, 401))
            return with_security_headers(RedirectResponse("/dang-nhap", 303))
        if path in ADMIN_PATHS and not session.user.is_admin:
            return with_security_headers(PlainTextResponse(NOT_FOUND, 404))
        if unsafe and not hmac.compare_digest(await submitted_csrf_token(request), session.csrf_token):
            return with_security_headers(PlainTextResponse("Yêu cầu bị chặn: thiếu mã CSRF. Tải lại trang.", 403))
        request.state.session = session
    response = await call_next(request)
    if path.startswith("/static/"):
        response.headers.setdefault("Cache-Control", "no-cache")  # dùng lại được, hỏi lại bằng ETag
    return with_security_headers(response)


def account_page(request: Request, mode: str, **context):
    return templates.TemplateResponse(request, "tai_khoan.html", {"mode": mode, **context})


@app.get("/dang-nhap")
async def login_page(request: Request, xong: str = ""):
    done = {"dang_ky": "Đã tạo tài khoản — đang chờ duyệt. Bạn sẽ nhận email khi tài khoản dùng được.",
            "mat_khau": "Đã đổi mật khẩu — đăng nhập lại."}
    return account_page(request, "dang_nhap", thong_bao=done.get(xong))


@app.post("/dang-nhap")
async def login(request: Request):
    fields = await form_fields(request)
    user, error = await authenticate_users.check_login(fields.get("email", ""), fields.get("mat_khau", ""))
    if user is None:
        return account_page(request, "dang_nhap", loi=error, email=fields.get("email", "")[:254])
    token = await authenticate_users.create_session(user.id)
    response = RedirectResponse("/hoi", status_code=303)
    response.set_cookie(authenticate_users.SESSION_COOKIE, token, httponly=True, secure=True, samesite="lax", path="/",
                        max_age=int(authenticate_users.SESSION_LIFETIME.total_seconds()))
    return response


@app.post("/dang-xuat")
async def logout(request: Request):
    await authenticate_users.end_session(request.cookies.get(authenticate_users.SESSION_COOKIE, ""))
    response = RedirectResponse("/dang-nhap", status_code=303)
    response.delete_cookie(authenticate_users.SESSION_COOKIE, path="/", secure=True, httponly=True, samesite="lax")
    return response


# Đăng ký và quên mật khẩu cùng một luồng: bước 1 nhập email → gửi mã; bước 2 nhập mã + mật khẩu mới.
CODE_FLOWS = {"/dang-ky": ("dang_ky", send_email_codes.REGISTER), "/quen-mat-khau": ("quen", send_email_codes.RESET_PASSWORD)}


@app.get("/dang-ky")
@app.get("/quen-mat-khau")
async def code_request_page(request: Request):
    mode, _ = CODE_FLOWS[request.url.path]
    return account_page(request, mode, buoc=1)


@app.post("/dang-ky")
@app.post("/quen-mat-khau")
async def code_request(request: Request):
    mode, purpose = CODE_FLOWS[request.url.path]
    email = (await form_fields(request)).get("email", "")[:254]
    await send_email_codes.request_code(email, purpose)
    return account_page(request, mode, buoc=2, email=email, thong_bao=CODE_SENT)


@app.post("/dang-ky/xac-nhan")
async def confirm_registration(request: Request):
    fields = await form_fields(request)
    error = await send_email_codes.complete_registration(
        fields.get("email", ""), fields.get("ma", ""), fields.get("ten", ""), fields.get("mat_khau", ""))
    if error:
        return account_page(request, "dang_ky", buoc=2, loi=error, email=fields.get("email", "")[:254],
                            ten=fields.get("ten", "")[:80])
    await approve_accounts.announce_new_account(fields.get("email", ""), fields.get("ten", ""))
    return RedirectResponse("/dang-nhap?xong=dang_ky", status_code=303)


@app.post("/quen-mat-khau/xac-nhan")
async def confirm_password_reset(request: Request):
    fields = await form_fields(request)
    error = await send_email_codes.complete_password_reset(
        fields.get("email", ""), fields.get("ma", ""), fields.get("mat_khau", ""))
    if error:
        return account_page(request, "quen", buoc=2, loi=error, email=fields.get("email", "")[:254])
    return RedirectResponse("/dang-nhap?xong=mat_khau", status_code=303)


# ---------------------------------------------------------------- Hỏi


def current_user(request: Request) -> authenticate_users.User:
    return request.state.session.user


@app.get("/")
async def home():
    return RedirectResponse("/hoi")


def thread_id_of(request: Request) -> str | None:
    value = request.cookies.get(THREAD_COOKIE, "")
    try:
        return str(uuid.UUID(value))
    except ValueError:
        return None


def set_thread_cookie(response, thread_id: str) -> None:
    # Mã cuộc hội thoại không phải bí mật: mọi lần đọc / ghi đều kiểm chủ sở hữu (manage_conversations, read_library)
    response.set_cookie(THREAD_COOKIE, thread_id, httponly=True, secure=True, samesite="lax", max_age=60 * 60 * 24 * 365)


async def shell_context(request: Request, page: str) -> dict:
    """Phần có mặt trên mọi trang: người đăng nhập, mã CSRF, danh sách cuộc hội thoại của người này; với quản trị
    thêm số tài khoản đang chờ (None với người khác — thanh bên không hiện mục Duyệt tài khoản)."""
    user = current_user(request)
    waiting = len(await approve_accounts.list_pending_accounts()) if user.is_admin else None
    return {"trang": page, "user": user, "csrf": request.state.session.csrf_token, "so_cho_duyet": waiting,
            "threads": await read_library.list_threads(user.id), "current_thread": thread_id_of(request)}


@app.get("/hoi")
async def ask_page(request: Request, hoi_thoai: str = ""):
    if hoi_thoai:  # chọn một cuộc hội thoại ở thanh bên
        response = RedirectResponse("/hoi", status_code=303)
        try:
            set_thread_cookie(response, str(uuid.UUID(hoi_thoai)))
        except ValueError:
            pass
        return response
    user = current_user(request)
    thread_id = thread_id_of(request)
    # Cuộc hội thoại của người khác → không có lượt nào (câu SQL lọc theo chủ); hỏi tiếp sẽ sang cuộc mới (ask)
    turns = [turn_view(row) for row in await read_library.load_thread_turns(thread_id, user.id)] if thread_id else []
    context = await shell_context(request, "hoi")
    response = templates.TemplateResponse(request, "hoi.html", {
        **context, "turns": turns, "samples": SAMPLE_QUESTIONS})
    if thread_id is None:
        set_thread_cookie(response, str(uuid.uuid4()))
    return response


@app.post("/hoi/moi")
async def new_conversation():
    response = RedirectResponse("/hoi", status_code=303)
    set_thread_cookie(response, str(uuid.uuid4()))
    return response


@app.post("/hoi/an")
async def hide_conversation(request: Request):
    """Nút xoá ở thanh bên: chỉ ẩn khỏi danh sách (docs/thanh-phan/ung-dung-web.md, Bảo mật)."""
    try:
        thread_id = str(uuid.UUID((await form_fields(request)).get("hoi_thoai", "")))
    except ValueError:
        return RedirectResponse("/hoi", status_code=303)
    await manage_conversations.hide_conversation(thread_id, current_user(request).id)
    response = RedirectResponse("/hoi", status_code=303)
    if thread_id == thread_id_of(request):
        set_thread_cookie(response, str(uuid.uuid4()))
    return response


def one_line_stream(payload: dict) -> StreamingResponse:
    return StreamingResponse(iter([ndjson_line(payload)]), media_type="application/x-ndjson")


@app.post("/api/hoi")
async def ask(request: Request):
    try:
        body = await request.json()
        question = str(body.get("cau_hoi", "")).strip()[:MAX_QUESTION_CHARS]
    except (ValueError, AttributeError):  # không phải JSON UTF-8 hợp lệ — trình duyệt luôn gửi đúng
        question = ""
    if not question:
        return one_line_stream({"loi": "Câu hỏi trống."})
    if not await model_is_ready():
        # người đọc là người hỏi, không phải người quản trị: nói việc họ làm được (đợi, hỏi lại, báo)
        return one_line_stream({"loi": "Máy chủ chưa sẵn sàng trả lời — model đang khởi động hoặc đang tắt. "
                                       "Đợi 1–2 phút rồi hỏi lại; vẫn lỗi thì báo người quản trị."})
    user = current_user(request)
    jobs: AnswerJobs = request.app.state.jobs
    if jobs.unfinished_job(user.id):  # trang thường đã khoá nút Gửi; còn lại: hai thẻ trình duyệt cùng lúc
        return one_line_stream({"loi": "Câu hỏi trước của bạn chưa xong — chờ xong hoặc bấm Dừng rồi hỏi tiếp."})
    thread_id = thread_id_of(request) or str(uuid.uuid4())
    new_thread = not await manage_conversations.claim_conversation(thread_id, user.id)
    if new_thread:  # cuộc hội thoại của người khác, không chủ, hoặc đã ẩn → hỏi trong cuộc mới
        thread_id = str(uuid.uuid4())
        await manage_conversations.claim_conversation(thread_id, user.id)
    job = await jobs.submit(user.id, thread_id, question, show_debug=user.is_admin)
    # trình duyệt ngắt kết nối chỉ dừng theo dõi, việc vẫn chạy (GET /api/hoi/{việc}/theo-doi để nối lại)
    response = StreamingResponse(jobs.follow(job), media_type="application/x-ndjson")
    if new_thread:
        set_thread_cookie(response, thread_id)
    return response


@app.get("/api/hoi/dang-chay")
async def running_question(request: Request):
    """Việc mới nhất của người này trong cuộc hội thoại đang mở — trang Hỏi đáp nối lại khi tải."""
    job = request.app.state.jobs.latest_job(current_user(request).id, thread_id_of(request))
    return JSONResponse(job.view() if job else {})


@app.get("/api/hoi/{job_id}/theo-doi")
async def follow_question(request: Request, job_id: str):
    jobs: AnswerJobs = request.app.state.jobs
    job = jobs.job_of(job_id, current_user(request).id)
    if job is None:
        return JSONResponse({"loi": "Không còn câu hỏi này."}, status_code=404)
    return StreamingResponse(jobs.follow(job), media_type="application/x-ndjson")


@app.post("/api/hoi/{job_id}/dung")
async def stop_question(request: Request, job_id: str):
    jobs: AnswerJobs = request.app.state.jobs
    job = jobs.job_of(job_id, current_user(request).id)
    if job is None:
        return JSONResponse({"loi": "Không còn câu hỏi này."}, status_code=404)
    await jobs.cancel(job)
    return JSONResponse({"da_dung": True})


@app.post("/api/danh-gia")
async def rate_answer(request: Request):
    """Người hỏi chấm câu trả lời: dung / sai / chua_du + ghi chú (docs/danh-gia.md, Dữ liệu từ lịch sử hỏi đáp)."""
    try:
        body = await request.json()
        answer_id, verdict, note = int(body["answer_id"]), str(body["nhan"]), str(body.get("ghi_chu") or "")
    except (ValueError, TypeError, KeyError, AttributeError):
        return JSONResponse({"ok": False}, 400)
    saved = await manage_conversations.save_feedback(answer_id, current_user(request).id, verdict, note)
    return JSONResponse({"ok": saved}, 200 if saved else 404)


# ---------------------------------------------------------------- Duyệt tài khoản (ADMIN_PATHS — middleware đã kiểm quyền)


@app.get("/duyet-tai-khoan")
async def approval_page(request: Request, xong: str = ""):
    done = {"duyet": "Đã duyệt — người đăng ký nhận email báo.", "tu_choi": "Đã từ chối — tài khoản bị khoá."}
    return templates.TemplateResponse(request, "duyet_tai_khoan.html", {
        **await shell_context(request, "duyet_tai_khoan"), "accounts": await approve_accounts.list_pending_accounts(),
        "thong_bao": done.get(xong)})


@app.post("/duyet-tai-khoan")
async def decide_account(request: Request):
    fields = await form_fields(request)
    decisions = {"duyet": approve_accounts.approve_account, "tu_choi": approve_accounts.reject_account}
    action, account = fields.get("viec", ""), fields.get("tai_khoan", "")
    # isdecimal (không isdigit: "²" qua isdigit nhưng int() báo lỗi); ≤ 18 chữ số thì vừa bigint
    if action in decisions and account.isdecimal() and len(account) <= 18 and await decisions[action](int(account)):
        return RedirectResponse(f"/duyet-tai-khoan?xong={action}", status_code=303)
    return RedirectResponse("/duyet-tai-khoan", status_code=303)  # đã xử lý ở thẻ khác, hoặc form sai


# ---------------------------------------------------------------- Tra cứu


@app.get("/tra-cuu")
async def library_page(request: Request, q: str = "", con_hieu_luc: int = 0, cap: str = "", trang: int = 1):
    rank = int(cap) if cap.isdigit() and int(cap) in read_library.RANK_NAMES else None
    page = max(1, trang)
    documents, has_next = await read_library.list_documents(q[:200], bool(con_hieu_luc), rank, page)
    return templates.TemplateResponse(request, "tra_cuu.html", {
        **await shell_context(request, "tra_cuu"), "documents": documents, "has_next": has_next, "page": page,
        "q": q[:200], "con_hieu_luc": bool(con_hieu_luc), "cap": rank, "ranks": read_library.RANK_NAMES,
    })


@app.get("/hieu-nang")
async def performance_page(request: Request):
    return templates.TemplateResponse(request, "hieu_nang.html", {
        **await shell_context(request, "hieu_nang"), "p": await read_performance.load_performance(current_user(request).id)})


@app.get("/van-ban/{document_id}")
async def document_page(request: Request, document_id: str, so_hieu: str = ""):
    try:
        document_id = str(uuid.UUID(document_id))
    except ValueError:
        return RedirectResponse("/tra-cuu")
    document = await read_library.load_document(document_id)
    if document is None:
        # Link căn cứ cũ: văn bản đã được nạp lại với mã mới (save_to_database) → sang văn bản cùng số hiệu.
        # Trình duyệt giữ phần #địa chỉ khi chuyển trang, nên vẫn tới đúng Điều / khoản.
        current_id = await read_library.find_document_by_number(so_hieu) if so_hieu else None
        return RedirectResponse(f"/van-ban/{current_id}" if current_id else "/tra-cuu")
    return templates.TemplateResponse(request, "van_ban.html", {**await shell_context(request, "tra_cuu"), "d": document})


@app.get("/ban-goc/{document_id}")
async def original_file(document_id: str):
    """File gốc (PDF/Word) đã tải về; văn bản chỉ có HTML thì chuyển sang trang nguồn."""
    try:
        document_id = str(uuid.UUID(document_id))
    except ValueError:
        return RedirectResponse("/tra-cuu")
    document = await read_library.load_document(document_id)
    if document is None:
        return RedirectResponse("/tra-cuu")
    path = read_library.original_file(document)
    if path is None:
        return RedirectResponse(document["source_url"] or "/tra-cuu")
    return FileResponse(path, filename=path.name)


def main() -> None:
    sys.stdout.reconfigure(encoding="utf-8")
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s: %(message)s")
    # Trong Docker phải nghe 0.0.0.0; docker-compose.yml chỉ mở cổng ra 127.0.0.1 của máy chủ
    in_docker = Path("/.dockerenv").exists()
    if config.WEB_HOST not in ("127.0.0.1", "localhost", "::1") and not in_docker:
        log.warning("WEB_HOST=%s: cookie đăng nhập có cờ Secure nên chỉ đăng nhập được qua HTTPS (tailscale serve) "
                    "hoặc http://127.0.0.1 — đặt WEB_HOST=127.0.0.1 trong .env", config.WEB_HOST)
    # Một server, hai socket: cổng mạng riêng và (khi bật) cổng internet — middleware phân biệt theo cổng đã nhận
    if config.WEB_INTERNET_PORT == config.WEB_PORT:
        raise RuntimeError("WEB_INTERNET_PORT phải khác WEB_PORT (cổng internet là cổng riêng) — sửa .env")
    sockets = [socket.create_server((config.WEB_HOST, config.WEB_PORT))]
    if internet_port_enabled():
        sockets.append(socket.create_server((config.WEB_HOST, config.WEB_INTERNET_PORT)))
        log.info("Mở cổng internet %d — chỉ nhận yêu cầu mang mã bí mật của Vercel", config.WEB_INTERNET_PORT)
    elif config.WEB_INTERNET_PORT > 0:
        log.warning("WEB_INTERNET_PORT=%d nhưng INTERNET_PROXY_SECRET trống hoặc ngắn hơn %d ký tự — không mở cổng "
                    "internet", config.WEB_INTERNET_PORT, MINIMUM_PROXY_SECRET_LENGTH)
    server = uvicorn.Server(uvicorn.Config(app, host=config.WEB_HOST, port=config.WEB_PORT, log_level="info"))
    # uvicorn tự chọn ProactorEventLoop trên Windows — psycopg async cần SelectorEventLoop (docs/code-standards.md).
    asyncio.run(server.serve(sockets=sockets), loop_factory=asyncio.SelectorEventLoop if sys.platform == "win32" else None)


def self_check() -> None:
    """Cổng internet chặn yêu cầu thiếu / sai mã, header lưu đệm. Không cần database (chỉ gọi trang công khai)."""
    from fastapi.testclient import TestClient  # chỉ bài tự kiểm cần

    client = TestClient(app, base_url="https://testserver")  # scope["server"] = ("testserver", 443)
    secret = "m" * MINIMUM_PROXY_SECRET_LENGTH
    config.WEB_PORT, config.WEB_INTERNET_PORT, config.INTERNET_PROXY_SECRET = 8000, 443, secret
    assert client.get("/dang-nhap").status_code == 403
    assert client.get("/dang-nhap", headers={PROXY_SECRET_HEADER: "sai"}).status_code == 403
    assert client.post("/dang-nhap", headers={PROXY_SECRET_HEADER: secret[:-1] + "x"}).status_code == 403
    page = client.get("/dang-nhap", headers={PROXY_SECRET_HEADER: secret})
    assert page.status_code == 200 and page.headers["cache-control"] == "no-store"
    assert page.headers["x-app-version"] == config.APP_VERSION
    static = client.get("/static/app.css", headers={PROXY_SECRET_HEADER: secret})
    assert static.status_code == 200 and static.headers["cache-control"] == "no-cache"
    config.INTERNET_PROXY_SECRET = "ngan"  # mã ngắn: cổng internet không bao giờ nhận, kể cả khi gửi đúng mã đó
    assert client.get("/dang-nhap", headers={PROXY_SECRET_HEADER: "ngan"}).status_code == 403
    config.INTERNET_PROXY_SECRET = ""
    assert client.get("/dang-nhap", headers={PROXY_SECRET_HEADER: ""}).status_code == 403
    config.WEB_INTERNET_PORT = 0  # tắt đường internet: mọi cổng là mạng riêng
    assert client.get("/dang-nhap").status_code == 200
    config.WEB_INTERNET_PORT, config.WEB_INTERNET_ORIGIN = 8001, "https://ngoai.example"  # 443 là cổng mạng riêng
    assert client.get("/dang-nhap").status_code == 200
    def request_from(origin: str) -> Request:
        return Request({"type": "http", "headers": [(b"origin", origin.encode())]})
    assert not is_same_origin_request(request_from("https://la.example"))
    assert is_same_origin_request(request_from("https://ngoai.example"))
    print("PASS")


if __name__ == "__main__":
    if "--check" in sys.argv:
        sys.stdout.reconfigure(encoding="utf-8")
        self_check()
    else:
        main()
