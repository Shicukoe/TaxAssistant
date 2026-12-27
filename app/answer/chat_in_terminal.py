"""Demo: chat trong terminal, in kết quả sau từng tầng để debug.

    bash scripts/chat_demo.sh

Lệnh trong lúc chat:  /moi — cuộc hội thoại mới   /lichsu — khung câu hỏi đã lưu của cuộc hội thoại này   /thoat
"""

import asyncio
import json
import sys
import time
import uuid

import psycopg
from psycopg.rows import dict_row

from app import config
from app.answer.answer_question import answer_in_conversation
from app.answer.present_answer import debug_view


def print_step(started: float):
    def on_step(step: str, result: object) -> None:
        print(f"  ┌ [{step}] {round((time.perf_counter() - started) * 1000)} ms", flush=True)
        for field, value in debug_view(step, result).items():
            if field == "articles":
                for line in value:
                    print(f"  │ {line}", flush=True)
            elif field == "citations":
                for citation in value or []:
                    print(f"  │ citation [{citation['trang_thai']}] đoạn {citation.get('doan')} "
                          f"{citation.get('vi_tri', '')}: {citation['trich_dan'][:80]}", flush=True)
            else:
                print(f"  │ {field}: {json.dumps(value, ensure_ascii=False, default=str)[:300]}", flush=True)
        for usage in getattr(result, "model_calls", None) or []:
            print(f"  │ model [{usage['step']}]: {usage['input_tokens']} token vào, {usage['output_tokens']} token ra, "
                  f"{usage['duration_ms']} ms", flush=True)
    return on_step


async def show_history(thread_id: str) -> None:
    async with await psycopg.AsyncConnection.connect(config.DATABASE_CONNECTION, row_factory=dict_row) as conn:
        rows = await (await conn.execute(
            "select id, text, khung from questions where thread_id = %s order by id", (thread_id,))).fetchall()
    for row in rows:
        frame = row["khung"] or {}
        print(f"  #{row['id']}  {row['text'][:50]!r}  loại: {frame.get('kind')}  mốc: {frame.get('as_of_date')}  "
              f"câu tìm: {(frame.get('search_text') or '')[:60]!r}", flush=True)


async def chat() -> None:
    thread_id = str(uuid.uuid4())
    print(f"Cuộc hội thoại {thread_id[:8]}. Lệnh: /moi /lichsu /thoat", flush=True)
    while True:
        try:
            question = input("\nBạn: ").strip()
        except EOFError:
            break
        if not question:
            continue
        if question == "/thoat":
            break
        if question == "/moi":
            thread_id = str(uuid.uuid4())
            print(f"Cuộc hội thoại mới {thread_id[:8]}", flush=True)
            continue
        if question == "/lichsu":
            await show_history(thread_id)
            continue

        started = time.perf_counter()
        answered = await answer_in_conversation(question, thread_id, on_step=print_step(started))
        print(f"\nBot ({round(time.perf_counter() - started, 1)} s):\n{answered.answer_text}", flush=True)


if __name__ == "__main__":
    sys.stdout.reconfigure(encoding="utf-8")
    # psycopg async không chạy với ProactorEventLoop mặc định của Windows (tài liệu psycopg).
    asyncio.run(chat(), loop_factory=asyncio.SelectorEventLoop if sys.platform == "win32" else None)
