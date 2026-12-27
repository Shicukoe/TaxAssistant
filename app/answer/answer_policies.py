"""Bảng chính sách theo ý định của câu hỏi (docs/thanh-phan/luong-tra-loi.md — Ý định của câu hỏi).

Ý định nhận bằng quy tắc theo dạng câu (quy tắc bất biến số 12), không gọi model, trên câu hỏi đã viết lại đủ chữ
(frame_question, `cau_tim`). Lời gọi phân tích cũng ghi ý định cho từng ý (`y_dinh`, enum = các ý định ở đây) — chỉ
để ghi lại, chưa thay quy tắc. Mỗi ý định có: một dòng gợi ý mềm cho câu đầu trong prompt — văn phong do model tự viết —
và một phép kiểm câu đầu có trả lời thẳng không (guardrail b3, docs/danh-gia.md — chế độ đo, chưa chặn).
Thêm ý định = thêm một dòng vào POLICIES, không viết if/else ở chỗ khác.

Chạy bài tự kiểm: python -m app.answer.answer_policies --check
"""

import re
from dataclasses import dataclass
from typing import Callable

from app.answer.read_legal_expressions import SHORT_DATE, LONG_DATE, find_quantities, remove_diacritics

CONFIRMATION = re.compile(r"\b(?:co phai|phai khong|dung khong|dung hay sai|co dung)\b")
# "có … không", "được … không" ở cuối câu — câu đã viết đủ chữ (frame_question), không còn "k", "ko"
YES_NO = re.compile(r"\b(?:co|duoc|phai|can|bi)\b.{1,200}\b(?:khong|chua)\s*\??$")
CONFIRMATION_OPENINGS = ("Đúng", "Chưa đúng", "Sai", "Có", "Không", "Chưa đủ căn cứ")
DURATION = re.compile(r"\b\d+\s*(?:ngay|thang|nam|quy)\b|\bngay \d|\bcham nhat|\bhang (?:thang|quy|nam)\b")


def has_number(text: str) -> bool:
    return bool(find_quantities(text)) or bool(re.search(r"\d", text))


def has_date_or_period(text: str) -> bool:
    plain = remove_diacritics(text)
    return bool(SHORT_DATE.search(text) or LONG_DATE.search(text) or DURATION.search(plain))


@dataclass(frozen=True)
class Policy:
    intent: str
    matches: Callable[[str], bool]  # câu hỏi đã bỏ dấu
    first_sentence_hint: str  # dòng hướng dẫn trong prompt
    answers_directly: Callable[[str], bool]  # câu đầu tra_loi có trả lời thẳng không


# Thứ tự là thứ tự ưu tiên: dòng đầu khớp thì dùng dòng đó.
POLICIES = [
    # Chỉ câu hỏi có / không thật sự — câu không có từ để hỏi (than phiền, câu cụt) không bị ép vào đây
    Policy("xac_nhan",
           lambda q: bool(CONFIRMATION.search(q) or YES_NO.search(q)),
           "Câu hỏi dạng có / không: nói có hay không (hoặc đúng / chưa đúng) ngay đầu câu, rồi nói ngắn vì sao.",
           lambda answer: answer.strip().startswith(CONFIRMATION_OPENINGS)),
    Policy("muc_phat",
           lambda q: bool(re.search(r"\bphat\b", q)) and bool(re.search(r"bao nhieu|muc|the nao|nhu the nao|ra sao", q)),
           "Câu hỏi về mức phạt: nêu mức tiền phạt của trường hợp trong câu hỏi ngay câu đầu.",
           has_number),
    Policy("thoi_han",
           # "gia hạn nộp" không phải hỏi ngày cuối của thời hạn
           lambda q: bool(re.search(r"\b(?:thoi han|(?<!gia )han (?:cuoi|chot|nop|khai)|khi nao|ngay nao|luc nao|"
                                    r"bao gio|thoi diem|cham nhat)\b", q)),
           "Câu hỏi về thời hạn / thời điểm: nêu ngày hoặc thời hạn ngay câu đầu.",
           has_date_or_period),
    Policy("ho_so_dieu_kien",
           lambda q: bool(re.search(r"\b(?:ho so|giay to|dieu kien|gom nhung|bao gom|truong hop nao|nhung truong hop|"
                                    r"nhung khoan|(?:khoan|thue|phi) nao)\b", q)),
           "Câu hỏi hỏi danh sách (hồ sơ, điều kiện, trường hợp): nêu ngắn các mục chính.",
           lambda answer: len(answer.strip()) > 0),
    Policy("dinh_muc",
           lambda q: bool(re.search(r"\b(?:bao nhieu|muc|ty le|thue suat|nguong)\b", q)),
           "Câu hỏi về con số (thuế suất, mức, ngưỡng): nêu con số ngay câu đầu.",
           has_number),
    # Sau các ý định trên: "Điều kiện khấu trừ … là gì" hỏi danh sách, "Mức phạt … là gì" hỏi con số
    Policy("dinh_nghia",
           lambda q: bool(re.search(r"\b(?:la gi|la cai gi|nghia la gi|khai niem|dinh nghia|the nao la|duoc hieu)\b", q)),
           "Câu hỏi khái niệm: câu đầu nói nó là gì theo căn cứ; khoản đó đã bãi bỏ hay đổi tên thì nói ngay sau, "
           "không thay cho định nghĩa.",
           lambda answer: len(answer.strip()) > 0),
    Policy("khac", lambda q: True, "Trả lời thẳng câu hỏi ngay câu đầu.", lambda answer: len(answer.strip()) > 0),
]
BY_INTENT = {policy.intent: policy for policy in POLICIES}


def detect_intent(question: str) -> str:
    plain = " ".join(remove_diacritics(question).split())
    return next(policy.intent for policy in POLICIES if policy.matches(plain))


def self_check() -> None:
    cases = {
        "Ngày 2/11 có phải là hạn cuối nộp thuế sử dụng đất phi nông nghiệp không?": "xac_nhan",
        "Doanh nghiệp có tổng doanh thu dưới 500 triệu đồng một năm có phải nộp thuế không": "xac_nhan",
        "Hộ kinh doanh có được giảm thuế không?": "xac_nhan",
        "Năm 2026 có chính sách gia hạn nộp thuế giá trị gia tăng, thuế thu nhập cá nhân và thuế thu nhập doanh nghiệp "
        "không?": "xac_nhan",
        "sao trả lời lâu vậy": "khac",
        "Có phải hộ kinh doanh doanh thu 500 triệu không phải nộp thuế?": "xac_nhan",
        "Tiền lương, tiền công có phải chịu thuế thu nhập cá nhân không?": "xac_nhan",
        "Nộp hồ sơ khai thuế chậm 75 ngày thì bị phạt bao nhiêu?": "muc_phat",
        "Sử dụng hóa đơn không hợp pháp bị phạt thế nào?": "muc_phat",
        "Hạn chót nộp tờ khai thuế theo quý là ngày nào?": "thoi_han",
        "Khi bán hàng hóa thì phải lập hóa đơn vào thời điểm nào?": "thoi_han",
        "Hồ sơ hoàn thuế giá trị gia tăng gồm những giấy tờ gì?": "ho_so_dieu_kien",
        "Doanh nghiệp được gia hạn nộp thuế trong những trường hợp nào?": "ho_so_dieu_kien",
        "Thuế suất thuế thu nhập doanh nghiệp phổ thông hiện nay là bao nhiêu?": "dinh_muc",
        "Tiền chậm nộp thuế được tính bao nhiêu phần trăm mỗi ngày?": "dinh_muc",
        "Thuế môn bài là gì v": "dinh_nghia",
        "Hóa đơn điện tử là gì?": "dinh_nghia",
        "Điều kiện để được khấu trừ thuế giá trị gia tăng đầu vào là gì?": "ho_so_dieu_kien",
        "Công ty có doanh thu 950 triệu đồng phải nộp các khoản nào?": "ho_so_dieu_kien",
        "Doanh nghiệp phải nộp các loại thuế, phí nào?": "ho_so_dieu_kien",
    }
    for question, intent in cases.items():
        assert detect_intent(question) == intent, (question, detect_intent(question))
    assert BY_INTENT["xac_nhan"].answers_directly("Đúng. Hạn cuối là thứ Hai, 02/11/2026.")
    assert not BY_INTENT["xac_nhan"].answers_directly("Theo Điều 21, hạn nộp là ngày 31/10.")
    assert BY_INTENT["muc_phat"].answers_directly("Bị phạt từ 8 đến 15 triệu đồng.")
    assert not BY_INTENT["muc_phat"].answers_directly("Bị phạt tiền theo quy định.")
    assert BY_INTENT["thoi_han"].answers_directly("Chậm nhất là ngày cuối cùng của tháng đầu quý sau.")
    print("PASS")


if __name__ == "__main__":
    self_check()
