"""Đưa đúng chữ đang áp dụng tại mốc — bước sau tìm Điều (docs/thanh-phan/luong-tra-loi.md, Chữ đang áp dụng tại mốc).

Văn bản hợp nhất gộp cả sửa đổi chưa tới ngày áp dụng: bản hợp nhất Luật Thuế TNDN ban hành 21/12/2026 đã chứa ngưỡng
doanh thu 10 tỷ đồng chỉ áp dụng từ kỳ tính thuế 2027. Ngày áp dụng của từng phần nằm ở bảng amendments
(app/ingest/read_amendment_notes.py). Điều có phần chưa tới ngày:
- có bản cũ (bản hợp nhất trước, văn bản gốc) đủ mọi sửa đổi đang áp dụng của bản mới → thay bằng Điều của bản cũ;
- không có → giữ Điều của bản mới, đánh dấu phần chưa tới ngày để pack_context bỏ khỏi ngữ cảnh; Điều mới hoàn toàn → bỏ.
Cả hai trường hợp kèm dòng "Từ 01/01/2027, … thay đổi theo …" cho người đọc. Chỉ quy tắc, không gọi model.

Chạy bài tự kiểm: python -m app.answer.use_text_in_force --check
"""

import re
from datetime import date

import psycopg
from psycopg.rows import dict_row

from app import config
from app.answer.load_articles import FROM_SQL, SELECT_COLUMNS, load_provision_spans, provision_label
from app.answer.read_legal_expressions import FOOTNOTE_MARK, remove_diacritics

# Mọi sửa đổi của các Điều có ít nhất một phần chưa tới ngày áp dụng
AMENDMENTS_SQL = """
    select a.chunk_id, a.char_start, a.char_end, a.label, a.eff_from, a.previous_eff_from, a.changed_by, a.footnote_text,
           ch.text,
           coalesce(a.eff_from > %(as_of)s, false) as chua_toi_ngay
    from amendments a join chunks ch on ch.id = a.chunk_id
    where a.chunk_id in (select chunk_id from amendments
                         where chunk_id = any(%(chunk_ids)s) and eff_from > %(as_of)s)
    order by a.chunk_id, a.eff_from, a.char_start"""
# Cùng Điều trong các bản cũ hơn của cùng văn bản gốc, mới nhất trước; bản có phần chưa tới ngày thì cũng không dùng được
OLDER_ARTICLES_SQL = f"""
    select {SELECT_COLUMNS}, d.ngay_ban_hanh, ch.text
    {FROM_SQL}
    where p.level = %(level)s and p.so = %(so)s and d.text_origin = 'native' and qd.document_id is null
      and d.content_matches_number is not false
      and d.ngay_ban_hanh < (select ngay_ban_hanh from documents where id = %(document_id)s::uuid)
      and d.id in (select base.to_doc from document_relations base
                   where base.from_doc = %(document_id)s::uuid and base.relation_type = 'hop_nhat'
                   union
                   select other.from_doc from document_relations base
                   join document_relations other on other.to_doc = base.to_doc and other.relation_type = 'hop_nhat'
                   where base.from_doc = %(document_id)s::uuid and base.relation_type = 'hop_nhat')
      and not exists (select 1 from amendments a where a.chunk_id = ch.id and a.eff_from > %(as_of)s)
    order by d.ngay_ban_hanh desc"""
WORD = re.compile(r"\w+")
# Nhãn đầu dòng, kể cả số chú thích dính vào nhãn ("1.2 Cá nhân cư trú …" là khoản 1, chú thích 2 mất ngoặc)
LINE_LABEL = re.compile(r"^\s*(?:\d+[a-zđ]?\s?(?:\[\d+\]\s?)*\.\d*|[a-zđ]\d*\s?(?:\[\d+\]\s?)*\))\s*")
ADDED = re.compile(r"\w+ này được bổ sung\b")
REPEALED = re.compile(r"\w+ này được bãi bỏ\b")
# Thông tin của Điều lấy theo bản cũ; còn lại (điểm tìm kiếm, nhãn hiệu lực của văn bản) giữ theo bản tìm được
OF_DOCUMENT = ("document_id", "so_hieu", "tieu_de", "loai", "source_url")
TAKEN_FROM_OLDER = ("chunk_id", "document_id", "so_hieu", "tieu_de", "loai", "text_origin", "source_url", "dieu_ten")


def words_only(text: str) -> str:
    """Chữ để so hai bản: bỏ số chú thích, dấu câu, hoa thường, dấu thanh ("hoá" và "hóa", "luỹ" và "lũy" là một)."""
    return " ".join(WORD.findall(remove_diacritics(FOOTNOTE_MARK.sub("", text))))


def has_all_current_text(older: str, older_issued: date, amendments: list[dict]) -> bool:
    """Bản cũ có đủ chữ đang áp dụng của Điều hay không. Văn bản hợp nhất đánh dấu [n] ở mọi chỗ sửa nên chỉ cần xét chỗ
    có dấu: mỗi dòng của sửa đổi đã áp dụng phải là một dòng y nguyên trong bản cũ (bản cũ còn dư chữ cũng là chưa sửa);
    phần chưa tới ngày mà trước đó còn một lần sửa sau ngày ban hành bản cũ thì chữ đang áp dụng của phần đó là của lần
    sửa ở giữa, bản cũ không có."""
    older_lines = {words_only(LINE_LABEL.sub("", line)) for line in older.split("\n")}
    coming = [(a["char_start"], a["char_end"]) for a in amendments if a["chua_toi_ngay"]]
    for amendment in amendments:
        if amendment["chua_toi_ngay"]:
            if amendment["previous_eff_from"] and amendment["previous_eff_from"] > older_issued:
                return False
            continue
        position = amendment["char_start"]
        for line in amendment["text"][position:amendment["char_end"]].split("\n"):
            start, position = position, position + len(line) + 1
            if any(first <= start < last for first, last in coming):
                continue
            if words_only(LINE_LABEL.sub("", line)) not in older_lines | {""}:
                return False
    return True


def change_note(article_label: str, changes: list[dict], consolidated: str) -> str:
    """'Từ 01/01/2027, điểm b khoản 2, khoản 3 (thêm mới) Điều 11 thay đổi theo Luật số 33/2026/QH16 (Văn bản hợp nhất …)'."""
    groups: dict[tuple, list[str]] = {}
    for change in changes:
        labels = groups.setdefault((change["eff_from"], change["changed_by"]), [])
        label = change["label"] or ""
        kind = " (thêm mới)" if ADDED.match(change["footnote_text"]) else \
            " (bãi bỏ)" if REPEALED.match(change["footnote_text"]) else ""
        if label + kind not in labels:
            labels.append(label + kind)
    pieces = []
    for (day, changed_by), labels in groups.items():
        whole = next((label for label in labels if not label or label.startswith(" (")), None)
        where = article_label + whole if whole is not None else \
            f"{', '.join(labels)} {article_label}".replace("tên Điều Điều", "tên Điều")
        pieces.append(f"từ {day:%d/%m/%Y}, {where} thay đổi" + (f" theo {changed_by}" if changed_by else ""))
    text = "; ".join(pieces)
    return f"{text[0].upper()}{text[1:]} ({consolidated})"


async def move_reference(article: dict) -> dict:
    """Khoản được dẫn chiếu: tìm lại vị trí của nó trong Điều của bản cũ."""
    reference = article.get("dan_chieu")
    if not reference or not reference.get("vi_tri"):
        return article
    spans = (await load_provision_spans([article["chunk_id"]]))[article["chunk_id"]]
    span = next(((start, end) for level, so, start, end in spans if level == "khoan" and so == reference["khoan"]), None)
    return {**article, "dan_chieu": {**reference, "vi_tri": span, "khoan": reference["khoan"] if span else None}}


def without_missing(articles: list[dict | None]) -> list[dict]:
    """Bỏ các chỗ None (Điều chưa áp dụng) và Điều được dẫn chiếu từ chúng; đánh lại số đoạn của dẫn chiếu."""
    numbers, kept = {}, []
    for number, article in enumerate(articles, start=1):
        source = ((article or {}).get("dan_chieu") or {}).get("tu_doan")
        if article is None or (source and source not in numbers):
            continue
        if source:
            article = {**article, "dan_chieu": {**article["dan_chieu"], "tu_doan": numbers[source]}}
        kept.append(article)
        numbers[number] = len(kept)
    return kept


async def use_text_in_force(articles: list[dict], as_of_date: str) -> list[dict]:
    """`articles` với chữ đang áp dụng tại mốc. Điều đổi sang bản cũ hoặc bị bỏ bớt mang thêm `sap_thay_doi` (dòng cho
    người đọc); bị bỏ bớt thì có `chua_ap_dung`: các vùng ký tự không đưa model. Điều đổi sang bản cũ giữ bản mới trong
    `van_ban_hien_hanh`: Điều nó dẫn chiếu tới phải tìm ở bản mới (bản cũ có thể thiếu sửa đổi ở Điều kia). Chạy lại trên
    kết quả thì không đổi gì."""
    if not articles:
        return articles
    result: list[dict | None] = []
    async with await psycopg.AsyncConnection.connect(config.DATABASE_CONNECTION, row_factory=dict_row) as conn:
        cursor = await conn.execute(AMENDMENTS_SQL, {"chunk_ids": [a["chunk_id"] for a in articles], "as_of": as_of_date})
        by_article: dict[int, list[dict]] = {}
        for row in await cursor.fetchall():
            by_article.setdefault(row["chunk_id"], []).append(row)
        for article in articles:
            amendments = by_article.get(article["chunk_id"])
            if not amendments:
                result.append(article)
                continue
            coming = [amendment for amendment in amendments if amendment["chua_toi_ngay"]]
            ranges = [(change["char_start"], change["char_end"]) for change in coming]
            note = change_note(provision_label(article["dieu_level"], article["dieu_so"]), coming,
                               f"{article['loai']} {article['so_hieu']}")
            older_rows = await (await conn.execute(OLDER_ARTICLES_SQL, {
                "level": article["dieu_level"], "so": article["dieu_so"], "document_id": article["document_id"],
                "as_of": as_of_date})).fetchall()
            older = next((row for row in older_rows if has_all_current_text(row["text"], row["ngay_ban_hanh"], amendments)), None)
            if older:
                result.append(await move_reference({
                    **article, **{key: older[key] for key in TAKEN_FROM_OLDER}, "sap_thay_doi": note,
                    "van_ban_hien_hanh": {key: article[key] for key in OF_DOCUMENT}}))
            elif any(start == 0 and end >= len(coming[0]["text"]) for start, end in ranges):  # cả Điều chưa áp dụng
                result.append(None)
            else:
                result.append({**article, "chua_ap_dung": ranges, "sap_thay_doi": note})
    return without_missing(result)


def self_check() -> None:
    newer = ("Điều 11. Thuế suất\n1. Mức chung là 20%.\n2. Ưu đãi:\na) 15%[7];\nb)[8] doanh thu không quá 10 tỷ đồng.\n"
             "3.[9] Được lựa chọn.")
    older = "Điều 11. Thuế suất\n1. Mức chung là 20%.\n2. Ưu đãi:\na) 15%;\nb) doanh thu từ 03 tỷ đến 50 tỷ đồng."
    issued = date(2026, 5, 20)

    def amendment(start: str, end: str | None, coming: bool, previous: date | None = None) -> dict:
        return {"char_start": newer.index(start), "char_end": newer.index(end) - 1 if end else len(newer), "text": newer,
                "chua_toi_ngay": coming, "previous_eff_from": previous}

    coming = [amendment("b)[8]", "3.[9]", True), amendment("3.[9]", None, True)]
    in_force = amendment("a) 15%[7]", "b)[8]", False)
    assert has_all_current_text(older, issued, coming), "chỉ khác ở phần chưa tới ngày → dùng bản cũ"
    assert has_all_current_text(older, issued, [in_force, *coming]), "sửa đổi đã áp dụng có trong bản cũ"
    assert not has_all_current_text(older.replace("15%", "17%"), issued, [in_force, *coming]), "bản cũ thiếu sửa đổi đã áp dụng"
    assert has_all_current_text(older.replace("a) 15%", "a) 15 %"), issued, [in_force, *coming]), "khác cách viết"
    assert not has_all_current_text(older.replace("15%", "15% và nộp bản giấy"), issued, [in_force, *coming]), "bản mới đã bỏ chữ"
    between = amendment("b)[8]", "3.[9]", True, previous=date(2026, 8, 1))
    assert not has_all_current_text(older, issued, [between]), "giữa hai bản còn một lần sửa mà bản cũ không có"
    assert has_all_current_text(older, date(2026, 9, 1), [between]), "bản cũ ban hành sau lần sửa ở giữa"
    new_year, summer = date(2027, 1, 1), date(2027, 7, 1)
    law = {"changed_by": "Luật số 33/2026/QH16", "footnote_text": "Điểm này được sửa đổi, bổ sung theo …"}
    added = {**law, "footnote_text": "Khoản này được bổ sung theo …"}
    changes = [{"label": "điểm b khoản 2", "eff_from": new_year, **law}, {"label": "khoản 3", "eff_from": new_year, **added},
               {"label": "khoản 3", "eff_from": new_year, **added},
               {"label": "tên Điều", "eff_from": summer, **law, "changed_by": None}]
    note = change_note("Điều 11", changes, "Văn bản hợp nhất 191/2026/VBHN-LQ-VPQH")
    assert note == ("Từ 01/01/2027, điểm b khoản 2, khoản 3 (thêm mới) Điều 11 thay đổi theo Luật số 33/2026/QH16; từ 01/07/2027, tên "
                    "Điều 11 thay đổi (Văn bản hợp nhất 191/2026/VBHN-LQ-VPQH)"), note
    assert change_note("Điều 5a", [{"label": None, "eff_from": new_year, **added}], "X") == (
        "Từ 01/01/2027, Điều 5a (thêm mới) thay đổi theo Luật số 33/2026/QH16 (X)")
    left = without_missing([None, {"a": 2}, {"a": 3, "dan_chieu": {"tu_doan": 1}}, {"a": 4, "dan_chieu": {"tu_doan": 2}},
                            {"a": 5, "dan_chieu": {"tu_doan": None}}])
    assert [(x["a"], (x.get("dan_chieu") or {}).get("tu_doan")) for x in left] == [(2, None), (4, 1), (5, None)], left
    print("PASS")


if __name__ == "__main__":
    self_check()
