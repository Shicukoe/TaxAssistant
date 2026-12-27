"""Chỗ duy nhất dựng câu trả lời để hiện (docs/architecture.md, Thư mục):

- render_answer: bản chữ lưu vào answers.text (cũng in ra ở chat_in_terminal);
- answer_view: dữ liệu gửi trình duyệt khi vừa trả lời xong (từ state của luồng trả lời);
- turn_view: cùng dạng đó cho một lượt đã lưu (từ database), để trình duyệt dựng bằng một hàm.
Trình duyệt dựng bằng textContent, không chèn HTML. Đổi cách trình bày câu trả lời chỉ sửa ở đây và static/hoi.js.

Chạy bài tự kiểm: python -m app.answer.present_answer --check
"""

from urllib.parse import quote

from app.answer.call_model import PROVIDER_NAMES
from app.answer.frame_question import NOT_TAX_KINDS
from app.answer.load_articles import provision_anchor

# Dòng cảnh báo trong answers.text — web đọc lại khi mở cuộc hội thoại cũ (saved_unverified_numbers).
UNVERIFIED_NUMBERS_LINE = "⚠ Con số chưa có căn cứ trong đoạn trích: "
# Căn cứ hiện cho người đọc: trích dẫn đã kiểm, hoặc chỉ số hiệu + link (chữ OCR, văn bản cách ly)
SHOWN_STATES = ("dat", "bo_chu_ocr", "bo_cach_ly")


def is_dropped(citation: dict) -> bool:
    """Trích dẫn bị bỏ vì không khớp nguyên văn hoặc trỏ tới đoạn không có."""
    return citation["trang_thai"].startswith("bo_khong") or citation["trang_thai"] == "bo_doan_khong_ton_tai"


def render_answer(state: dict, draft: dict, citations: list[dict], unverified_numbers: list[str],
                  has_cause: bool) -> str:
    """Bản chữ: mốc, kết luận, cảnh báo con số, các căn cứ."""
    lines = [f"Áp dụng tại mốc: {state['as_of_date']}"]
    if not has_cause:
        lines.append("KHÔNG CÓ CĂN CỨ trong dữ liệu đã tìm.")
    lines.append(draft.get("ket_luan", ""))
    if unverified_numbers:
        lines.append(UNVERIFIED_NUMBERS_LINE + ", ".join(unverified_numbers))
    for citation in citations:
        if citation["trang_thai"] == "dat":
            warning = " [cần kiểm hiệu lực — văn bản cũ, cổng ghi còn hiệu lực]" if citation.get("can_kiem_hieu_luc") else ""
            warning = f" [{citation['het_hieu_luc']}]" if citation.get("het_hieu_luc") else warning
            lines.append(f"- {citation['vi_tri']} {citation['loai']} {citation['so_hieu']}{warning}: \"{citation['trich_dan']}\"")
        elif citation["trang_thai"] == "bo_chu_ocr":
            lines.append(f"- {citation['so_hieu']} (bản scan — xem bản gốc: {citation['link']})")
        elif citation["trang_thai"] == "bo_cach_ly":
            lines.append(f"- {citation['so_hieu']} (chữ đang chờ kiểm tay, chưa trích được — xem bản gốc: {citation['link']})")
    if dropped := sum(is_dropped(c) for c in citations):
        lines.append(f"({dropped} trích dẫn bị bỏ vì không khớp nguyên văn)")
    return "\n".join(lines)


def saved_unverified_numbers(answer_text: str) -> list[str]:
    """Con số chưa có căn cứ của câu trả lời đã lưu — đọc lại từ dòng cảnh báo trong answers.text."""
    for line in answer_text.splitlines():
        if line.startswith(UNVERIFIED_NUMBERS_LINE):
            return line.removeprefix(UNVERIFIED_NUMBERS_LINE).split(", ")
    return []


def legacy_conclusion(text: str) -> str:
    """Câu trả lời lưu trước migration 008 chỉ có answers.text (bản chữ: mốc, kết luận, căn cứ) → lấy phần kết luận."""
    skipped = ("Áp dụng tại mốc", "KHÔNG CÓ CĂN CỨ", "- ", "⚠", "(")
    kept, inside_quote = [], False
    for line in text.splitlines():
        if line.startswith("- "):  # dòng căn cứ — đoạn trích có thể kéo sang các dòng sau tới dấu " đóng
            inside_quote = not line.rstrip().endswith('"')
        elif inside_quote:
            inside_quote = not line.rstrip().endswith('"')
        elif not line.startswith(skipped):
            kept.append(line)
    return "\n".join(kept).strip()


def vn_date(value) -> str:
    """'2026-12-31' hoặc date → '31/12/2026'."""
    text = str(value or "")[:10]
    return f"{text[8:10]}/{text[5:7]}/{text[:4]}" if len(text) == 10 else text


def citation_link(citation: dict) -> str | None:
    """Link tới đúng khoản / điểm được trích trong trang văn bản: neo dựng từ nhãn vị trí (load_articles.provision_anchor),
    nên câu trả lời cũ vẫn tới đúng chỗ sau khi pipeline nạp lại văn bản. Căn cứ chỉ có số hiệu (OCR, cách ly) → trang
    văn bản. Căn cứ lưu theo định dạng cũ (không có document_id) → không có link."""
    document_id = citation.get("document_id")
    if not document_id:
        return None
    # số hiệu đi kèm: văn bản được nạp lại thì có mã mới, trang văn bản tìm lại theo số hiệu (server.document_page)
    page = f"/van-ban/{document_id}" + (f"?so_hieu={quote(citation['so_hieu'])}" if citation.get("so_hieu") else "")
    if citation.get("trang_thai") == "dat" and citation.get("vi_tri"):
        return f"{page}#{provision_anchor(citation['vi_tri'])}"
    return page


def citation_view(citation: dict) -> dict:
    """Một căn cứ để hiện: trích dẫn đã kiểm (có link tới đúng khoản) hoặc căn cứ chỉ có số hiệu + link."""
    link = citation_link(citation)
    return {"trang_thai": citation["trang_thai"], "vi_tri": citation.get("vi_tri"), "loai": citation.get("loai"),
            "so_hieu": citation.get("so_hieu"), "tieu_de": citation.get("tieu_de"), "trich_dan": citation.get("trich_dan"),
            # câu dẫn của khoản chứa điểm được trích (check_answer.lead_in) — đọc cùng đoạn trích, cũng là chữ gốc
            "cau_dan": (citation.get("cau_dan") or [None])[-1] if (citation.get("ma") or "").count(".") == 2 else None,
            "link": link,
            "can_kiem_hieu_luc": citation.get("can_kiem_hieu_luc", False),
            "het_hieu_luc": citation.get("het_hieu_luc")}


def result_view(*, small_talk: bool, answer_id, rating: dict | None, as_of, context: str | None, has_cause: bool,
                conclusion: str, unverified_numbers: list[str], citations: list[dict],
                fallback_note: str | None = None, written_by: str | None = None) -> dict:
    """Dạng chung của một câu trả lời gửi trình duyệt. fallback_note: câu trả lời do model dự phòng viết — lý do không
    dùng được nơi gọi trước; written_by: nơi đã viết (call_model.PROVIDER_NAMES)."""
    views = [citation_view(c) for c in citations]
    return {
        "chao_hoi": small_talk, "answer_id": answer_id, "danh_gia": rating, "moc": vn_date(as_of),
        "ngu_canh": context, "co_can_cu": has_cause, "ket_luan": conclusion,
        "model_du_phong": f"Viết bằng model dự phòng {PROVIDER_NAMES.get(written_by, written_by)} ({fallback_note})"
                          if fallback_note else None,
        "con_so_chua_can_cu": unverified_numbers,
        "can_cu": [c for c in views if c["trang_thai"] in SHOWN_STATES],
        "so_trich_dan_bi_bo": sum(is_dropped(c) for c in views),
    }


def answer_view(state: dict) -> dict:
    """Câu trả lời vừa xong, từ state của luồng trả lời. Hỏi nối tiếp → ghi ngữ cảnh mang từ lượt trước."""
    carried = state.get("label_source") == "luot_truoc"
    context = (" · ".join(state.get("tax_types") or []) + f" · mốc {vn_date(state.get('as_of_date'))}"
               if carried else None)
    return result_view(
        small_talk=state.get("question_kind") in NOT_TAX_KINDS, answer_id=state.get("answer_id"), rating=None,
        as_of=state.get("as_of_date"), context=context, has_cause=state.get("has_cause", False),
        conclusion=(state.get("draft") or {}).get("ket_luan", ""),
        unverified_numbers=state.get("unverified_numbers", []), citations=state.get("citations", []),
        fallback_note=next(iter(state.get("write_usage") or []), {}).get("fallback_reason"),
        written_by=next(iter(state.get("write_usage") or []), {}).get("provider"))


def turn_view(row: dict) -> dict:
    """Một lượt đã lưu (read_library.load_thread_turns) → cùng dạng với kết quả trực tiếp."""
    return {"cau_hoi": row["cau_hoi"], "giay": None, "ket_qua": result_view(
        small_talk=row["kind"] in NOT_TAX_KINDS, answer_id=row["answer_id"],
        rating={"nhan": row["verdict"], "ghi_chu": row["note"]} if row["verdict"] else None,
        as_of=row["as_of_date"], context=None, has_cause=row["has_cause"],
        conclusion=row["ket_luan"] or legacy_conclusion(row["tra_loi"]),
        unverified_numbers=saved_unverified_numbers(row["tra_loi"] or ""), citations=row["citations"] or [])}


def self_check() -> None:
    saved = render_answer({"as_of_date": "2026-10-23"}, {"ket_luan": "Phạt 8–25 triệu"}, [], ["25.000.000", "90"], True)
    assert saved_unverified_numbers(saved) == ["25.000.000", "90"], "mở lại cuộc hội thoại vẫn thấy cảnh báo"
    assert saved_unverified_numbers("Áp dụng tại mốc: 2026-10-23\nPhạt 8 triệu") == []
    citation = {"trang_thai": "dat", "vi_tri": "khoản 3 Điều 13", "loai": "Nghị định", "so_hieu": "125/2020/NĐ-CP",
                "trich_dan": "Phạt tiền từ 5.000.000 đồng", "link": "https://x", "document_id": "abc", "chunk_id": 7}
    text = render_answer({"as_of_date": "2026-10-23"}, {"ket_luan": "Phạt 5–8 triệu"},
                         [citation, {"trang_thai": "bo_khong_khop"}], [], True)
    assert legacy_conclusion(text) == "Phạt 5–8 triệu", "bản chữ cũ → chỉ lấy kết luận"
    assert vn_date("2026-12-31") == "31/12/2026" and vn_date(None) == ""
    state = {"question_kind": "tra_cuu", "as_of_date": "2026-10-23", "has_cause": True, "answer_id": 3,
             "draft": {"ket_luan": "Phạt 5–8 triệu"}, "citations": [citation, {"trang_thai": "bo_khong_khop"}]}
    live = answer_view(state)
    assert live["can_cu"][0]["link"] == "/van-ban/abc?so_hieu=125/2020/N%C4%90-CP#khoan-3-dieu-13", \
        "link tới đúng khoản, kèm số hiệu để tìm lại văn bản đã nạp lại"
    assert citation_link({"trang_thai": "bo_chu_ocr", "document_id": "abc"}) == "/van-ban/abc"
    assert citation_link({"trang_thai": "dat", "vi_tri": "Điều 1"}) is None, "định dạng cũ, không có document_id"
    assert live["so_trich_dan_bi_bo"] == 1 and live["moc"] == "23/10/2026" and live["ngu_canh"] is None
    row = {"cau_hoi": "q", "kind": "tra_cuu", "answer_id": 3, "verdict": None, "note": None, "as_of_date": "2026-10-23",
           "has_cause": True, "ket_luan": "Phạt 5–8 triệu", "tra_loi": text, "citations": state["citations"]}
    assert turn_view(row)["ket_qua"] == live, "lượt đã lưu và kết quả trực tiếp cùng một dạng"
    print("PASS")


if __name__ == "__main__":
    self_check()
