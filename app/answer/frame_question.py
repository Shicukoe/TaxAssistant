"""Khung câu hỏi — hai node LangGraph (docs/thanh-phan/luong-tra-loi.md, Hiểu câu hỏi):

- understand_question: mốc thời gian, loại thuế (quy tắc, quy tắc bất biến số 12); loại tin nhắn và câu tìm kiếm viết
  lại do một lời gọi định tuyến ngắn. Câu chào rõ ràng, câu khái niệm nhận bằng quy tắc, không gọi model. Model đọc
  câu tìm kiếm của lượt trước nên tự nhận ra hỏi nối tiếp; viết đủ chữ viết tắt và dùng thuật ngữ luật để tìm đúng Điều.
- split_question: tách câu nhiều ý thành các câu tìm kiếm ngắn — mỗi ý tìm riêng. Câu hỏi phân tích ("khoản chi nào
  được trừ, khoản nào bị loại, cần bổ sung hồ sơ gì, rủi ro truy thu, xử phạt") cần 5–6 mảng luật; tìm một lần với cả
  câu chỉ ra vài Điều của một hai mảng. Câu ngắn một ý, hoặc câu hỏi nối tiếp → giữ nguyên, không gọi model. Câu tách
  ra chỉ dùng để tìm, không đưa vào câu trả lời.

Chạy bài tự kiểm: python -m app.answer.frame_question --check
"""

import re
from datetime import date

import httpx

from app import config
from app.answer.call_local_model import ModelOutputCutError, ask_local_model_for_json
from app.answer.read_legal_expressions import find_as_of_date, remove_diacritics

# Loại tin nhắn. Hai loại nhận bằng quy tắc, rẽ nhánh riêng trong answer_graph: chào hỏi, khái niệm. Ba loại không phải
# câu hỏi thuế (định tuyến) → câu trả lời mẫu (answer_simple_questions.FALLBACK_ANSWERS).
TAX_QUESTION, SMALL_TALK, CONCEPT, ABOUT_APP, OUT_OF_SCOPE = "tra_cuu", "chao_hoi", "khai_niem", "ung_dung", "ngoai_pham_vi"
NOT_TAX_KINDS = (SMALL_TALK, ABOUT_APP, OUT_OF_SCOPE)

# Từ khoá viết không dấu, khớp trên câu hỏi đã bỏ dấu.
TAX_TYPE_KEYWORDS = {
    "ho_kinh_doanh": ["ho kinh doanh", "ca nhan kinh doanh", "hkd"],
    "hoa_don": ["hoa don"],
    "quan_ly_thue_xu_phat": ["xu phat", "bi phat", "phat ", "cham nop", "nop cham", "khai cham", "tien cham", "vi pham"],
    "GTGT": ["gtgt", "gia tri gia tang", "vat"],
    "TNDN": ["tndn", "thu nhap doanh nghiep"],
    "TNCN": ["tncn", "thu nhap ca nhan"],
    "xuat_nhap_khau": ["xuat khau", "nhap khau", "hai quan", "mien thue hang"],
    "le_phi": ["mon bai", "le phi", "truoc ba"],
    "dat_dai": ["su dung dat", "thue dat", "tien dat", "nha dat", "phi nong nghiep", "mat nuoc"],
}
# Câu chào / không phải câu hỏi (đã bỏ dấu): "xin chào", "hello", "cảm ơn", "ok".
SMALL_TALK_PATTERN = re.compile(
    r"^(?:(?:xin )?chao(?: ban| em| anh| chi| co| bot| tro ly)?|hi|hello|hey|alo|hel+o+l*|test|thu|cam on(?: ban| nhe)?"
    r"|thanks?|thank you|ok|oke|okay|vang|da)[\s.!?,]*$"
)
# Câu hỏi khái niệm (đã bỏ dấu): "thuế là gì", "khái niệm hóa đơn", "thế nào là hộ kinh doanh".
CONCEPT_PATTERNS = [
    re.compile(r"^(?:cho (?:toi|minh|em) hoi )?(?:khai niem|dinh nghia)(?: ve| cua)? (?P<term>.+?)[\s.!?]*$"),
    re.compile(r"^(?:cho (?:toi|minh|em) hoi )?the nao (?:la|duoc goi la) (?P<term>.+?)[\s.!?]*$"),
    re.compile(r"^(?:cho (?:toi|minh|em) hoi )?(?P<term>.+?) (?:la gi|la cai gi|nghia la gi|co nghia la gi"
               r"|duoc hieu (?:la gi|nhu the nao)|duoc dinh nghia (?:la gi|nhu the nao))[\s.!?]*$"),
]
MAX_CONCEPT_WORDS = 8  # dài hơn thì là câu hỏi tình huống, không phải hỏi khái niệm


def detect_simple_question(question: str) -> tuple[str | None, str | None]:
    """(loại, thuật ngữ đã bỏ dấu): chào hỏi → (SMALL_TALK, None); khái niệm → (CONCEPT, 'thue'); khác → (None, None)."""
    plain = " ".join(remove_diacritics(question).split())
    if not re.search(r"[a-z]", plain) or SMALL_TALK_PATTERN.match(plain):
        return SMALL_TALK, None
    for pattern in CONCEPT_PATTERNS:
        if (m := pattern.match(plain)) and len(m["term"].split()) <= MAX_CONCEPT_WORDS:
            term = " ".join(re.sub(r"[^a-z0-9 ]", " ", m["term"]).split())
            if term:
                return CONCEPT, term
    return None, None


ROUTE_KINDS = {"thue": TAX_QUESTION, "chao": SMALL_TALK, "ung_dung": ABOUT_APP, "khac": OUT_OF_SCOPE}
ROUTE_SCHEMA = {
    "type": "object",
    "properties": {
        "loai": {"enum": list(ROUTE_KINDS)},
        "cau_tim": {"type": "string", "maxLength": 200},
    },
    "required": ["loai", "cau_tim"],
    "additionalProperties": False,
}
ROUTE_PROMPT = (
    "Bạn đọc tin nhắn gửi trợ lý tra cứu pháp luật thuế Việt Nam và trả JSON.\n"
    "loai: thue = hỏi về thuế, phí, lệ phí, hoá đơn, kê khai, nộp thuế, xử phạt, tiền sử dụng đất, tiền thuê đất, "
    "hải quan; chao = chào, cảm ơn, xã giao; ung_dung = nói về chính trợ lý (chậm, lỗi, khen, chê, cách dùng); "
    "khac = việc không liên quan tới thuế.\n"
    "cau_tim: khi loai = thue, viết lại tin nhắn thành một câu hỏi đầy đủ, rõ nghĩa bằng thuật ngữ của văn bản luật "
    "thuế; viết đủ chữ viết tắt, sửa lỗi gõ; tin nhắn hỏi tiếp câu trước thì ghép ý của câu trước vào, giữ đúng con "
    "số trong tin nhắn. Không thêm con số hay dữ kiện tin nhắn không nêu. Loại khác: chuỗi rỗng.\n"
    "Viết tắt hay gặp: hkd = hộ kinh doanh, dn = doanh nghiệp, tncn = thuế thu nhập cá nhân, tndn = thuế thu nhập "
    "doanh nghiệp, gtgt = thuế giá trị gia tăng, bn = bao nhiêu, ntn = như thế nào, k / ko = không, tr = triệu.\n"
    "Ví dụ:\n"
    "Tin nhắn: dn nop to khai quy han khi nao → {\"loai\": \"thue\", \"cau_tim\": \"Doanh nghiệp nộp tờ khai thuế theo "
    "quý chậm nhất khi nào?\"}\n"
    "Câu trước: Thuế suất thuế giá trị gia tăng của hàng hoá thông thường là bao nhiêu?\n"
    "Tin nhắn: còn nông sản thì sao → {\"loai\": \"thue\", \"cau_tim\": \"Thuế suất thuế giá trị gia tăng của nông sản "
    "là bao nhiêu?\"}\n"
    "Tin nhắn: trợ lý bị lỗi à, chờ mãi → {\"loai\": \"ung_dung\", \"cau_tim\": \"\"}\n"
    "Tin nhắn: giá xăng hôm nay → {\"loai\": \"khac\", \"cau_tim\": \"\"}"
)
NUMBER = re.compile(r"\d+")


def match_tax_types(question: str) -> list[str]:
    """Loại thuế bằng từ khoá — chỉ để ghi lại và hiện ngữ cảnh, không lọc tìm kiếm."""
    plain = remove_diacritics(question) + " "
    return [label for label, words in TAX_TYPE_KEYWORDS.items() if any(w in plain for w in words)]


def route_message(previous_question: str, question: str) -> str:
    """Nội dung gửi model định tuyến: câu tìm kiếm của lượt trước (nếu có) + tin nhắn."""
    return (f"Câu trước: {previous_question}\n" if previous_question else "") + f"Tin nhắn: {question}"


def read_route(labels: dict, question: str, previous_question: str = "") -> tuple[str, str]:
    """(loại tin nhắn, câu tìm kiếm). Câu hỏi thuế mà model không viết lại, hoặc viết lại có con số không có trong tin
    nhắn và câu trước (model nhỏ tự thêm "100 triệu đồng") → tìm bằng câu gốc: con số quyết định đúng sai, không lấy
    từ model (quy tắc bất biến số 12)."""
    kind = ROUTE_KINDS.get(labels.get("loai"), TAX_QUESTION)
    search_text = " ".join((labels.get("cau_tim") or "").split())
    invented = set(NUMBER.findall(search_text)) - set(NUMBER.findall(f"{previous_question} {question}"))
    return kind, (search_text if kind == TAX_QUESTION and search_text and not invented else question)


async def understand_question(state: dict) -> dict:
    """Node LangGraph. Ghi đè mọi ô của lượt này — checkpoint còn giữ giá trị của lượt trước."""
    question = state["question"]
    today = date.today()
    as_of, as_of_source = find_as_of_date(question, today)
    kind, concept_term = detect_simple_question(question)
    search_text, label_source, usage = question, "quy_tac", []
    previous_question = state.get("search_text") or ""
    if kind is None:
        try:
            labels, call_usage = await ask_local_model_for_json(
                [{"role": "system", "content": ROUTE_PROMPT},
                 {"role": "user", "content": route_message(previous_question, question)}],
                ROUTE_SCHEMA, temperature=config.LLM_CLASSIFY_TEMPERATURE, max_tokens=200,
            )
            usage.append({**call_usage, "step": "understand_question"})
            kind, search_text = read_route(labels, question, previous_question)
            label_source = "model"
        except (httpx.HTTPError, ValueError, ModelOutputCutError):
            # định tuyến lỗi không được chặn câu hỏi thật (docs/danh-gia.md, guardrail h)
            kind, label_source = TAX_QUESTION, "loi_dinh_tuyen"
    is_follow_up = kind == TAX_QUESTION and bool(previous_question) and search_text != question
    if as_of is None and is_follow_up and state.get("as_of_date"):
        as_of, as_of_source = date.fromisoformat(state["as_of_date"]), "luot_truoc"
    if as_of is None:
        as_of, as_of_source = today, "mac_dinh_hom_nay"
    return {
        "as_of_date": as_of.isoformat(),
        "as_of_source": as_of_source,
        "tax_types": match_tax_types(search_text),
        "question_kind": kind,
        "concept_term": concept_term,
        "label_source": "luot_truoc" if is_follow_up else label_source,  # present_answer hiện ngữ cảnh mang sang
        # câu không phải câu hỏi thuế không làm "câu trước" của lượt sau
        "search_text": search_text if kind not in NOT_TAX_KINDS else previous_question,
        "search_parts": [search_text],  # split_question ghi đè nếu tách
        "calendar_notes": [],  # compute_facts ghi đè nếu câu hỏi về thời hạn
        "understand_usage": usage,
        "split_usage": [],
    }


# --- Tách câu nhiều ý ---
MAX_PARTS = 5
LONG_QUESTION_WORDS = 30  # câu hỏi một ý thường dưới 20 từ
SPLIT_SCHEMA = {
    "type": "object",
    "properties": {
        "cac_y": {"type": "array", "items": {"type": "string", "maxLength": 200}, "minItems": 1, "maxItems": MAX_PARTS},
    },
    "required": ["cac_y"],
    "additionalProperties": False,
}
SPLIT_PROMPT = (
    "Tách câu hỏi về thuế Việt Nam thành các ý cần tra trong văn bản luật. Mỗi ý là một câu tìm kiếm ngắn, dùng thuật "
    "ngữ của văn bản luật, ví dụ: \"Các khoản chi được trừ khi xác định thu nhập chịu thuế thu nhập doanh nghiệp\", "
    "\"Xử phạt hành vi khai sai dẫn đến thiếu số tiền thuế phải nộp\", \"Khai bổ sung hồ sơ khai thuế\". "
    f"Mỗi ý một mảng quy định khác nhau, tối đa {MAX_PARTS} ý. Không thêm thông tin câu hỏi không nêu. Chỉ trả JSON."
)


def needs_split(question: str) -> bool:
    """Câu dài hoặc hỏi nhiều câu — câu ngắn một ý tìm bằng cả câu như cũ."""
    return len(question.split()) > LONG_QUESTION_WORDS or question.count("?") >= 2


def clean_parts(parts: list[str], fallback: str) -> list[str]:
    """Bỏ ý rỗng, trùng; không còn ý nào → tìm bằng cả câu."""
    kept = list(dict.fromkeys(" ".join(part.split()) for part in parts if part.strip()))
    return kept[:MAX_PARTS] or [fallback]


async def split_question(state: dict) -> dict:
    """Node LangGraph. Trả các câu tìm kiếm — một câu nếu không cần tách."""
    question, search_text = state["question"], state["search_text"]
    if not needs_split(question):
        return {"search_parts": [search_text], "split_usage": []}
    result, usage = await ask_local_model_for_json(
        [{"role": "system", "content": SPLIT_PROMPT}, {"role": "user", "content": question}],
        SPLIT_SCHEMA, temperature=config.LLM_CLASSIFY_TEMPERATURE, max_tokens=400,
    )
    return {"search_parts": clean_parts(result["cac_y"], search_text),
            "split_usage": [{**usage, "step": "split_question"}]}


def self_check() -> None:
    assert match_tax_types("2026 còn phải nộp thuế môn bài ko") == ["le_phi"]
    assert "dat_dai" in match_tax_types("hạn cuối nộp thuế sử dụng đất phi nông nghiệp")
    assert read_route({"loai": "ung_dung", "cau_tim": ""}, "sao trả lời lâu vậy") == (ABOUT_APP, "sao trả lời lâu vậy")
    assert read_route({"loai": "thue", "cau_tim": " Thuế  TNCN? "}, "tncn bn") == (TAX_QUESTION, "Thuế TNCN?")
    assert read_route({"loai": "thue", "cau_tim": ""}, "tncn bn") == (TAX_QUESTION, "tncn bn"), "không viết lại → câu gốc"
    invented = read_route({"loai": "thue", "cau_tim": "Hộ kinh doanh thu 100 triệu nộp gì?"}, "hkd nộp thuế ntn")
    assert invented == (TAX_QUESTION, "hkd nộp thuế ntn"), "con số model tự thêm → bỏ bản viết lại"
    assert read_route({"loai": "thue", "cau_tim": "Chậm 100 ngày khai thuế phạt bao nhiêu?"}, "còn 100 ngày",
                      "Chậm 75 ngày phạt bao nhiêu?")[1].startswith("Chậm 100"), "số của tin nhắn, câu trước thì được"
    assert route_message("", "alo") == "Tin nhắn: alo" and route_message("A?", "còn B?").startswith("Câu trước: A?")
    assert not needs_split("Nộp hồ sơ khai thuế chậm 75 ngày thì bị phạt bao nhiêu?")
    assert needs_split("Hóa đơn điện tử là gì? Khi nào phải lập hóa đơn?")
    assert needs_split(" ".join(["chi phí"] * 20))
    assert clean_parts(["  Khai bổ sung  hồ sơ ", "Khai bổ sung hồ sơ", ""], "cả câu") == ["Khai bổ sung hồ sơ"]
    assert clean_parts(["", "  "], "cả câu") == ["cả câu"]
    assert len(clean_parts([str(i) for i in range(9)], "x")) == MAX_PARTS
    print("PASS")


if __name__ == "__main__":
    self_check()
