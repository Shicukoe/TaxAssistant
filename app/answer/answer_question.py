"""Luồng trả lời: các tầng nối tiếp (docs/thanh-phan/luong-tra-loi.md).

hiểu câu hỏi (một lời gọi phân tích: loại, câu tìm, các ý) → tìm Điều (từng ý) → lấy chữ đang áp dụng tại mốc → kéo Điều
được dẫn chiếu (và khoản chấm dứt khoản thu) → hạn nộp của kỳ, lùi qua ngày nghỉ → đóng gói ngữ cảnh → viết → kiểm trích dẫn → lưu.
Rẽ nhánh sau bước hiểu câu hỏi: chào hỏi, nói về trợ lý, ngoài phạm vi → câu mẫu → lưu; khái niệm → tra định nghĩa
→ kiểm trích dẫn (không thấy định nghĩa → tìm thường). Luồng cố định, không phải agent.

Mỗi tầng là một hàm nhận tham số rõ ràng và trả một dataclass — hợp đồng của tầng, không có state chung; sửa một tầng
không đụng tầng khác. Hỏi nối tiếp: lượt trước đọc từ questions.khung. Chỉ bước lưu ghi database, trong một
transaction — thử lại chạy lại bước từ đầu, ghi giữa chừng sẽ bị lặp.

Bài tự kiểm: python -m app.answer.answer_question --check
"""

import asyncio
import json
import logging
import sys
import time
from collections.abc import Awaitable, Callable
from dataclasses import dataclass, replace
from datetime import date
from typing import TypeVar

import httpx
import psycopg
from psycopg.rows import dict_row

from app import config
from app.answer.add_referenced_articles import add_referenced_articles
from app.answer.answer_simple_questions import look_up_definition, small_talk_answer
from app.answer.call_model import ModelUnavailableError, providers
from app.answer.check_answer import CheckedAnswer, check_citations
from app.answer.compute_facts import add_deadline_rule
from app.answer.frame_question import (
    CONCEPT, NOT_TAX_KINDS, PreviousTurn, QuestionFrame, understand_question,
)
from app.answer.pack_context import ContextPackage, pack_context
from app.answer.present_answer import render_answer
from app.answer.search_articles import search_articles
from app.answer.use_text_in_force import use_text_in_force
from app.answer.write_answer import Draft, write_answer

log = logging.getLogger(__name__)

T = TypeVar("T")
StepCallback = Callable[[str, object], None]  # (tên bước, kết quả của bước) — tiến độ cho web / terminal
TextCallback = Callable[[str], None]  # câu trả lời đang viết, chưa kiểm

STEP_ATTEMPTS = 3
FIRST_RETRY_SECONDS = 0.5  # chờ 0,5 rồi 1 giây giữa các lần thử
MODEL_STEP_SECONDS = config.LLM_TIMEOUT_SECONDS + 10
SEARCH_STEP_SECONDS = 60
OTHER_STEP_SECONDS = 30


@dataclass
class AnsweredQuestion:
    """Kết quả của cả luồng: mọi tầng, bản chữ lưu vào answers.text, id đã lưu."""
    frame: QuestionFrame
    package: ContextPackage | None  # None: câu mẫu (không tìm)
    draft: Draft | None  # None: câu mẫu; câu định nghĩa có bản nháp dựng sẵn, không lời gọi model
    checked: CheckedAnswer
    answer_text: str
    question_id: int | None = None
    answer_id: int | None = None

    def model_calls(self) -> list[dict]:
        return self.frame.model_calls + (self.draft.model_calls if self.draft else [])

    def answer_model(self) -> str:
        """Model đã viết câu trả lời (Cloudflare hay model dự phòng trên OpenRouter) — không phải model cấu hình. Câu
        không gọi model viết (chào hỏi, khái niệm, không tìm thấy Điều) → model của nơi gọi đầu tiên."""
        written = next(iter(self.draft.model_calls if self.draft else []), {})
        return written.get("model") or providers()[0].model


def is_connection_error(error: Exception) -> bool:
    """Chỉ thử lại lỗi kết nối — không thử lại khi model trả lời kém (docs/code-standards.md). Lời gọi model: chỉ khi
    model trên máy không kết nối được (model ngoài: call_model đã thử từng nơi và xếp lý do, ngắt nơi lỗi)."""
    if isinstance(error, ModelUnavailableError):
        return any(name == "local" and failure.reason == "mang" for name, failure in error.failures)
    return isinstance(error, (httpx.ConnectError, httpx.RemoteProtocolError, psycopg.OperationalError))


async def run_step(work: Callable[[], Awaitable[T]], seconds: float) -> T:
    """Một bước, giới hạn `seconds` giây; lỗi kết nối thì chạy lại từ đầu, tối đa STEP_ATTEMPTS lần. `work` tạo
    coroutine mới mỗi lần thử."""
    for attempt in range(1, STEP_ATTEMPTS + 1):
        try:
            async with asyncio.timeout(seconds):
                return await work()
        except Exception as error:
            if attempt == STEP_ATTEMPTS or not is_connection_error(error):
                raise
            log.warning("Lỗi kết nối (%s), thử lại lần %d", type(error).__name__, attempt + 1)
            await asyncio.sleep(FIRST_RETRY_SECONDS * 2 ** (attempt - 1))
    raise AssertionError("không tới được")


def ignore_step(step: str, result: object) -> None:
    pass


def ignore_text(text: str) -> None:
    pass


async def answer_question(question: str, previous: PreviousTurn | None, *, on_step: StepCallback = ignore_step,
                          on_text: TextCallback = ignore_text) -> AnsweredQuestion:
    """Trả lời một tin nhắn, không ghi database (lưu: save_answer). `previous`: lượt trước của cuộc hội thoại."""
    frame = await run_step(lambda: understand_question(question, previous), MODEL_STEP_SECONDS)
    on_step("understand_question", frame)
    if frame.kind in NOT_TAX_KINDS:  # guardrail h: câu mẫu, không tìm, không gọi model viết
        text = small_talk_answer(frame.kind)
        checked = CheckedAnswer({"co_can_cu": False, "ket_luan": text, "can_cu": []}, [], [], False, [])
        on_step("reply_small_talk", checked)
        return AnsweredQuestion(frame, None, None, checked, text)

    package, draft = None, None
    if frame.kind == CONCEPT:
        definition = await run_step(lambda: look_up_definition(frame.concept_term or "", frame.as_of_date),
                                    OTHER_STEP_SECONDS)
        on_step("look_up_definition", {"articles": [definition[0]] if definition else []})
        if definition:
            article, content = definition
            # bản nháp là câu định nghĩa nguyên văn — không qua tầng viết nên không kiểm câu đầu theo ý định
            package = ContextPackage(
                question=frame.question, understood=frame.search_text or frame.question, as_of_date=frame.as_of_date,
                parts=frame.search_parts, intent=None, articles=[article], context="", unit_table={}, range_facts=[],
                calendar_notes=[])
            draft = Draft(content, [])
    if package is None:  # câu khái niệm không thấy định nghĩa: ngắn, một ý — tìm bằng cả câu
        found = await run_step(
            lambda: search_articles(frame.search_parts, frame.as_of_date, frame.search_text, frame.question,
                                    frame.other_wordings),
            SEARCH_STEP_SECONDS)
        on_step("search_articles", found)
        frame = replace(frame, search_parts=found.search_parts)
        # trước bước dẫn chiếu: dẫn chiếu phải đọc từ chữ đang áp dụng, không từ chữ của năm sau
        articles = await run_step(lambda: use_text_in_force(found.articles, frame.as_of_date), OTHER_STEP_SECONDS)
        on_step("use_text_in_force", {"articles": articles})
        articles = await run_step(
            lambda: add_referenced_articles(articles, found.ceased_sources, frame.as_of_date), OTHER_STEP_SECONDS)
        articles = await run_step(lambda: use_text_in_force(articles, frame.as_of_date), OTHER_STEP_SECONDS)
        on_step("add_referenced_articles", {"articles": articles})
        inherited_year = int(frame.as_of_date[:4]) if frame.as_of_source == "luot_truoc" else None
        articles, calendar_notes = await run_step(
            lambda: add_deadline_rule(frame.question, frame.search_text, articles, frame.as_of_date, inherited_year),
            OTHER_STEP_SECONDS)
        on_step("add_deadline_rule", {"articles": articles, "calendar_notes": calendar_notes})
        package = await run_step(lambda: pack_context(frame, articles, calendar_notes, found.document_notes),
                                 OTHER_STEP_SECONDS)
        on_step("pack_context", package)
        draft = await run_step(lambda: write_answer(package, on_text), MODEL_STEP_SECONDS)
        on_step("write_answer", draft)
    checked = await run_step(lambda: check_citations(draft.content, package), OTHER_STEP_SECONDS)
    on_step("check_citations", checked)
    text = render_answer(frame.as_of_date, checked.draft, checked.citations, checked.unverified_numbers,
                         checked.has_cause)
    return AnsweredQuestion(frame, package, draft, checked, text)


PREVIOUS_TURN_SQL = """
    select q.khung, q.text, q.kind, q.as_of_date from questions q
    where q.thread_id = %s order by q.id desc limit 1"""


def previous_turn_of(row: dict | None) -> PreviousTurn | None:
    """Lượt trước từ câu hỏi đã lưu gần nhất. Câu lưu trước khi có cột khung: câu gốc làm câu tìm (câu không phải câu
    hỏi thuế thì không có câu tìm)."""
    if row is None:
        return None
    if row["khung"]:
        return PreviousTurn(row["khung"].get("search_text") or "", row["khung"].get("as_of_date"))
    search_text = "" if row["kind"] in NOT_TAX_KINDS else row["text"]
    return PreviousTurn(search_text, row["as_of_date"].isoformat() if row["as_of_date"] else None)


async def load_previous_turn(thread_id: str) -> PreviousTurn | None:
    async with await psycopg.AsyncConnection.connect(config.DATABASE_CONNECTION, row_factory=dict_row) as conn:
        return previous_turn_of(await (await conn.execute(PREVIOUS_TURN_SQL, (thread_id,))).fetchone())


async def save_answer(thread_id: str, answered: AnsweredQuestion, started_at: float) -> tuple[int, int]:
    """Bản ghi chính thức trong một transaction; trả (id câu hỏi, id câu trả lời). Cuộc hội thoại từ web đã có chủ
    (server nhận chủ trước khi chạy luồng); từ terminal thì tạo ở đây, không chủ."""
    frame, checked = answered.frame, answered.checked
    async with await psycopg.AsyncConnection.connect(config.DATABASE_CONNECTION) as conn:
        async with conn.transaction():
            await conn.execute("insert into conversations (thread_id) values (%s) on conflict (thread_id) do nothing",
                               (thread_id,))
            cursor = await conn.execute(
                "insert into questions (text, kind, sac_thue, as_of_date, thread_id, khung) "
                "values (%s, %s, %s, %s, %s, %s) returning id",
                (frame.question, frame.kind, ",".join(frame.tax_types), frame.as_of_date, thread_id,
                 json.dumps(frame.saved(), ensure_ascii=False)),
            )
            question_id = (await cursor.fetchone())[0]
            cursor = await conn.execute(
                "insert into answers (question_id, text, ket_luan, model, has_cause, citations, duration_ms) "
                "values (%s, %s, %s, %s, %s, %s, %s) returning id",
                (question_id, answered.answer_text, checked.draft.get("ket_luan"), answered.answer_model(),
                 checked.has_cause, json.dumps(checked.citations, ensure_ascii=False),
                 round((time.time() - started_at) * 1000)),
            )
            answer_id = (await cursor.fetchone())[0]
            for usage in answered.model_calls():
                await conn.execute(
                    "insert into usage_log (question_id, model, input_tokens, output_tokens, duration_ms) "
                    "values (%s, %s, %s, %s, %s)",
                    (question_id, usage["model"], usage["input_tokens"], usage["output_tokens"], usage["duration_ms"]),
                )
                await conn.execute(
                    "insert into model_calls (question_id, step, model, request, output) values (%s, %s, %s, %s, %s)",
                    (question_id, usage["step"], usage["model"], json.dumps(usage["request"], ensure_ascii=False),
                     usage["output"]),
                )
    return question_id, answer_id


async def answer_in_conversation(question: str, thread_id: str, on_step: StepCallback = ignore_step,
                                 on_text: TextCallback = ignore_text) -> AnsweredQuestion:
    """Một lượt của cuộc hội thoại: đọc lượt trước, trả lời, lưu."""
    started_at = time.time()
    previous = await run_step(lambda: load_previous_turn(thread_id), OTHER_STEP_SECONDS)
    answered = await answer_question(question, previous, on_step=on_step, on_text=on_text)
    answered.question_id, answered.answer_id = await run_step(
        lambda: save_answer(thread_id, answered, started_at), OTHER_STEP_SECONDS)
    on_step("save_answer", {"question_id": answered.question_id})
    return answered


async def check_run_step() -> None:
    calls = []

    async def flaky() -> str:
        calls.append(1)
        if len(calls) < 3:
            raise httpx.ConnectError("mất kết nối")
        return "xong"
    assert await run_step(flaky, 5) == "xong" and len(calls) == 3, "lỗi kết nối: thử lại tới lần thứ ba"

    async def broken() -> None:
        calls.append(1)
        raise ValueError("model trả lời kém")
    calls.clear()
    try:
        await run_step(broken, 5)
        raise AssertionError("phải báo lỗi")
    except ValueError:
        assert len(calls) == 1, "lỗi khác không thử lại"

    async def slow() -> None:
        await asyncio.sleep(5)
    try:
        await run_step(slow, 0.05)
        raise AssertionError("phải hết giờ")
    except TimeoutError:
        pass


def self_check() -> None:
    asyncio.run(check_run_step())
    saved = {"khung": {"search_text": "Thuế suất thuế GTGT?", "as_of_date": "2026-12-27"}, "text": "gtgt bn",
             "kind": "tra_cuu", "as_of_date": None}
    assert previous_turn_of(saved) == PreviousTurn("Thuế suất thuế GTGT?", "2026-12-27"), "lượt trước từ khung"
    old = {"khung": None, "text": "gtgt bn", "kind": "tra_cuu", "as_of_date": date(2026, 12, 1)}
    assert previous_turn_of(old) == PreviousTurn("gtgt bn", "2026-12-01"), "câu lưu trước khi có khung"
    assert previous_turn_of({**old, "kind": "chao_hoi"}).search_text == "", "câu chào không làm câu trước"
    assert previous_turn_of(None) is None
    assert is_connection_error(psycopg.OperationalError()) and not is_connection_error(TimeoutError())
    print("PASS")


if __name__ == "__main__":
    if "--check" in sys.argv:
        self_check()
