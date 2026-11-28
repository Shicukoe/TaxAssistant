"""Khung câu hỏi — hai node LangGraph:

- understand_question: mốc thời gian (quy tắc), loại thuế và loại câu hỏi (quy tắc từ khoá, model chỉ khi quy tắc
  không ra). Quy tắc bất biến số 12: thông tin quyết định đúng sai lấy tất định khi làm được. Model (Qwen, T=0) ổn
  định nhưng sai có hệ thống (nghiêng về TNCN/TNDN) → chỉ dùng khi không từ khoá nào khớp.
- split_question: tách câu nhiều ý thành các câu tìm kiếm ngắn — mỗi ý tìm riêng. Câu hỏi phân tích ("khoản chi nào
  được trừ, khoản nào bị loại, cần bổ sung hồ sơ gì, rủi ro truy thu, xử phạt") cần 5–6 mảng luật; tìm một lần với cả
  câu chỉ ra vài Điều của một hai mảng. Câu ngắn một ý, hoặc câu hỏi nối tiếp → giữ nguyên, không gọi model. Câu tách
  ra chỉ dùng để tìm, không đưa vào câu trả lời.

Chạy bài tự kiểm: python -m app.answer.frame_question --check
"""

import re
from datetime import date

from app import config
from app.answer.call_local_model import ask_local_model_for_json
from app.answer.read_legal_expressions import find_as_of_date, remove_diacritics

TAX_TYPES = ["GTGT", "TNDN", "TNCN", "ho_kinh_doanh", "hoa_don", "quan_ly_thue_xu_phat", "xuat_nhap_khau", "le_phi",
             "dat_dai", "khac"]
QUESTION_KINDS = ["tra_cuu", "vi_pham", "so_sanh_thoi_gian", "ngoai_pham_vi"]
# Hai loại nhận bằng quy tắc, rẽ nhánh riêng trong answer_graph (docs/thanh-phan/luong-tra-loi.md) — model không gán.
SMALL_TALK, CONCEPT = "chao_hoi", "khai_niem"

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
VIOLATION_KEYWORDS = ["xu phat", "bi phat", "phat ", "vi pham", "cham nop", "nop cham", "khai cham"]
COMPARISON_KEYWORDS = ["so sanh", "khac nhau", "truoc va sau", "thay doi"]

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


CLASSIFY_SCHEMA = {
    "type": "object",
    "properties": {
        "loai_thue": {"type": "array", "items": {"enum": TAX_TYPES}, "maxItems": 3},
        "loai_cau_hoi": {"enum": QUESTION_KINDS},
    },
    "required": ["loai_thue", "loai_cau_hoi"],
    "additionalProperties": False,
}
CLASSIFY_PROMPT = (
    "Phân loại câu hỏi về thuế Việt Nam. Chỉ trả JSON theo schema.\n"
    "loai_thue: GTGT = thuế giá trị gia tăng; TNDN = thuế thu nhập doanh nghiệp; TNCN = thuế thu nhập cá nhân; "
    "ho_kinh_doanh = hộ, cá nhân kinh doanh; hoa_don = hoá đơn, chứng từ; quan_ly_thue_xu_phat = kê khai, nộp thuế, "
    "xử phạt; xuat_nhap_khau = thuế xuất khẩu, nhập khẩu; le_phi = lệ phí môn bài, lệ phí trước bạ, phí và lệ phí; "
    "dat_dai = thuế sử dụng đất, tiền sử dụng đất, tiền thuê đất; khac = loại khác. "
    "Chỉ chọn loại câu hỏi thật sự nhắc tới.\n"
    "loai_cau_hoi: tra_cuu = hỏi quy định; vi_pham = hỏi bị phạt, xử lý vi phạm; so_sanh_thoi_gian = so quy định "
    "giữa các thời điểm; ngoai_pham_vi = không phải câu hỏi về thuế, phí, lệ phí, tiền sử dụng đất, tiền thuê đất."
)


def match_keywords(question: str) -> tuple[list[str], str | None]:
    """Loại thuế và loại câu hỏi bằng từ khoá. Trả ([], None) nếu không khớp gì."""
    plain = remove_diacritics(question) + " "
    tax_types = [label for label, words in TAX_TYPE_KEYWORDS.items() if any(w in plain for w in words)]
    if any(w in plain for w in VIOLATION_KEYWORDS):
        kind = "vi_pham"
    elif any(w in plain for w in COMPARISON_KEYWORDS) or len(set(re.findall(r"\b(?:19|20)\d{2}\b", plain))) >= 2:
        kind = "so_sanh_thoi_gian"
    else:
        kind = None
    return tax_types, kind


async def understand_question(state: dict) -> dict:
    """Node LangGraph. Hỏi nối tiếp (không từ khoá loại thuế, đã có lượt trước) → mang ô từ lượt trước sang."""
    question = state["question"]
    today = date.today()
    previous_tax_types = state.get("tax_types") or []
    previous_question = state.get("search_text") or ""

    as_of, as_of_source = find_as_of_date(question, today)
    simple_kind, concept_term = detect_simple_question(question)
    if simple_kind:  # chào hỏi / khái niệm: không mang ô từ lượt trước, không gọi model
        return {
            "as_of_date": (as_of or today).isoformat(),
            "as_of_source": as_of_source if as_of else "mac_dinh_hom_nay",
            "tax_types": [], "question_kind": simple_kind, "concept_term": concept_term,
            "label_source": "quy_tac", "search_text": question, "understand_usage": [],
            # đặt lại mỗi lượt: khái niệm không thấy định nghĩa → tìm thường, không qua split_question
            "search_parts": [question], "split_usage": [], "calendar_notes": [],
        }
    tax_types, kind = match_keywords(question)
    usage = []

    is_follow_up = not tax_types and bool(previous_tax_types)
    if is_follow_up:
        tax_types, label_source = previous_tax_types, "luot_truoc"
        kind = kind or state.get("question_kind") or "tra_cuu"
        if as_of is None and state.get("as_of_date"):
            as_of, as_of_source = date.fromisoformat(state["as_of_date"]), "luot_truoc"
        search_text = f"{previous_question} {question}"
    else:
        label_source = "tu_khoa"
        search_text = question
        if not tax_types or kind is None:
            labels, call_usage = await ask_local_model_for_json(
                [{"role": "system", "content": CLASSIFY_PROMPT}, {"role": "user", "content": question}],
                CLASSIFY_SCHEMA, temperature=config.LLM_CLASSIFY_TEMPERATURE, max_tokens=200,
            )
            usage.append({**call_usage, "step": "understand_question"})
            if not tax_types:
                tax_types = list(dict.fromkeys(labels["loai_thue"]))  # model đôi khi trả nhãn trùng
                label_source = "model"
            kind = kind or labels["loai_cau_hoi"]

    if as_of is None:
        as_of, as_of_source = today, "mac_dinh_hom_nay"

    # Ghi đè mọi ô của lượt này — checkpoint còn giữ giá trị của lượt trước.
    return {
        "as_of_date": as_of.isoformat(),
        "as_of_source": as_of_source,
        "tax_types": tax_types,
        "question_kind": kind,
        "concept_term": None,
        "label_source": label_source,
        "search_text": search_text,
        "search_parts": [search_text],  # split_question ghi đè nếu tách
        "calendar_notes": [],  # compute_facts ghi đè nếu câu hỏi về thời hạn
        "understand_usage": usage,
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
    if state.get("label_source") == "luot_truoc" or not needs_split(question):
        return {"search_parts": [search_text], "split_usage": []}
    result, usage = await ask_local_model_for_json(
        [{"role": "system", "content": SPLIT_PROMPT}, {"role": "user", "content": question}],
        SPLIT_SCHEMA, temperature=config.LLM_CLASSIFY_TEMPERATURE, max_tokens=400,
    )
    return {"search_parts": clean_parts(result["cac_y"], search_text),
            "split_usage": [{**usage, "step": "split_question"}]}


def self_check() -> None:
    assert match_keywords("2026 còn phải nộp thuế môn bài ko")[0] == ["le_phi"]
    assert "dat_dai" in match_keywords("hạn cuối nộp thuế sử dụng đất phi nông nghiệp")[0]
    assert not needs_split("Nộp hồ sơ khai thuế chậm 75 ngày thì bị phạt bao nhiêu?")
    assert needs_split("Hóa đơn điện tử là gì? Khi nào phải lập hóa đơn?")
    assert needs_split(" ".join(["chi phí"] * 20))
    assert clean_parts(["  Khai bổ sung  hồ sơ ", "Khai bổ sung hồ sơ", ""], "cả câu") == ["Khai bổ sung hồ sơ"]
    assert clean_parts(["", "  "], "cả câu") == ["cả câu"]
    assert len(clean_parts([str(i) for i in range(9)], "x")) == MAX_PARTS
    print("PASS")


if __name__ == "__main__":
    self_check()
