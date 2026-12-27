"""Tầng viết: model viết câu trả lời theo JSON schema, chỉ từ gói ngữ cảnh (docs/thanh-phan/luong-tra-loi.md, Viết).
Hợp đồng: ContextPackage (pack_context) → Draft. Prompt của tầng viết chỉ nằm ở đây.

Model **chỉ ghi mã khối** làm căn cứ — code chèn nguyên văn của khối (check_answer). Model chép lại chữ luật thì hay
chép kèm dòng nguồn, nối khoản bằng "…", sai số chú thích → trích dẫn bị bỏ; ghi mã thì không có lỗi đó.

Không có Điều nào → không gọi model, trả "không có căn cứ" (guardrail d, docs/danh-gia.md). Câu trả lời chạy ra từng
chữ: đọc dần chuỗi JSON model đang viết và đưa ra hàm gọi lại `on_text` — giao diện ghi rõ "chưa kiểm căn cứ" cho tới
khi kiểm xong.

Chạy bài tự kiểm: python -m app.answer.write_answer --check
"""

import re
from collections.abc import Callable
from dataclasses import dataclass

from app import config
from app.answer.answer_policies import BY_INTENT
from app.answer.call_model import stream_model_json
from app.answer.pack_context import ContextPackage, facts_block

MAX_SOURCES = 6
# can_cu viết trước tra_loi: mỗi token ở đây là thời gian người hỏi chưa thấy kết luận → `y` chỉ là một cụm ngắn. Bỏ
# hẳn `y` (chỉ ghi mã) làm model chọn khối kém đi (đo 29/11/2026: dẫn đúng văn bản 17/22)
SOURCE_NOTE_CHARS = 60
ANSWER_CHARS = 300  # tra_loi: một câu
EXPLANATION_CHARS = 350  # 1–2 câu (văn phong tra nhanh)
PART_CHARS = 600  # mỗi ý của câu nhiều ý
SENTENCE_END = re.compile(r"[.!?](?=\s|$)")
# Câu trả lời mẫu trong prompt — ngữ cảnh không có câu trả lời thì model nhỏ chép nguyên câu này (check_answer, b7)
STYLE_EXAMPLE_ANSWER = "Bị phạt từ 8 đến 15 triệu đồng."
SYSTEM_PROMPT = (
    "Bạn là trợ lý tra cứu pháp luật thuế Việt Nam cho một kế toán đang cần tra nhanh trong lúc làm việc. Chỉ dùng các "
    "khối luật bên dưới; không dùng hiểu biết riêng. Mỗi đoạn <doan> là một Điều luật: thuộc tính van_ban, dieu cho "
    "biết văn bản và Điều (ghi_chu, hieu_luc nếu có); các khối <khoan ma=\"…\"> là chữ của luật.\n"
    "Viết theo thứ tự:\n"
    "- can_cu: các khối dùng để trả lời, mỗi khối ghi ma = đúng mã trong ma=\"…\" và y = vài từ nói khối đó quy định "
    "gì (như \"chậm 61–90 ngày: phạt 8–15 triệu\"). Chỉ chọn khối áp dụng đúng đối tượng và đúng trường hợp của câu "
    "hỏi. Khối đầu tiên là khối trả lời trực tiếp.\n"
    "- tra_loi: MỘT câu trả lời thẳng câu hỏi. {intent_hint}\n"
    "- giai_thich: 1–2 câu ngắn nói vì sao. Câu nào có con số, thời hạn hay quy định thì ghi [n] ở cuối câu, n là "
    "thứ tự của khối trong can_cu (bắt đầu từ 1). Nhiều trường hợp thì viết nếu–thì, trường hợp khớp câu hỏi trước.\n"
    "- co_can_cu = true khi có khối trả lời được câu hỏi.\n"
    "Quy tắc:\n"
    "- tra_loi và giai_thich viết bằng lời của bạn, như kế toán trả lời đồng nghiệp: câu ngắn, tự nhiên. Không chép "
    "nguyên câu luật; không chép van_ban, dieu hay mã khối vào câu — nguồn đã có trong can_cu, trong câu chỉ dùng dấu "
    "[n]. Không mở đầu bằng \"Theo\" hay \"Căn cứ\". Viết số dễ đọc: \"8 đến 15 triệu đồng\", \"thứ Hai, 02/11/2026\".\n"
    f"- Ví dụ cách viết (không phải dữ kiện, không dùng con số của ví dụ): hỏi \"Nộp tờ khai chậm 75 ngày phạt bao "
    f"nhiêu?\" → tra_loi \"{STYLE_EXAMPLE_ANSWER}\", giai_thich \"Mức này áp dụng khi nộp chậm từ 61 đến 90 ngày [1].\"\n"
    "- Có <du_kien> thì dùng nguyên dữ kiện đó, không tự so khoảng, không tự tính lại ngày.\n"
    "- Đoạn ghi ĐÃ HẾT HIỆU LỰC: chỉ dùng khi không có đoạn nào khác, và nói rõ văn bản đó đã hết hiệu lực.\n"
    "- Khối chỉ dẫn sang văn bản không có trong các đoạn: nói rõ cần xem văn bản đó.\n"
    "- Không có căn cứ trong các khối thì co_can_cu = false, can_cu rỗng, tra_loi nói chưa tìm thấy căn cứ.\n"
    "- Câu hỏi về vi phạm, xử phạt: trình bày nếu–thì, không kết luận ai đã vi phạm.\n"
    "- Câu hỏi gồm nhiều ý: tung_y trả lời lần lượt từng ý đã liệt kê, mỗi ý một hai câu có dấu [n]. Dữ kiện câu hỏi "
    "chưa nêu thì chia trường hợp nếu–thì và nói rõ cần thêm dữ kiện gì."
)


def answer_schema(codes: list[str], part_count: int) -> dict:
    """Căn cứ trước, cờ sau cùng — thứ tự khoá là thứ tự grammar của llama.cpp ép model viết: model chọn khối rồi mới
    trả lời. `ma` là enum các mã đã đưa: model không ghi được mã không có. `y` là cụm ngắn model ghi khối nói gì — không
    hiện cho người đọc, giúp model chọn đúng khối trước khi trả lời. Câu nhiều ý: đúng một câu trả lời cho mỗi ý — chỉ dặn bằng lời thì model nhỏ
    thường gộp thành một câu chung chung."""
    sources = {"type": "array", "maxItems": MAX_SOURCES, "items": {
        "type": "object",
        "properties": {"ma": {"enum": codes} if codes else {"type": "string"},
                       "y": {"type": "string", "maxLength": SOURCE_NOTE_CHARS}},
        "required": ["ma", "y"], "additionalProperties": False}}
    flag = {"type": "boolean"}
    if part_count > 1:
        each_part = {"type": "array", "minItems": part_count, "maxItems": part_count,
                     "items": {"type": "object", "properties": {"tra_loi": {"type": "string", "maxLength": PART_CHARS}},
                               "required": ["tra_loi"], "additionalProperties": False}}
        properties = {"can_cu": sources, "tung_y": each_part, "co_can_cu": flag}
    else:
        properties = {"can_cu": sources, "tra_loi": {"type": "string", "maxLength": ANSWER_CHARS},
                      "giai_thich": {"type": "string", "maxLength": EXPLANATION_CHARS}, "co_can_cu": flag}
    return {"type": "object", "properties": properties, "required": list(properties), "additionalProperties": False}


@dataclass
class Draft:
    content: dict  # JSON model trả (can_cu, tra_loi + giai_thich hoặc tung_y, co_can_cu) + ket_luan code ghép
    model_calls: list[dict]  # usage + request + chữ trả của lời gọi viết (rỗng: không gọi model)


def user_message(package: ContextPackage) -> str:
    """Lượt người dùng gửi model: mốc, các khối luật, dữ kiện code tính, câu hỏi, cách hiểu, các ý."""
    message = f"Mốc thời gian: {package.as_of_date}\n\nCác đoạn văn bản luật:\n{package.context}"
    if block := facts_block(package.range_facts, package.calendar_notes):
        message += f"\n\n{block}"
    message += f"\n\nCâu hỏi: {package.question}"
    if package.understood != package.question:
        message += f"\nHiểu là: {package.understood}"
    if len(package.parts) > 1:
        message += "\n\nCác ý cần trả lời, theo đúng thứ tự trong tung_y:\n" + "\n".join(
            f"{number}. {part}" for number, part in enumerate(package.parts, start=1))
    return message


async def write_answer(package: ContextPackage, on_text: Callable[[str], None] = lambda _: None) -> Draft:
    """Bản nháp của model. `on_text(câu trả lời đang viết)` mỗi khi phần chữ hiện cho người đọc dài thêm."""
    if not package.articles:
        content = {"co_can_cu": False, "can_cu": [], "tra_loi": "Không tìm thấy Điều luật nào phù hợp trong dữ liệu.",
                   "giai_thich": "", "ket_luan": "Không tìm thấy Điều luật nào phù hợp trong dữ liệu."}
        return Draft(content, [])
    parts = package.parts
    shown = ""

    def show_progress(raw: str) -> None:
        nonlocal shown
        text = live_conclusion(raw, parts)
        if text != shown:
            shown = text
            on_text(text)

    system = SYSTEM_PROMPT.replace("{intent_hint}", BY_INTENT[package.intent].first_sentence_hint)
    content, usage = await stream_model_json(
        [{"role": "system", "content": system}, {"role": "user", "content": user_message(package)}],
        # câu nhiều ý trả lời dài hơn; giới hạn vẫn chặn lặp vô tận
        answer_schema(list(package.unit_table), len(parts)), purpose="answer",
        max_tokens=config.LLM_ANSWER_MAX_TOKENS * (2 if len(parts) > 1 else 1), step="write_answer",
        on_text=show_progress,
    )
    content = drop_cut_sentences(content)
    content["ket_luan"] = conclusion_text(content, parts)  # các bước kiểm, bản lưu và giao diện đọc ket_luan
    return Draft(content, [{**usage, "step": "write_answer"}])


def drop_cut_sentence(text: str, limit: int) -> str:
    """Chuỗi chạm maxLength của schema bị grammar cắt giữa câu → bỏ câu dở, giữ tới dấu kết câu cuối. Không có câu
    trọn nào thì giữ nguyên (cắt hết còn tệ hơn một câu dở)."""
    if len(text) < limit - 1:
        return text
    ends = [match.end() for match in SENTENCE_END.finditer(text)]
    kept = text[:ends[-1]] if ends and ends[-1] < len(text) else text
    return re.sub(r"\s+\d{1,2}\.$", "", kept)  # số thứ tự ý đứng trơ ở cuối ("… [3]. 4.") cũng là phần dở


def drop_cut_sentences(draft: dict) -> dict:
    updated = dict(draft)
    for key, limit in (("tra_loi", ANSWER_CHARS), ("giai_thich", EXPLANATION_CHARS)):
        if updated.get(key):
            updated[key] = drop_cut_sentence(updated[key], limit)
    if updated.get("tung_y"):
        updated["tung_y"] = [{**part, "tra_loi": drop_cut_sentence(part["tra_loi"], PART_CHARS)}
                             for part in updated["tung_y"]]
    return updated


def conclusion_text(draft: dict, parts: list[str]) -> str:
    """Câu trả lời đầy đủ: câu đầu + giải thích; câu nhiều ý: "1. <ý>: <trả lời>"."""
    if "tung_y" in draft:
        return join_parts(parts, [item["tra_loi"] for item in draft["tung_y"]])
    return "\n\n".join(part.strip() for part in (draft.get("tra_loi", ""), draft.get("giai_thich", "")) if part.strip())


def join_parts(parts: list[str], answers: list[str]) -> str:
    """Câu nhiều ý: "1. <ý>: <trả lời>" — cùng một cách ghép cho bản đang viết và bản cuối."""
    return "\n\n".join(f"{number}. {part}: {answer}" for number, (part, answer) in enumerate(zip(parts, answers), 1))


def partial_json_strings(raw: str, key: str) -> list[str]:
    """Giá trị (có thể còn dở) của mọi chuỗi "key": "…" trong JSON đang viết. Dừng ở dấu " đóng hoặc ở cuối chữ;
    bỏ escape còn dở ở cuối. \\u của nửa cặp surrogate bị bỏ — không mã hoá được ra UTF-8."""
    values = []
    for match in re.finditer(rf'"{key}"\s*:\s*"', raw):
        position, chars = match.end(), []
        while position < len(raw) and raw[position] != '"':
            char = raw[position]
            if char != "\\":
                chars.append(char)
                position += 1
                continue
            if position + 1 >= len(raw):
                break
            escaped = raw[position + 1]
            if escaped == "u":
                if position + 6 > len(raw):
                    break
                code = int(raw[position + 2:position + 6], 16)
                if not 0xD800 <= code <= 0xDFFF:
                    chars.append(chr(code))
                position += 6
                continue
            chars.append({"n": "\n", "t": "\t", "r": "\r", "b": "\b", "f": "\f"}.get(escaped, escaped))
            position += 2
        values.append("".join(chars))
    return values


def live_conclusion(raw: str, parts: list[str]) -> str:
    """Câu trả lời đang viết từ JSON dở: tra_loi + giai_thich, hoặc các tra_loi của câu nhiều ý."""
    if len(parts) > 1:
        answers = partial_json_strings(raw, "tra_loi")
        return join_parts(parts, answers) if answers else ""
    pieces = [next(iter(partial_json_strings(raw, key)), "") for key in ("tra_loi", "giai_thich")]
    return "\n\n".join(piece for piece in pieces if piece)


def self_check() -> None:
    raw = '{"can_cu": [{"ma": "2.4.a", "y": "x"}], "tra_loi":"Phạt từ 8 \\"đồng\\"\\nđến 15'
    assert live_conclusion(raw, []) == 'Phạt từ 8 "đồng"\nđến 15', live_conclusion(raw, [])
    assert live_conclusion(raw + "\\", []) == 'Phạt từ 8 "đồng"\nđến 15', "escape dở ở cuối bị bỏ"
    assert live_conclusion(raw + '", "giai_thich": "Vì [1]', []).endswith("15\n\nVì [1]")
    assert live_conclusion('{"can_cu": [{"ma": "1", "y": "Thu\\u1ebf', []) == "", "chữ trong y không hiện"
    raw = '{"can_cu": [], "tung_y": [{"tra_loi": "Được trừ."}, {"tra_loi": "Phạt 2'
    assert live_conclusion(raw, ["Chi phí", "Xử phạt"]) == "1. Chi phí: Được trừ.\n\n2. Xử phạt: Phạt 2"
    assert join_parts(["A"], ["x"]) == "1. A: x"
    cut = "Câu một [1]. " + "x" * (EXPLANATION_CHARS - 30) + " Ngày 31/10/2026 là ngày cuối cùng"
    assert drop_cut_sentence(cut[:EXPLANATION_CHARS], EXPLANATION_CHARS) == "Câu một [1].", "chạm giới hạn: bỏ câu dở"
    assert drop_cut_sentence("Ngắn, chưa có dấu chấm", EXPLANATION_CHARS) == "Ngắn, chưa có dấu chấm", "chưa chạm giới hạn"
    enumerated = ("Hạn là 30 ngày [2]. " + "y" * (EXPLANATION_CHARS - 40) + " [3]. 4. Ngày 31/10")[:EXPLANATION_CHARS]
    assert drop_cut_sentence(enumerated, EXPLANATION_CHARS).endswith("y [3]."), "bỏ cả số thứ tự trơ ở cuối"
    assert drop_cut_sentences({"tra_loi": "Có.", "giai_thich": cut[:EXPLANATION_CHARS]})["giai_thich"] == "Câu một [1]."
    schema = answer_schema(["1", "1.2"], 1)
    assert list(schema["properties"]) == ["can_cu", "tra_loi", "giai_thich", "co_can_cu"], "căn cứ trước, cờ sau cùng"
    assert schema["properties"]["can_cu"]["items"]["properties"]["ma"] == {"enum": ["1", "1.2"]}, "mã bị grammar ép"
    assert list(answer_schema(["1"], 2)["properties"]) == ["can_cu", "tung_y", "co_can_cu"]
    assert conclusion_text({"tra_loi": "Phạt 8 đến 15 triệu.", "giai_thich": "Chậm 61–90 ngày [1]."}, []) == \
        "Phạt 8 đến 15 triệu.\n\nChậm 61–90 ngày [1]."
    package = ContextPackage("Chậm 75 ngày phạt bao nhiêu?", "Nộp hồ sơ khai thuế chậm 75 ngày bị phạt bao nhiêu?",
                             "2026-12-27", ["Nộp hồ sơ khai thuế chậm 75 ngày bị phạt bao nhiêu?"], "muc_phat", [{}],
                             "<doan so=\"1\">…</doan>", {"1": [1, 0, 9]}, [{"chu": "75 ngày thuộc khối 1.4.a"}], [])
    message = user_message(package)
    assert message.startswith("Mốc thời gian: 2026-12-27") and "<du_kien>" in message, message
    assert message.index("Câu hỏi: Chậm 75") < message.index("Hiểu là: Nộp hồ sơ"), "câu gốc trước, cách hiểu sau"
    assert "Các ý cần trả lời" not in message, "một ý: không liệt kê ý"
    print("PASS")


if __name__ == "__main__":
    self_check()
