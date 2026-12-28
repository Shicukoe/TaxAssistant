"""Hai nhánh cho câu hỏi đơn giản (docs/thanh-phan/luong-tra-loi.md — rẽ nhánh theo loại câu hỏi):

- chào hỏi, nói về chính trợ lý, ngoài phạm vi thuế → câu trả lời mẫu theo loại, không tìm, không gọi model viết;
- khái niệm ("thuế là gì") → tra thẳng khoản "<thuật ngữ> là …" trong Điều "Giải thích từ ngữ" hoặc Điều mang
  đúng tên khái niệm, của văn bản dùng
  được tại mốc hỏi; kết luận chính là câu định nghĩa, rồi đi tiếp kiểm trích dẫn như mọi câu trả lời.
  Không thấy → luồng tìm thường (answer_question).
Cả hai không gọi model nên trả lời gần như tức thì.
"""

import re

import psycopg
from psycopg.rows import dict_row

from app import config
from app.answer.frame_question import ABOUT_APP, OUT_OF_SCOPE, SMALL_TALK
from app.answer.load_articles import AUTHORITY_WEIGHT_SQL, NEEDS_VALIDITY_CHECK_SQL, NOT_ENDED_SQL, REPLACED_BY_SQL
from app.answer.read_legal_expressions import NUMBER_PREFIX

# Câu mẫu không xưng hô — cùng giọng với tầng viết (docs/thanh-phan/luong-tra-loi.md, Viết)
SMALL_TALK_ANSWER = (
    "Xin chào. Đây là trợ lý tra cứu pháp luật thuế. Cứ hỏi một câu về thuế, ví dụ \"Nộp hồ sơ khai thuế chậm 61 ngày bị "
    "phạt bao nhiêu?\" hoặc \"Thuế là gì?\". Mỗi câu trả lời đều trích nguyên văn Điều luật và ghi mốc thời gian áp dụng."
)
# Tin nhắn không phải câu hỏi thuế (frame_question, lời gọi phân tích) — guardrail h, docs/danh-gia.md
FALLBACK_ANSWERS = {
    SMALL_TALK: SMALL_TALK_ANSWER,
    ABOUT_APP: (
        "Cảm ơn đã góp ý. Mỗi câu thường mất khoảng 15 giây: tìm Điều luật, viết câu trả lời rồi kiểm từng trích dẫn với "
        "văn bản gốc. Nếu gặp lỗi, vui lòng báo người quản trị. Có thể hỏi tiếp về thuế ngay tại đây."
    ),
    OUT_OF_SCOPE: (
        "Câu này nằm ngoài phạm vi tra cứu. Trợ lý chỉ trả lời về pháp luật thuế Việt Nam: thuế, phí, lệ phí, hoá đơn, "
        "kê khai, nộp thuế, xử phạt, tiền sử dụng đất. Ví dụ: \"Hộ kinh doanh doanh thu 500 triệu một năm có phải nộp "
        "thuế không?\""
    ),
}
# Không có căn cứ (guardrail d): nói thật, không hiện chữ model đoán
NO_BASIS_ANSWER = (
    "Chưa tìm thấy quy định khớp với câu hỏi này trong dữ liệu. Nên hỏi rõ hơn: ai (cá nhân, hộ kinh doanh, doanh "
    "nghiệp), loại thuế nào, tình huống cụ thể ra sao."
)

# Khoản/điểm mở đầu bằng "<thuật ngữ> là" trong Điều tên "Giải thích từ ngữ"; cùng bộ lọc dùng được như tìm kiếm.
DEFINITION_SQL = f"""
    select ch.id as chunk_id, d.id::text as document_id, d.so_hieu, d.tieu_de, d.loai, d.text_origin, d.source_url,
           a.level as dieu_level, a.so as dieu_so, a.ten as dieu_ten, k.text as dinh_nghia,
           {NEEDS_VALIDITY_CHECK_SQL} as can_kiem_hieu_luc, {REPLACED_BY_SQL} as het_hieu_luc,
           null::text as ly_do_cach_ly, 1.0 as score
    from provisions k
    join provisions a on a.id = k.parent_id and a.level = 'dieu'
    join chunks ch on ch.dieu_provision_id = a.id
    join documents d on d.id = k.document_id
    where k.level in ('khoan', 'diem')
      -- Điều "Giải thích từ ngữ", hoặc Điều mang đúng tên khái niệm: Luật Quản lý thuế 108/2025 đặt
      -- "Điều … Hóa đơn điện tử", khoản 1 "Hóa đơn điện tử là …"
      and (lower(f_unaccent(a.ten)) like 'giai thich tu ngu%%' or lower(f_unaccent(a.ten)) = %(term)s)
      and lower(f_unaccent(k.text)) ~ %(pattern)s
      and d.text_origin = 'native'
      and not exists (select 1 from quarantined_documents qd where qd.document_id = d.id)
      and d.content_matches_number is not false
      and (d.eff_from is null or d.eff_from <= %(as_of)s)
      and {NOT_ENDED_SQL}
      and (d.doc_group <> 'VBHN' or d.ngay_ban_hanh is null or d.ngay_ban_hanh <= %(as_of)s)
      -- định nghĩa mới chưa tới ngày áp dụng (bảng amendments) → bản hợp nhất trước, hoặc văn bản gốc
      and not exists (select 1 from amendments am join chunk_positions kp on kp.chunk_id = am.chunk_id
                      where am.chunk_id = ch.id and kp.provision_id = k.id and am.eff_from > %(as_of)s
                        and am.char_start < kp.char_end and am.char_end > kp.char_start)
    -- tên cột tự đặt không dùng được trong biểu thức ORDER BY → lặp lại biểu thức
    order by {REPLACED_BY_SQL} is not null, can_kiem_hieu_luc, {AUTHORITY_WEIGHT_SQL} desc, d.ngay_ban_hanh desc nulls last
    limit 1"""


def small_talk_answer(kind: str) -> str:
    """Câu trả lời mẫu cho tin nhắn không phải câu hỏi thuế (chào, nói về trợ lý, ngoài phạm vi)."""
    return FALLBACK_ANSWERS.get(kind, SMALL_TALK_ANSWER)


async def look_up_definition(term: str, as_of_date: str) -> tuple[dict, dict] | None:
    """Định nghĩa trong luật: (Điều chứa định nghĩa, bản nháp có kết luận là câu định nghĩa nguyên văn). Không thấy →
    None, answer_question chuyển sang tìm thường."""
    # Đã bỏ dấu và chỉ còn [a-z0-9 ] (detect_simple_question) — an toàn để ghép vào biểu thức chính quy.
    pattern = rf"^\s*(\d+(\.\d+)*[.)]|[a-z][)/.])?\s*{re.escape(term)}\s+(la|duoc hieu la)\s"
    async with await psycopg.AsyncConnection.connect(config.DATABASE_CONNECTION, row_factory=dict_row) as conn:
        row = await (await conn.execute(DEFINITION_SQL, {"pattern": pattern, "term": term, "as_of": as_of_date})).fetchone()
    if row is None:
        return None
    definition = row.pop("dinh_nghia")
    sentence = NUMBER_PREFIX.sub("", definition, count=1)
    return row, {"co_can_cu": True, "ket_luan": sentence, "can_cu": [{"doan": 1, "trich_dan": definition}]}
