"""Đo riêng tầng viết và tầng kiểm trên đầu vào cố định (docs/danh-gia.md, mục 5 — Bài đo theo tầng).

Đầu vào: thư mục do `measure_answers --luu-goi` ghi — mỗi câu một file gồm câu hỏi, khung, gói ngữ cảnh
(pack_context.ContextPackage) và bản nháp. Không hiểu lại câu hỏi, không tìm lại: đổi prompt tầng viết thì chỉ chỗ đó
thay đổi giữa hai lần đo, số tìm kiếm không xen vào. Cùng chỉ số với measure_answers (trích dẫn đạt, dẫn đúng văn bản,
link sai, câu đầu thẳng, phép kiểm không đạt, phiên bản prompt).

    python -m app.answer.measure_writing <thư mục>                  tầng viết (model thật) + tầng kiểm
    python -m app.answer.measure_writing <thư mục> --chi-kiem       chỉ tầng kiểm trên bản nháp đã lưu — không gọi
                                                                    model (đổi guardrail)
    python -m app.answer.measure_writing <thư mục> --ngan-sach 10000   đóng gói lại với ngân sách ngữ cảnh khác rồi viết
    python -m app.answer.measure_writing <thư mục> --out ket_qua.json  ghi chi tiết từng câu

Câu không có gói (câu mẫu, lỗi) và câu định nghĩa (bản nháp dựng sẵn, không qua tầng viết) được bỏ qua.

Bài tự kiểm: python -m app.answer.measure_writing --check
"""

import argparse
import asyncio
import json
import sys
import time
from pathlib import Path

from app.answer.check_answer import check_citations
from app.answer.measure_answers import PRINTED_FIELDS, checked_row, load_turn, result_fields, summarize
from app.answer.pack_context import pack_context
from app.answer.write_answer import Draft, write_answer


def writable(turn: dict) -> bool:
    """Câu có gói ngữ cảnh thật cho tầng viết (câu định nghĩa có gói nhưng ngữ cảnh rỗng)."""
    return bool(turn["package"] and turn["package"].context)


async def measure_turn(turn: dict, only_check: bool, budget: int | None) -> dict:
    package = turn["package"]
    if budget:
        package = await pack_context(turn["frame"], package.articles, package.calendar_notes, package.document_notes,
                                     budget)
    started, first_text = time.perf_counter(), None

    def on_text(text: str) -> None:
        nonlocal first_text
        if first_text is None and text:
            first_text = time.perf_counter() - started

    try:
        draft = Draft(turn["draft"], []) if only_check else await write_answer(package, on_text)
        checked = await check_citations(draft.content, package)
        state, error = result_fields(checked, draft, package, draft.model_calls), None
    except Exception as exc:  # một câu lỗi không dừng cả bộ đo
        state, error = {}, f"{type(exc).__name__}: {exc}"
    return await checked_row(turn["item"], state, time.perf_counter() - started, error, first_text)


async def measure(folder: Path, only_check: bool, budget: int | None, out: Path | None) -> dict:
    turns = [load_turn(path) for path in sorted(folder.glob("*.json"))]
    rows, skipped = [], 0
    for turn in turns:
        if not writable(turn):
            skipped += 1
            continue
        row = await measure_turn(turn, only_check, budget)
        rows.append(row)
        print(json.dumps({key: row[key] for key in PRINTED_FIELDS}, ensure_ascii=False), flush=True)
        if out:
            out.write_text(json.dumps(rows, ensure_ascii=False, indent=1), encoding="utf-8")
    return {**summarize(rows), "bo_qua": skipped}


def self_check() -> None:
    from app.answer.pack_context import ContextPackage
    package = ContextPackage("q", "q", "2026-12-27", ["q"], "khac", [{}], "<doan so=\"1\">x</doan>", {"1": [1, 0, 1]},
                             [], [])
    assert writable({"package": package})
    assert not writable({"package": None}), "câu mẫu không có gói"
    assert not writable({"package": ContextPackage("q", "q", "2026-12-27", ["q"], None, [{}], "", {}, [], [])}), \
        "câu định nghĩa: ngữ cảnh rỗng"
    print("PASS")


def main() -> None:
    parser = argparse.ArgumentParser(description="Đo tầng viết + tầng kiểm trên gói ngữ cảnh đã lưu")
    parser.add_argument("folder", nargs="?", type=Path)
    parser.add_argument("--chi-kiem", action="store_true", help="chỉ chạy tầng kiểm trên bản nháp đã lưu")
    parser.add_argument("--ngan-sach", type=int, help="đóng gói lại với số ký tự ngữ cảnh này")
    parser.add_argument("--out", type=Path, help="ghi chi tiết từng câu ra file JSON")
    parser.add_argument("--check", action="store_true", help="chạy bài tự kiểm")
    args = parser.parse_args()
    if args.check:
        self_check()
        return
    if not args.folder:
        parser.error("cần thư mục do measure_answers --luu-goi ghi")
    loop_factory = asyncio.SelectorEventLoop if sys.platform == "win32" else None  # psycopg async (code-standards.md)
    total = asyncio.run(measure(args.folder, args.chi_kiem, args.ngan_sach, args.out), loop_factory=loop_factory)
    print(json.dumps(total, ensure_ascii=False))


if __name__ == "__main__":
    sys.stdout.reconfigure(encoding="utf-8")
    main()
