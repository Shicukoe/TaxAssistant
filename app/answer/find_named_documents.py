"""Văn bản được gọi tên trong câu hỏi: "Thông tư 80/2021/TT-BTC còn hiệu lực không", "Điều 13 Nghị định 125/2020"
(docs/thanh-phan/luong-tra-loi.md, Tìm Điều). Quy tắc, không gọi model.

Tìm theo nội dung không trả lời được loại câu này: số hiệu không nằm trong chữ của Điều, còn văn bản đã hết hiệu lực thì
bị bộ lọc ẩn đi. Ở đây tra thẳng bảng documents:
  - hiệu lực tại mốc, viết thành câu (status_line) — hiện cho người đọc và đưa model làm dữ kiện;
  - nơi cần đọc: chính văn bản (hoặc bản hợp nhất đang dùng) khi còn hiệu lực, văn bản thay nó khi đã hết;
  - Điều được nêu số, khoản tuyên bố thay thế / bãi bỏ.

Chạy bài tự kiểm: python -m app.answer.find_named_documents --check
"""

import re
import sys
from dataclasses import dataclass, field
from datetime import date

import psycopg
from psycopg.rows import dict_row

from app import config
from app.answer.load_articles import (
    FILTER_SQL, FROM_SQL, NEEDS_VALIDITY_CHECK_SQL, REPLACED_BY_SQL, SELECT_COLUMNS, YEAR_ONLY_END_SQL, expiry_note,
)
from app.answer.read_legal_expressions import (
    ARTICLE_MENTION, DOCUMENT_KINDS, document_mentions, remove_diacritics, without_document_mentions,
)

MAX_DOCUMENTS = 3  # số văn bản được gọi tên trong một câu
MAX_ARTICLES = 2  # số Điều được nêu số
# Câu chỉ còn các từ này sau khi bỏ số hiệu → chỉ hỏi hiệu lực của văn bản, không hỏi nội dung
STATUS_WORDS = set(
    "hieu luc con het ap dung bi duoc thay the doi bai bo sua chua da dang moi cu nhat van ban thong tu nghi dinh quyet "
    "luat phap lenh cong hop lien tich so ngay bao gio khi nao hien nay hanh hay roi khong ko k vay a nhi la co thi tu "
    "den bang cai gi nua cho hoi oi the nao thi hanh cua tinh trang ve theo".split())
# so_hieu so ở dạng bỏ dấu, chữ thường, bỏ số 0 đầu: "01/2026/TT-BTC" = "1/2026/tt-btc". Không ghi đuôi ("123/2020") thì
# khớp mọi đuôi, chọn theo loại văn bản sau (pick_documents).
NAMED_SQL = f"""
    select d.id::text as document_id, d.so_hieu, d.loai, lower(f_unaccent(d.loai)) as kind, d.eff_from, d.eff_to,
           d.eff_status_code, {YEAR_ONLY_END_SQL} as year_end, {NEEDS_VALIDITY_CHECK_SQL} as can_kiem_hieu_luc,
           {REPLACED_BY_SQL} as het_hieu_luc,
           (select v.loai || ' ' || v.so_hieu from document_relations r join documents v on v.id = r.from_doc
            where r.relation_type = 'hop_nhat' and r.to_doc = d.id and v.ngay_ban_hanh <= %(as_of)s
              and exists (select 1 from chunks c where c.document_id = v.id)
            order by v.ngay_ban_hanh desc limit 1) as ban_hop_nhat
    from documents d
    where ltrim(lower(f_unaccent(d.so_hieu)), '0') = %(number)s
       or (%(any_suffix)s and ltrim(lower(f_unaccent(d.so_hieu)), '0') like %(number)s || '/%%')
    order by d.ngay_ban_hanh desc nulls last"""
CONSOLIDATED_SQL = """
    select from_doc::text from document_relations where relation_type = 'hop_nhat' and to_doc = any(%s::uuid[])"""
ARTICLE_SQL = f"""
    select {SELECT_COLUMNS} {FROM_SQL}
    where d.id = any(%(documents)s::uuid[]) and p.level = 'dieu' and p.so = %(article)s and {FILTER_SQL}
    order by d.ngay_ban_hanh desc nulls last limit 1"""


@dataclass
class NamedDocuments:
    notes: list[str] = field(default_factory=list)  # câu hiệu lực của từng văn bản được gọi tên
    read_in: list[str] = field(default_factory=list)  # id văn bản cần đọc: chính nó + bản hợp nhất, hoặc văn bản thay nó
    articles: list[dict] = field(default_factory=list)  # Điều được nêu số, cột như kết quả tìm kiếm
    declared_at: list[dict] = field(default_factory=list)  # chỗ tuyên bố hết hiệu lực (add_referenced_articles kéo vào)
    only_status: bool = False  # câu chỉ hỏi hiệu lực, không hỏi nội dung


def is_status_question(text: str) -> bool:
    words = re.findall(r"[a-z0-9]+", remove_diacritics(without_document_mentions(text)))
    return all(word in STATUS_WORDS for word in words)


def named_numbers(text: str) -> list[tuple[str | None, str]]:
    """(loại, số hiệu) đã bỏ dấu, bỏ trùng: "80/2021" và "80/2021/tt-btc" trong cùng câu là một văn bản."""
    found: list[tuple[str | None, str]] = []
    for match in document_mentions(text):
        kind = DOCUMENT_KINDS.get(match["kind"], match["kind"])
        number = match["number"].lstrip("0")
        same = next((i for i, (_, other) in enumerate(found)
                     if other == number or other.startswith(number + "/") or number.startswith(other + "/")), None)
        if same is None:
            found.append((kind, number))
        elif len(number) > len(found[same][1]):
            found[same] = (kind or found[same][0], number)
    return found[:MAX_DOCUMENTS]


def readable_document_number(number: str) -> str:
    """'999/2024/nd-cp' → '999/2024/NĐ-CP'."""
    return re.sub(r"\bND\b", "NĐ", number.upper())


def pick_documents(rows: list[dict], kind: str | None) -> list[dict]:
    """Đúng loại người hỏi ghi thì lấy loại đó; ghi nhầm loại thì vẫn nhận số hiệu."""
    return [row for row in rows if row["kind"] == kind] or rows


def is_in_force(row: dict, as_of: date) -> bool:
    return not (row["het_hieu_luc"] or (row["eff_from"] and row["eff_from"] > as_of)
                or (row["eff_to"] and row["eff_to"] <= as_of) or (row["year_end"] and row["year_end"] <= as_of)
                or (row["eff_status_code"] == "HHL" and row["eff_to"] is None))


def status_line(row: dict, as_of: date) -> str:
    """Một câu về hiệu lực của văn bản tại mốc."""
    name, replaced = f"{row['loai']} {row['so_hieu']}", row["het_hieu_luc"]
    if replaced and replaced.get("loai_quan_he") == "cham_dut":  # khoản thu bị chấm dứt, không phải văn bản bị thay
        note = expiry_note(replaced)
        return f"{name}: {note[0].lower()}{note[1:]}"
    if replaced:
        since = date.fromisoformat(replaced["tu_ngay"])
        exceptions = "; một số quy định còn áp dụng theo ngoại lệ ghi tại đó" if replaced["con_ngoai_le"] else ""
        return (f"{name} đã hết hiệu lực từ {since:%d/%m/%Y}, theo {replaced['vi_tri']} {replaced['theo_loai']} "
                f"{replaced['theo_so_hieu']}{exceptions}")
    if row["eff_from"] and row["eff_from"] > as_of:
        return f"{name} chưa có hiệu lực tại {as_of:%d/%m/%Y}; áp dụng từ {row['eff_from']:%d/%m/%Y}"
    ended = next((day for day in (row["eff_to"], row["year_end"]) if day and day <= as_of), None)
    if ended:
        return f"{name} đã hết hiệu lực từ {ended:%d/%m/%Y}"
    if row["eff_status_code"] == "HHL":
        return f"{name} đã hết hiệu lực (cổng của Bộ Tư pháp không ghi từ ngày nào)"
    since = f" (từ {row['eff_from']:%d/%m/%Y})" if row["eff_from"] else ""
    line = f"{name} còn hiệu lực{' một phần' if row['eff_status_code'] == 'HHL1P' else ''} tại {as_of:%d/%m/%Y}{since}"
    if row["ban_hop_nhat"]:
        line += f"; đã có bản hợp nhất các sửa đổi: {row['ban_hop_nhat']}"
    if row["can_kiem_hieu_luc"]:
        line += "; ban hành đã hơn 10 năm nên cần kiểm lại hiệu lực"
    return line


async def find_named_documents(question: str, search_text: str, as_of_date: str) -> NamedDocuments | None:
    """Văn bản được gọi tên bằng số hiệu trong câu gốc, hoặc trong câu tìm (hỏi tiếp: số hiệu nằm ở câu trước). Không có
    số hiệu nào → None."""
    text = f"{question}\n{search_text}"
    numbers = named_numbers(text)
    if not numbers:
        return None
    as_of = date.fromisoformat(as_of_date)
    named, own = NamedDocuments(
        only_status=is_status_question(question if document_mentions(question) else search_text)), []
    async with await psycopg.AsyncConnection.connect(config.DATABASE_CONNECTION, row_factory=dict_row) as conn:
        for kind, number in numbers:
            cursor = await conn.execute(NAMED_SQL, {"number": number, "any_suffix": number.count("/") == 1,
                                                    "as_of": as_of})
            rows = pick_documents(await cursor.fetchall(), kind)
            if not rows:
                named.notes.append(f"Văn bản số {readable_document_number(number)} không có trong kho dữ liệu")
            if len(rows) > MAX_DOCUMENTS:  # số hiệu văn bản hợp nhất lặp lại mỗi năm ("11/VBHN-BTC") → chỉ bản mới nhất
                rows = rows[:1]
            for row in rows:
                named.notes.append(status_line(row, as_of))
                if is_in_force(row, as_of):
                    own.append(row["document_id"])
                elif replaced := row["het_hieu_luc"]:
                    named.read_in.append(replaced["theo_id"])
                    named.declared_at.append({
                        "document_id": replaced["theo_id"], "vi_tri": replaced["vi_tri"],
                        "ghi_chu": f"nơi tuyên bố {row['loai']} {row['so_hieu']} hết hiệu lực"})
        for documents in (own, named.read_in):
            cursor = await conn.execute(CONSOLIDATED_SQL, (documents,))
            documents += [row["from_doc"] for row in await cursor.fetchall()]
        # số Điều chỉ đúng trong chính văn bản được gọi tên — văn bản thay nó đánh số khác
        for article in list(dict.fromkeys(ARTICLE_MENTION.findall(remove_diacritics(text))))[:MAX_ARTICLES] if own else []:
            row = await (await conn.execute(ARTICLE_SQL, {"documents": own, "article": article,
                                                          "as_of": as_of})).fetchone()
            if row:
                row.pop("uu_tien")
                named.articles.append({**row, "score": 0.0, "nguon": ["dieu_duoc_nhac"]})
    named.read_in = own + named.read_in
    return named


def self_check() -> None:
    assert is_status_question("Thông tư 80/2021/TT-BTC còn hiệu lực không?")
    assert is_status_question("nghị định 123/2020 đã bị thay thế bằng văn bản nào chưa")
    assert not is_status_question("Thông tư 111/2013 về thuế TNCN còn áp dụng không")
    assert not is_status_question("Điều 13 Nghị định 125/2020 phạt bao nhiêu")
    assert named_numbers("Thông tư 80/2021 ... Thông tư 80/2021/TT-BTC, NĐ 01/2026") == \
        [("thong tu", "80/2021/tt-btc"), ("nghi dinh", "1/2026")]
    assert readable_document_number("27/2026/vbhn-nd-btc") == "27/2026/VBHN-NĐ-BTC"
    as_of = date(2026, 12, 28)
    row = {"so_hieu": "80/2021/TT-BTC", "loai": "Thông tư", "eff_from": date(2022, 1, 1), "eff_to": date(2026, 7, 1),
           "eff_status_code": "HHL", "year_end": None, "can_kiem_hieu_luc": False, "ban_hop_nhat": None,
           "het_hieu_luc": {"tu_ngay": "2026-07-01", "theo_loai": "Thông tư", "theo_so_hieu": "89/2026/TT-BTC",
                            "vi_tri": "khoản 3 Điều 99", "con_ngoai_le": False, "loai_quan_he": "bai_bo"}}
    assert not is_in_force(row, as_of) and status_line(row, as_of) == (
        "Thông tư 80/2021/TT-BTC đã hết hiệu lực từ 01/07/2026, theo khoản 3 Điều 99 Thông tư 89/2026/TT-BTC")
    portal_only = {**row, "het_hieu_luc": None}
    assert not is_in_force(portal_only, as_of) and status_line(portal_only, as_of).endswith("hết hiệu lực từ 01/07/2026")
    assert is_in_force(portal_only, date(2026, 6, 30)), "tại mốc cũ vẫn còn hiệu lực"
    current = {**portal_only, "eff_to": None, "eff_status_code": "HHL1P", "ban_hop_nhat": "Văn bản hợp nhất 1/VBHN-BTC"}
    assert is_in_force(current, as_of) and status_line(current, as_of) == (
        "Thông tư 80/2021/TT-BTC còn hiệu lực một phần tại 28/12/2026 (từ 01/01/2022); đã có bản hợp nhất các sửa đổi: "
        "Văn bản hợp nhất 1/VBHN-BTC")
    future = {**current, "eff_from": date(2027, 1, 1)}
    assert not is_in_force(future, as_of) and "chưa có hiệu lực" in status_line(future, as_of)
    assert pick_documents([{"kind": "nghi quyet"}, {"kind": "luat"}], "luat") == [{"kind": "luat"}]
    assert pick_documents([{"kind": "nghi quyet"}], "luat") == [{"kind": "nghi quyet"}], "ghi nhầm loại vẫn nhận số hiệu"
    print("PASS")


if __name__ == "__main__":
    if "--check" in sys.argv:
        self_check()
