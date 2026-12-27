"""Đo bước định tuyến (docs/danh-gia.md, guardrail h): mỗi tin nhắn của route_eval_questions.json đi qua
understand_question (model thật, không tìm, không viết, không ghi database) → loại có đúng không, câu tìm kiếm viết lại
có đủ chữ cần có không, mất bao lâu.

    python -m app.answer.measure_routes
"""

import asyncio
import json
import sys
import time
from collections import Counter
from pathlib import Path

from app.answer.frame_question import PreviousTurn, understand_question
from app.answer.read_legal_expressions import remove_diacritics

DEFAULT_FILE = Path(__file__).with_name("route_eval_questions.json")


async def measure(path: Path) -> dict:
    items = json.loads(path.read_text(encoding="utf-8"))["cau_hoi"]
    right_kind = right_words = failed = 0
    seconds, models = [], Counter()
    for item in items:
        started = time.perf_counter()
        previous = PreviousTurn(item["cau_truoc"]) if item.get("cau_truoc") else None
        result = await understand_question(item["hoi"], previous)
        seconds.append(time.perf_counter() - started)
        kind_ok = result.kind == item["loai"]
        rewritten = remove_diacritics(result.search_parts[0]).lower()
        words_ok = all(word in rewritten for word in item.get("can_co", []))
        right_kind += kind_ok
        right_words += kind_ok and words_ok
        failed += result.label_source == "loi_dinh_tuyen"  # mọi nơi gọi model đều lỗi (call_model)
        model = next(iter(result.model_calls), {}).get("model", "quy_tac")
        models[model] += 1
        mark = "đạt" if kind_ok and words_ok else "SAI"
        print(f"{mark:<4} {seconds[-1]:5.1f}s  {item['hoi'][:50]:<50} → {result.kind:<14} "
              f"{result.search_parts[0][:90]}  [{model}]", flush=True)
    return {"so_cau": len(items), "dung_loai": right_kind, "dung_loai_va_chu": right_words,
            "loi_goi_model": failed, "model": dict(models),
            "giay_trung_binh": round(sum(seconds) / len(seconds), 1), "giay_cham_nhat": round(max(seconds), 1)}


if __name__ == "__main__":
    sys.stdout.reconfigure(encoding="utf-8")
    loop_factory = asyncio.SelectorEventLoop if sys.platform == "win32" else None
    print(json.dumps(asyncio.run(measure(DEFAULT_FILE), loop_factory=loop_factory), ensure_ascii=False))
