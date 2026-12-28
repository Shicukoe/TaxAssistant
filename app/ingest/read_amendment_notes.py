"""Đọc chú thích của văn bản hợp nhất → bảng amendments: phần nào của Điều được sửa, từ ngày nào, theo văn bản nào
(docs/thanh-phan/du-lieu-luat.md — Từng khoản có ngày áp dụng riêng).

Chạy (sau save_to_database; trong pipeline: công đoạn amendment_notes):
    python -m app.ingest.read_amendment_notes
    python -m app.ingest.read_amendment_notes --check     (bài tự kiểm, không cần database)

Trong Điều, dấu "[n]" đứng ngay sau nhãn ("14b.[6] Doanh nghiệp nhỏ và vừa …") hoặc giữa câu ("… tại cơ quan thuế cơ
sở[7]"). Chú thích n nằm sau phần chữ ký, hai dạng: thẻ <li id="fn-n"> của cổng, hoặc dòng "[n] …" ở bản cũ hơn. Ví dụ
  "Khoản này được bổ sung theo quy định tại khoản 1 Điều 1 của Luật số 33/2026/QH16, có hiệu lực kể từ ngày 01 tháng 01
   năm 2027.", "Điểm này được sửa đổi … của Luật số 33/2026/QH16, áp dụng từ kỳ tính thuế năm 2027."
Chú thích chép lại điều khoản thi hành của văn bản sửa đổi ("Điều 26 của Luật … quy định như sau: …") không nói về phần
chữ nào của văn bản này → bỏ. save_to_database gọi save_amendments cho từng văn bản hợp nhất ngay khi nạp; chạy riêng thì
đọc lại toàn bộ (sau khi sửa cách đọc), không sửa đoạn đã nạp nên không phải tính lại vector.
"""

import json
import logging
import re
import sys
from dataclasses import dataclass
from datetime import date

import psycopg

from app import config
from app.ingest import download_moj_documents as moj
from app.ingest import read_attachments
from app.ingest.split_articles import html_to_text_lines
from app.ingest.stage_report import StageReport

log = logging.getLogger(__name__)

HTML_FOOTNOTE = re.compile(r'<li[^>]*\bid="fn-(\d+)"[^>]*>(.*?)</li>', re.DOTALL)
LINE_FOOTNOTE = re.compile(r"^\[(\d+)\]\s*(\S.*)$")
MARK = re.compile(r"\[(\d+)\]")
# Nhãn đầu dòng, kể cả khoản / điểm chèn thêm ("14b.", "b3)") mà bộ tách không coi là khoản, điểm riêng, và dấu chú thích
# đứng trước dấu chấm ("2[15]. (được bãi bỏ)")
CLAUSE_LINE = re.compile(r"(\d+)([a-zđ]?)\s?(?:\[\d+\]\s?)*\.(?!\d)")
POINT_LINE = re.compile(r"([a-zđ]\d*)\s?(?:\[\d+\]\s?)*\)")
# "Khoản này được sửa đổi …" → cả khoản; "Cụm từ …", "Đoạn mở đầu này …", "Bổ sung từ …" → chỉ phần chữ quanh dấu [n]
ABOUT_WHOLE_PART = re.compile(r"(?:Khoản|Điểm|Điều|Tiết) này\b")
CHANGE = re.compile(r"\bđược\s+(?:sửa đổi|bổ sung|thay thế|thay|bãi bỏ|bỏ)\b|^(?:Bỏ|Bãi bỏ|Bổ sung|Thay)\b", re.IGNORECASE)
QUOTES_ANOTHER_RULE = re.compile(r"quy định (?:\w+ ){0,4}như sau|căn cứ ban hành như sau")
EFFECTIVE_DATE = re.compile(
    r"(?:hiệu lực(?: thi hành)?,?\s*(?:kể )?|áp dụng (?:kể )?)(?:t[ừù] )?ngày\s+(\d{1,2})(?:\s+tháng\s+|/)(\d{1,2})(?:\s+năm\s+|/)(\d{4})"
    r"|(?:kể )?từ (\d{1,2})/(\d{1,2})/(\d{4})"
    r"|(?:áp dụng|hiệu lực(?: thi hành)?) (?:kể )?(?:từ|cho) (?:kỳ tính thuế|năm tính thuế|năm ngân sách|kỳ|năm)\b"
    r"(?: thu nhập [\w ]{0,25}?)?(?: từ)?(?: năm)? (\d{4})"
    r"|(?:kể )?từ năm ngân sách (\d{4})", re.IGNORECASE)
AMENDING_DOCUMENT = re.compile(
    r"(Bộ luật|Luật|Pháp lệnh|Nghị quyết|Nghị định|Thông tư liên tịch|Thông tư|Quyết định)\b[^,;“”]{0,120}?\s(?:số\s+)?(\d+/[\w/\-]+)")


@dataclass
class Amendment:
    start: int
    end: int
    label: str | None  # None: cả Điều
    eff_from: date | None
    previous_eff_from: date | None  # lần sửa liền trước, khi chú thích ghi nhiều lần
    changed_by: str | None
    footnote_index: int
    footnote_text: str


def read_footnotes(doc: dict) -> dict[int, str]:
    """Số chú thích → chữ của chú thích."""
    if moj.has_text_content(doc):
        html = doc["documentContent"]["content"]
        notes = {int(number): " ".join(line.text for line in html_to_text_lines(body)).replace("↩", "").strip()
                 for number, body in HTML_FOOTNOTE.findall(html)}
        # có văn bản lặp lại số trong chữ của chú thích: <li id="fn-3">[3] Cụm từ …
        notes = {number: MARK.sub("", note, count=1).strip() if note.startswith("[") else note
                 for number, note in notes.items()}
        if notes:
            return notes
        lines = html_to_text_lines(html)
    else:
        attachment = read_attachments.find_attachment(doc)
        lines = read_attachments.read_attachment_lines(attachment) if attachment else []
    return {int(match[1]): match[2] for line in lines if (match := LINE_FOOTNOTE.match(line.text))}


def read_effective_dates(note: str) -> tuple[date | None, date | None, str | None]:
    """(ngày áp dụng của lần sửa muộn nhất, của lần liền trước, văn bản sửa của lần muộn nhất). Kỳ tính thuế năm N →
    01/01/N."""
    found = []
    for match in EFFECTIVE_DATE.finditer(note):
        day, month, year = match[1] or match[4], match[2] or match[5], match[3] or match[6]
        tax_year = match[7] or match[8]
        try:
            effective = date(int(tax_year), 1, 1) if tax_year else date(int(year), int(month), int(day))
        except ValueError:
            continue
        found.append((effective, match.start()))
    latest, position = max(found, default=(None, len(note)))
    previous = max((effective for effective, _ in found if effective < latest), default=None)
    # mỗi lần sửa một câu "được sửa đổi … của Luật số …"; sau "được sửa đổi", văn bản đầu tiên là văn bản sửa, văn bản sau
    # có khi là văn bản bị sửa ("Nghị định số 70/2025/NĐ-CP sửa đổi một số điều của Nghị định số 123/2020/NĐ-CP")
    changes = [match.start() for match in CHANGE.finditer(note[:position])]
    document = AMENDING_DOCUMENT.search(note[:position], changes[-1] if changes else 0)
    return latest, previous, f"{document[1]} số {document[2]}" if document else None


@dataclass
class LabelledPart:
    """Phần chữ từ một nhãn đầu dòng tới trước nhãn kế tiếp."""
    start: int
    end: int
    label: str | None
    clause: str | None  # '14b'
    point: str | None  # 'b3'


def split_by_labels(text: str) -> list[LabelledPart]:
    """Điều → dòng tên Điều, rồi từng phần bắt đầu bằng một nhãn. Phần đầu không nhãn (chữ trước khoản 1) là một phần."""
    parts, start, clause = [], 0, None
    for number, line in enumerate(text.split("\n")):
        clause_match, point_match = CLAUSE_LINE.match(line), POINT_LINE.match(line)
        point = point_match[1] if point_match else None
        if clause_match:
            clause = clause_match[1] + clause_match[2]
        if number <= 1 or clause_match or point:
            label = None
            if point:
                label = f"điểm {point}" + (f" khoản {clause}" if clause else "")
            elif clause_match:
                label = f"khoản {clause}"
            elif number == 0:
                label = "tên Điều"
            parts.append(LabelledPart(start, start + len(line), label, clause if clause_match or point else None, point))
        else:
            parts[-1].end = start + len(line)
        start += len(line) + 1
    return parts


def find_amendments(text: str, footnotes: dict[int, str]) -> tuple[list[Amendment], list[int]]:
    """Các sửa đổi trong một Điều, và số của những chú thích chưa hiểu."""
    parts, found, not_understood = split_by_labels(text), [], []
    for mark in MARK.finditer(text):
        index = int(mark[1])
        note = footnotes.get(index)
        if note is None:
            continue
        position = next(i for i, part in reversed(list(enumerate(parts))) if part.start <= mark.start())
        part = parts[position]
        whole = ABOUT_WHOLE_PART.match(note)
        if not CHANGE.search(note) or QUOTES_ANOTHER_RULE.search(note):
            not_understood.append(index)
            continue
        start, end, label = part.start, part.end, part.label
        if whole and note.startswith("Điều này"):
            start, end, label = 0, len(text), None
        elif whole and part.clause and not part.point:  # cả khoản: gồm các điểm của nó
            for following in parts[position + 1:]:
                if following.clause != part.clause:
                    break
                end = following.end
        found.append(Amendment(start, end, label, *read_effective_dates(note), index, note))
    return found, not_understood


def save_amendments(conn: psycopg.Connection, document_id, so_hieu: str, doc: dict) -> dict[str, int]:
    """Đọc chú thích của một văn bản hợp nhất, thay các dòng cũ của nó trong bảng amendments. Trả số đếm. save_to_database
    gọi hàm này trong cùng transaction nạp văn bản: không có lúc nào văn bản đã vào kho mà chưa có ngày áp dụng."""
    footnotes = read_footnotes(doc)
    rows, unclear = [], 0
    for chunk_id, text in conn.execute("select id, text from chunks where document_id = %s", (document_id,)).fetchall():
        amendments, not_understood = find_amendments(text, footnotes)
        rows += [(chunk_id, a.start, a.end, a.label, a.eff_from, a.previous_eff_from, a.changed_by,
                  a.footnote_index, a.footnote_text) for a in amendments]
        unclear += len(not_understood)
        if not_understood:
            log.info("%s: chưa hiểu chú thích %s", so_hieu, not_understood)
    with conn.transaction():
        conn.execute("delete from amendments where chunk_id in (select id from chunks where document_id = %s)", (document_id,))
        conn.cursor().executemany(
            "insert into amendments (chunk_id, char_start, char_end, label, eff_from, "
            "previous_eff_from, changed_by, footnote_index, footnote_text) "
            "values (%s, %s, %s, %s, %s, %s, %s, %s, %s)", rows)
    return {"sua_doi": len(rows), "sua_doi_khong_ghi_ngay": sum(row[4] is None for row in rows), "chu_thich_chua_hieu": unclear}


def read_amendment_notes() -> StageReport:
    report = StageReport("chu_thich_hop_nhat")
    with psycopg.connect(config.DATABASE_CONNECTION, autocommit=True) as conn:
        documents = conn.execute(
            "select id, so_hieu, raw_path from documents where doc_group = 'VBHN' and text_origin = 'native'").fetchall()
        for document_id, so_hieu, raw_path in documents:
            try:
                doc = json.loads((config.PROJECT_ROOT / raw_path).read_bytes())["data"]
                for name, number in save_amendments(conn, document_id, so_hieu, doc).items():
                    report.count(name, number)
                report.count("van_ban_hop_nhat")
            except Exception as e:  # một văn bản lỗi không chặn văn bản khác (quy tắc bất biến số 11)
                report.fail(so_hieu, e, log)
    log.info(report.summary())
    return report


def self_check() -> None:
    law = "của Luật số 33/2026/QH16"
    since_2027 = "có hiệu lực kể từ ngày 01 tháng 01 năm 2027."
    footnotes = read_footnotes({"documentContent": {"content": (
        "<p>x</p>" * 50 + f'<ol><li class="footnote-item" id="fn-6"><p>Khoản này được bổ sung theo quy định tại khoản 1 Điều 1 '
        f"{law}, {since_2027} <em>↩</em></p></li></ol>")}})
    assert footnotes == {6: f"Khoản này được bổ sung theo quy định tại khoản 1 Điều 1 {law}, {since_2027}"}, footnotes

    text = ("Điều 11. Thuế suất\n1. Mức chung.\n2. Thuế suất ưu đãi:\na) 15%;\nb)[8] doanh thu không quá 10 tỷ đồng;\n"
            "b3)[7] khoản chi;\n2a.[9] Doanh nghiệp:\na) được lựa chọn;\n3. Khai tại cơ quan thuế cơ sở[10].\n4. Khác.[11]")
    notes = {
        8: f"Điểm này được sửa đổi, bổ sung theo quy định tại điểm a khoản 3 Điều 1 {law}, áp dụng từ kỳ tính thuế năm 2027.",
        7: f"Điểm này được sửa đổi, bổ sung theo quy định tại khoản 2 Điều 1 {law}, {since_2027}",
        9: f"Khoản này được bổ sung theo quy định tại điểm b khoản 3 Điều 1 {law}, {since_2027}",
        10: ("Cụm từ “cơ quan thuế huyện” được thay thế bởi cụm từ “cơ quan thuế cơ sở” theo quy định tại điểm a khoản 4 "
             f"Điều 2 {law}, có hiệu lực kể từ ngày 01 tháng 7 năm 2027."),
        11: f"Điều 5 {law}, {since_2027[:-1]} quy định như sau: “Điều 5. Hiệu lực thi hành…”",
    }
    amendments, not_understood = find_amendments(text, notes)
    assert [a.label for a in amendments] == ["điểm b khoản 2", "điểm b3 khoản 2", "khoản 2a", "khoản 3"], amendments
    pieces = [text[a.start:a.end] for a in amendments]
    assert pieces[0] == "b)[8] doanh thu không quá 10 tỷ đồng;", pieces
    assert pieces[2] == "2a.[9] Doanh nghiệp:\na) được lựa chọn;", "cả khoản gồm các điểm của nó"
    assert [a.eff_from for a in amendments] == [date(2027, 1, 1)] * 3 + [date(2027, 7, 1)]
    assert {a.changed_by for a in amendments} == {"Luật số 33/2026/QH16"} and not_understood == [11]
    whole = find_amendments("Điều 5a.[3] Mới\n1. Chữ.", {3: f"Điều này được bổ sung theo quy định tại Điều 1 {law}, {since_2027}"})
    assert (whole[0][0].start, whole[0][0].end, whole[0][0].label) == (0, 23, None), whole
    # sửa hai lần: lần muộn nhất
    twice = ("Khoản này được sửa đổi, bổ sung theo quy định tại Điều 249 của Luật Đất đai số 31/2024/QH15, có hiệu lực kể từ ngày "
             "01 tháng 8 năm 2024 theo quy định tại khoản 2 Điều 1 của Luật số 43/2024/QH15; được sửa đổi, bổ sung theo quy "
             f"định tại điểm b khoản 1 Điều 2 {law}, có hiệu lực kể từ ngày 01 tháng 01 năm 2028.")
    assert read_effective_dates(twice) == (date(2028, 1, 1), date(2024, 8, 1), "Luật số 33/2026/QH16")
    assert read_effective_dates("Cụm từ “thuế môn bài” được thay thế") == (None, None, None)
    for wording in ("áp dụng từ kỳ tính thuế 2027", "áp dụng từ năm 2027", "áp dụng kể từ năm ngân sách 2027", "kể từ 01/01/2027",
                    "áp dụng từ kỳ tính thuế thu nhập doanh nghiệp năm 2027", "có hiệu lực kể từ ngày 01/01/2027"):
        assert read_effective_dates(f"Khoản này được sửa đổi theo Điều 1 {law}, {wording}.")[0] == date(2027, 1, 1), wording
    before_dot = split_by_labels("Điều 7. Tên\n1. Một:\na) chữ;\n2[15]. (được bãi bỏ)\na[16]) chữ")
    assert [part.label for part in before_dot] == ["tên Điều", "khoản 1", "điểm a khoản 1", "khoản 2", "điểm a khoản 2"], before_dot
    amending_base = ("Khoản này được sửa đổi theo quy định tại khoản 2 Điều 1 Nghị định 70/2025/NĐ-CP ngày 20/3/2025 của Chính phủ "
                     "sửa đổi một số điều của Nghị định số 123/2020/NĐ-CP, có hiệu lực thi hành từ ngày 01/6/2025.")
    assert read_effective_dates(amending_base) == (date(2025, 6, 1), None, "Nghị định số 70/2025/NĐ-CP")
    print("PASS")


def main() -> None:
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s: %(message)s")
    print(read_amendment_notes().summary())


if __name__ == "__main__":
    self_check() if "--check" in sys.argv else main()
