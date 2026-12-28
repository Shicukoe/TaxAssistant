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
    ARTICLE_MENTION, DOCUMENT_KINDS, DocumentMention, document_mentions, remove_diacritics, without_document_mentions,
)

MAX_DOCUMENTS = 5  # số văn bản được gọi tên trong một câu
MAX_ARTICLES = 2  # số Điều được nêu số
CONSOLIDATED = "van ban hop nhat"
# Chỉ hỏi hiệu lực của văn bản khi câu có từ về hiệu lực (STATUS_CUE), và bỏ số hiệu đi thì chỉ còn các từ dưới đây.
# "Thông tư 80/2021 có gì mới", "còn Nghị định 125/2020?" là hỏi nội dung.
STATUS_CUE = re.compile(
    r"\b(?:hieu luc|het han|(?:con|dang) (?:duoc )?(?:ap dung|dung|xai)|ap dung (?:tu|den|nua|khong|ko|chua)|thay the"
    r"|(?:bi|duoc|da) (?:thay|bo|sua)|thay (?:doi|bang)|bai bo|sua doi|hien hanh)\b")
STATUS_WORDS = set(
    "hieu luc con het han ap dung xai bi duoc thay the doi bai bo sua chua da dang moi cu nhat van ban thong tu nghi dinh "
    "quyet luat phap lenh cong hop lien tich so ngay thang nam bao gio khi nao hien nay hanh hay roi khong ko k vay a nhi "
    "la co thi tu den bang cai gi nua cho hoi oi the thi hanh cua tinh trang ve theo toi sau truoc va luc".split())
# Chữ nối số Điều với văn bản viết liền sau ("Điều 13 của Nghị định 125/2020") và viết liền trước ("Nghị định 125/2020
# khoản 2 Điều 13"). Dấu phẩy phía sau chỉ là chữ nối khi không có văn bản liền trước.
ARTICLE_OF_NEXT = re.compile(r"\s*(?:cua|tai|trong|thuoc|theo)?\s*")
ARTICLE_OF_PREVIOUS = re.compile(r"[\s,(:]*(?:(?:diem|khoan)\s+\w+[\s,]*)*")
# Số hiệu so ở dạng bỏ dấu, chỉ giữ chữ cái, chữ số và "/", bỏ số 0 đầu: "01/2026/TT-BTC", "1/2026/tt btc" cùng là
# "1/2026/ttbtc" (kho có cả "02/2020/ TT-BCT", và "51/2025/TT-BTС" với chữ С của bảng Kirin → translate). Lấy cả lời tuyên bố có hiệu lực sau mốc: hỏi về năm cũ vẫn cần biết văn
# bản hết hiệu lực từ ngày nào.
NAMED_SQL = f"""
    select * from (
        select d.id::text as document_id, d.so_hieu, d.loai, lower(f_unaccent(d.loai)) as kind, d.ngay_ban_hanh,
               d.eff_from, d.eff_to, d.eff_status_code, {YEAR_ONLY_END_SQL} as year_end,
               {NEEDS_VALIDITY_CHECK_SQL} as can_kiem_hieu_luc,
               {REPLACED_BY_SQL.replace("%(as_of)s", "'infinity'::date")} as het_hieu_luc,
               ltrim(regexp_replace(translate(lower(f_unaccent(d.so_hieu)), 'сртвн', 'cptbh'), '[^a-z0-9/]', '', 'g'),
                     '0') as number_key,
               (select v.loai || ' ' || v.so_hieu from document_relations r join documents v on v.id = r.from_doc
                where r.relation_type = 'hop_nhat' and r.to_doc = d.id and v.ngay_ban_hanh <= %(as_of)s
                  and exists (select 1 from chunks c where c.document_id = v.id)
                order by v.ngay_ban_hanh desc limit 1) as ban_hop_nhat
        from documents d) named
    where number_key = %(key)s or number_key like %(pattern)s
    order by ngay_ban_hanh desc nulls last"""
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
    rest = remove_diacritics(without_document_mentions(text))
    return bool(STATUS_CUE.search(rest)) and all(
        word in STATUS_WORDS or word.isdigit() for word in re.findall(r"[a-z0-9]+", rest))


def number_key(number: str) -> str:
    """Số hiệu ở dạng để so, giống cột number_key của NAMED_SQL."""
    return re.sub(r"[^a-z0-9/]", "", number).lstrip("0")


def mention_kind(mention: DocumentMention) -> str | None:
    """Loại người hỏi ghi, không ghi thì đọc từ đuôi số hiệu: "80/2021/tt-btc" → "thong tu"."""
    suffix = mention.number.split("/")[-1]
    return mention.kind or next((kind for start, kind in DOCUMENT_KINDS.items() if suffix.startswith(start)), None)


def is_same_kind(one: str | None, other: str | None) -> bool:
    """Thiếu loại, hoặc loại này là cách gọi tắt của loại kia ("luật" — "bộ luật", "thông tư" — "thông tư liên tịch")."""
    return not one or not other or one in other or other in one


def distinct_mentions(mentions: list[DocumentMention]) -> list[DocumentMention]:
    """Bỏ chỗ nhắc lại: "80/2021" và "80/2021/tt-btc" trong cùng câu là một văn bản, giữ dạng ghi đủ hơn."""
    found: list[DocumentMention] = []
    for mention in mentions:
        same = next((i for i, other in enumerate(found) if is_same_mention(mention, other)), None)
        if same is None:
            found.append(mention)
        elif len(mention.number) > len(found[same].number):
            found[same] = mention
    return found[:MAX_DOCUMENTS]


def is_same_mention(one: DocumentMention, other: DocumentMention) -> bool:
    short, long = sorted((number_key(one.number), number_key(other.number)), key=len)
    return (short == long or long.startswith(short + "/")) and is_same_kind(mention_kind(one), mention_kind(other))


def named_articles(text: str, mentions: list[DocumentMention]) -> list[tuple[str, DocumentMention]]:
    """(số Điều, văn bản của nó): văn bản viết liền sau ("Điều 13 của Nghị định 125/2020"), không có thì văn bản đứng
    trước gần nhất ("Nghị định 125/2020 Điều 13"), rồi tới văn bản đầu tiên phía sau."""
    plain, found = remove_diacritics(text), []
    for match in ARTICLE_MENTION.finditer(plain):
        after = next((m for m in mentions if m.start >= match.end()), None)
        before = next((m for m in reversed(mentions) if m.end <= match.start()), None)
        gap = plain[match.end():after.start] if after else ""
        if after and ARTICLE_OF_NEXT.fullmatch(gap):
            owner = after
        elif before and (ARTICLE_OF_PREVIOUS.fullmatch(plain, before.end, match.start()) or gap.strip() != ","):
            owner = before
        else:
            owner = after
        if owner and (match[1], owner) not in found:
            found.append((match[1], owner))
    return found[:MAX_ARTICLES]


def readable_document_number(number: str) -> str:
    """'999/2024/nd-cp' → '999/2024/NĐ-CP'."""
    return re.sub(r"\b([NQ])D", r"\1Đ", number.upper())


def readable_mention(mention: DocumentMention) -> str:
    names = {"nghi dinh": "Nghị định", "thong tu": "Thông tư", "thong tu lien tich": "Thông tư liên tịch", "luat": "Luật",
             "bo luat": "Bộ luật", "phap lenh": "Pháp lệnh", "nghi quyet": "Nghị quyết", "quyet dinh": "Quyết định",
             "chi thi": "Chỉ thị", "cong van": "Công văn", CONSOLIDATED: "Văn bản hợp nhất"}
    return f"{names.get(mention.kind, 'Văn bản số')} {readable_document_number(mention.number)}"


def document_name(row: dict) -> str:
    """Số hiệu văn bản hợp nhất lặp lại mỗi năm ("15/VBHN-BTC") → kèm ngày ban hành."""
    issued = f" (ban hành {row['ngay_ban_hanh']:%d/%m/%Y})" if row["kind"] == CONSOLIDATED and row["ngay_ban_hanh"] else ""
    return f"{row['loai']} {row['so_hieu']}{issued}"


def pick_documents(rows: list[dict], mention: DocumentMention, as_of: date) -> list[dict]:
    """Văn bản khớp với chỗ gọi tên: đúng số hiệu trước, đúng loại, đúng ngày ban hành nếu có ghi. Một số hiệu dùng lại
    nhiều năm → bản mới nhất đã ban hành tại mốc. Ghi đủ số hiệu thì ghi nhầm loại vẫn nhận."""
    key, has_suffix = number_key(mention.number), bool(re.search(r"/[a-z]", mention.number))
    rows = [row for row in rows if row["number_key"] == key] or rows
    rows = [row for row in rows if is_same_kind(row["kind"], mention.kind)] or (rows if has_suffix else [])
    if mention.issued:
        rows = [row for row in rows if row["ngay_ban_hanh"] == mention.issued] or rows
    picked: dict[str, dict] = {}
    for row in sorted(rows, key=lambda row: row["ngay_ban_hanh"] is None or row["ngay_ban_hanh"] > as_of):
        picked.setdefault(row["number_key"], row)  # rows đã xếp mới → cũ; bản ban hành sau mốc xuống cuối
    return list(picked.values())[:MAX_DOCUMENTS]


def end_of_validity(row: dict) -> tuple[date | None, dict | None]:
    """(ngày hết hiệu lực, chỗ tuyên bố). Lời tuyên bố thay thế / bãi bỏ trong văn bản luật đáng tin hơn ngày ghi trên cổng
    (cổng ghi NĐ 108/2015 hết hiệu lực từ 2017; NĐ 360/2025 mới thay nó từ 01/01/2026). Khoản thu bị chấm dứt thì văn bản
    về nó có thể đã hết hiệu lực từ trước. Ngày hết không sau ngày bắt đầu là cổng ghi sai."""
    replaced, on_portal = row["het_hieu_luc"], row["eff_to"] or row["year_end"]
    if on_portal and row["eff_from"] and on_portal <= row["eff_from"]:
        on_portal = None
    if replaced is None:
        return on_portal, None
    declared = date.fromisoformat(replaced["tu_ngay"])
    if replaced.get("loai_quan_he") == "cham_dut" and on_portal and on_portal < declared:
        return on_portal, None
    return declared, replaced


def is_in_force(row: dict, as_of: date) -> bool:
    end = end_of_validity(row)[0]
    return not ((row["ngay_ban_hanh"] and row["ngay_ban_hanh"] > as_of) or (row["eff_from"] and row["eff_from"] > as_of)
                or (end and end <= as_of) or (row["eff_status_code"] == "HHL" and end is None))


def end_clause(end: date, replaced: dict | None) -> str:
    """'hết hiệu lực từ 01/07/2026, theo khoản 3 Điều 99 Thông tư 89/2026/TT-BTC'."""
    if replaced is None:
        return f"hết hiệu lực từ {end:%d/%m/%Y}"
    if replaced.get("loai_quan_he") == "cham_dut":  # khoản thu bị chấm dứt, không phải văn bản bị thay
        note = expiry_note(replaced)
        return f"{note[0].lower()}{note[1:]}"
    base = f" (bản hợp nhất của {replaced['van_ban_bi_thay']})" if replaced.get("van_ban_bi_thay") else ""
    exceptions = "; một số quy định còn áp dụng theo ngoại lệ ghi tại đó" if replaced["con_ngoai_le"] else ""
    return (f"hết hiệu lực từ {end:%d/%m/%Y}{base}, theo {replaced['vi_tri']} {replaced['theo_loai']} "
            f"{replaced['theo_so_hieu']}{exceptions}")


def status_line(row: dict, as_of: date, today: date) -> str:
    """Một câu về hiệu lực của văn bản tại mốc. Trạng thái trên cổng là của hôm nay, không phải của mốc đã qua."""
    name, (end, replaced) = document_name(row), end_of_validity(row)
    if row["ngay_ban_hanh"] and row["ngay_ban_hanh"] > as_of:
        return f"{row['loai']} {row['so_hieu']} ban hành ngày {row['ngay_ban_hanh']:%d/%m/%Y}, tại {as_of:%d/%m/%Y} chưa có"
    if row["eff_from"] and row["eff_from"] > as_of:
        return f"{name} chưa có hiệu lực tại {as_of:%d/%m/%Y}; áp dụng từ {row['eff_from']:%d/%m/%Y}"
    if end and end <= as_of:
        clause = end_clause(end, replaced)
        return f"{name}: {clause}" if clause.startswith("không còn") else f"{name} đã {clause}"
    if row["eff_status_code"] == "HHL" and end is None:
        if as_of >= today:
            return f"{name} đã hết hiệu lực (cổng của Bộ Tư pháp không ghi từ ngày nào)"
        return (f"{name} nay đã hết hiệu lực; cổng của Bộ Tư pháp không ghi từ ngày nào nên chưa rõ tại "
                f"{as_of:%d/%m/%Y} còn hiệu lực hay không")
    is_partial = row["eff_status_code"] == "HHL1P"
    since = f" (từ {row['eff_from']:%d/%m/%Y})" if row["eff_from"] else ""
    line = f"{name} còn hiệu lực{' một phần' if is_partial and as_of >= today else ''} tại {as_of:%d/%m/%Y}{since}"
    if end:
        line += f"; {end_clause(end, replaced)}"
    elif is_partial and as_of < today:
        line += "; nay cổng của Bộ Tư pháp ghi đã hết hiệu lực một phần"
    if row["ban_hop_nhat"]:
        line += f"; đã có bản hợp nhất các sửa đổi: {row['ban_hop_nhat']}"
    if row["can_kiem_hieu_luc"] and not end:
        line += "; ban hành đã hơn 10 năm nên cần kiểm lại hiệu lực"
    return line


def missing_line(mention: DocumentMention, same_number: list[dict]) -> str:
    """Văn bản không có trong kho. Có văn bản khác loại cùng số ("Nghị định 80/2021" — Thông tư 80/2021/TT-BTC) thì nói
    ra, không tự coi là một: hai văn bản khác nhau trùng số là chuyện thường."""
    others = ", ".join(dict.fromkeys(document_name(row) for row in same_number[:2]))
    return f"{readable_mention(mention)} không có trong kho dữ liệu" + (f"; cùng số này có {others}" if others else "")


async def find_named_documents(question: str, search_text: str, as_of_date: str) -> NamedDocuments | None:
    """Văn bản được gọi tên bằng số hiệu trong câu gốc; câu gốc không gọi tên văn bản nào thì đọc câu tìm (hỏi tiếp: số
    hiệu nằm ở câu trước). Không có số hiệu nào → None."""
    text = question if document_mentions(question) else f"{question}\n{search_text}"
    mentions = document_mentions(text)
    if not mentions:
        return None
    as_of, today = date.fromisoformat(as_of_date), date.today()
    named = NamedDocuments(only_status=is_status_question(question if text == question else search_text))
    own: dict[DocumentMention, list[str]] = {}  # văn bản được gọi tên còn hiệu lực → id của nó và bản hợp nhất
    async with await psycopg.AsyncConnection.connect(config.DATABASE_CONNECTION, row_factory=dict_row) as conn:
        for mention in distinct_mentions(mentions):
            key = number_key(mention.number)
            pattern = key + ("%" if re.search(r"/[a-z]", key) else "/%")
            candidates = await (await conn.execute(NAMED_SQL, {"key": key, "pattern": pattern, "as_of": as_of})).fetchall()
            rows = pick_documents(candidates, mention, as_of)
            if not rows:
                named.notes.append(missing_line(mention, candidates))
            for row in rows:
                named.notes.append(status_line(row, as_of, today))
                if is_in_force(row, as_of):
                    own.setdefault(mention, []).append(row["document_id"])
                elif (replaced := end_of_validity(row)[1]) and end_of_validity(row)[0] <= as_of:
                    named.read_in.append(replaced["theo_id"])
                    named.declared_at.append({
                        "document_id": replaced["theo_id"], "vi_tri": replaced["vi_tri"],
                        "ghi_chu": f"nơi tuyên bố {row['loai']} {row['so_hieu']} hết hiệu lực"})
        for documents in (*own.values(), named.read_in):
            cursor = await conn.execute(CONSOLIDATED_SQL, (documents,))
            documents += [row["from_doc"] for row in await cursor.fetchall()]
        # số Điều chỉ đúng trong chính văn bản được gọi tên — văn bản thay nó đánh số khác
        for article, owner in named_articles(text, mentions):
            documents = next((ids for mention, ids in own.items() if is_same_mention(mention, owner)), [])
            row = await (await conn.execute(ARTICLE_SQL, {"documents": documents, "article": article,
                                                          "as_of": as_of})).fetchone()
            if row:
                row.pop("uu_tien")
                named.articles.append({**row, "score": 0.0, "nguon": ["dieu_duoc_nhac"]})
    named.read_in = [document for documents in own.values() for document in documents] + named.read_in
    return named


def self_check() -> None:
    for text in ("Thông tư 80/2021/TT-BTC còn hiệu lực không?", "nghị định 123/2020 đã bị thay thế bằng văn bản nào chưa",
                 "TT 80/2021 còn dùng không", "Nghị định 126/2020 năm 2024 còn hiệu lực không", "TT 78/2021 bị bãi bỏ chưa"):
        assert is_status_question(text), text
    for text in ("Thông tư 111/2013 về thuế TNCN còn áp dụng không", "Điều 13 Nghị định 125/2020 phạt bao nhiêu",
                 "Thông tư 80/2021 có gì mới", "còn Nghị định 125/2020?", "Nghị định 125/2020 áp dụng thế nào"):
        assert not is_status_question(text), text

    def numbers(text: str) -> list[str]:
        return [mention.number for mention in distinct_mentions(document_mentions(text))]

    assert numbers("Thông tư 80/2021 ... Thông tư 80/2021/TT-BTC, NĐ 01/2026") == ["80/2021/tt-btc", "01/2026"]
    assert numbers("Nghị định 80/2021 và Thông tư 80/2021/TT-BTC") == ["80/2021", "80/2021/tt-btc"], "khác loại"
    assert number_key("01/2026/tt-btc") == number_key("1/2026/ttbtc")
    assert readable_document_number("27/2026/vbhn-nd-btc") == "27/2026/VBHN-NĐ-BTC"

    def owners(text: str) -> list[tuple[str, str]]:
        return [(article, mention.number) for article, mention in named_articles(text, document_mentions(text))]

    both = [("13", "125/2020"), ("8", "126/2020")]
    assert owners("Điều 13 của Nghị định 125/2020 và Điều 8 của Nghị định 126/2020") == both
    assert owners("Nghị định 125/2020 Điều 13, Nghị định 126/2020 Điều 8") == both
    assert owners("Nghị định 126/2020 với khoản 2 Điều 13, Nghị định 125/2020") == [("13", "125/2020")]
    assert owners("Điều 13 nói gì?\nmức phạt theo Nghị định 125/2020") == [("13", "125/2020")]

    as_of = today = date(2026, 12, 28)
    row = {"so_hieu": "80/2021/TT-BTC", "loai": "Thông tư", "kind": "thong tu", "number_key": "80/2021/ttbtc",
           "ngay_ban_hanh": date(2021, 9, 29), "eff_from": date(2022, 1, 1), "eff_to": date(2026, 7, 1),
           "eff_status_code": "HHL", "year_end": None, "can_kiem_hieu_luc": False, "ban_hop_nhat": None,
           "het_hieu_luc": {"tu_ngay": "2026-07-01", "theo_loai": "Thông tư", "theo_so_hieu": "89/2026/TT-BTC",
                            "vi_tri": "khoản 3 Điều 99", "con_ngoai_le": False, "loai_quan_he": "bai_bo"}}
    assert not is_in_force(row, as_of) and status_line(row, as_of, today) == (
        "Thông tư 80/2021/TT-BTC đã hết hiệu lực từ 01/07/2026, theo khoản 3 Điều 99 Thông tư 89/2026/TT-BTC")
    in_2024 = date(2024, 12, 31)
    assert is_in_force(row, in_2024) and status_line(row, in_2024, today) == (
        "Thông tư 80/2021/TT-BTC còn hiệu lực tại 31/12/2024 (từ 01/01/2022); hết hiệu lực từ 01/07/2026, theo khoản 3 "
        "Điều 99 Thông tư 89/2026/TT-BTC")
    wrong_portal = {**row, "eff_to": date(2023, 1, 1)}
    assert is_in_force(wrong_portal, in_2024), "lời tuyên bố trong văn bản luật thắng ngày của cổng"
    assert end_of_validity({**row, "het_hieu_luc": None, "eff_to": date(2020, 1, 1)}) == (None, None), "hết trước khi có"
    ceased = {**row["het_hieu_luc"], "loai_quan_he": "cham_dut", "nguyen_van": "Chấm dứt thu lệ phí môn bài"}
    assert end_of_validity({**row, "eff_to": date(2025, 1, 1), "het_hieu_luc": ceased}) == (date(2025, 1, 1), None)
    assert status_line({**row, "het_hieu_luc": ceased}, as_of, today).startswith(
        "Thông tư 80/2021/TT-BTC: không còn áp dụng từ 01/07/2026")
    portal_only = {**row, "het_hieu_luc": None}
    assert status_line(portal_only, as_of, today).endswith("đã hết hiệu lực từ 01/07/2026")
    assert is_in_force(portal_only, date(2026, 6, 30)), "tại mốc cũ vẫn còn hiệu lực"
    undated = {**portal_only, "eff_to": None}
    assert "không ghi từ ngày nào)" in status_line(undated, as_of, today)
    assert "chưa rõ tại 31/12/2024" in status_line(undated, in_2024, today) and not is_in_force(undated, in_2024)
    current = {**undated, "eff_status_code": "HHL1P", "ban_hop_nhat": "Văn bản hợp nhất 1/VBHN-BTC"}
    assert is_in_force(current, as_of) and status_line(current, as_of, today) == (
        "Thông tư 80/2021/TT-BTC còn hiệu lực một phần tại 28/12/2026 (từ 01/01/2022); đã có bản hợp nhất các sửa đổi: "
        "Văn bản hợp nhất 1/VBHN-BTC")
    assert "còn hiệu lực tại 31/12/2024" in status_line(current, in_2024, today), "hết một phần là trạng thái hôm nay"
    future = {**current, "eff_from": date(2027, 1, 1)}
    assert not is_in_force(future, as_of) and "chưa có hiệu lực" in status_line(future, as_of, today)
    assert status_line(row, date(2020, 12, 31), today) == (
        "Thông tư 80/2021/TT-BTC ban hành ngày 29/09/2021, tại 31/12/2020 chưa có")

    def picked(text: str, rows: list[dict]) -> list[date]:
        return [row["ngay_ban_hanh"] for row in pick_documents(rows, document_mentions(text)[0], as_of)]

    yearly = [{**row, "so_hieu": "15/VBHN-BTC", "loai": "Văn bản hợp nhất", "kind": CONSOLIDATED,
               "number_key": "15/vbhnbtc", "ngay_ban_hanh": day} for day in (date(2027, 1, 2), date(2026, 5, 5), date(2018, 5, 9))]
    assert picked("15/VBHN-BTC", yearly) == [date(2026, 5, 5)], "bản mới nhất đã ban hành tại mốc"
    assert picked("15/VBHN-BTC ngày 9/5/2018", yearly) == [date(2018, 5, 9)]
    assert document_name(yearly[1]) == "Văn bản hợp nhất 15/VBHN-BTC (ban hành 05/05/2026)"
    assert picked("Nghị định 80/2021", [row]) == [] and picked("Nghị định 80/2021/TT-BTC", [row]) == [row["ngay_ban_hanh"]]
    assert missing_line(document_mentions("Nghị định 80/2021")[0], [row]) == (
        "Nghị định 80/2021 không có trong kho dữ liệu; cùng số này có Thông tư 80/2021/TT-BTC")
    assert is_same_kind("luat", "bo luat") and not is_same_kind("nghi dinh", "thong tu")
    print("PASS")


if __name__ == "__main__":
    if "--check" in sys.argv:
        self_check()
