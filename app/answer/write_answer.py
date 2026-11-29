"""Model viết câu trả lời theo JSON schema, chỉ từ các Điều được đưa vào (docs/thanh-phan/luong-tra-loi.md).

Mỗi Điều được chia thành khối có mã (load_articles.split_into_units): phần đầu 'N', khoản 'N.k', điểm 'N.k.d'. Model
**chỉ ghi mã khối** làm căn cứ — grammar của llama.cpp ép mã thuộc đúng danh sách đã đưa — code chèn nguyên văn của khối
(check_answer). Model nhỏ chép lại chữ luật thì hay chép kèm dòng nguồn, nối khoản bằng "…", sai số chú thích → trích
dẫn bị bỏ; ghi mã thì không có lỗi đó.

Dữ kiện code tính (compute_facts) đi trong khối <du_kien>: con số trong câu hỏi thuộc khoảng của khối nào; lịch ngày
nghỉ của thời hạn. Khối có khoảng cùng đơn vị mà không chứa con số bị rút khỏi ngữ cảnh.

Không tìm được Điều nào → không gọi model, trả "không có căn cứ" (guardrail d, docs/danh-gia.md). Câu trả lời chạy ra
từng chữ: đọc dần chuỗi JSON model đang viết và đẩy ra bằng get_stream_writer của LangGraph — giao diện ghi rõ "chưa
kiểm căn cứ" cho tới khi kiểm xong.

Chạy bài tự kiểm: python -m app.answer.write_answer --check
"""

import re

from langgraph.config import get_stream_writer

from app import config
from app.answer.answer_policies import BY_INTENT, detect_intent
from app.answer.call_local_model import stream_local_model_json
from app.answer.compute_facts import match_ranges
from app.answer.load_articles import (
    Unit, clean_text, expiry_note, load_chunk_texts, load_provision_spans, provision_label, split_into_units,
)
from app.answer.read_legal_expressions import ARTICLE_HEADING, CLAUSE_LABEL, remove_diacritics

MAX_CHARS_PER_ARTICLE = 6000
MAX_REFERENCED_CHARS = 3000  # Điều được dẫn chiếu: chỉ để model thấy nửa còn lại của quy định
# Tổng chữ luật đưa model — trần cứng, tính cả phần đầu Điều. Trên CPU, thời gian chủ yếu là đọc ngữ cảnh (máy chủ HP:
# ~53 token/giây, ~3,3 ký tự/token) → Điều dài chỉ đưa phần đầu và các khối khớp câu hỏi nhất (select_units); ngân sách
# chia kiểu rót nước (share_budget). Câu nhiều ý cần nhiều mảng luật hơn.
CONTEXT_CHAR_BUDGET = 6500
MULTI_PART_CONTEXT_CHAR_BUDGET = 11000
MAX_UNIT_CHARS = 2500  # một khối dài hơn (Điều không chia khoản) chỉ đưa phần đầu
MIN_UNIT_CHARS = 80  # phần còn lại của ngân sách ngắn hơn thì bỏ khối, không đưa một mẩu vô nghĩa
WORD = re.compile(r"[a-z0-9]+")
RANGE_MATCH_BONUS = 10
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


def query_words(query: str) -> set[str]:
    return {word for word in WORD.findall(remove_diacritics(query)) if len(word) > 1}


def select_units(units: list[Unit], texts: dict[str, str], query: str, limit: int, keep: set[str]) -> list[Unit]:
    """Khối đưa model cho một Điều: cả Điều nếu vừa; không thì phần đầu + khối khớp `keep` (dữ kiện khoảng) + khối có
    nhiều từ chung với câu hỏi nhất, giữ thứ tự gốc. Điểm được chọn kéo theo câu dẫn của khoản chứa nó."""
    if sum(len(texts[u.code]) for u in units) <= limit:
        return units
    words = query_words(query)
    score = {u.code: len(words & set(WORD.findall(remove_diacritics(texts[u.code]))))
             + (RANGE_MATCH_BONUS if u.code in keep else 0) for u in units}
    by_code = {u.code: u for u in units}
    picked, used = set(), 0
    for unit in sorted(units, key=lambda u: (u.level != "dau", -score[u.code], u.start)):
        group = [unit] + ([by_code[f"{unit.code.split('.')[0]}.{unit.clause}"]]
                          if unit.level == "diem" and f"{unit.code.split('.')[0]}.{unit.clause}" in by_code else [])
        size = sum(len(texts[u.code]) for u in group if u.code not in picked)
        if used + size > limit and picked and unit.code not in keep:
            continue
        picked |= {u.code for u in group}
        used += size
    return [u for u in units if u.code in picked]


def share_budget(wants: list[int], budget: int) -> list[int]:
    """Chia `budget` ký tự cho các Điều kiểu rót nước: Điều cần ít lấy đủ, phần dư dồn đều cho các Điều còn lại.
    Chia đều cứng thì Điều ngắn bỏ phí phần của nó còn Điều dài bị cắt mất khối cần."""
    limits, left = [0] * len(wants), budget
    for position, index in enumerate(sorted(range(len(wants)), key=lambda i: wants[i])):
        limits[index] = min(wants[index], left // (len(wants) - position))
        left -= limits[index]
    return limits


def unit_for_model(unit: Unit, text: str) -> str:
    """Chữ của khối không kèm nhãn đầu ("4.", "a)", "Điều 13.") — mã đã nói vị trí; nhãn là thứ model hay chép vào câu
    trả lời. Chỉ đổi chữ đưa model; trích dẫn hiện ra cắt từ chữ gốc theo bảng mã."""
    label = ARTICLE_HEADING if unit.level == "dau" else CLAUSE_LABEL
    return label.sub("", text, count=1) or text


def build_context(articles: list[dict], texts: dict[int, str], spans: dict[int, list], query: str,
                  question: str, budget: int) -> tuple[str, dict[str, list[int]], list[dict]]:
    """Ngữ cảnh đưa model, bảng mã khối → [số đoạn, đầu, cuối] (check_answer chèn nguyên văn theo bảng này), dữ kiện
    khoảng (compute_facts.match_ranges)."""
    all_units, unit_texts = {}, {}
    for number, article in enumerate(articles, start=1):
        text = texts[article["chunk_id"]]
        units = split_into_units(number, text, spans.get(article["chunk_id"], []))
        if (reference := article.get("dan_chieu")) and reference["vi_tri"]:  # Điều được dẫn chiếu: chỉ khoản được nhắc
            start, end = reference["vi_tri"]
            units = [u for u in units if start <= u.start < end] or units
        all_units[number] = units
        for unit in units:
            unit_texts[unit.code] = clean_text(text[unit.start:unit.end])[:MAX_UNIT_CHARS]
    titles = {str(number): f"{provision_label(a['dieu_level'], a['dieu_so'])}. {a.get('dieu_ten') or ''}".strip(". ")
              for number, a in enumerate(articles, start=1)}
    facts, dropped = match_ranges(question, unit_texts, titles)
    matched = {fact["ma"] for fact in facts}
    kept_units = {number: [u for u in all_units[number] if u.code not in dropped] for number in all_units}
    wants = [min(MAX_REFERENCED_CHARS if article.get("dan_chieu") else MAX_CHARS_PER_ARTICLE,
                 sum(len(unit_texts[u.code]) for u in kept_units[number]))
             for number, article in enumerate(articles, start=1)]
    limits = share_budget(wants, budget)
    blocks, table = [], {}
    for number, article in enumerate(articles, start=1):
        limit = limits[number - 1]
        # Nguồn đi trong thuộc tính, không viết thành câu, không có dấu [n] — model nhỏ chép nguyên chữ ở gần chỗ nó viết
        attributes = {"so": number, "van_ban": f"{article['loai']} {article['so_hieu']}",
                      "dieu": provision_label(article["dieu_level"], article["dieu_so"])}
        if reference := article.get("dan_chieu"):
            attributes["dieu"] += f", khoản {reference['khoan']}" if reference["vi_tri"] else ""
            attributes["ghi_chu"] = (f"được dẫn chiếu từ đoạn {reference['tu_doan']}" if reference["tu_doan"]
                                     else "quy định chấm dứt khoản thu: văn bản về khoản thu đó không còn áp dụng")
        if article.get("het_hieu_luc"):
            attributes["hieu_luc"] = f"ĐÃ HẾT HIỆU LỰC: {expiry_note(article['het_hieu_luc'])}"
        kept = select_units(kept_units[number], unit_texts, query, limit, matched)
        lines = ["<doan " + " ".join(f'{key}="{str(value).replace(chr(34), chr(39))}"'
                                     for key, value in attributes.items()) + ">"]
        room = limit  # trần cứng: phần đầu Điều và khối khớp khoảng cũng tính vào ngân sách
        for unit in kept:
            text = unit_for_model(unit, unit_texts[unit.code])
            if room < MIN_UNIT_CHARS and lines[1:] and unit.code not in matched:
                continue
            text = text if unit.code in matched else text[:max(room, MIN_UNIT_CHARS)]
            room -= len(text)
            lines.append(f'<khoan ma="{unit.code}">{text}</khoan>')
            table[unit.code] = [number, unit.start, unit.end]
        blocks.append("\n".join(lines + ["</doan>"]))
    return "\n\n".join(blocks), table, facts


def facts_block(range_facts: list[dict], calendar_notes: list[dict]) -> str:
    lines = [fact["chu"] for fact in range_facts]
    if calendar_notes:  # compute_facts.add_deadline_rule: thời hạn rơi vào ngày nghỉ
        lines.append("Thời hạn trong luật rơi vào ngày nghỉ thì ngày cuối cùng là ngày làm việc liền kề sau, theo khối "
                     "quy định về ngày nghỉ ở trên. Câu hỏi nêu một ngày thì so ngày đó với thời hạn sau khi lùi:")
        lines += [note["ghi_chu"] for note in calendar_notes]
    if not lines:
        return ""
    return "<du_kien>\nDữ kiện code đã tính, đúng — dùng nguyên, không tự tính lại:\n" + "\n".join(
        f"- {line}" for line in lines) + "\n</du_kien>"


async def write_answer(state: dict) -> dict:
    """Node LangGraph."""
    articles = state.get("articles") or []
    # câu đã viết đủ chữ của bước định tuyến ("bn" → "bao nhiêu"; hỏi nối tiếp đã ghép ý câu trước)
    understood = state.get("search_text") or state["question"]
    intent = detect_intent(understood)
    if not articles:
        draft = {"co_can_cu": False, "can_cu": [], "tra_loi": "Không tìm thấy Điều luật nào phù hợp trong dữ liệu.",
                 "giai_thich": "", "ket_luan": "Không tìm thấy Điều luật nào phù hợp trong dữ liệu."}
        return {"draft": draft, "write_usage": [], "passage_units": {}, "range_facts": [], "answer_intent": intent}

    chunk_ids = [a["chunk_id"] for a in articles]
    texts, spans = await load_chunk_texts(chunk_ids), await load_provision_spans(chunk_ids)
    parts = state.get("search_parts") or []
    budget = MULTI_PART_CONTEXT_CHAR_BUDGET if len(parts) > 1 else CONTEXT_CHAR_BUDGET
    context, table, range_facts = build_context(articles, texts, spans, " ".join([state["question"], *parts]),
                                                state["question"], budget)
    question = f"Mốc thời gian: {state['as_of_date']}\n\nCác đoạn văn bản luật:\n{context}"
    if block := facts_block(range_facts, state.get("calendar_notes") or []):
        question += f"\n\n{block}"
    question += f"\n\nCâu hỏi: {state['question']}"
    if understood != state["question"]:
        question += f"\nHiểu là: {understood}"
    if len(parts) > 1:
        question += "\n\nCác ý cần trả lời, theo đúng thứ tự trong tung_y:\n" + "\n".join(
            f"{number}. {part}" for number, part in enumerate(parts, start=1))
    write = stream_writer()
    shown = ""

    def show_progress(raw: str) -> None:
        nonlocal shown
        text = live_conclusion(raw, parts)
        if text != shown:
            shown = text
            write({"dang_viet": text})

    system = SYSTEM_PROMPT.replace("{intent_hint}", BY_INTENT[intent].first_sentence_hint)
    draft, usage = await stream_local_model_json(
        [{"role": "system", "content": system}, {"role": "user", "content": question}],
        # câu nhiều ý trả lời dài hơn; giới hạn vẫn chặn lặp vô tận
        answer_schema(list(table), len(parts)), temperature=config.LLM_ANSWER_TEMPERATURE,
        max_tokens=config.LLM_ANSWER_MAX_TOKENS * (2 if len(parts) > 1 else 1), on_text=show_progress,
    )
    draft = drop_cut_sentences(draft)
    draft["ket_luan"] = conclusion_text(draft, parts)  # các bước kiểm, bản lưu và giao diện đọc ket_luan
    return {"draft": draft, "write_usage": [{**usage, "step": "write_answer"}], "passage_units": table,
            "range_facts": range_facts, "answer_intent": intent}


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


def stream_writer():
    """Gửi bản đang viết ra stream_mode="custom" của LangGraph; gọi node ngoài đồ thị (bài đo, script) → bỏ qua."""
    try:
        return get_stream_writer()
    except RuntimeError:
        return lambda _: None


def self_check() -> None:
    raw = '{"can_cu": [{"ma": "2.4.a", "y": "x"}], "tra_loi":"Phạt từ 8 \\"đồng\\"\\nđến 15'
    assert live_conclusion(raw, []) == 'Phạt từ 8 "đồng"\nđến 15', live_conclusion(raw, [])
    assert live_conclusion(raw + "\\", []) == 'Phạt từ 8 "đồng"\nđến 15', "escape dở ở cuối bị bỏ"
    assert live_conclusion(raw + '", "giai_thich": "Vì [1]', []).endswith("15\n\nVì [1]")
    assert live_conclusion('{"can_cu": [{"ma": "1", "y": "Thu\\u1ebf', []) == "", "chữ trong y không hiện"
    raw = '{"can_cu": [], "tung_y": [{"tra_loi": "Được trừ."}, {"tra_loi": "Phạt 2'
    assert live_conclusion(raw, ["Chi phí", "Xử phạt"]) == "1. Chi phí: Được trừ.\n\n2. Xử phạt: Phạt 2"
    assert join_parts(["A"], ["x"]) == "1. A: x"
    assert share_budget([500, 4000, 4000], 6500) == [500, 3000, 3000], "Điều ngắn lấy đủ, phần dư dồn cho Điều dài"
    assert share_budget([100, 200], 6500) == [100, 200] and share_budget([], 6500) == []
    assert sum(share_budget([3000, 3000, 3000], 6500)) <= 6500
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
    article = ("Điều 13. Xử phạt hành vi vi phạm về thời hạn nộp hồ sơ khai thuế\n"
               "1. Phạt cảnh cáo đối với hành vi nộp hồ sơ khai thuế quá thời hạn từ 01 ngày đến 05 ngày.\n"
               "3. Phạt tiền từ 5.000.000 đồng đến 8.000.000 đồng đối với hành vi nộp hồ sơ quá thời hạn từ 31 ngày "
               "đến 60 ngày.\n"
               "4. Phạt tiền từ 8.000.000 đồng đến 15.000.000 đồng đối với một trong các hành vi sau:\n"
               "a) Nộp hồ sơ khai thuế quá thời hạn từ 61 ngày đến 90 ngày;\n"
               "b) Nộp hồ sơ khai thuế quá thời hạn từ 91 ngày trở lên nhưng không phát sinh số thuế phải nộp;\n")
    starts = {key: article.index("\n" + key) + 1 for key in ("1. ", "3. ", "4. ", "a) ", "b) ")}  # nhãn đầu dòng
    spans = [("khoan", "1", starts["1. "], starts["3. "]), ("khoan", "3", starts["3. "], starts["4. "]),
             ("khoan", "4", starts["4. "], len(article)), ("diem", "a", starts["a) "], starts["b) "]),
             ("diem", "b", starts["b) "], len(article))]
    articles = [{"chunk_id": 7, "loai": "Văn bản hợp nhất", "so_hieu": "27/2026/VBHN-NĐ-BTC", "dieu_level": "dieu",
                 "dieu_so": "13", "dieu_ten": "Xử phạt"}]
    question = "Nộp hồ sơ khai thuế chậm 75 ngày thì bị phạt bao nhiêu?"
    context, table, facts = build_context(articles, {7: article}, {7: spans}, question, question, 10_000)
    assert [f["ma"] for f in facts] == ["1.4.a"], facts
    assert '<khoan ma="1.4.a">Nộp hồ sơ khai thuế quá thời hạn từ 61 ngày đến 90 ngày;</khoan>' in context, context
    assert '<doan so="1" van_ban="Văn bản hợp nhất 27/2026/VBHN-NĐ-BTC" dieu="Điều 13">' in context, context
    assert '<khoan ma="1">Xử phạt hành vi vi phạm' in context and "[" not in context, "không nhãn Điều, không dấu [n]"
    assert 'ma="1.3"' not in context and 'ma="1.4.b"' not in context, "khối có khoảng ngày không chứa 75 bị rút"
    assert 'ma="1.4"' in context, "câu dẫn có mức tiền của khoản 4 giữ lại"
    assert article[table["1.4.a"][1]:table["1.4.a"][2]].startswith("a) Nộp hồ sơ"), "bảng mã → vị trí chữ gốc"
    assert "75 ngày trong câu hỏi thuộc khối 1.4.a" in facts_block(facts, [])
    small, _, _ = build_context(articles, {7: article}, {7: spans}, question, "Thuế suất?", 250)
    assert 'ma="1"' in small and 'ma="1.4.a"' not in small, "Điều dài: phần đầu + khối khớp câu hỏi"
    print("PASS")


if __name__ == "__main__":
    self_check()
