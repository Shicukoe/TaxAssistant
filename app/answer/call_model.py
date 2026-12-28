"""Chỗ duy nhất gọi model (quy tắc bất biến số 7): model viết trên Cloudflare Workers AI, dự phòng Groq (gói Free) rồi
model miễn phí trên OpenRouter (hoặc chỉ llama-server trên máy khi chưa có khoá nào), và model embedding BGE-M3 trên máy (cổng 9932).
docs/thanh-phan/luong-tra-loi.md, Gọi model.

Thứ tự thử: config.LLM_PROVIDERS. Mỗi nơi gọi lỗi được xếp vào một lý do (REASONS) để log, giao diện và người quản trị
biết lỗi ở tầng nào. Đầu ra của model ngoài chỉ "cố gắng" theo JSON schema → kiểm lại bằng schema_errors trước khi dùng.

Trả về nội dung cùng usage (model đã viết, token, thời gian; request gửi đi và chữ model trả) để bước cuối của luồng ghi
usage_log và model_calls — node không ghi database giữa chừng (docs/code-standards.md).

Bài tự kiểm (không gọi mạng): python -m app.answer.call_model --check
"""

import asyncio
import hashlib
import json
import logging
import re
import sys
import time
from collections.abc import Callable
from dataclasses import dataclass, replace
from datetime import UTC, datetime, timedelta

import httpx

from app import config

log = logging.getLogger(__name__)

# Lý do một nơi gọi không dùng được → chữ cho người đọc. Khoá là mã ghi log.
REASONS = {
    "mang": "không kết nối được",
    "het_luot": "hết lượt miễn phí hôm nay",
    "toc_do": "gọi quá nhanh, bị giới hạn",
    "xac_thuc": "token sai, hết hạn hoặc thiếu quyền",
    "may_chu": "máy chủ model lỗi",
    "json_sai": "trả sai định dạng",
    "cat_ngang": "câu trả lời bị cắt ngang",
    "cau_hinh": "chưa cấu hình đủ",
    "tam_ngat": "đang tạm ngắt sau lỗi trước",
    "tu_choi": "bộ lọc nội dung từ chối câu này",
    "qua_dai": "câu hỏi kèm đoạn luật dài quá mức nơi này nhận",
}
PROVIDER_NAMES = {"cloudflare": "Cloudflare", "groq": "Groq", "openrouter": "OpenRouter", "local": "model trên máy chủ"}
# Ngắt một nơi gọi một thời gian sau lỗi không tự hết ngay — câu sau không mất thời gian chờ một nơi chắc chắn lỗi
# Hết lượt: thử lại sau từng này phút chứ không tin mốc 00:00 UTC — 28/12/2026 Cloudflare còn báo hết lượt sau mốc 11
# phút; ngắt tới mốc kế tiếp thì mất cả ngày. Lần gọi bị từ chối không tốn lượt, mất chưa tới một giây.
QUOTA_PAUSE = timedelta(minutes=15)
AUTH_PAUSE = timedelta(minutes=10)
NETWORK_PAUSE = timedelta(minutes=2)
NETWORK_FAILURES_BEFORE_PAUSE = 3
# Quá tốc độ mà nơi gọi báo chờ không lâu hơn chừng này: chờ rồi gọi lại tại chỗ, thay vì bỏ sang nơi kế tiếp. Cần cho
# Groq — 8.000 token/phút, một câu hỏi (phân tích + viết) gần chạm.
MAX_RATE_LIMIT_WAIT = timedelta(seconds=40)
RATE_LIMIT_WAITS = 2  # số lần chờ như vậy trong một lời gọi
SCHEMA_RETRIES = 1  # model ngoài trả sai schema / bị cắt: thử lại một lần trước khi chuyển sang nơi kế tiếp
# Mã lỗi Workers AI ({"errors": [{"code", "message"}]}) → lý do — nghien-cuu-cloudflare-workers-ai.md, câu 5
CLOUDFLARE_ERROR_CODES = {
    3036: "het_luot",  # "You have used up your daily free allocation of 10,000 neurons"
    3040: "may_chu",  # "Capacity temporarily exceeded"
    3007: "may_chu", 3008: "may_chu",  # hết giờ / bị huỷ phía Cloudflare
    5007: "cau_hinh", 3042: "cau_hinh", 5028: "cau_hinh",  # sai tên model / model đã ngừng
    7003: "cau_hinh",  # "Could not route to /client/v4/accounts/…" — Account ID sai
    10000: "xac_thuc",  # "Authentication error"
}
# error.metadata.error_type của OpenRouter → lý do (trang Errors and Debugging, Typed error codes)
OPENROUTER_ERROR_TYPES = {
    "authentication": "xac_thuc",
    "permission_denied": "cau_hinh", "payment_required": "cau_hinh", "not_found": "cau_hinh",
    "rate_limit_exceeded": "toc_do",
    "provider_overloaded": "may_chu", "provider_unavailable": "may_chu", "server": "may_chu",
    "content_policy_violation": "tu_choi", "refusal": "tu_choi",
    "max_tokens_exceeded": "cat_ngang",
}
ALERT_HINTS = {
    "cloudflare": "Kiểm CLOUDFLARE_ACCOUNT_ID, CLOUDFLARE_API_TOKEN (còn hạn, có quyền Workers AI), CLOUDFLARE_MODEL",
    "groq": "Kiểm GROQ_API_KEY, GROQ_MODEL (console.groq.com)",
    "openrouter": "Kiểm OPENROUTER_API_KEY, OPENROUTER_MODEL (model còn bản :free không); lỗi nói không có nhà cung cấp "
                  "hợp chính sách dữ liệu thì model miễn phí này chỉ chạy khi cho phép thu dữ liệu "
                  "(OPENROUTER_DATA_COLLECTION) — việc người dùng quyết",
}


class ProviderError(RuntimeError):
    """Một nơi gọi không cho được kết quả dùng được."""

    def __init__(self, reason: str, detail: str = "", until: datetime | None = None) -> None:
        super().__init__(f"{reason}: {detail}" if detail else reason)
        self.reason, self.detail = reason, detail
        self.until = until  # nơi gọi tự báo dùng lại được lúc nào (reset_time)


class ModelUnavailableError(RuntimeError):
    """Mọi nơi gọi đều lỗi. user_message nói tầng nào lỗi và người hỏi làm được gì."""

    def __init__(self, failures: list[tuple[str, ProviderError]]) -> None:
        self.failures = failures
        super().__init__("; ".join(f"{name} {error}" for name, error in failures))

    @property
    def user_message(self) -> str:
        parts = "; ".join(f"{PROVIDER_NAMES[name]} — {REASONS.get(error.reason, error.reason)}"
                          for name, error in self.failures)
        return (f"Không gọi được model viết câu trả lời ({parts}). Thử lại sau vài phút; vẫn lỗi thì báo người "
                "quản trị.")


@dataclass
class Provider:
    name: str  # "cloudflare" | "groq" | "openrouter" | "local"
    base_url: str
    model: str
    headers: dict
    timeout: httpx.Timeout
    enforces_schema: bool  # llama.cpp ép đúng schema bằng grammar; Workers AI, OpenRouter chỉ cố gắng
    streams_json: bool = True  # Groq không stream được khi ép schema (trang Structured Outputs)


@dataclass
class ProviderHealth:
    """Trạng thái một nơi gọi ngoài trong tiến trình web — ngắt có thời hạn, ghi log khi ngắt và khi dùng lại."""
    paused_until: datetime | None = None
    pause_reason: str = ""
    network_failures: int = 0
    auth_alert_sent: bool = False


health = {name: ProviderHealth() for name in config.CLOUD_PROVIDERS}


def is_configured(name: str) -> bool:
    if name == "cloudflare":
        return bool(config.CLOUDFLARE_ACCOUNT_ID and config.CLOUDFLARE_API_TOKEN)
    if name == "groq":
        return bool(config.GROQ_API_KEY)
    if name == "openrouter":
        return bool(config.OPENROUTER_API_KEY)
    return True


def make_provider(name: str) -> Provider:
    if name == "cloudflare":
        return Provider("cloudflare", config.CLOUDFLARE_BASE_URL, config.CLOUDFLARE_MODEL,
                        {"Authorization": f"Bearer {config.CLOUDFLARE_API_TOKEN}"},
                        httpx.Timeout(config.CLOUDFLARE_TIMEOUT_SECONDS, connect=10), enforces_schema=False)
    if name == "groq":
        return Provider("groq", config.GROQ_BASE_URL, config.GROQ_MODEL,
                        {"Authorization": f"Bearer {config.GROQ_API_KEY}"},
                        httpx.Timeout(config.GROQ_TIMEOUT_SECONDS, connect=10), enforces_schema=False, streams_json=False)
    if name == "openrouter":
        return Provider("openrouter", config.OPENROUTER_BASE_URL, config.OPENROUTER_MODEL,
                        {"Authorization": f"Bearer {config.OPENROUTER_API_KEY}"},
                        httpx.Timeout(config.OPENROUTER_TIMEOUT_SECONDS, connect=10), enforces_schema=False)
    return Provider("local", config.LLM_BASE_URL, config.LLM_MODEL, {},
                    httpx.Timeout(config.LLM_TIMEOUT_SECONDS), enforces_schema=True)


def providers() -> list[Provider]:
    return [make_provider(name) for name in config.LLM_PROVIDERS]


# --- Ngắt / dùng lại nơi gọi ngoài ---

def next_utc_midnight(now: datetime) -> datetime:
    """Lượt miễn phí của Workers AI và OpenRouter đặt lại lúc 00:00 UTC (7:00 sáng giờ Việt Nam)."""
    return (now + timedelta(days=1)).replace(hour=0, minute=0, second=0, microsecond=0)


def pause_reason(name: str, now: datetime) -> str | None:
    """Lý do đang ngắt nơi gọi, hoặc None nếu dùng được. Hết hạn ngắt → ghi log dùng lại."""
    state = health[name]
    if state.paused_until is None:
        return None
    if now >= state.paused_until:
        log.info("goi_model nha_cung_cap=%s dung_lai sau_ngat=%s", name, state.pause_reason)
        state.paused_until, state.pause_reason = None, ""
        return None
    return state.pause_reason


def pause(name: str, reason: str, until: datetime) -> None:
    health[name].paused_until, health[name].pause_reason = until, reason
    log.warning("goi_model nha_cung_cap=%s ngat ly_do=%s den=%s", name, reason, until.isoformat(timespec="minutes"))


async def note_result(name: str, error: ProviderError | None, now: datetime) -> None:
    """Sau mỗi lần gọi một nơi ngoài: đếm lỗi mạng liên tiếp, ngắt khi cần, email quản trị một lần khi khoá / cấu hình
    hỏng."""
    state = health[name]
    if error is None or error.reason in ("json_sai", "cat_ngang", "tu_choi", "qua_dai"):  # nơi gọi vẫn trả lời được
        state.network_failures = 0
        return
    if error.reason == "het_luot":
        pause(name, "het_luot", error.until or min(now + QUOTA_PAUSE, next_utc_midnight(now)))
    elif error.reason == "toc_do" and error.until:  # nơi gọi báo mốc dùng lại (mức mỗi phút của gói miễn phí)
        pause(name, "toc_do", error.until)
    elif error.reason in ("xac_thuc", "cau_hinh"):  # sửa .env mới hết — không gọi lại liên tục
        pause(name, error.reason, now + AUTH_PAUSE)
        if not state.auth_alert_sent:
            state.auth_alert_sent = True
            await alert_admins(f"{PROVIDER_NAMES[name]} từ chối lời gọi model",
                               f"{PROVIDER_NAMES[name]} trả lỗi {REASONS[error.reason]} ({error.detail}). Câu hỏi "
                               f"chuyển sang nơi gọi kế tiếp nếu có. {ALERT_HINTS[name]} trong .env rồi khởi động lại "
                               "web.")
    elif error.reason in ("mang", "may_chu"):
        state.network_failures += 1
        if state.network_failures >= NETWORK_FAILURES_BEFORE_PAUSE:
            state.network_failures = 0
            pause(name, error.reason, now + NETWORK_PAUSE)


async def alert_admins(subject: str, text: str) -> None:
    from app.web.email_admins import email_admins  # app.web nạp FastAPI — chỉ nạp khi thật sự gửi
    try:
        await asyncio.to_thread(email_admins, subject, text)
    except Exception:  # email lỗi không được làm hỏng câu trả lời
        log.exception("Không gửi được email báo quản trị: %s", subject)


# --- Một lần gọi ---

def request_body(provider: Provider, messages: list[dict], purpose: str, max_tokens: int, json_schema: dict | None,
                 stream: bool) -> dict:
    """Luôn gửi rõ thông số lấy mẫu, không dựa vào mặc định của server. purpose: "classify" (đầu ra ngắn, T=0) hoặc
    "answer" (thông số theo model — config.sampling_of)."""
    sampling = config.sampling_of(provider.model)
    temperature = config.LLM_CLASSIFY_TEMPERATURE if purpose == "classify" else sampling["temperature"]
    max_tokens += config.REASONING_TOKENS_BY_MODEL.get(provider.model, 0)  # model không tắt được suy luận
    body = {"model": provider.model, "messages": messages, "temperature": temperature, "top_p": sampling["top_p"],
            "seed": config.LLM_SEED, "max_tokens": max_tokens}
    if provider.name == "local":
        body |= {"top_k": sampling["top_k"], "presence_penalty": 0}
        if json_schema is not None:
            # Ép đầu ra theo schema (grammar của llama.cpp) — README tools/server, mục response_format.
            body["response_format"] = {"type": "json_object", "schema": json_schema}
    elif provider.name == "groq":
        # gpt-oss không tắt được suy luận; phần suy luận không xin về vì app không dùng (trang Reasoning)
        body |= {"reasoning_effort": "low", "include_reasoning": False}
        if json_schema is not None:  # strict: ép đúng schema khi sinh chữ → không cần viết schema vào prompt
            body["response_format"] = {"type": "json_schema", "json_schema": {
                "name": "ket_qua", "schema": strict_schema(json_schema), "strict": True}}
    elif json_schema is not None:  # model ngoài chỉ cố gắng theo schema; viết schema vào prompt hệ thống cho rõ khuôn
        body["messages"] = with_schema_hint(messages, json_schema)
    if provider.name == "cloudflare":
        if json_schema is not None and not stream:  # JSON mode của Workers AI không chạy cùng stream (trang JSON mode)
            body["response_format"] = {"type": "json_schema",
                                       "json_schema": {"name": "ket_qua", "schema": json_schema, "strict": True}}
        body |= config.CLOUDFLARE_EXTRA_BODY_BY_MODEL.get(provider.model, {})
    if provider.name == "openrouter":
        # Nhà cung cấp Gemma 4 :free nhận response_format nhưng không nhận structured_outputs (endpoints API) → chỉ
        # xin JSON, khuôn nằm trong prompt. Không gửi "models": OpenRouter tính tiền nếu chuyển sang model trả phí.
        if json_schema is not None and not stream:
            body["response_format"] = {"type": "json_object"}
        body["provider"] = {"data_collection": config.OPENROUTER_DATA_COLLECTION}
    if stream:
        body |= {"stream": True, "stream_options": {"include_usage": True}}
    return body


def strict_schema(schema: dict) -> dict:
    """Phần schema chế độ strict của Groq nhận: type, enum, properties, items; mọi ô bắt buộc, object đóng. Giới hạn độ
    dài / số phần tử bỏ khỏi request — schema_errors vẫn kiểm theo schema gốc."""
    if "enum" in schema:
        return {"type": "string", "enum": schema["enum"]}
    if schema["type"] == "object":
        return {"type": "object", "properties": {key: strict_schema(value) for key, value in schema["properties"].items()},
                "required": list(schema["properties"]), "additionalProperties": False}
    if schema["type"] == "array":
        return {"type": "array", "items": strict_schema(schema["items"])}
    return {"type": schema["type"]}


def prompt_version(request: dict) -> str:
    """Phiên bản prompt của một lời gọi: băm prompt hệ thống (đã gồm khuôn JSON với model ngoài) + response_format.
    Không có cột riêng — prompt nằm nguyên trong model_calls.request (migration 011); bộ đo ghi băm này kèm số đo."""
    system = next((m["content"] for m in request.get("messages", []) if m.get("role") == "system"), "")
    payload = json.dumps([system, request.get("response_format")], ensure_ascii=False, sort_keys=True)
    return hashlib.sha256(payload.encode()).hexdigest()[:8]


def example_of(schema: dict) -> object:
    """Đối tượng mẫu dựng từ schema, để model thấy dữ liệu trông thế nào. Chữ và mã là chỗ trống — mẫu không gợi ý
    nội dung hay mã khối nào."""
    if "enum" in schema:
        return "<một giá trị trong enum>"
    kind = schema.get("type")
    if kind == "object":
        return {key: example_of(value) for key, value in schema.get("properties", {}).items()}
    if kind == "array":
        return [example_of(schema["items"])] if "items" in schema else []
    return {"string": "<chữ>", "boolean": True, "integer": 0}.get(kind)


def with_schema_hint(messages: list[dict], json_schema: dict) -> list[dict]:
    """Model ngoài chỉ cố gắng theo schema → viết schema vào prompt hệ thống, kèm đối tượng mẫu: chỉ có schema thì
    Gemma 4 có lúc chép lại chính schema (đo 27/12/2026)."""
    hint = ("\n\nChỉ trả về một đối tượng JSON chứa dữ liệu, đúng khuôn mô tả bằng JSON Schema dưới đây. Không chép lại "
            "schema (không có khoá \"type\", \"properties\"), không thêm chữ nào ngoài JSON, không bọc trong ```.\n"
            "JSON Schema: " + json.dumps(json_schema, ensure_ascii=False)
            + "\nDữ liệu trả về có dạng như: " + json.dumps(example_of(json_schema), ensure_ascii=False))
    if messages and messages[0]["role"] == "system":
        return [{**messages[0], "content": messages[0]["content"] + hint}, *messages[1:]]
    return [{"role": "system", "content": hint.strip()}, *messages]


def error_codes(text: str) -> list[int]:
    """Mã lỗi trong thân lỗi kiểu Cloudflare {"errors": [{"code": …}]} hoặc kiểu OpenAI {"error": {"code": …}}."""
    try:
        body = json.loads(text)
    except ValueError:
        return []
    if not isinstance(body, dict):
        return []
    errors = body.get("errors") or ([body["error"]] if isinstance(body.get("error"), dict) else [])
    return [error["code"] for error in errors if isinstance(error, dict) and isinstance(error.get("code"), int)]


def openrouter_error_type(text: str) -> str | None:
    """error.metadata.error_type trong thân lỗi của OpenRouter."""
    try:
        body = json.loads(text)
        return body["error"]["metadata"]["error_type"]
    except (ValueError, KeyError, TypeError):
        return None


def reset_time(headers: httpx.Headers | dict | None) -> datetime | None:
    """Thời điểm dùng lại được: Retry-After của Groq (giây — trang Rate Limits), hoặc X-RateLimit-Reset của OpenRouter
    (mili giây từ mốc Unix — trang Limits)."""
    headers = headers or {}
    value = headers.get("x-ratelimit-reset")
    try:
        if after := headers.get("retry-after"):
            return datetime.now(UTC) + timedelta(seconds=float(after))
        return datetime.fromtimestamp(int(value) / 1000, UTC) if value else None
    except (ValueError, OverflowError):
        return None


def error_from_response(status: int, text: str, headers: httpx.Headers | dict | None = None) -> ProviderError:
    """HTTP lỗi → lý do: theo mã lỗi của Workers AI / error_type của OpenRouter nếu có, rồi theo chữ, rồi theo HTTP
    status (nghien-cuu-cloudflare-workers-ai.md, câu 5; trang Errors and Debugging của OpenRouter)."""
    detail = " ".join(text.split())[:300]
    lowered = detail.lower()
    until = reset_time(headers)
    for code in error_codes(text):
        if code in CLOUDFLARE_ERROR_CODES:
            return ProviderError(CLOUDFLARE_ERROR_CODES[code], f"mã {code}: {detail}")
    if any(marker in lowered for marker in (*config.CLOUDFLARE_QUOTA_MARKERS, *config.GROQ_QUOTA_MARKERS,
                                         *config.OPENROUTER_QUOTA_MARKERS)):
        return ProviderError("het_luot", detail, until)
    if reason := OPENROUTER_ERROR_TYPES.get(openrouter_error_type(text) or ""):
        return ProviderError(reason, detail, until)
    if status in (401, 403):
        return ProviderError("xac_thuc", detail)
    if status == 413:  # Groq: một lời gọi lớn hơn cả giới hạn token mỗi phút
        return ProviderError("qua_dai", detail)
    if status in (402, 404):  # 402: tài khoản OpenRouter âm tiền; 404: sai tên model / không còn nhà cung cấp hợp lệ
        return ProviderError("cau_hinh", detail)
    if status == 429:
        return ProviderError("toc_do", detail, until)
    if status >= 500 or status == 408:
        return ProviderError("may_chu", detail)
    if "json mode couldn't be met" in lowered or "json_validate_failed" in lowered:
        return ProviderError("json_sai", detail)
    return ProviderError("may_chu", f"HTTP {status}: {detail}")


def error_in_body(payload: dict) -> ProviderError | None:
    """Lỗi OpenRouter gửi sau khi đã trả 200: trong thân JSON hoặc trong một mẩu stream ({"error": {"code", …}},
    finish_reason "error") — trang Errors and Debugging, Mid-stream errors."""
    choices = payload.get("choices") or [{}]
    error = payload.get("error") or choices[0].get("error")
    if not isinstance(error, dict):
        return None
    code = error.get("code") if isinstance(error.get("code"), int) else 500
    return error_from_response(code, json.dumps({"error": error}, ensure_ascii=False))


async def call_once(provider: Provider, body: dict, on_text: Callable[[str], None] | None) -> tuple[str, dict, str]:
    """(chữ model trả, usage của server, finish_reason). Lỗi mạng / HTTP → ProviderError."""
    url = provider.base_url.rstrip("/") + "/chat/completions"
    try:
        async with httpx.AsyncClient(timeout=provider.timeout, headers=provider.headers) as client:
            if not body.get("stream"):
                response = await client.post(url, json=body)
                if response.is_error:
                    raise error_from_response(response.status_code, response.text, response.headers)
                result = response.json()
                if error := error_in_body(result):
                    raise error
                choice = result["choices"][0]
                return choice["message"].get("content") or "", result.get("usage") or {}, choice.get("finish_reason")
            # Server-sent events kiểu OpenAI: mỗi dòng "data: {…}" có choices[0].delta.content; finish_reason ở mẩu
            # cuối có choices; stream_options.include_usage → thêm một mẩu "usage"; kết thúc bằng "data: [DONE]".
            # Dòng bắt đầu bằng ":" là chú thích giữ kết nối (OpenRouter: ": OPENROUTER PROCESSING") — bỏ qua.
            pieces, usage, finish_reason = [], {}, None
            async with client.stream("POST", url, json=body) as response:
                if response.is_error:
                    raise error_from_response(response.status_code, (await response.aread()).decode(errors="replace"),
                                              response.headers)
                async for line in response.aiter_lines():
                    data = line.removeprefix("data:").strip()
                    if not line.startswith("data:") or data == "[DONE]":
                        continue
                    chunk = json.loads(data)
                    if error := error_in_body(chunk):
                        raise error
                    usage = chunk.get("usage") or usage
                    for choice in chunk.get("choices") or []:
                        finish_reason = choice.get("finish_reason") or finish_reason
                        if piece := (choice.get("delta") or {}).get("content"):
                            pieces.append(piece)
                            if on_text:
                                on_text("".join(pieces))
            return "".join(pieces), usage, finish_reason
    except ProviderError:
        raise
    except httpx.TimeoutException as error:
        limit = provider.timeout.connect if isinstance(error, httpx.ConnectTimeout) else provider.timeout.read
        raise ProviderError("mang", f"quá {limit} giây: {type(error).__name__}") from error
    except httpx.HTTPError as error:
        raise ProviderError("mang", f"{type(error).__name__}: {error}"[:300]) from error
    except (ValueError, KeyError, IndexError) as error:  # trả về không phải JSON kiểu OpenAI
        raise ProviderError("may_chu", f"đáp lại lạ: {type(error).__name__}: {error}"[:300]) from error


# --- Kiểm đầu ra ---

CODE_FENCE = re.compile(r"^```(?:json)?\s*|\s*```$")
# Gemma 4 tắt suy luận vẫn có thể in thẻ suy nghĩ rỗng trước câu trả lời (model card)
THOUGHT_BLOCK = re.compile(r"<\|channel>thought.*?<channel\|>|<think>.*?</think>", re.DOTALL)


def parse_json_output(text: str) -> object:
    """Chữ model → JSON. Bỏ thẻ suy nghĩ và rào ``` mà model trên cloud hay thêm dù đã dặn; còn chữ thừa quanh JSON
    thì lấy từ dấu { đầu tới dấu } cuối."""
    cleaned = CODE_FENCE.sub("", THOUGHT_BLOCK.sub("", text).strip())
    try:
        return json.loads(cleaned)
    except ValueError:
        start, end = cleaned.find("{"), cleaned.rfind("}")
        if start == -1 or end <= start:
            raise
        return json.loads(cleaned[start:end + 1])


def schema_errors(value: object, schema: dict, path: str = "$") -> list[str]:
    """Lỗi của value so với phần JSON Schema app dùng: type, properties, required, additionalProperties, enum, items,
    minItems, maxItems. Không kiểm maxLength: chữ dài hơn vẫn dùng được, giới hạn nằm trong prompt."""
    expected = schema.get("type")
    types = {"object": dict, "array": list, "string": str, "boolean": bool}
    if expected == "integer" and not (isinstance(value, int) and not isinstance(value, bool)):
        return [f"{path}: cần số nguyên"]
    if expected in types and not isinstance(value, types[expected]):
        return [f"{path}: cần {expected}"]
    if "enum" in schema and value not in schema["enum"]:
        return [f"{path}: {value!r} không thuộc danh sách cho phép"]
    errors = []
    if isinstance(value, dict):
        properties = schema.get("properties", {})
        errors += [f"{path}.{key}: thiếu" for key in schema.get("required", []) if key not in value]
        if schema.get("additionalProperties") is False:
            errors += [f"{path}.{key}: không có trong schema" for key in value if key not in properties]
        for key, item in value.items():
            if key in properties:
                errors += schema_errors(item, properties[key], f"{path}.{key}")
    if isinstance(value, list):
        if len(value) < schema.get("minItems", 0):
            errors.append(f"{path}: ít hơn {schema['minItems']} phần tử")
        if "maxItems" in schema and len(value) > schema["maxItems"]:
            errors.append(f"{path}: nhiều hơn {schema['maxItems']} phần tử")
        if "items" in schema:
            for index, item in enumerate(value):
                errors += schema_errors(item, schema["items"], f"{path}[{index}]")
    return errors


def checked_output(text: str, json_schema: dict, finish_reason: str | None, max_tokens: int) -> dict:
    if finish_reason == "length":
        raise ProviderError("cat_ngang", f"chạm max_tokens={max_tokens}")
    try:
        value = parse_json_output(text)
    except ValueError as error:
        raise ProviderError("json_sai", f"không phải JSON: {error}") from error
    if errors := schema_errors(value, json_schema):
        raise ProviderError("json_sai", "; ".join(errors[:5]))
    return value


# --- Gọi theo thứ tự dự phòng ---

async def call_waiting_for_rate_limit(provider: Provider, body: dict,
                                      on_text: Callable[[str], None] | None) -> tuple[str, dict, str]:
    """call_once, và khi nơi gọi báo quá tốc độ mà chỉ cần chờ ngắn (MAX_RATE_LIMIT_WAIT) thì chờ rồi gọi lại."""
    for waits_left in range(RATE_LIMIT_WAITS, -1, -1):
        try:
            return await call_once(provider, body, on_text)
        except ProviderError as error:
            wait = error.until - datetime.now(UTC) if error.until else None
            if error.reason != "toc_do" or wait is None or wait > MAX_RATE_LIMIT_WAIT or not waits_left:
                raise
            seconds = max(wait.total_seconds(), 0) + 1
            log.info("goi_model nha_cung_cap=%s cho_toc_do giay=%.1f", provider.name, seconds)
            await asyncio.sleep(seconds)
    raise AssertionError("không tới được đây")


async def call_model_json(messages: list[dict], json_schema: dict, *, purpose: str, max_tokens: int, step: str,
                          on_text: Callable[[str], None] | None = None) -> tuple[dict, dict]:
    """Thử từng nơi gọi theo thứ tự; trả (JSON đã kiểm, usage). Mọi nơi lỗi → ModelUnavailableError."""
    failures: list[tuple[str, ProviderError]] = []
    for provider in providers():
        now = datetime.now(UTC)
        if provider.name in config.CLOUD_PROVIDERS:
            if not is_configured(provider.name):
                failures.append((provider.name, ProviderError("cau_hinh", "thiếu khoá trong .env")))
                continue
            if paused := pause_reason(provider.name, now):
                failures.append((provider.name, ProviderError("tam_ngat", paused)))
                continue
        # model trên máy bị grammar ép đúng schema — sai / bị cắt là dấu hiệu lặp, thử lại chỉ tốn thêm ~100 giây
        retries = 0 if provider.enforces_schema else SCHEMA_RETRIES
        attempt_messages = messages
        for attempt in range(1, retries + 2):
            started = time.perf_counter()
            # lần thử lại không stream: nhà cung cấp chỉ ép JSON theo schema khi không stream (request_body)
            stream = on_text is not None and attempt == 1 and provider.streams_json
            try:
                body = request_body(provider, attempt_messages, purpose, max_tokens, json_schema, stream=stream)
            except RuntimeError as error:  # model chưa có thông số (config.sampling_of)
                failures.append((provider.name, ProviderError("cau_hinh", str(error))))
                break
            error, output, usage = None, "", {}
            try:
                output, usage, finish_reason = await call_waiting_for_rate_limit(provider, body,
                                                                                 on_text if stream else None)
                value = checked_output(output, json_schema, finish_reason, max_tokens)
            except ProviderError as caught:
                error = caught
            duration_ms = round((time.perf_counter() - started) * 1000)
            log.info("goi_model buoc=%s nha_cung_cap=%s model=%s lan=%d ket_qua=%s ms=%d token_vao=%s token_ra=%s%s",
                     step, provider.name, provider.model, attempt, error.reason if error else "dat", duration_ms,
                     usage.get("prompt_tokens"), usage.get("completion_tokens"),
                     f" chi_tiet={error.detail[:200]!r}" if error else "")
            if provider.name in config.CLOUD_PROVIDERS:
                await note_result(provider.name, error, now)
            if error is None:
                return value, {
                    "model": provider.model,
                    "provider": provider.name,
                    "fallback_reason": fallback_note(failures),
                    "input_tokens": usage.get("prompt_tokens", 0),
                    "output_tokens": usage.get("completion_tokens", 0),
                    "duration_ms": duration_ms,
                    "request": body,
                    "output": output,
                }
            if error.reason not in ("json_sai", "cat_ngang") or attempt > retries:
                failures.append((provider.name, error))
                break
            if error.reason == "json_sai" and output:  # cho model thấy lần trước sai ở đâu
                attempt_messages = [*messages, {"role": "assistant", "content": output[:4000]},
                                    {"role": "user", "content": retry_instruction(error)}]
    raise ModelUnavailableError(failures)


def retry_instruction(error: ProviderError) -> str:
    return (f"Đối tượng trên sai khuôn: {error.detail[:300]}. Trả lại đúng một đối tượng JSON chứa dữ liệu theo khuôn "
            "đã cho — không chép lại schema.")


def fallback_note(failures: list[tuple[str, ProviderError]]) -> str | None:
    """Câu cho người đọc khi câu trả lời không do nơi gọi đầu tiên viết."""
    if not failures:
        return None
    return "; ".join(f"{PROVIDER_NAMES[name]}: {REASONS.get(error.reason, error.reason)}" for name, error in failures)


async def ask_model_for_json(messages: list[dict], json_schema: dict, *, purpose: str, max_tokens: int,
                             step: str) -> tuple[dict, dict]:
    """Một lần gọi, đầu ra JSON theo schema đã kiểm."""
    return await call_model_json(messages, json_schema, purpose=purpose, max_tokens=max_tokens, step=step)


async def ask_judge_for_json(model: str, messages: list[dict], json_schema: dict, *, max_tokens: int,
                             step: str) -> tuple[dict, dict]:
    """Một lần gọi model `model` trên Cloudflare cho việc phụ (check_support). Không dự phòng, không tính vào việc ngắt
    nơi gọi: việc phụ lỗi không được ảnh hưởng đường trả lời. Lỗi → ProviderError."""
    if not is_configured("cloudflare"):
        raise ProviderError("cau_hinh", "thiếu khoá trong .env")
    if paused := pause_reason("cloudflare", datetime.now(UTC)):
        raise ProviderError("tam_ngat", paused)
    provider = replace(make_provider("cloudflare"), model=model)
    body = request_body(provider, messages, "classify", max_tokens, json_schema, stream=False)
    started = time.perf_counter()
    output, usage, finish_reason = await call_once(provider, body, None)
    value = checked_output(output, json_schema, finish_reason, max_tokens)
    duration_ms = round((time.perf_counter() - started) * 1000)
    log.info("goi_model buoc=%s nha_cung_cap=cloudflare model=%s ket_qua=dat ms=%d token_vao=%s token_ra=%s", step, model,
             duration_ms, usage.get("prompt_tokens"), usage.get("completion_tokens"))
    return value, {"model": model, "provider": "cloudflare", "input_tokens": usage.get("prompt_tokens", 0),
                   "output_tokens": usage.get("completion_tokens", 0), "duration_ms": duration_ms, "request": body,
                   "output": output, "step": step}


async def stream_model_json(messages: list[dict], json_schema: dict, *, purpose: str, max_tokens: int, step: str,
                            on_text: Callable[[str], None]) -> tuple[dict, dict]:
    """Như ask_model_for_json nhưng nhận chữ dần — on_text(chữ đã nhận tới lúc này) sau mỗi mẩu, để hiện câu trả lời
    đang viết. Chuyển sang dự phòng thì chữ bắt đầu lại từ đầu (giao diện thay cả đoạn)."""
    return await call_model_json(messages, json_schema, purpose=purpose, max_tokens=max_tokens, step=step,
                                 on_text=on_text)


async def model_is_ready() -> bool:
    """Nhận câu hỏi được khi có ít nhất một nơi viết: nơi gọi ngoài đã cấu hình và không đang ngắt, hoặc (chỉ khi thứ
    tự là local) model trên máy trả /health."""
    now = datetime.now(UTC)
    if any(is_configured(name) and pause_reason(name, now) is None
           for name in config.LLM_PROVIDERS if name in config.CLOUD_PROVIDERS):
        return True
    if "local" not in config.LLM_PROVIDERS:
        return False
    try:
        async with httpx.AsyncClient(timeout=3) as client:
            return (await client.get(config.LLM_BASE_URL.removesuffix("/v1") + "/health")).status_code == 200
    except httpx.HTTPError:
        return False


async def embed_texts(texts: list[str]) -> list[list[float]]:
    """Vector BGE-M3 (đã chuẩn hoá L2 — README llama-server, /v1/embeddings) từ llama-server thứ hai, cổng 9932."""
    async with httpx.AsyncClient(timeout=config.LLM_TIMEOUT_SECONDS) as client:
        response = await client.post(f"{config.EMBEDDING_BASE_URL}/embeddings",
                                     json={"model": config.EMBEDDING_MODEL, "input": texts})
        response.raise_for_status()
    data = sorted(response.json()["data"], key=lambda item: item["index"])
    return [item["embedding"] for item in data]


def self_check() -> None:
    version = prompt_version({"messages": [{"role": "system", "content": "A"}, {"role": "user", "content": "x"}]})
    assert version == prompt_version({"messages": [{"role": "system", "content": "A"}, {"role": "user", "content": "y"}]}), \
        "câu hỏi khác, cùng prompt → cùng phiên bản"
    assert version != prompt_version({"messages": [{"role": "system", "content": "B"}]}) and len(version) == 8
    schema = {"type": "object", "additionalProperties": False, "required": ["can_cu", "co_can_cu"],
              "properties": {"can_cu": {"type": "array", "maxItems": 2, "items": {
                  "type": "object", "required": ["ma"], "properties": {"ma": {"enum": ["1", "1.2"]}}}},
                  "co_can_cu": {"type": "boolean"}}}
    assert schema_errors({"can_cu": [{"ma": "1.2"}], "co_can_cu": True}, schema) == []
    assert schema_errors({"can_cu": [{"ma": "9"}], "co_can_cu": True}, schema) == \
        ["$.can_cu[0].ma: '9' không thuộc danh sách cho phép"], "mã khối model tự nghĩ ra → sai schema"
    assert schema_errors({"can_cu": []}, schema) == ["$.co_can_cu: thiếu"]
    assert schema_errors({"can_cu": [], "co_can_cu": "true"}, schema) == ["$.co_can_cu: cần boolean"]
    assert schema_errors({"can_cu": [], "co_can_cu": True, "them": 1}, schema) == ["$.them: không có trong schema"]
    assert len(schema_errors({"can_cu": [{"ma": "1"}] * 3, "co_can_cu": True}, schema)) == 1, "maxItems"
    assert parse_json_output('```json\n{"a": 1}\n```') == {"a": 1}, "bỏ rào ``` model cloud hay thêm"
    assert parse_json_output('<|channel>thought\n<channel|>{"a": 1}') == {"a": 1}, "thẻ suy nghĩ rỗng của Gemma 4"
    assert parse_json_output('Đây là JSON: {"a": {"b": 2}} xong.') == {"a": {"b": 2}}
    for text, reason in (("{", "json_sai"), ('{"can_cu": []}', "json_sai")):
        try:
            checked_output(text, schema, "stop", 100)
            raise AssertionError(text)
        except ProviderError as error:
            assert error.reason == reason
    try:
        checked_output('{"can_cu": [], "co_can_cu": true}', schema, "length", 100)
        raise AssertionError("bị cắt mà vẫn dùng")
    except ProviderError as error:
        assert error.reason == "cat_ngang"

    assert error_from_response(401, '{"errors":[{"code":10000,"message":"Authentication error"}]}').reason == "xac_thuc"
    assert error_from_response(429, "Too many requests").reason == "toc_do"
    assert error_from_response(503, "busy").reason == "may_chu"
    quota = '{"errors":[{"code":3036,"message":"You have used up your daily free allocation"}],"success":false}'
    assert error_from_response(429, quota).reason == "het_luot", "429 hết lượt ≠ 429 quá tốc độ"
    assert error_from_response(429, '{"errors":[{"code":3040,"message":"Capacity"}]}').reason == "may_chu"
    assert error_from_response(400, '{"errors":[{"code":5007,"message":"No such model"}]}').reason == "cau_hinh"
    assert error_from_response(404, '{"errors":[{"code":7003,"message":"Could not route"}]}').reason == "cau_hinh"
    assert error_from_response(400, '{"error":{"code":10000,"message":"x"}}').reason == "xac_thuc"
    for marker in config.CLOUDFLARE_QUOTA_MARKERS:
        assert error_from_response(429, f"error: {marker.upper()} today").reason == "het_luot", marker
    assert next_utc_midnight(datetime(2026, 12, 27, 18, 5, tzinfo=UTC)) == datetime(2026, 12, 28, tzinfo=UTC)

    hinted = with_schema_hint([{"role": "system", "content": "Viết."}, {"role": "user", "content": "Hỏi"}], schema)
    assert hinted[0]["content"].startswith("Viết.") and '"enum"' in hinted[0]["content"] and len(hinted) == 2
    assert example_of(schema) == {"can_cu": [{"ma": "<một giá trị trong enum>"}], "co_can_cu": True}, \
        "mẫu không gợi ý mã khối nào"
    assert json.dumps(example_of(schema), ensure_ascii=False) in hinted[0]["content"]
    unavailable = ModelUnavailableError([("cloudflare", ProviderError("het_luot")),
                                         ("openrouter", ProviderError("mang"))])
    assert "Cloudflare — hết lượt miễn phí hôm nay; OpenRouter — không kết nối được" in unavailable.user_message
    assert fallback_note([("cloudflare", ProviderError("tam_ngat", "het_luot"))]) == \
        "Cloudflare: đang tạm ngắt sau lỗi trước"

    # OpenRouter: lỗi HTTP, lỗi trong thân 200, lỗi giữa stream (trang Errors and Debugging, Limits)
    reset_ms = int(datetime(2026, 12, 28, tzinfo=UTC).timestamp() * 1000)
    per_day = error_from_response(429, '{"error":{"code":429,"message":"Rate limit exceeded: free-models-per-day"}}',
                                  {"x-ratelimit-reset": str(reset_ms)})
    assert per_day.reason == "het_luot" and per_day.until == datetime(2026, 12, 28, tzinfo=UTC), "hết 50 lượt/ngày"
    per_minute = error_from_response(429, '{"error":{"code":429,"message":"Rate limit exceeded: free-models-per-min"}}',
                                     {"x-ratelimit-reset": str(reset_ms)})
    assert per_minute.reason == "toc_do" and per_minute.until is not None, "quá 20 lượt/phút: ngắt tới mốc báo"
    no_endpoint = '{"error":{"code":404,"message":"No endpoints found matching your data policy"}}'
    assert error_from_response(404, no_endpoint).reason == "cau_hinh", "data_collection deny loại hết nhà cung cấp"
    assert error_from_response(402, '{"error":{"code":402,"message":"Insufficient credits"}}').reason == "cau_hinh"
    blocked = '{"error":{"code":403,"message":"SAFETY","metadata":{"error_type":"content_policy_violation"}}}'
    assert error_from_response(403, blocked).reason == "tu_choi", "bộ lọc nội dung ≠ khoá sai"
    assert error_from_response(401, '{"error":{"code":401,"message":"No auth credentials found"}}').reason == "xac_thuc"
    mid_stream = {"error": {"code": 502, "message": "Provider disconnected mid-stream",
                            "metadata": {"error_type": "provider_unavailable"}},
                  "choices": [{"index": 0, "delta": {"content": ""}, "finish_reason": "error"}]}
    assert error_in_body(mid_stream).reason == "may_chu"
    assert error_in_body({"choices": [{"error": {"code": 429, "message": "Rate limit exceeded",
                                                 "metadata": {"error_type": "rate_limit_exceeded"}}}]}).reason == "toc_do"
    assert error_in_body({"choices": [{"delta": {"content": "x"}}]}) is None
    assert reset_time({"x-ratelimit-reset": "abc"}) is None and reset_time(None) is None

    openrouter = Provider("openrouter", "", "google/gemma-4-26b-a4b-it:free", {}, httpx.Timeout(1), False)
    body = request_body(openrouter, [{"role": "user", "content": "Hỏi"}], "answer", 500, schema, stream=False)
    assert body["provider"] == {"data_collection": config.OPENROUTER_DATA_COLLECTION} and "models" not in body, \
        "không gửi danh sách model dự phòng (có thể tính tiền)"
    assert body["response_format"] == {"type": "json_object"} and "top_k" not in body
    assert '"enum"' in body["messages"][0]["content"], "schema nằm trong prompt hệ thống"
    streamed = request_body(openrouter, [{"role": "user", "content": "Hỏi"}], "answer", 500, schema, stream=True)
    assert "response_format" not in streamed and streamed["stream"] is True

    # Groq: ép schema bằng strict, lỗi theo trang Rate Limits / Errors
    groq = Provider("groq", "", "openai/gpt-oss-120b", {}, httpx.Timeout(1), False, streams_json=False)
    limited = {"type": "object", "properties": {"ma": {"enum": ["1", "2"]}, "y": {"type": "array", "maxItems": 2,
               "items": {"type": "string", "maxLength": 9}}}, "required": ["ma"], "additionalProperties": False}
    body = request_body(groq, [{"role": "system", "content": "Viết."}], "answer", 500, limited, stream=False)
    assert body["response_format"]["json_schema"] == {"name": "ket_qua", "strict": True, "schema": {
        "type": "object", "properties": {"ma": {"type": "string", "enum": ["1", "2"]},
                                         "y": {"type": "array", "items": {"type": "string"}}},
        "required": ["ma", "y"], "additionalProperties": False}}
    assert body["messages"] == [{"role": "system", "content": "Viết."}], "đã ép schema thì không viết schema vào prompt"
    assert body["reasoning_effort"] == "low" and body["max_tokens"] == 1524 and "top_k" not in body
    minute = '{"error":{"message":"Rate limit reached for model on tokens per minute (TPM): Limit 8000","code":"rate_limit_exceeded"}}'
    soon = error_from_response(429, minute, {"retry-after": "7"})
    assert soon.reason == "toc_do" and timedelta(seconds=5) < soon.until - datetime.now(UTC) <= timedelta(seconds=7)
    day = error_from_response(429, minute.replace("per minute (TPM)", "per day (TPD)"), {"retry-after": "3600"})
    assert day.reason == "het_luot" and day.until > datetime.now(UTC) + timedelta(minutes=59)
    assert error_from_response(413, minute).reason == "qua_dai"
    assert error_from_response(401, '{"error":{"message":"Invalid API Key","code":"invalid_api_key"}}').reason == "xac_thuc"
    assert error_from_response(400, '{"error":{"message":"x","code":"json_validate_failed"}}').reason == "json_sai"

    async def rate_limited_then_ok(provider, body, on_text):
        tries.append(1)
        if len(tries) <= case["so_lan_bi_chan"]:
            raise ProviderError("toc_do", "", datetime.now(UTC) + case["cho"])
        return "{}", {}, "stop"

    async def no_sleep(seconds):
        slept.append(seconds)

    saved = globals()["call_once"], asyncio.sleep
    globals()["call_once"], asyncio.sleep = rate_limited_then_ok, no_sleep
    try:
        for case in ({"so_lan_bi_chan": 2, "cho": timedelta(seconds=7), "dat": True},
                     {"so_lan_bi_chan": 3, "cho": timedelta(seconds=7), "dat": False},
                     {"so_lan_bi_chan": 1, "cho": timedelta(minutes=5), "dat": False}):
            tries, slept = [], []
            try:
                asyncio.run(call_waiting_for_rate_limit(groq, {}, None))
                assert case["dat"] and len(tries) == 3 and all(7 < s <= 8 for s in slept), (tries, slept)
            except ProviderError as error:
                assert not case["dat"] and error.reason == "toc_do", "chờ quá lâu / chờ mãi thì sang nơi kế tiếp"
    finally:
        globals()["call_once"], asyncio.sleep = saved

    # JSON sai → thử lại không stream, kèm lỗi lần trước (không gọi mạng: thay call_once)
    calls = []

    async def fake_call_once(provider, body, on_text):
        calls.append((body, on_text))
        if len(calls) == 1:
            return json.dumps(schema), {}, "stop"  # model chép lại chính schema
        return '{"can_cu": [{"ma": "1"}], "co_can_cu": true}', {}, "stop"

    saved = globals()["call_once"], config.LLM_PROVIDERS, config.OPENROUTER_API_KEY
    globals()["call_once"] = fake_call_once
    config.LLM_PROVIDERS, config.OPENROUTER_API_KEY = ("openrouter",), "khoa-thu"
    try:
        value, _ = asyncio.run(call_model_json([{"role": "system", "content": "Viết."}, {"role": "user", "content": "Hỏi"}],
                                               schema, purpose="classify", max_tokens=50, step="thu",
                                               on_text=lambda _: None))
    finally:
        globals()["call_once"], config.LLM_PROVIDERS, config.OPENROUTER_API_KEY = saved
    assert value == {"can_cu": [{"ma": "1"}], "co_can_cu": True} and len(calls) == 2
    assert calls[0][0]["stream"] is True and calls[0][1] is not None, "lần đầu stream"
    assert "stream" not in calls[1][0] and calls[1][1] is None, "lần thử lại không stream"
    assert calls[1][0]["response_format"] == {"type": "json_object"}, "không stream thì xin nhà cung cấp ép JSON"
    assert calls[1][0]["messages"][-2]["role"] == "assistant" and "sai khuôn" in calls[1][0]["messages"][-1]["content"]

    # Ngắt / dùng lại một nơi gọi ngoài (không gọi mạng: chỉ đổi trạng thái)
    now = datetime(2026, 12, 27, 10, tzinfo=UTC)
    asyncio.run(note_result("cloudflare", ProviderError("het_luot"), now))
    assert pause_reason("cloudflare", now + timedelta(minutes=14)) == "het_luot"
    assert pause_reason("cloudflare", now + timedelta(minutes=15)) is None, "hết lượt → 15 phút sau thử lại"
    asyncio.run(note_result("cloudflare", ProviderError("het_luot"), now.replace(hour=23, minute=55)))
    assert pause_reason("cloudflare", now.replace(day=28, hour=0)) is None, "đặt lại 00:00 UTC → dùng lại ngay"
    asyncio.run(note_result("cloudflare", ProviderError("het_luot"), now.replace(day=28, hour=0, minute=5)))
    assert pause_reason("cloudflare", now.replace(day=28, hour=0, minute=20)) is None, "nơi gọi đặt lại trễ: không mất cả ngày"
    asyncio.run(note_result("openrouter", per_minute, now))
    assert pause_reason("openrouter", now) == "toc_do" and pause_reason("cloudflare", now) is None, "ngắt riêng từng nơi"
    health["openrouter"].paused_until = None
    asyncio.run(note_result("openrouter", ProviderError("toc_do"), now))
    assert pause_reason("openrouter", now) is None, "429 không báo mốc thì không ngắt"
    asyncio.run(note_result("openrouter", ProviderError("tu_choi"), now))
    assert pause_reason("openrouter", now) is None, "bộ lọc từ chối một câu không ngắt cả nơi gọi"
    for _ in range(NETWORK_FAILURES_BEFORE_PAUSE - 1):
        asyncio.run(note_result("cloudflare", ProviderError("mang"), now))
    assert pause_reason("cloudflare", now) is None, "chưa đủ lỗi liên tiếp"
    asyncio.run(note_result("cloudflare", None, now))
    asyncio.run(note_result("cloudflare", ProviderError("mang"), now))
    assert pause_reason("cloudflare", now) is None, "trả lời được thì đếm lại từ đầu"
    for _ in range(NETWORK_FAILURES_BEFORE_PAUSE):
        asyncio.run(note_result("cloudflare", ProviderError("may_chu"), now))
    assert pause_reason("cloudflare", now + timedelta(minutes=1)) == "may_chu"
    for state in health.values():
        state.paused_until, state.network_failures = None, 0
    print("PASS")


if __name__ == "__main__":
    if "--check" in sys.argv:
        self_check()
