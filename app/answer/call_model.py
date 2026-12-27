"""Chỗ duy nhất gọi model (quy tắc bất biến số 7): model viết trên Cloudflare Workers AI hoặc llama-server trên máy,
và model embedding BGE-M3 trên máy (cổng 9932). docs/thanh-phan/luong-tra-loi.md, Gọi model.

Thứ tự thử theo LLM_PROVIDER: cloudflare → Cloudflare rồi model trên máy (dự phòng); local → chỉ model trên máy. Mỗi
nơi gọi lỗi được xếp vào một lý do (REASONS) để log, giao diện và người quản trị biết lỗi ở tầng nào. Đầu ra của
Cloudflare chỉ "cố gắng" theo JSON schema → kiểm lại bằng schema_errors trước khi dùng.

Trả về nội dung cùng usage (model đã viết, token, thời gian; request gửi đi và chữ model trả) để bước cuối của luồng ghi
usage_log và model_calls — node không ghi database giữa chừng (docs/code-standards.md).

Bài tự kiểm (không gọi mạng): python -m app.answer.call_model --check
"""

import asyncio
import json
import logging
import re
import sys
import time
from collections.abc import Callable
from dataclasses import dataclass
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
}
PROVIDER_NAMES = {"cloudflare": "Cloudflare", "local": "model trên máy chủ"}
# Ngắt Cloudflare một thời gian sau lỗi không tự hết ngay — câu sau không mất thời gian chờ một nơi chắc chắn lỗi
AUTH_PAUSE = timedelta(minutes=10)
NETWORK_PAUSE = timedelta(minutes=2)
NETWORK_FAILURES_BEFORE_PAUSE = 3
SCHEMA_RETRIES = 1  # Cloudflare trả sai schema / bị cắt: thử lại một lần trước khi chuyển sang dự phòng
# Mã lỗi Workers AI ({"errors": [{"code", "message"}]}) → lý do — nghien-cuu-cloudflare-workers-ai.md, câu 5
CLOUDFLARE_ERROR_CODES = {
    3036: "het_luot",  # "You have used up your daily free allocation of 10,000 neurons"
    3040: "may_chu",  # "Capacity temporarily exceeded"
    3007: "may_chu", 3008: "may_chu",  # hết giờ / bị huỷ phía Cloudflare
    5007: "cau_hinh", 3042: "cau_hinh", 5028: "cau_hinh",  # sai tên model / model đã ngừng
    7003: "cau_hinh",  # "Could not route to /client/v4/accounts/…" — Account ID sai
    10000: "xac_thuc",  # "Authentication error"
}


class ProviderError(RuntimeError):
    """Một nơi gọi không cho được kết quả dùng được."""

    def __init__(self, reason: str, detail: str = "") -> None:
        super().__init__(f"{reason}: {detail}" if detail else reason)
        self.reason, self.detail = reason, detail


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
    name: str  # "cloudflare" | "local"
    base_url: str
    model: str
    headers: dict
    timeout: httpx.Timeout
    enforces_schema: bool  # llama.cpp ép đúng schema bằng grammar; Workers AI chỉ cố gắng


@dataclass
class CloudflareHealth:
    """Trạng thái Cloudflare trong tiến trình web — ngắt có thời hạn, ghi log khi ngắt và khi dùng lại."""
    paused_until: datetime | None = None
    pause_reason: str = ""
    network_failures: int = 0
    auth_alert_sent: bool = False


cloudflare_health = CloudflareHealth()


def cloudflare_configured() -> bool:
    return bool(config.CLOUDFLARE_ACCOUNT_ID and config.CLOUDFLARE_API_TOKEN)


def providers() -> list[Provider]:
    local = Provider("local", config.LLM_BASE_URL, config.LLM_MODEL, {},
                     httpx.Timeout(config.LLM_TIMEOUT_SECONDS), enforces_schema=True)
    if config.LLM_PROVIDER == "local":
        return [local]
    cloudflare = Provider("cloudflare", config.CLOUDFLARE_BASE_URL, config.CLOUDFLARE_MODEL,
                          {"Authorization": f"Bearer {config.CLOUDFLARE_API_TOKEN}"},
                          httpx.Timeout(config.CLOUDFLARE_TIMEOUT_SECONDS, connect=10), enforces_schema=False)
    return [cloudflare, local] if config.LLM_FALLBACK_LOCAL else [cloudflare]


# --- Trạng thái Cloudflare ---

def next_utc_midnight(now: datetime) -> datetime:
    """Lượt miễn phí của Workers AI đặt lại lúc 00:00 UTC (7:00 sáng giờ Việt Nam)."""
    return (now + timedelta(days=1)).replace(hour=0, minute=0, second=0, microsecond=0)


def cloudflare_pause_reason(now: datetime) -> str | None:
    """Lý do đang ngắt Cloudflare, hoặc None nếu dùng được. Hết hạn ngắt → ghi log dùng lại."""
    health = cloudflare_health
    if health.paused_until is None:
        return None
    if now >= health.paused_until:
        log.info("goi_model nha_cung_cap=cloudflare dung_lai sau_ngat=%s", health.pause_reason)
        health.paused_until, health.pause_reason = None, ""
        return None
    return health.pause_reason


def pause_cloudflare(reason: str, until: datetime) -> None:
    cloudflare_health.paused_until, cloudflare_health.pause_reason = until, reason
    log.warning("goi_model nha_cung_cap=cloudflare ngat ly_do=%s den=%s", reason, until.isoformat(timespec="minutes"))


async def note_cloudflare_result(error: ProviderError | None, now: datetime) -> None:
    """Sau mỗi lần gọi Cloudflare: đếm lỗi mạng liên tiếp, ngắt khi cần, email quản trị một lần khi token hỏng."""
    health = cloudflare_health
    if error is None or error.reason in ("json_sai", "cat_ngang"):  # Cloudflare vẫn trả lời được
        health.network_failures = 0
        return
    if error.reason == "het_luot":
        pause_cloudflare("het_luot", next_utc_midnight(now))
    elif error.reason in ("xac_thuc", "cau_hinh"):  # sửa .env mới hết — không gọi lại liên tục
        pause_cloudflare(error.reason, now + AUTH_PAUSE)
        if not health.auth_alert_sent:
            health.auth_alert_sent = True
            await alert_admins("Cloudflare từ chối lời gọi model",
                               f"Workers AI trả lỗi {REASONS[error.reason]} ({error.detail}). Câu hỏi đang dùng model "
                               "dự phòng trên máy chủ. Kiểm CLOUDFLARE_ACCOUNT_ID, CLOUDFLARE_API_TOKEN (còn hạn, "
                               "có quyền Workers AI), CLOUDFLARE_MODEL trong .env rồi khởi động lại web.")
    elif error.reason in ("mang", "may_chu"):
        health.network_failures += 1
        if health.network_failures >= NETWORK_FAILURES_BEFORE_PAUSE:
            health.network_failures = 0
            pause_cloudflare(error.reason, now + NETWORK_PAUSE)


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
    if provider.name == "cloudflare":  # token suy luận tính vào max_tokens (config.CLOUDFLARE_REASONING_TOKENS)
        max_tokens += config.CLOUDFLARE_REASONING_TOKENS.get(provider.model, 0)
    body = {"model": provider.model, "messages": messages, "temperature": temperature, "top_p": sampling["top_p"],
            "seed": config.LLM_SEED, "max_tokens": max_tokens}
    if provider.name == "local":
        body |= {"top_k": sampling["top_k"], "presence_penalty": 0}
        if json_schema is not None:
            # Ép đầu ra theo schema (grammar của llama.cpp) — README tools/server, mục response_format.
            body["response_format"] = {"type": "json_object", "schema": json_schema}
    else:
        if json_schema is not None:
            # Workers AI chỉ cố gắng theo schema; viết schema vào prompt hệ thống để model thấy rõ khuôn
            body["messages"] = with_schema_hint(messages, json_schema)
            if not stream:  # JSON mode của Workers AI không chạy cùng stream (trang JSON mode)
                body["response_format"] = {"type": "json_schema",
                                           "json_schema": {"name": "ket_qua", "schema": json_schema, "strict": True}}
        body |= config.CLOUDFLARE_EXTRA_BODY_BY_MODEL.get(provider.model, {})
    if stream:
        body |= {"stream": True, "stream_options": {"include_usage": True}}
    return body


def with_schema_hint(messages: list[dict], json_schema: dict) -> list[dict]:
    hint = ("\n\nChỉ trả về một đối tượng JSON đúng schema sau, không thêm chữ nào ngoài JSON, không bọc trong ```:\n"
            + json.dumps(json_schema, ensure_ascii=False))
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


def error_from_response(status: int, text: str) -> ProviderError:
    """HTTP lỗi → lý do: theo mã lỗi của Workers AI nếu có, rồi theo chữ, rồi theo HTTP status
    (nghien-cuu-cloudflare-workers-ai.md, câu 5)."""
    detail = " ".join(text.split())[:300]
    lowered = detail.lower()
    for code in error_codes(text):
        if code in CLOUDFLARE_ERROR_CODES:
            return ProviderError(CLOUDFLARE_ERROR_CODES[code], f"mã {code}: {detail}")
    if any(marker in lowered for marker in config.CLOUDFLARE_QUOTA_MARKERS):
        return ProviderError("het_luot", detail)
    if status in (401, 403):
        return ProviderError("xac_thuc", detail)
    if status == 404:
        return ProviderError("cau_hinh", detail)
    if status == 429:
        return ProviderError("toc_do", detail)
    if status >= 500:
        return ProviderError("may_chu", detail)
    if "json mode couldn't be met" in lowered:
        return ProviderError("json_sai", detail)
    return ProviderError("may_chu", f"HTTP {status}: {detail}")


async def call_once(provider: Provider, body: dict, on_text: Callable[[str], None] | None) -> tuple[str, dict, str]:
    """(chữ model trả, usage của server, finish_reason). Lỗi mạng / HTTP → ProviderError."""
    url = provider.base_url.rstrip("/") + "/chat/completions"
    try:
        async with httpx.AsyncClient(timeout=provider.timeout, headers=provider.headers) as client:
            if not body.get("stream"):
                response = await client.post(url, json=body)
                if response.is_error:
                    raise error_from_response(response.status_code, response.text)
                result = response.json()
                choice = result["choices"][0]
                return choice["message"].get("content") or "", result.get("usage") or {}, choice.get("finish_reason")
            # Server-sent events kiểu OpenAI: mỗi dòng "data: {…}" có choices[0].delta.content; finish_reason ở mẩu
            # cuối có choices; stream_options.include_usage → thêm một mẩu "usage"; kết thúc bằng "data: [DONE]".
            pieces, usage, finish_reason = [], {}, None
            async with client.stream("POST", url, json=body) as response:
                if response.is_error:
                    raise error_from_response(response.status_code, (await response.aread()).decode(errors="replace"))
                async for line in response.aiter_lines():
                    if not line.startswith("data: ") or line == "data: [DONE]":
                        continue
                    chunk = json.loads(line.removeprefix("data: "))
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
        raise ProviderError("mang", f"quá {provider.timeout.read or provider.timeout.connect} giây: "
                                    f"{type(error).__name__}") from error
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

async def call_model_json(messages: list[dict], json_schema: dict, *, purpose: str, max_tokens: int, step: str,
                          on_text: Callable[[str], None] | None = None) -> tuple[dict, dict]:
    """Thử từng nơi gọi theo thứ tự; trả (JSON đã kiểm, usage). Mọi nơi lỗi → ModelUnavailableError."""
    failures: list[tuple[str, ProviderError]] = []
    for provider in providers():
        now = datetime.now(UTC)
        if provider.name == "cloudflare":
            if not cloudflare_configured():
                failures.append((provider.name, ProviderError("cau_hinh", "thiếu CLOUDFLARE_ACCOUNT_ID / _API_TOKEN")))
                continue
            if paused := cloudflare_pause_reason(now):
                failures.append((provider.name, ProviderError("tam_ngat", paused)))
                continue
        # model trên máy bị grammar ép đúng schema — sai / bị cắt là dấu hiệu lặp, thử lại chỉ tốn thêm ~100 giây
        retries = 0 if provider.enforces_schema else SCHEMA_RETRIES
        for attempt in range(1, retries + 2):
            started = time.perf_counter()
            try:
                body = request_body(provider, messages, purpose, max_tokens, json_schema, stream=on_text is not None)
            except RuntimeError as error:  # model chưa có thông số (config.sampling_of)
                failures.append((provider.name, ProviderError("cau_hinh", str(error))))
                break
            error, output, usage = None, "", {}
            try:
                output, usage, finish_reason = await call_once(provider, body, on_text)
                value = checked_output(output, json_schema, finish_reason, max_tokens)
            except ProviderError as caught:
                error = caught
            duration_ms = round((time.perf_counter() - started) * 1000)
            log.info("goi_model buoc=%s nha_cung_cap=%s model=%s lan=%d ket_qua=%s ms=%d token_vao=%s token_ra=%s%s",
                     step, provider.name, provider.model, attempt, error.reason if error else "dat", duration_ms,
                     usage.get("prompt_tokens"), usage.get("completion_tokens"),
                     f" chi_tiet={error.detail[:200]!r}" if error else "")
            if provider.name == "cloudflare":
                await note_cloudflare_result(error, now)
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
    raise ModelUnavailableError(failures)


def fallback_note(failures: list[tuple[str, ProviderError]]) -> str | None:
    """Câu cho người đọc khi câu trả lời không do nơi gọi đầu tiên viết."""
    if not failures:
        return None
    return "; ".join(f"{PROVIDER_NAMES[name]}: {REASONS.get(error.reason, error.reason)}" for name, error in failures)


async def ask_model_for_json(messages: list[dict], json_schema: dict, *, purpose: str, max_tokens: int,
                             step: str) -> tuple[dict, dict]:
    """Một lần gọi, đầu ra JSON theo schema đã kiểm."""
    return await call_model_json(messages, json_schema, purpose=purpose, max_tokens=max_tokens, step=step)


async def stream_model_json(messages: list[dict], json_schema: dict, *, purpose: str, max_tokens: int, step: str,
                            on_text: Callable[[str], None]) -> tuple[dict, dict]:
    """Như ask_model_for_json nhưng nhận chữ dần — on_text(chữ đã nhận tới lúc này) sau mỗi mẩu, để hiện câu trả lời
    đang viết. Chuyển sang dự phòng thì chữ bắt đầu lại từ đầu (giao diện thay cả đoạn)."""
    return await call_model_json(messages, json_schema, purpose=purpose, max_tokens=max_tokens, step=step,
                                 on_text=on_text)


async def model_is_ready() -> bool:
    """Nhận câu hỏi được khi có ít nhất một nơi viết: Cloudflare đã cấu hình và không đang ngắt, hoặc model trên máy
    trả /health."""
    if config.LLM_PROVIDER == "cloudflare" and cloudflare_configured() \
            and cloudflare_pause_reason(datetime.now(UTC)) is None:
        return True
    if config.LLM_PROVIDER == "cloudflare" and not config.LLM_FALLBACK_LOCAL:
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
    unavailable = ModelUnavailableError([("cloudflare", ProviderError("het_luot")), ("local", ProviderError("mang"))])
    assert "Cloudflare — hết lượt miễn phí hôm nay; model trên máy chủ — không kết nối được" in unavailable.user_message
    assert fallback_note([("cloudflare", ProviderError("tam_ngat", "het_luot"))]) == \
        "Cloudflare: đang tạm ngắt sau lỗi trước"

    # Ngắt / dùng lại Cloudflare (không gọi mạng: chỉ đổi trạng thái)
    now = datetime(2026, 12, 27, 10, tzinfo=UTC)
    asyncio.run(note_cloudflare_result(ProviderError("het_luot"), now))
    assert cloudflare_pause_reason(now + timedelta(hours=13)) == "het_luot"
    assert cloudflare_pause_reason(now + timedelta(hours=14)) is None, "đặt lại 00:00 UTC → dùng lại"
    for _ in range(NETWORK_FAILURES_BEFORE_PAUSE - 1):
        asyncio.run(note_cloudflare_result(ProviderError("mang"), now))
    assert cloudflare_pause_reason(now) is None, "chưa đủ lỗi liên tiếp"
    asyncio.run(note_cloudflare_result(None, now))
    asyncio.run(note_cloudflare_result(ProviderError("mang"), now))
    assert cloudflare_pause_reason(now) is None, "trả lời được thì đếm lại từ đầu"
    for _ in range(NETWORK_FAILURES_BEFORE_PAUSE):
        asyncio.run(note_cloudflare_result(ProviderError("may_chu"), now))
    assert cloudflare_pause_reason(now + timedelta(minutes=1)) == "may_chu"
    cloudflare_health.paused_until = None
    print("PASS")


if __name__ == "__main__":
    if "--check" in sys.argv:
        self_check()
