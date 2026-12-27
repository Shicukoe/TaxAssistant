"""Hàng đợi câu hỏi (docs/thanh-phan/ung-dung-web.md, Ranh giới).

Mỗi câu hỏi là một việc; một worker chạy lần lượt từng việc qua đồ thị trả lời (llama-server chạy một slot,
checkpointer dùng một kết nối). Việc chạy tách khỏi kết nối của trình duyệt: F5, chuyển trang, mất mạng giữa chừng
không huỷ việc — trình duyệt chỉ theo dõi (follow), nối lại thì nhận lại mọi dòng từ đầu. Mỗi người tối đa một việc
chưa xong (như ChatGPT / Claude: đang trả lời thì nút Gửi thành nút Dừng).

Hàng đợi nằm trong bộ nhớ của web: khởi động lại web thì mất việc đang chờ. Việc xong giữ KEEP_FINISHED_SECONDS để
trình duyệt nối lại lấy kết quả; câu trả lời chính thức đã ghi database ở bước cuối của đồ thị (save_answer).
"""

import asyncio
import json
import logging
import time
import uuid
from collections import deque
from collections.abc import AsyncIterator
from dataclasses import dataclass, field

from app.answer.call_model import ModelUnavailableError
from app.answer.load_articles import provision_label
from app.answer.present_answer import answer_view

log = logging.getLogger(__name__)

KEEP_FINISHED_SECONDS = 600
STEP_NAMES = {  # tên bước hiện cho người dùng trong lúc chờ
    "understand_question": "Đọc câu hỏi, lấy mốc thời gian",
    "reply_small_talk": "Trả lời tin nhắn không phải câu hỏi thuế",
    "look_up_definition": "Tra định nghĩa trong Điều \"Giải thích từ ngữ\"",
    "split_question": "Tách câu hỏi thành từng ý",
    "search_articles": "Tìm Điều luật liên quan",
    "add_referenced_articles": "Kéo thêm Điều được dẫn chiếu",
    "add_deadline_rule": "Kiểm thời hạn rơi vào ngày nghỉ",
    "write_answer": "Viết câu trả lời",
    "check_citations": "Kiểm từng trích dẫn với văn bản gốc",
    "save_answer": "Lưu câu trả lời",
}
# Khung debug (chỉ tài khoản quản trị): ô nào của state sau mỗi bước — giống bản terminal.
DEBUG_FIELDS = {
    "understand_question": ["as_of_date", "as_of_source", "tax_types", "question_kind", "concept_term", "label_source",
                            "search_text"],
    "look_up_definition": ["articles"],
    "split_question": ["search_parts"],
    "search_articles": ["articles", "search_warning"],
    "add_referenced_articles": ["articles"],
    "add_deadline_rule": ["calendar_notes", "articles"],
    "write_answer": ["answer_intent", "range_facts", "draft", "write_usage"],
    "check_citations": ["citations", "unverified_numbers", "has_cause", "guardrail_checks"],
    "save_answer": ["question_id"],
}


def debug_view(node: str, update: dict) -> dict:
    view = {}
    for field_name in DEBUG_FIELDS.get(node, []):
        value = update.get(field_name)
        if field_name == "articles":
            value = [f"{a['score']}  {a['loai']} {a['so_hieu']} — {provision_label(a['dieu_level'], a['dieu_so'])}. "
                     f"{(a['dieu_ten'] or '')[:60]}  [{', '.join(a.get('nguon', []))}]" for a in value or []]
        elif field_name == "write_usage":  # request (cả ngữ cảnh gửi model) và output quá dài cho khung debug
            value = [{k: v for k, v in usage.items() if k not in ("request", "output")} for usage in value or []]
        view[field_name] = value
    return view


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
    changed: asyncio.Condition = field(default_factory=asyncio.Condition)
    task: asyncio.Task | None = None
    finished_at: float | None = None
    answer_id: int | None = None

    @property
    def finished(self) -> bool:
        return self.finished_at is not None

    def view(self) -> dict:
        return {"viec": self.id, "cau_hoi": self.question, "xong": self.finished, "answer_id": self.answer_id}


class AnswerJobs:
    def __init__(self, graph):
        self.graph = graph
        self.jobs: dict[str, AnswerJob] = {}
        self.waiting: deque[AnswerJob] = deque()
        self.has_work = asyncio.Event()
        self.current: AnswerJob | None = None
        self.worker: asyncio.Task | None = None

    def start(self) -> None:
        self.worker = asyncio.create_task(self.run_forever())

    async def stop(self) -> None:
        for task in (self.current.task if self.current else None, self.worker):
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
        await self.publish(job, {"viec": job.id})
        self.waiting.append(job)
        await self.announce_positions()
        self.has_work.set()
        return job

    async def cancel(self, job: AnswerJob) -> None:
        if job.finished:
            return
        if job in self.waiting:
            self.waiting.remove(job)
            await self.finish(job, {"da_dung": True})
            await self.announce_positions()
        elif job.task is not None:
            job.task.cancel()  # answer() bắt CancelledError, phát "da_dung"

    async def follow(self, job: AnswerJob) -> AsyncIterator[str]:
        """Mọi dòng của việc, từ đầu, rồi chờ dòng mới tới khi việc xong. Trình duyệt ngắt kết nối → chỉ dừng theo dõi."""
        sent = 0
        while True:
            async with job.changed:
                # lambda chạy xong ngay trong vòng này, `sent` không đổi giữa chừng
                await job.changed.wait_for(lambda: len(job.lines) > sent or job.finished)  # noqa: B023
                new_lines, done = job.lines[sent:], job.finished
            for line in new_lines:
                yield line
            sent += len(new_lines)
            if done and sent == len(job.lines):
                return

    async def publish(self, job: AnswerJob, payload: dict) -> None:
        async with job.changed:
            job.lines.append(ndjson_line(payload))
            job.changed.notify_all()

    async def finish(self, job: AnswerJob, payload: dict) -> None:
        async with job.changed:
            job.lines.append(ndjson_line(payload))
            job.finished_at = time.time()
            job.changed.notify_all()

    async def announce_positions(self) -> None:
        """Mỗi việc đang chờ biết còn bao nhiêu câu trước nó (kể cả câu đang chạy)."""
        ahead = 1 if self.current is not None else 0
        for position, job in enumerate(self.waiting):
            if ahead + position:
                await self.publish(job, {"cho": ahead + position})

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
            await self.announce_positions()
            job.task = asyncio.create_task(self.answer(job))
            # wait thay cho await: việc bị Dừng (huỷ) không được làm dừng worker
            await asyncio.wait([job.task])
            self.current = None

    async def answer(self, job: AnswerJob) -> None:
        state, started, written = {}, time.perf_counter(), ""
        run_config = {"configurable": {"thread_id": job.thread_id}}
        try:
            # "updates": xong từng bước; "custom": kết luận đang viết (write_answer) — chỉ gửi phần chữ mới thêm
            async for mode, chunk in self.graph.astream(
                    {"question": job.question, "thread_id": job.thread_id, "started_at": time.time()}, run_config,
                    stream_mode=["updates", "custom"], durability="async"):
                if mode == "custom":
                    text = chunk.get("dang_viet", "")
                    await self.publish(job, {"viet_them": text[len(written):]} if text.startswith(written)
                                       else {"dang_viet": text})
                    written = text
                    continue
                for node, update in chunk.items():
                    state.update(update or {})
                    event = {"buoc": node, "ten": STEP_NAMES.get(node, node),
                             "ms": round((time.perf_counter() - started) * 1000)}
                    if job.show_debug:
                        event["debug"] = debug_view(node, update or {})
                    await self.publish(job, event)
        except asyncio.CancelledError:
            await self.finish(job, {"da_dung": True})
            raise
        except ModelUnavailableError as e:  # mọi nơi gọi model đều lỗi — đã ghi log từng lần gọi (call_model)
            log.error("Không trả lời được: %s", e)
            await self.finish(job, {"loi": e.user_message})
            return
        except Exception as e:  # lỗi một câu hỏi không làm sập app
            log.exception("Lỗi khi trả lời")
            await self.finish(job, {"loi": f"Lỗi khi trả lời: {type(e).__name__}. Thử hỏi lại."})
            return
        job.answer_id = state.get("answer_id")
        await self.finish(job, {"ket_qua": answer_view(state), "giay": round(time.perf_counter() - started, 1)})


async def self_check() -> None:
    """Hàng đợi với đồ thị giả: chạy lần lượt, theo dõi lại từ đầu, dừng việc đang chờ và đang chạy."""
    class FakeGraph:
        async def astream(self, inputs, run_config, **_):
            yield "custom", {"dang_viet": "Bị phạt"}
            await asyncio.sleep(0.05 if inputs["question"] != "chậm" else 10)
            yield "updates", {"save_answer": {"answer_id": 7, "question_kind": "chao_hoi", "draft": {"ket_luan": "x"}}}

    jobs = AnswerJobs(FakeGraph())
    jobs.start()
    first = await jobs.submit(1, "t1", "nhanh", False)
    slow = await jobs.submit(2, "t2", "chậm", False)
    waiting = await jobs.submit(3, "t3", "chờ", False)
    lines = [json.loads(line) async for line in jobs.follow(first)]
    assert lines[0] == {"viec": first.id} and "ket_qua" in lines[-1] and first.answer_id == 7, lines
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
    await jobs.stop()
    print("PASS")


if __name__ == "__main__":
    asyncio.run(self_check())
