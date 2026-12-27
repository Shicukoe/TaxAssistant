"""Kiểm ủng hộ: khối luật được dẫn có thật sự nói điều câu trả lời nói không (docs/thanh-phan/luong-tra-loi.md, Kiểm
ủng hộ). Guardrail của check_answer so chữ, so số; lỗi "trích đúng chữ nhưng luật không nói vậy" chỉ đọc hiểu mới thấy.

Model kiểm khác model viết (config.SUPPORT_CHECK_MODEL). Chạy nền sau khi người hỏi đã nhận câu trả lời; **chỉ ghi lại**
(model_calls, bước check_support) — không đổi câu trả lời, không hiện cho người hỏi. Lỗi → một dòng log.

    python -m app.answer.check_support --xem          các câu bị nghi trong những câu trả lời đã lưu
    python -m app.answer.check_support <thư mục>      đo trên các câu measure_answers --luu-goi đã lưu
Bài tự kiểm: python -m app.answer.check_support --check
"""

import asyncio
import json
import logging
import re
import sys
from collections import Counter
from pathlib import Path

import psycopg

from app import config
from app.answer.call_model import ProviderError, ask_judge_for_json
from app.answer.check_answer import SOURCE_MARK
from app.answer.present_answer import SHOWN_STATES

log = logging.getLogger(__name__)

STEP = "check_support"
MAX_SENTENCES = 8
VERDICTS = ("co", "mot_phan", "khong")
SENTENCE_BREAK = re.compile(r"(?<=[.!?])\s+|\n+")
PROMPT = (
    "Với mỗi câu trong câu trả lời về thuế, đọc các đoạn luật câu đó dẫn và cho biết các đoạn ấy có nói điều câu đó nói "
    "không. Chỉ dựa vào đoạn được đưa, không dùng hiểu biết riêng.\n"
    "- ung_ho: co = mọi ý của câu (đối tượng, điều kiện, con số, kết luận) đều có trong đoạn, kể cả khi diễn đạt khác; "
    "mot_phan = có ý không thấy trong đoạn; khong = đoạn không nói tới, hoặc nói ngược lại.\n"
    "- ly_do: nếu không phải co, một câu ngắn nêu ý nào không thấy; nếu co thì chuỗi rỗng.\n"
    "Trả lần lượt đúng thứ tự các câu, mỗi câu một phần tử."
)


def cited_sentences(conclusion: str, citations: list[dict]) -> list[dict]:
    """Các câu có dấu [n] kèm chữ luật chúng dẫn: [{"cau", "doan": [chữ]}]. Dấu trỏ theo thứ tự căn cứ hiện ra; căn cứ
    không trích được (OCR, cách ly) không có chữ để so nên bỏ."""
    shown = [c for c in citations if c["trang_thai"] in SHOWN_STATES]
    sentences = []
    for sentence in SENTENCE_BREAK.split(conclusion):
        numbers = [int(n) for mark in SOURCE_MARK.findall(sentence) for n in re.findall(r"\d+", mark)]
        cited = [shown[n - 1] for n in dict.fromkeys(numbers) if 1 <= n <= len(shown)]
        passages = ["\n".join([*(c.get("cau_dan") or []), c["trich_dan"]]) for c in cited if c["trang_thai"] == "dat"]
        text = " ".join(SOURCE_MARK.sub("", sentence).split())
        if passages and text:
            sentences.append({"cau": text, "doan": passages})
    return sentences[:MAX_SENTENCES]


def support_schema(count: int) -> dict:
    verdict = {"type": "object",
               "properties": {"ung_ho": {"enum": list(VERDICTS)}, "ly_do": {"type": "string", "maxLength": 200}},
               "required": ["ung_ho", "ly_do"], "additionalProperties": False}
    return {"type": "object", "properties": {"cac_cau": {"type": "array", "minItems": count, "maxItems": count,
                                                         "items": verdict}},
            "required": ["cac_cau"], "additionalProperties": False}


def support_message(question: str, sentences: list[dict]) -> str:
    blocks = [f"Câu {number}: {item['cau']}\nĐoạn luật câu {number} dẫn:\n" + "\n---\n".join(item["doan"])
              for number, item in enumerate(sentences, start=1)]
    return f"Câu hỏi: {question}\n\n" + "\n\n".join(blocks)


async def judge_support(question: str, conclusion: str, citations: list[dict]) -> tuple[list[dict], dict | None]:
    """([{cau, ung_ho, ly_do}], lời gọi model). Không câu nào dẫn được chữ luật → ([], None), không gọi model."""
    sentences = cited_sentences(conclusion, citations)
    if not sentences:
        return [], None
    result, usage = await ask_judge_for_json(
        config.SUPPORT_CHECK_MODEL,
        [{"role": "system", "content": PROMPT}, {"role": "user", "content": support_message(question, sentences)}],
        support_schema(len(sentences)), max_tokens=150 * len(sentences) + 200, step=STEP)
    return [{"cau": item["cau"], **verdict} for item, verdict in zip(sentences, result["cac_cau"])], usage


async def record_support(answered: object) -> None:
    """Sau khi đã hiện một câu trả lời (answer_question.AnsweredQuestion đã lưu): kiểm và ghi lại. Không bao giờ báo lỗi
    ra ngoài — việc phụ. Câu mẫu, câu định nghĩa (chữ luật nguyên văn) không cần kiểm."""
    if not config.SUPPORT_CHECK_MODEL or not answered.checked.has_cause or not answered.model_calls():
        return
    if not (answered.draft and answered.draft.model_calls):
        return
    try:
        verdicts, usage = await judge_support(answered.frame.question, answered.checked.draft["ket_luan"],
                                              answered.checked.citations)
        if usage is None:
            return
        async with await psycopg.AsyncConnection.connect(config.DATABASE_CONNECTION) as conn:
            await conn.execute(
                "insert into usage_log (question_id, model, input_tokens, output_tokens, duration_ms) "
                "values (%s, %s, %s, %s, %s)",
                (answered.question_id, usage["model"], usage["input_tokens"], usage["output_tokens"], usage["duration_ms"]))
            await conn.execute(
                "insert into model_calls (question_id, step, model, request, output) values (%s, %s, %s, %s, %s)",
                (answered.question_id, STEP, usage["model"], json.dumps(usage["request"], ensure_ascii=False),
                 json.dumps(verdicts, ensure_ascii=False)))
        log.info("kiem_ung_ho cau_hoi=%s %s", answered.question_id, dict(Counter(v["ung_ho"] for v in verdicts)))
    except ProviderError as error:
        log.warning("kiem_ung_ho cau_hoi=%s khong_goi_duoc=%s", answered.question_id, error.reason)
    except psycopg.Error as error:
        log.warning("kiem_ung_ho cau_hoi=%s khong_ghi_duoc=%s", answered.question_id, type(error).__name__)


async def show_suspects() -> None:
    async with await psycopg.AsyncConnection.connect(config.DATABASE_CONNECTION) as conn:
        rows = await (await conn.execute(
            "select q.id, q.text, m.output from model_calls m join questions q on q.id = m.question_id "
            "where m.step = %s order by m.id desc limit 200", (STEP,))).fetchall()
    counts = Counter()
    for question_id, question, output in rows:
        verdicts = json.loads(output)
        counts.update(v["ung_ho"] for v in verdicts)
        for verdict in (v for v in verdicts if v["ung_ho"] != "co"):
            print(f"#{question_id} {question[:80]}\n   {verdict['ung_ho']}: {verdict['cau']}\n   {verdict['ly_do']}")
    print(f"{len(rows)} câu trả lời đã kiểm · từng câu: {dict(counts)}")


async def measure(folder: Path) -> dict:
    """Trên câu đã lưu của bộ đo: kiểm lại trích dẫn bản nháp (không gọi model viết) rồi kiểm ủng hộ."""
    from app.answer.check_answer import check_citations
    from app.answer.measure_answers import load_turn
    counts, failed, tokens = Counter(), 0, Counter()
    for turn in (load_turn(path) for path in sorted(folder.glob("*.json"))):
        if not (turn["package"] and turn["package"].context):
            continue
        checked = await check_citations(turn["draft"], turn["package"])
        if not checked.has_cause:
            continue
        try:
            verdicts, usage = await judge_support(turn["package"].question, checked.draft["ket_luan"], checked.citations)
        except ProviderError as error:
            failed += 1
            print(f"LỖI {error.reason}: {turn['item']['hoi'][:70]}", flush=True)
            continue
        counts.update(v["ung_ho"] for v in verdicts)
        if usage:
            tokens.update(vao=usage["input_tokens"], ra=usage["output_tokens"], ms=usage["duration_ms"], lan=1)
        for verdict in (v for v in verdicts if v["ung_ho"] != "co"):
            print(f"{verdict['ung_ho']:<9} {turn['item']['hoi'][:60]}\n    {verdict['cau']}\n    → {verdict['ly_do']}", flush=True)
    return {"tung_cau": dict(counts), "loi": failed, "token": dict(tokens)}


def self_check() -> None:
    citations = [{"trang_thai": "bo_khong_khop"},
                 {"trang_thai": "dat", "trich_dan": "a) Chậm 61 đến 90 ngày;", "cau_dan": ["4. Phạt từ 8 đến 15 triệu:"]},
                 {"trang_thai": "bo_chu_ocr"}]
    text = "Bị phạt từ 8 đến 15 triệu đồng.\n\nMức này cho chậm 61 đến 90 ngày [1]. Xem thêm bản scan [2]. Khác [7]."
    sentences = cited_sentences(text, citations)
    assert sentences == [{"cau": "Mức này cho chậm 61 đến 90 ngày .",
                          "doan": ["4. Phạt từ 8 đến 15 triệu:\na) Chậm 61 đến 90 ngày;"]}], sentences
    schema = support_schema(2)["properties"]["cac_cau"]
    assert schema["minItems"] == schema["maxItems"] == 2 and "Câu 1:" in support_message("q", sentences)
    print("PASS")


if __name__ == "__main__":
    sys.stdout.reconfigure(encoding="utf-8")
    loop = asyncio.SelectorEventLoop if sys.platform == "win32" else None  # psycopg async (docs/code-standards.md)
    if "--check" in sys.argv:
        self_check()
    elif "--xem" in sys.argv:
        asyncio.run(show_suspects(), loop_factory=loop)
    elif len(sys.argv) > 1:
        print(json.dumps(asyncio.run(measure(Path(sys.argv[1])), loop_factory=loop), ensure_ascii=False))
    else:
        print(__doc__)
