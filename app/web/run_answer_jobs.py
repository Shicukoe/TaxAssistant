"""Hàng đợi câu hỏi (docs/thanh-phan/ung-dung-web.md, Ranh giới).

Mỗi câu hỏi là một việc; một worker chạy lần lượt từng việc qua luồng trả lời (answer_question.answer_in_conversation)
— gói miễn phí của model ngoài giới hạn số lượt gọi mỗi phút. Việc chạy tách khỏi kết nối của trình duyệt: F5, chuyển
trang, mất mạng giữa chừng không huỷ việc — trình duyệt chỉ theo dõi (follow), nối lại thì nhận lại mọi dòng từ đầu.
Mỗi người tối đa một việc chưa xong (như ChatGPT / Claude: đang trả lời thì nút Gửi thành nút Dừng).

Hàng đợi nằm trong bộ nhớ của web: khởi động lại web thì mất việc đang chờ. Việc xong giữ KEEP_FINISHED_SECONDS để
trình duyệt nối lại lấy kết quả; câu trả lời chính thức đã ghi database ở bước cuối của luồng (save_answer).
"""

import asyncio
import json
import logging
import time
import uuid
from collections import deque
from collections.abc import AsyncIterator, Awaitable, Callable
from dataclasses import dataclass, field
from types import SimpleNamespace

from app.answer.call_model import ModelUnavailableError
from app.answer.present_answer import answer_view, debug_view

log = logging.getLogger(__name__)

KEEP_FINISHED_SECONDS = 600
STEP_NAMES = {  # tên bước hiện cho người dùng trong lúc chờ
    "understand_question": "Đọc câu hỏi, tách ý, lấy mốc thời gian",
    "reply_small_talk": "Trả lời tin nhắn không phải câu hỏi thuế",
    "look_up_definition": "Tra định nghĩa trong Điều \"Giải thích từ ngữ\"",
    "search_articles": "Tìm Điều luật liên quan",
    "add_referenced_articles": "Kéo thêm Điều được dẫn chiếu",
    "use_text_in_force": "Kiểm quy định chưa tới ngày áp dụng",
    "add_deadline_rule": "Tính hạn nộp, lùi qua ngày nghỉ",
    "pack_context": "Chọn khối luật đưa model",
    "write_answer": "Viết câu trả lời",
    "check_citations": "Kiểm từng trích dẫn với văn bản gốc",
    "save_answer": "Lưu câu trả lời",
}
AnswerFunction = Callable[..., Awaitable]  # answer_question.answer_in_conversation(câu hỏi, thread_id, on_step, on_text)


def ndjson_line(payload: dict) -> str:
    return json.dumps(payload, ensure_ascii=False, default=str) + "\n"


@dataclass
class AnswerJob:
    id: str
    user_id: int
    thread_id: str
    question: str
    show_debug: bool
    lines: list[str] = field(default_factory=list)  # mọi dòng NDJSON đã phát — trình duyệt nối lại thì nhận lại từ đầu
    # đặt mỗi khi có dòng mới; người theo dõi xoá rồi chờ. Phát dòng là hàm thường (gọi được từ hàm gọi lại của luồng
    # trả lời), và asyncio chạy một luồng nên giữa lúc kiểm số dòng và lúc chờ không ai chen vào
    changed: asyncio.Event = field(default_factory=asyncio.Event)
    task: asyncio.Task | None = None
    finished_at: float | None = None
    answer_id: int | None = None

    @property
    def finished(self) -> bool:
        return self.finished_at is not None

    def view(self) -> dict:
        return {"viec": self.id, "cau_hoi": self.question, "xong": self.finished, "answer_id": self.answer_id}


class AnswerJobs:
    def __init__(self, answer: AnswerFunction, after_answer: Callable[[object], Awaitable[None]] | None = None):
        """`after_answer(câu đã trả lời)`: việc phụ chạy nền sau khi người hỏi đã nhận kết quả (check_support)."""
        self.answer_function = answer
        self.after_answer = after_answer
        self.background: set[asyncio.Task] = set()  # giữ tham chiếu: task không ai giữ có thể bị thu hồi giữa chừng
        self.jobs: dict[str, AnswerJob] = {}
        self.waiting: deque[AnswerJob] = deque()
        self.has_work = asyncio.Event()
        self.current: AnswerJob | None = None
        self.worker: asyncio.Task | None = None

    def start(self) -> None:
        self.worker = asyncio.create_task(self.run_forever())

    async def stop(self) -> None:
        for task in (self.current.task if self.current else None, self.worker, *self.background):
            if task:
                task.cancel()
        await asyncio.gather(*(t for t in (self.worker,) if t), return_exceptions=True)

    def unfinished_job(self, user_id: int) -> AnswerJob | None:
        return next((job for job in self.jobs.values() if job.user_id == user_id and not job.finished), None)

    def job_of(self, job_id: str, user_id: int) -> AnswerJob | None:
        """Chỉ chủ của việc mới thấy việc đó."""
        job = self.jobs.get(job_id)
        return job if job is not None and job.user_id == user_id else None

    def latest_job(self, user_id: int, thread_id: str | None) -> AnswerJob | None:
        """Việc mới nhất của người này trong cuộc hội thoại — trang Hỏi đáp nối lại khi tải."""
        return next((job for job in reversed(self.jobs.values())
                     if job.user_id == user_id and job.thread_id == thread_id), None)

    async def submit(self, user_id: int, thread_id: str, question: str, show_debug: bool) -> AnswerJob:
        self.forget_old_jobs()
        job = AnswerJob(id=str(uuid.uuid4()), user_id=user_id, thread_id=thread_id, question=question,
                        show_debug=show_debug)
        self.jobs[job.id] = job
        self.publish(job, {"viec": job.id})
        self.waiting.append(job)
        self.announce_positions()
        self.has_work.set()
        return job

    async def cancel(self, job: AnswerJob) -> None:
        if job.finished:
            return
        if job in self.waiting:
            self.waiting.remove(job)
            self.finish(job, {"da_dung": True})
            self.announce_positions()
        elif job.task is not None:
            job.task.cancel()  # answer() bắt CancelledError, phát "da_dung"

    async def follow(self, job: AnswerJob) -> AsyncIterator[str]:
        """Mọi dòng của việc, từ đầu, rồi chờ dòng mới tới khi việc xong. Trình duyệt ngắt kết nối → chỉ dừng theo dõi."""
        sent = 0
        while True:
            if sent < len(job.lines):
                new_lines = job.lines[sent:]
                sent += len(new_lines)
                for line in new_lines:
                    yield line
                continue
            if job.finished:
                return
            job.changed.clear()
            await job.changed.wait()

    def publish(self, job: AnswerJob, payload: dict) -> None:
        job.lines.append(ndjson_line(payload))
        job.changed.set()

    def finish(self, job: AnswerJob, payload: dict) -> None:
        job.finished_at = time.time()
        self.publish(job, payload)

    def announce_positions(self) -> None:
        """Mỗi việc đang chờ biết còn bao nhiêu câu trước nó (kể cả câu đang chạy)."""
        ahead = 1 if self.current is not None else 0
        for position, job in enumerate(self.waiting):
            if ahead + position:
                self.publish(job, {"cho": ahead + position})

    def forget_old_jobs(self) -> None:
        cutoff = time.time() - KEEP_FINISHED_SECONDS
        for job_id in [i for i, job in self.jobs.items() if job.finished and job.finished_at < cutoff]:
            del self.jobs[job_id]

    async def run_forever(self) -> None:
        while True:
            while not self.waiting:
                self.has_work.clear()
                await self.has_work.wait()
            job = self.waiting.popleft()
            self.current = job
            self.announce_positions()
            job.task = asyncio.create_task(self.answer(job))
            # wait thay cho await: việc bị Dừng (huỷ) không được làm dừng worker
            await asyncio.wait([job.task])
            self.current = None

    async def answer(self, job: AnswerJob) -> None:
        started, written = time.perf_counter(), ""

        def on_step(step: str, result: object) -> None:  # xong một bước
            event = {"buoc": step, "ten": STEP_NAMES.get(step, step), "ms": round((time.perf_counter() - started) * 1000)}
            if job.show_debug:
                event["debug"] = debug_view(step, result)
            self.publish(job, event)

        def on_text(text: str) -> None:  # kết luận đang viết (write_answer) — chỉ gửi phần chữ mới thêm
            nonlocal written
            self.publish(job, {"viet_them": text[len(written):]} if text.startswith(written) else {"dang_viet": text})
            written = text

        try:
            answered = await self.answer_function(job.question, job.thread_id, on_step, on_text)
        except asyncio.CancelledError:
            self.finish(job, {"da_dung": True})
            raise
        except ModelUnavailableError as e:  # mọi nơi gọi model đều lỗi — đã ghi log từng lần gọi (call_model)
            log.error("Không trả lời được: %s", e)
            self.finish(job, {"loi": e.user_message})
            return
        except Exception as e:  # lỗi một câu hỏi không làm sập app
            log.exception("Lỗi khi trả lời")
            self.finish(job, {"loi": f"Lỗi khi trả lời: {type(e).__name__}. Thử hỏi lại."})
            return
        job.answer_id = answered.answer_id
        self.finish(job, {"ket_qua": answer_view(answered), "giay": round(time.perf_counter() - started, 1)})
        if self.after_answer:
            task = asyncio.create_task(self.after_answer(answered))
            self.background.add(task)
            task.add_done_callback(self.background.discard)


async def self_check() -> None:
    """Hàng đợi với luồng trả lời giả: chạy lần lượt, theo dõi lại từ đầu, dừng việc đang chờ và đang chạy."""
    async def fake_answer(question, thread_id, on_step, on_text):
        on_text("Bị phạt")
        on_text("Bị phạt 8 triệu")
        await asyncio.sleep(0.05 if question != "chậm" else 10)
        on_step("save_answer", {"question_id": 1})
        return SimpleNamespace(  # dạng của answer_question.AnsweredQuestion — chỉ các ô answer_view đọc
            answer_id=7, draft=None,
            frame=SimpleNamespace(kind="chao_hoi", as_of_date="2026-12-27", label_source="quy_tac", tax_types=[]),
            checked=SimpleNamespace(has_cause=False, draft={"ket_luan": "x"}, unverified_numbers=[], citations=[]))

    recorded = []

    async def fake_after(answered: object) -> None:
        recorded.append(answered.answer_id)

    jobs = AnswerJobs(fake_answer, fake_after)
    jobs.start()
    first = await jobs.submit(1, "t1", "nhanh", False)
    slow = await jobs.submit(2, "t2", "chậm", False)
    waiting = await jobs.submit(3, "t3", "chờ", False)
    lines = [json.loads(line) async for line in jobs.follow(first)]
    assert lines[0] == {"viec": first.id} and "ket_qua" in lines[-1] and first.answer_id == 7, lines
    assert {"viet_them": "Bị phạt"} in lines and {"viet_them": " 8 triệu"} in lines, "chỉ gửi phần chữ mới thêm"
    assert any(line.get("buoc") == "save_answer" for line in lines), lines
    from app.answer.search_articles import SearchResult
    assert debug_view("search_articles", SearchResult([], [], "x", ["a"])) == {
        "articles": [], "search_warning": "x", "search_parts": ["a"], "document_notes": []}
    assert debug_view("add_deadline_rule", {"articles": [], "calendar_notes": []}) == {"calendar_notes": [],
                                                                                       "articles": []}
    assert [json.loads(line) async for line in jobs.follow(first)] == lines, "theo dõi lại → cùng các dòng từ đầu"
    assert {"cho": 2} in [json.loads(line) for line in waiting.lines], "việc thứ ba chờ hai câu trước"
    assert jobs.unfinished_job(2) is slow and jobs.job_of(slow.id, 1) is None, "chỉ chủ thấy việc"
    await jobs.cancel(waiting)
    assert json.loads(waiting.lines[-1]) == {"da_dung": True} and waiting not in jobs.waiting
    await asyncio.sleep(0.05)
    await jobs.cancel(slow)
    assert json.loads([line async for line in jobs.follow(slow)][-1]) == {"da_dung": True}, "dừng việc đang chạy"
    after = await jobs.submit(1, "t1", "nhanh", False)
    assert "ket_qua" in json.loads([line async for line in jobs.follow(after)][-1]), "worker chạy tiếp sau khi dừng"
    assert jobs.latest_job(1, "t1") is after
    await asyncio.sleep(0.01)
    assert recorded == [7, 7], "việc phụ chạy sau mỗi câu trả lời xong, không chạy cho câu bị dừng"
    await jobs.stop()
    print("PASS")


if __name__ == "__main__":
    asyncio.run(self_check())
