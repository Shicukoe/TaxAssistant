"""Khung câu hỏi — tầng hiểu câu hỏi của luồng trả lời (docs/thanh-phan/luong-tra-loi.md, Hiểu câu hỏi). Hợp đồng:
câu hỏi + lượt trước (PreviousTurn) → QuestionFrame.

- Quy tắc (quy tắc bất biến số 12): mốc thời gian, loại thuế; câu chào rõ ràng, câu khái niệm — không gọi model.
- Một lời gọi phân tích (không stream, JSON, không persona): loại tin nhắn, hỏi tiếp hay không, câu tìm viết lại
  (đủ chữ viết tắt, thuật ngữ luật, ghép ý câu trước), các ý cần tra (≤ 5, mỗi ý một câu tìm — câu nhiều ý tìm từng
  ý), tiền đề, dữ kiện thiếu. Câu hỏi phân tích ("khoản chi nào được trừ, khoản nào bị loại, cần bổ sung hồ sơ gì, rủi
  ro truy thu, xử phạt") cần 5–6 mảng luật; tìm một lần với cả câu chỉ ra vài Điều của một hai mảng.
- Guardrail trên đầu ra model (read_analysis): con số model ghi phải có trong tin nhắn hoặc câu trước; ý rỗng, trùng
  bị bỏ; lời gọi lỗi → khung mặc định một ý = câu gốc. Ý định do quy tắc tính trên câu tìm (answer_policies); ý định,
  đối tượng, sắc thuế, tiền đề, dữ kiện thiếu model ghi chỉ được lưu lại.

Chạy bài tự kiểm: python -m app.answer.frame_question --check
"""

import re
from dataclasses import asdict, dataclass, field
from datetime import date

from app.answer.answer_policies import BY_INTENT, detect_intent
from app.answer.call_model import ModelUnavailableError, ask_model_for_json
from app.answer.read_legal_expressions import FOREIGN_SCRIPT, find_as_of_date, remove_diacritics, tax_periods

# Loại tin nhắn. Hai loại nhận bằng quy tắc, rẽ nhánh riêng trong answer_question: chào hỏi, khái niệm. Ba loại không phải
# câu hỏi thuế (lời gọi phân tích) → câu trả lời mẫu (answer_simple_questions.FALLBACK_ANSWERS).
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
# Câu hỏi khái niệm (đã bỏ dấu): "thuế là gì", "khái niệm hóa đơn", "thế nào là hộ kinh doanh". Tiểu từ cuối câu
# ("vậy", "v", "ạ", "nhỉ", "thế", "hả") không đổi nghĩa — "Thuế môn bài là gì v" vẫn là câu khái niệm.
QUESTION_END = r"(?:\s+(?:vay|v|z|a|nhi|the|ha|nhe|day|ban|ah))*[\s.!?]*$"
CONCEPT_PATTERNS = [
    re.compile(r"^(?:cho (?:toi|minh|em) hoi )?(?:khai niem|dinh nghia)(?: ve| cua)? (?P<term>.+?)" + QUESTION_END),
    re.compile(r"^(?:cho (?:toi|minh|em) hoi )?the nao (?:la|duoc goi la) (?P<term>.+?)" + QUESTION_END),
    re.compile(r"^(?:cho (?:toi|minh|em) hoi )?(?P<term>.+?) (?:la gi|la cai gi|nghia la gi|co nghia la gi"
               r"|duoc hieu (?:la gi|nhu the nao)|duoc dinh nghia (?:la gi|nhu the nao))" + QUESTION_END),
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


ANALYSIS_KINDS = {"thue": TAX_QUESTION, "chao": SMALL_TALK, "ung_dung": ABOUT_APP, "khac": OUT_OF_SCOPE}
MAX_PARTS = 5
ANALYSIS_SCHEMA = {
    "type": "object",
    "properties": {
        "loai": {"enum": list(ANALYSIS_KINDS)},
        "hoi_tiep": {"type": "boolean"},
        "cau_tim": {"type": "string", "maxLength": 500},
        "cac_y": {"type": "array", "maxItems": MAX_PARTS, "items": {
            "type": "object",
            "properties": {
                "cau_tim": {"type": "string", "maxLength": 200},
                "y_dinh": {"enum": list(BY_INTENT)},
                "doi_tuong": {"type": "string", "maxLength": 80},
                "sac_thue": {"type": "string", "maxLength": 80},
            },
            "required": ["cau_tim", "y_dinh", "doi_tuong", "sac_thue"],
            "additionalProperties": False}},
        "tien_de": {"type": "string", "maxLength": 200},
        "thieu": {"type": "string", "maxLength": 200},
    },
    "required": ["loai", "hoi_tiep", "cau_tim", "cac_y", "tien_de", "thieu"],
    "additionalProperties": False,
}
ANALYSIS_PROMPT = (
    "Đọc tin nhắn gửi trợ lý tra cứu pháp luật thuế Việt Nam và trả JSON mô tả tin nhắn hỏi gì. Không trả lời câu hỏi.\n"
    "- loai: thue = hỏi về thuế, phí, lệ phí, hoá đơn, kê khai, nộp thuế, xử phạt, tiền sử dụng đất, tiền thuê đất, "
    "hải quan; chao = chào, cảm ơn, xã giao; ung_dung = nói về chính trợ lý (chậm, lỗi, khen, chê, cách dùng); "
    "khac = việc không liên quan tới thuế.\n"
    "- hoi_tiep: true khi tin nhắn hỏi tiếp câu trước (\"còn … thì sao\", thiếu đối tượng hay việc mà câu trước đã nêu).\n"
    "- cau_tim: khi loai = thue, viết lại tin nhắn thành một câu hỏi đầy đủ, rõ nghĩa bằng thuật ngữ của văn bản luật "
    "thuế; viết đủ chữ viết tắt, sửa lỗi gõ; hỏi tiếp thì ghép ý của câu trước vào. Loại khác: chuỗi rỗng.\n"
    f"- cac_y: các việc cần tra, tối đa {MAX_PARTS}; mỗi việc sẽ được tìm riêng trong kho văn bản luật.\n"
    "  + Câu hỏi một việc: một phần tử, cau_tim chép đúng cau_tim ở trên.\n"
    "  + Cùng một quy định hỏi cho nhiều sắc thuế (gia hạn, hoàn, chậm nộp… thuế này và thuế kia): vẫn là một việc, "
    "cau_tim nêu đủ các sắc thuế.\n"
    "  + Hỏi chung phải nộp hay được miễn những gì: tách theo từng sắc thuế của đối tượng đó (doanh nghiệp: thuế thu "
    "nhập doanh nghiệp, thuế giá trị gia tăng, lệ phí môn bài; hộ kinh doanh: thuế giá trị gia tăng, thuế thu nhập cá "
    "nhân), mỗi việc tìm trường hợp được miễn hoặc không chịu sắc thuế đó. Luật quy định riêng từng sắc thuế nên câu "
    "tìm chung kiểu \"các loại thuế phải nộp\" không tìm ra gì.\n"
    "  Mỗi phần tử: cau_tim = câu tìm ngắn, đọc riêng vẫn đủ nghĩa: mở đầu bằng cách luật gọi điều cần tìm (đối tượng "
    "không chịu thuế, thu nhập được miễn thuế, mức doanh thu không phải nộp thuế, thuế suất, thời hạn nộp, mức phạt…), "
    "rồi \"đối với\" đối tượng và con số của tin nhắn — tên Điều luật viết như vậy nên câu tìm trúng; y_dinh = xac_nhan (có / không, đúng / sai), muc_phat (mức phạt), thoi_han (hạn, thời điểm), "
    "ho_so_dieu_kien (hồ sơ, điều kiện, các khoản, các trường hợp), dinh_muc (thuế suất, mức, ngưỡng), dinh_nghia "
    "(là gì), khac; doi_tuong = ai (doanh nghiệp, hộ kinh doanh, cá nhân…), tin nhắn không nêu thì chuỗi rỗng; "
    "sac_thue = sắc thuế hoặc khoản thu (GTGT, TNDN, TNCN, lệ phí môn bài, hoá đơn, quản lý thuế…). Loại khác: "
    "danh sách rỗng.\n"
    "- tien_de: nhận định về luật mà tin nhắn coi là đúng, cần kiểm lại (như \"doanh thu dưới 100 triệu thì không phải "
    "khai thuế\"); dữ kiện của khách (doanh thu, ngành nghề) không phải tiền đề; không có: chuỗi rỗng.\n"
    "- thieu: dữ kiện cần để trả lời mà tin nhắn chưa nêu (như loại hình doanh nghiệp, kỳ tính thuế); không thiếu: "
    "chuỗi rỗng.\n"
    "Giữ đúng con số của tin nhắn; không thêm con số hay dữ kiện tin nhắn không nêu.\n"
    "Viết tắt hay gặp: hkd = hộ kinh doanh, dn = doanh nghiệp, tncn = thuế thu nhập cá nhân, tndn = thuế thu nhập "
    "doanh nghiệp, gtgt = thuế giá trị gia tăng, bn = bao nhiêu, ntn = như thế nào, k / ko = không, tr = triệu.\n"
    "Ví dụ:\n"
    "Tin nhắn: dn nop to khai quy han khi nao → {\"loai\": \"thue\", \"hoi_tiep\": false, \"cau_tim\": \"Doanh "
    "nghiệp nộp tờ khai thuế theo quý chậm nhất khi nào?\", \"cac_y\": [{\"cau_tim\": \"Doanh nghiệp nộp tờ khai "
    "thuế theo quý chậm nhất khi nào?\", \"y_dinh\": \"thoi_han\", \"doi_tuong\": \"doanh nghiệp\", \"sac_thue\": "
    "\"quản lý thuế\"}], \"tien_de\": \"\", \"thieu\": \"\"}\n"
    "Câu trước: Thuế suất thuế giá trị gia tăng của hàng hoá thông thường là bao nhiêu?\n"
    "Tin nhắn: còn nông sản thì sao → {\"loai\": \"thue\", \"hoi_tiep\": true, \"cau_tim\": \"Thuế suất thuế giá "
    "trị gia tăng của nông sản là bao nhiêu?\", \"cac_y\": [{\"cau_tim\": \"Thuế suất thuế giá trị gia tăng của "
    "nông sản là bao nhiêu?\", \"y_dinh\": \"dinh_muc\", \"doi_tuong\": \"\", \"sac_thue\": \"GTGT\"}], "
    "\"tien_de\": \"\", \"thieu\": \"\"}\n"
    "Tin nhắn: hkd bán tạp hoá thu 2 tỷ phải đóng những thuế gì, nộp trễ thuế gtgt với tncn thì sao → {\"loai\": "
    "\"thue\", \"hoi_tiep\": false, \"cau_tim\": \"Hộ kinh doanh bán tạp hoá có doanh thu 2 tỷ đồng một năm phải nộp "
    "những loại thuế nào, nộp chậm thuế giá trị gia tăng và thuế thu nhập cá nhân bị xử lý như thế nào?\", \"cac_y\": "
    "[{\"cau_tim\": \"Đối tượng không chịu thuế giá trị gia tăng đối với hộ kinh doanh có doanh thu năm 2 tỷ đồng\", "
    "\"y_dinh\": \"dinh_muc\", \"doi_tuong\": \"hộ kinh doanh\", \"sac_thue\": \"GTGT\"}, {\"cau_tim\": \"Mức doanh "
    "thu không phải nộp thuế thu nhập cá nhân đối với hộ kinh doanh có doanh thu năm 2 tỷ đồng\", \"y_dinh\": \"dinh_muc\", \"doi_tuong\": "
    "\"hộ kinh doanh\", \"sac_thue\": \"TNCN\"}, {\"cau_tim\": \"Tiền chậm nộp khi hộ kinh doanh nộp chậm thuế giá "
    "trị gia tăng, thuế thu nhập cá nhân\", \"y_dinh\": \"muc_phat\", \"doi_tuong\": \"hộ kinh doanh\", "
    "\"sac_thue\": \"quản lý thuế\"}], \"tien_de\": \"\", \"thieu\": \"\"}\n"
    "Tin nhắn: trợ lý bị lỗi à, chờ mãi → {\"loai\": \"ung_dung\", \"hoi_tiep\": false, \"cau_tim\": \"\", "
    "\"cac_y\": [], \"tien_de\": \"\", \"thieu\": \"\"}"
)
NUMBER = re.compile(r"\d+")


@dataclass
class PreviousTurn:
    """Lượt trước của cuộc hội thoại — chỉ khung, không lịch sử (answer_question đọc từ questions.khung)."""
    search_text: str  # câu tìm của lượt trước
    as_of_date: str | None = None  # ISO; hỏi tiếp mà tin nhắn không nêu mốc thì dùng mốc này


@dataclass
class QuestionFrame:
    """Hiểu câu hỏi ra sao — đầu vào của mọi tầng sau, lưu vào questions.khung (trừ lời gọi model)."""
    question: str  # câu gốc
    kind: str  # TAX_QUESTION, CONCEPT hoặc một loại trong NOT_TAX_KINDS
    as_of_date: str  # ISO
    as_of_source: str
    tax_types: list[str]  # từ khoá — chỉ để ghi lại và hiện ngữ cảnh
    concept_term: str | None  # thuật ngữ đã bỏ dấu của câu hỏi khái niệm ("thue")
    label_source: str  # quy_tac / model / loi_phan_tich / luot_truoc
    # câu tìm của lượt này (đã viết đủ chữ, đã ghép ý câu trước); tin nhắn không phải câu hỏi thuế giữ câu tìm của lượt
    # trước — để lượt sau vẫn hỏi tiếp được câu thuế trước đó
    search_text: str
    search_parts: list[str]  # câu tìm của từng ý; một ý → [câu tìm]
    intent: str  # ý định (answer_policies, quy tắc) — chọn hướng dẫn câu đầu, phép kiểm câu đầu
    follow_up: bool = False  # hỏi tiếp lượt trước (model nói, chỉ khi có lượt trước)
    # các ý model tách: cau_tim, y_dinh, doi_tuong, sac_thue — chỉ ghi lại, ý định dùng quy tắc (quy tắc bất biến 12)
    model_parts: list[dict] = field(default_factory=list)
    premise: str = ""  # điều tin nhắn coi là đúng, cần kiểm theo luật (model ghi)
    missing_facts: str = ""  # dữ kiện cần mà tin nhắn chưa nêu (model ghi)
    # câu một ý: cách viết khác của câu tìm (câu gốc, câu tìm ngắn của model) — tìm bằng mọi cách viết rồi gộp hạng
    other_wordings: list[str] = field(default_factory=list)
    model_calls: list[dict] = field(default_factory=list)  # usage + request + chữ trả của từng lời gọi model

    def next_turn(self) -> PreviousTurn:
        return PreviousTurn(self.search_text, self.as_of_date)

    def saved(self) -> dict:
        """Khung lưu vào questions.khung — lời gọi model đã có trong model_calls."""
        return {key: value for key, value in asdict(self).items() if key != "model_calls"}


@dataclass
class Analysis:
    """Đầu ra của lời gọi phân tích sau guardrail."""
    kind: str
    search_text: str  # câu tìm cả câu; câu gốc nếu model không viết lại hoặc viết thêm số
    search_parts: list[str]
    follow_up: bool
    model_parts: list[dict]
    premise: str
    missing_facts: str
    other_wordings: list[str] = field(default_factory=list)


def match_tax_types(question: str) -> list[str]:
    """Loại thuế bằng từ khoá — chỉ để ghi lại và hiện ngữ cảnh, không lọc tìm kiếm."""
    plain = remove_diacritics(question) + " "
    return [label for label, words in TAX_TYPE_KEYWORDS.items() if any(w in plain for w in words)]


def analysis_message(previous_question: str, question: str) -> str:
    """Nội dung gửi model phân tích: câu tìm kiếm của lượt trước (nếu có) + tin nhắn."""
    return (f"Câu trước: {previous_question}\n" if previous_question else "") + f"Tin nhắn: {question}"


def one_line(text: str | None) -> str:
    """Một dòng, bỏ ký tự lạ (chuỗi chạm giới hạn độ dài có khi kết thúc bằng một ký tự chữ khác: "mức xử phạt,ร")."""
    return " ".join(FOREIGN_SCRIPT.sub("", text or "").split())


def read_analysis(labels: dict, question: str, previous_question: str = "") -> Analysis:
    """Đầu ra model → Analysis. Con số quyết định đúng sai, không lấy từ model (quy tắc bất biến số 12): câu tìm có con
    số không có trong tin nhắn và câu trước (model tự thêm "100 triệu đồng") → cả câu: tìm bằng câu gốc; một ý: bỏ ý.
    Ý rỗng, trùng → bỏ; quá MAX_PARTS → giữ MAX_PARTS; không còn ý nào → một ý là câu tìm cả câu.
    Câu một ý giữ thêm câu gốc và câu tìm ngắn: model viết lại mỗi lần một khác, tìm bằng một cách viết thì hụt Điều đúng
    khi cách viết đó lệch chữ của luật. Hỏi tiếp thì câu gốc thiếu nửa câu trước nên không dùng để tìm."""
    kind = ANALYSIS_KINDS.get(labels.get("loai"), TAX_QUESTION)
    allowed = set(NUMBER.findall(f"{previous_question} {question}"))

    def made_up(text: str) -> bool:
        return bool(set(NUMBER.findall(text)) - allowed)

    if kind != TAX_QUESTION:
        return Analysis(kind, question, [question], False, [], "", "")
    rewritten = one_line(labels.get("cau_tim"))
    search_text = rewritten if rewritten and not made_up(rewritten) else question
    model_parts = [{**part, "cau_tim": one_line(part.get("cau_tim"))} for part in labels.get("cac_y") or []]
    kept = list(dict.fromkeys(part["cau_tim"] for part in model_parts if part["cau_tim"] and not made_up(part["cau_tim"])))
    search_parts = kept[:MAX_PARTS] if len(kept) > 1 else [search_text]
    follow_up = bool(labels.get("hoi_tiep")) and bool(previous_question)
    wordings = ([] if follow_up else [question]) + kept if len(search_parts) == 1 else []
    return Analysis(kind, search_text, search_parts, follow_up, model_parts[:MAX_PARTS], one_line(labels.get("tien_de")),
                    one_line(labels.get("thieu")), [text for text in dict.fromkeys(wordings) if text != search_text])


def inherited_as_of(question: str, previous_as_of: date, today: date) -> date:
    """Mốc của tin nhắn hỏi nối tiếp không ghi năm: mốc của lượt trước. Tin nhắn nêu kỳ khác ("còn quý 4 thì sao" sau câu về
    quý 1/2026) → mốc của kỳ đó, cùng năm với lượt trước; lượt trước hỏi tại hôm nay → kỳ gần hôm nay nhất."""
    same_year = f" (năm {previous_as_of.year})" if previous_as_of != today else ""
    periods = tax_periods(question + same_year, previous_as_of, today)
    return find_as_of_date(periods[-1].name, today)[0] if periods else previous_as_of


async def understand_question(question: str, previous: PreviousTurn | None) -> QuestionFrame:
    """Khung của tin nhắn; `previous`: lượt trước của cuộc hội thoại (None: câu đầu)."""
    today = date.today()
    as_of, as_of_source = find_as_of_date(question, today)
    kind, concept_term = detect_simple_question(question)
    previous_question = previous.search_text if previous else ""
    analysis = Analysis(kind or TAX_QUESTION, question, [question], False, [], "", "")
    label_source, usage = "quy_tac", []
    if kind is None:
        try:
            labels, call_usage = await ask_model_for_json(
                [{"role": "system", "content": ANALYSIS_PROMPT},
                 {"role": "user", "content": analysis_message(previous_question, question)}],
                ANALYSIS_SCHEMA, purpose="classify", max_tokens=700, step="understand_question",
            )
            usage.append({**call_usage, "step": "understand_question"})
            analysis, label_source = read_analysis(labels, question, previous_question), "model"
        except ModelUnavailableError:
            # lời gọi phân tích lỗi không được chặn câu hỏi thật (docs/danh-gia.md, guardrail h): một ý = câu gốc
            label_source = "loi_phan_tich"
    if as_of is None and analysis.follow_up and previous and previous.as_of_date:
        as_of, as_of_source = inherited_as_of(question, date.fromisoformat(previous.as_of_date), today), "luot_truoc"
    if as_of is None:
        as_of, as_of_source = today, "mac_dinh_hom_nay"
    # câu không phải câu hỏi thuế không làm "câu trước" của lượt sau
    carried = analysis.search_text if analysis.kind not in NOT_TAX_KINDS else previous_question
    return QuestionFrame(
        question=question, kind=analysis.kind, as_of_date=as_of.isoformat(), as_of_source=as_of_source,
        tax_types=match_tax_types(analysis.search_text), concept_term=concept_term,
        label_source="luot_truoc" if analysis.follow_up else label_source,  # present_answer hiện ngữ cảnh mang sang
        search_text=carried, search_parts=analysis.search_parts,
        # câu đã viết đủ chữ của lời gọi phân tích ("bn" → "bao nhiêu"; hỏi nối tiếp đã ghép ý câu trước)
        intent=detect_intent(carried or question), follow_up=analysis.follow_up, model_parts=analysis.model_parts,
        premise=analysis.premise, missing_facts=analysis.missing_facts, other_wordings=analysis.other_wordings,
        model_calls=usage)


def self_check() -> None:
    assert match_tax_types("2026 còn phải nộp thuế môn bài ko") == ["le_phi"]
    assert "dat_dai" in match_tax_types("hạn cuối nộp thuế sử dụng đất phi nông nghiệp")
    assert detect_simple_question("Thuế môn bài là gì v") == (CONCEPT, "thue mon bai"), "tiểu từ cuối câu"
    assert detect_simple_question("thuế là gì vậy ạ?") == (CONCEPT, "thue")
    assert detect_simple_question("khái niệm hoá đơn điện tử") == (CONCEPT, "hoa don dien tu")
    assert detect_simple_question("xin chào") == (SMALL_TALK, None)

    def labels(**changed: object) -> dict:
        one = {"cau_tim": "Thuế TNCN?", "y_dinh": "dinh_muc", "doi_tuong": "", "sac_thue": "TNCN"}
        return {"loai": "thue", "hoi_tiep": False, "cau_tim": " Thuế  TNCN? ", "cac_y": [one], "tien_de": "",
                "thieu": ""} | changed

    analysis = read_analysis({"loai": "ung_dung", "cau_tim": "", "cac_y": []}, "sao trả lời lâu vậy")
    assert (analysis.kind, analysis.search_parts) == (ABOUT_APP, ["sao trả lời lâu vậy"])
    analysis = read_analysis(labels(), "tncn bn")
    assert (analysis.kind, analysis.search_text, analysis.search_parts) == (TAX_QUESTION, "Thuế TNCN?", ["Thuế TNCN?"])
    assert read_analysis(labels(cau_tim="Thuế TNCN,ร"), "tncn bn").search_text == "Thuế TNCN,", "bỏ ký tự lạ"
    assert read_analysis(labels(cau_tim=""), "tncn bn").search_text == "tncn bn", "không viết lại → câu gốc"
    december, first_quarter = date(2026, 12, 28), date(2026, 3, 31)
    assert inherited_as_of("Còn quý 4 thì sao?", first_quarter, december) == december, "quý 4/2026 đang chứa hôm nay"
    assert inherited_as_of("Còn quý 2 thì sao?", first_quarter, december) == date(2026, 6, 30)
    assert inherited_as_of("Còn quý 1 thì sao?", december, december) == date(2027, 3, 31)
    assert inherited_as_of("Mức phạt là bao nhiêu?", first_quarter, december) == first_quarter
    invented = read_analysis(labels(cau_tim="Hộ kinh doanh thu 100 triệu nộp gì?"), "hkd nộp thuế ntn")
    assert invented.search_text == "hkd nộp thuế ntn", "con số model tự thêm → bỏ bản viết lại"
    follow = read_analysis(labels(cau_tim="Chậm 100 ngày khai thuế phạt bao nhiêu?", hoi_tiep=True), "còn 100 ngày",
                           "Chậm 75 ngày phạt bao nhiêu?")
    assert follow.search_text.startswith("Chậm 100") and follow.follow_up, "số của tin nhắn, câu trước thì được"
    assert not read_analysis(labels(hoi_tiep=True), "tncn bn").follow_up, "không có lượt trước thì không hỏi tiếp"
    parts = [{"cau_tim": text, "y_dinh": "khac", "doi_tuong": "", "sac_thue": ""}
             for text in ["Chi phí được trừ", " Chi phí  được trừ", "", "Phạt 20 triệu", "Khai bổ sung"]]
    split = read_analysis(labels(cac_y=parts), "chi phí nào được trừ, khai bổ sung thế nào, phạt ra sao")
    assert split.search_parts == ["Chi phí được trừ", "Khai bổ sung"], "bỏ ý rỗng, trùng, có số lạ"
    assert len(split.model_parts) == 5, "các ý model tách vẫn ghi lại đủ"
    many = [{"cau_tim": f"Ý {chr(65 + i)}", "y_dinh": "khac", "doi_tuong": "", "sac_thue": ""} for i in range(7)]
    assert len(read_analysis(labels(cac_y=many), "q").search_parts) == MAX_PARTS
    assert split.other_wordings == [], "câu nhiều ý: mỗi ý một câu tìm"
    one_part = labels(cau_tim="Hạn nộp thuế đất là ngày nào?", cac_y=[{"cau_tim": "Thời hạn nộp thuế đất"}])
    assert read_analysis(one_part, "hạn thuế đất").other_wordings == ["hạn thuế đất", "Thời hạn nộp thuế đất"]
    assert read_analysis({**one_part, "hoi_tiep": True}, "còn đất thì sao", "Hạn nộp thuế?").other_wordings == [
        "Thời hạn nộp thuế đất"], "hỏi tiếp: câu gốc không đủ nghĩa"
    assert read_analysis(labels(cac_y=[]), "tncn bn").search_parts == ["Thuế TNCN?"], "không có ý → câu tìm cả câu"
    assert analysis_message("", "alo") == "Tin nhắn: alo"
    assert analysis_message("A?", "còn B?").startswith("Câu trước: A?")
    frame = QuestionFrame("q", TAX_QUESTION, "2026-12-27", "mac_dinh_hom_nay", [], None, "model", "Câu tìm?", ["Câu tìm?"],
                          "khac", model_calls=[{"step": "understand_question"}])
    assert "model_calls" not in frame.saved() and frame.saved()["search_text"] == "Câu tìm?", "khung lưu không kèm lời gọi"
    assert frame.next_turn() == PreviousTurn("Câu tìm?", "2026-12-27")
    print("PASS")


if __name__ == "__main__":
    self_check()
