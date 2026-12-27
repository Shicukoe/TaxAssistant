"""Dữ kiện code tính thay model (quy tắc bất biến số 12, docs/architecture.md — Luồng trả lời):
  - match_ranges: con số trong câu hỏi thuộc khoảng của khối luật nào ("75 ngày thuộc khối 2.4.a: từ 61 đến 90 ngày");
  - thời hạn rơi vào ngày nghỉ (dưới đây); fix_weekdays sửa thứ trong tuần model ghi sai.

Văn bản ghi "chậm nhất là ngày 31 tháng 10"; năm 2026 ngày đó là thứ Bảy, nên theo quy tắc ngày nghỉ (Điều 3 Nghị định
252/2026/NĐ-CP) hạn là thứ Hai 02/11/2026. Model nhỏ không tự tính thứ trong tuần → code tính (quy tắc bất biến số 12):
  - add_deadline_rule (trước khi đóng gói ngữ cảnh): câu hỏi về thời hạn → thêm Điều quy tắc ngày nghỉ còn hiệu lực tại mốc vào
    ngữ cảnh, tính sẵn lịch cho ngày "D tháng M" trong các đoạn tìm được (và ngày trong câu hỏi) ở năm của mốc;
  - with_calendar_notes (gọi trong check_answer): kết luận nhắc một ngày nghỉ mà chưa nêu ngày lùi → thêm dòng lịch.
Chỉ tính thứ Bảy, Chủ nhật và ngày lễ dương lịch cố định; Tết âm lịch, Giỗ Tổ, ngày nghỉ bù chưa tính.

Chạy bài tự kiểm: python -m app.answer.compute_facts --check
"""

import re
import sys
from datetime import date, timedelta

import psycopg
from psycopg.rows import dict_row

from app import config
from app.answer.load_articles import FILTER_SQL, FROM_SQL, SELECT_COLUMNS, load_chunk_texts
from app.answer.read_legal_expressions import (
    DATED, LONG_DATE, SHORT_DATE, find_quantities, find_ranges, readable_number, remove_diacritics,
)

# Câu hỏi về thời hạn (đã bỏ dấu): "thời hạn", "hạn cuối", "hạn nộp", "là hạn", "chậm nhất", "đến hạn", "quá hạn"
# "gia hạn nộp" không phải câu hỏi về ngày cuối cùng của thời hạn
DEADLINE_WORDS = re.compile(
    r"\b(?:thoi han|(?<!gia )han (?:cuoi|chot|nop|khai)|la han|cham nhat|den han|qua han|ngay cuoi)\b")
# Ngày lễ dương lịch cố định (Bộ luật Lao động 2019, Điều 112): Tết Dương lịch, 30/4, 1/5, Quốc khánh 2/9
FIXED_HOLIDAYS = {(1, 1), (30, 4), (1, 5), (2, 9)}
WEEKDAYS = ["thứ Hai", "thứ Ba", "thứ Tư", "thứ Năm", "thứ Sáu", "thứ Bảy", "Chủ nhật"]
MAX_NOTES = 5
HOLIDAY_RULE_SQL = f"""
    select {SELECT_COLUMNS}
    {FROM_SQL}
    where {FILTER_SQL}
      and ch.text like '%%ngày cuối cùng của thời hạn%%trùng với ngày nghỉ%%'
    order by d.ngay_ban_hanh desc nulls last
    limit 1"""


def is_working_day(day: date) -> bool:
    return day.weekday() < 5 and (day.day, day.month) not in FIXED_HOLIDAYS


def next_working_day(day: date) -> date:
    day += timedelta(days=1)
    while not is_working_day(day):
        day += timedelta(days=1)
    return day


def find_dates(text: str, year: int, patterns: tuple[re.Pattern, ...], yearless_only: bool = False) -> list[date]:
    """Ngày trong chữ; không ghi năm thì lấy `year`. yearless_only: bỏ ngày có ghi năm (trong văn bản luật đó là mốc
    lịch sử, không phải thời hạn lặp lại hằng năm)."""
    found = []
    for pattern in patterns:
        for day, month, written_year in pattern.findall(text):
            if yearless_only and written_year:
                continue
            try:
                found.append(date(int(written_year or year), int(month), int(day)))
            except ValueError:  # "31/2", "1/13" — không phải ngày
                continue
    return found


def calendar_note(day: date) -> dict | None:
    """Ghi chú lịch cho ngày nghỉ, hoặc None nếu là ngày làm việc."""
    if is_working_day(day):
        return None
    shifted = next_working_day(day)
    holiday = " (ngày lễ)" if (day.day, day.month) in FIXED_HOLIDAYS else ""
    return {"ngay": day.isoformat(), "ngay_lui": shifted.isoformat(),
            "ghi_chu": f"{day:%d/%m/%Y} là {WEEKDAYS[day.weekday()]}{holiday} → ngày cuối cùng của thời hạn tính là "
                       f"{WEEKDAYS[shifted.weekday()]} {shifted:%d/%m/%Y}"}


def calendar_notes(question: str, passages: list[str], year: int) -> list[dict]:
    """Ngày nghỉ trong câu hỏi (cả dạng "2-11") và trong các đoạn luật (chỉ dạng "ngày D tháng M" không ghi năm).
    Câu hỏi nêu ngày → chỉ giữ ghi chú có ngày đó (là ngày nghỉ, hoặc là ngày lùi tới): ghi chú thừa làm model lấy
    nhầm thứ của ngày khác."""
    asked = find_dates(question, year, (LONG_DATE, SHORT_DATE))
    days = list(asked)
    for text in passages:
        days += find_dates(text, year, (LONG_DATE,), yearless_only=True)
    notes = [note for day in dict.fromkeys(days) if (note := calendar_note(day))]
    asked_iso = {day.isoformat() for day in asked}
    related = [note for note in notes if note["ngay"] in asked_iso or note["ngay_lui"] in asked_iso]
    return (related or notes)[:MAX_NOTES]


def dates_without_basis(conclusion: str, sources: list[str], notes: list[dict], year: int) -> list[str]:
    """Ngày ghi đủ năm trong kết luận mà không có trong nguồn (đoạn trích, câu hỏi) hay lịch đã tính, và câu "ngày X là
    thứ Y" sai thứ. Kiểm cả ngày — kiểm từng số rời thì "01/11/2026" lọt vì "01", "11" có ở chỗ khác."""
    allowed = {day for text in sources for day in find_dates(text, year, (LONG_DATE, SHORT_DATE))}
    allowed |= {date.fromisoformat(note[key]) for note in notes for key in ("ngay", "ngay_lui")}
    problems = []
    for match in DATED.finditer(conclusion):
        day = dated_value(match)
        if day is None or day not in allowed:
            problems.append(match[0])
        elif match["weekday"] and match["weekday"].lower() != WEEKDAYS[day.weekday()].lower():
            problems.append(f"{match[0]} (đúng là {WEEKDAYS[day.weekday()]})")
    return problems


def dated_value(match: re.Match) -> date | None:
    parts = (match["year"] or match["year2"], match["month"] or match["month2"], match["day"] or match["day2"])
    try:
        return date(*map(int, parts))
    except ValueError:
        return None


async def add_deadline_rule(question: str, articles: list[dict], as_of_date: str) -> tuple[list[dict], list[dict]]:
    """(Điều, lịch ngày nghỉ): câu hỏi về thời hạn → thêm Điều quy tắc ngày nghỉ, tính lịch. Không nói về thời hạn →
    giữ nguyên, lịch rỗng."""
    if not DEADLINE_WORDS.search(remove_diacritics(question)):
        return articles, []
    async with await psycopg.AsyncConnection.connect(config.DATABASE_CONNECTION, row_factory=dict_row) as conn:
        rule = await (await conn.execute(HOLIDAY_RULE_SQL, {"as_of": as_of_date})).fetchone()
    if rule is not None and rule["chunk_id"] not in {a["chunk_id"] for a in articles}:
        articles = articles + [{**rule, "score": 0.0, "nguon": ["quy_tac_ngay_nghi"]}]
    texts = await load_chunk_texts([a["chunk_id"] for a in articles])
    year = date.fromisoformat(str(as_of_date)[:10]).year
    return articles, calendar_notes(question, list(texts.values()), year)


def with_calendar_notes(conclusion: str, question: str, notes: list[dict], year: int) -> str:
    """Kết luận nhắc một ngày nghỉ, hoặc câu hỏi nêu ngày nghỉ / ngày lùi tới → thêm dòng lịch do code tính ở cuối,
    kể cả khi model đã tự viết ngày lùi: dòng này là bản tính tất định để người đọc đối chiếu."""
    in_conclusion = set(find_dates(conclusion, year, (LONG_DATE, SHORT_DATE)))
    in_question = set(find_dates(question, year, (LONG_DATE, SHORT_DATE)))
    lines = [note["ghi_chu"] for note in notes
             if date.fromisoformat(note["ngay"]) in in_conclusion | in_question
             or date.fromisoformat(note["ngay_lui"]) in in_question]
    return conclusion + "".join(f"\n\nLịch: {line}." for line in lines)


def match_ranges(question: str, unit_texts: dict[str, str],
                 article_titles: dict[str, str] | None = None) -> tuple[list[dict], set[str]]:
    """Con số trong câu hỏi thuộc khoảng của khối nào (cùng đơn vị). Trả (dữ kiện, mã khối bị rút).

    Model nhỏ tự so khoảng thì sai ("75 ngày nằm trong 61–90" rồi vẫn ghi mức của 31–60) → code so. Trong một Điều,
    khi đã có khối chứa con số, các khối khác có khoảng cùng đơn vị mà không chứa con số bị rút khỏi ngữ cảnh. Khối có
    khoảng khác đơn vị (mức tiền phạt của khoản) giữ nguyên. unit_texts: mã khối → chữ của khối. article_titles: số
    đoạn → "Điều 13. Xử phạt …" — nhiều Điều cùng có khoảng 61–90 ngày (chậm nộp hồ sơ khai thuế, chậm đăng ký thuế)
    thì dữ kiện ghi tên Điều để model chọn đúng đối tượng (đo 29/11/2026: thiếu tên Điều → chọn nhầm mức 3–5 triệu)."""
    article_titles = article_titles or {}
    facts, dropped = [], set()
    ranges = {code: find_ranges(text) for code, text in unit_texts.items()}
    for quantity in dict.fromkeys(find_quantities(question)):
        for article in dict.fromkeys(code.split(".")[0] for code in unit_texts):
            same_unit = {code: [r for r in found if r.unit == quantity.unit] for code, found in ranges.items()
                         if code.split(".")[0] == article and any(r.unit == quantity.unit for r in found)}
            matched = [code for code, found in same_unit.items() if any(r.contains(quantity) for r in found)]
            if not matched:
                continue
            for code in matched:
                where = next(r for r in same_unit[code] if r.contains(quantity))
                title = f" ({article_titles[article]})" if article in article_titles else ""
                facts.append({"ma": code, "chu": f"{readable_number(quantity.value, quantity.unit)} "
                              f"{where.describe().rsplit(' ', 1)[-1]} trong câu hỏi thuộc khối {code}{title}: "
                              f"{where.describe()}"})
            dropped |= set(same_unit) - set(matched)
    return facts, dropped


def fix_weekdays(text: str) -> tuple[str, list[str]]:
    """Sửa tất định thứ trong tuần ghi sai cạnh một ngày đủ năm ('02/11/2026 là thứ Bảy' → 'thứ Hai'). Trả (chữ đã
    sửa, các chỗ đã sửa). Ngày sai thì không sửa — guardrail c gắn cờ (dates_without_basis)."""
    fixes, pieces, last = [], [], 0
    for match in DATED.finditer(text):
        day = dated_value(match)
        if day is None or not match["weekday"]:
            continue
        right = WEEKDAYS[day.weekday()]
        if match["weekday"].lower() != right.lower():
            start, end = match.span("weekday")
            pieces += [text[last:start], right]
            last = end
            fixes.append(f"{day:%d/%m/%Y}: {match['weekday']} → {right}")
    return "".join(pieces) + text[last:], fixes


def self_check() -> None:
    units = {"2.3": "Phạt tiền từ 5.000.000 đồng đến 8.000.000 đồng đối với hành vi quá thời hạn từ 31 ngày đến 60 ngày",
             "2.4": "Phạt tiền từ 8.000.000 đồng đến 15.000.000 đồng đối với một trong các hành vi sau:",
             "2.4.a": "Nộp hồ sơ khai thuế quá thời hạn từ 61 ngày đến 90 ngày;",
             "2.4.b": "Nộp hồ sơ khai thuế quá thời hạn từ 91 ngày trở lên nhưng không phát sinh số thuế phải nộp;",
             "3.1": "Thời hạn nộp hồ sơ chậm nhất là ngày thứ 30 kể từ ngày phát sinh"}
    facts, dropped = match_ranges("Nộp hồ sơ khai thuế chậm 75 ngày thì bị phạt bao nhiêu?", units)
    assert [f["ma"] for f in facts] == ["2.4.a"] and "từ 61 đến 90 ngày" in facts[0]["chu"], facts
    assert dropped == {"2.3", "2.4.b"}, dropped  # câu dẫn 2.4 (mức tiền) giữ; Điều khác không đụng
    titled, _ = match_ranges("chậm 75 ngày", units, {"2": "Điều 13. Xử phạt chậm nộp hồ sơ khai thuế"})
    assert titled[0]["chu"].startswith("75 ngày trong câu hỏi thuộc khối 2.4.a (Điều 13. Xử phạt chậm nộp hồ sơ khai "
                                       "thuế): "), titled
    assert match_ranges("Thuế suất là bao nhiêu?", units) == ([], set()), "không có con số → không dữ kiện"
    assert match_ranges("chậm 200 tháng", units) == ([], set()), "khác đơn vị → không so"
    fixed, fixes = fix_weekdays("Hạn là 02/11/2026 (thứ Bảy), không phải 31/10/2026 là thứ Bảy.")
    assert fixed == "Hạn là 02/11/2026 (thứ Hai), không phải 31/10/2026 là thứ Bảy.", fixed
    assert fixes == ["02/11/2026: thứ Bảy → thứ Hai"]
    assert not is_working_day(date(2026, 10, 31)) and next_working_day(date(2026, 10, 31)) == date(2026, 11, 2)
    assert next_working_day(date(2026, 4, 30)) == date(2026, 5, 4), "30/4 thứ Năm, 1/5 thứ Sáu → thứ Hai 4/5"
    assert find_dates("Ngày 2-11 là hạn cuối", 2026, (LONG_DATE, SHORT_DATE)) == [date(2026, 11, 2)]
    assert find_dates("theo 25/2026/VBHN-BTC, giảm 1/13", 2026, (SHORT_DATE,)) == []
    passage = "chậm nhất là ngày 31 tháng 10; có hiệu lực từ ngày 01 tháng 7 năm 2026; ngày 31 tháng 3 năm dương lịch"
    assert find_dates(passage, 2026, (LONG_DATE,), yearless_only=True) == [date(2026, 10, 31), date(2026, 3, 31)]
    notes = calendar_notes("Ngày 2-11 là hạn cuối nộp thuế sử dụng đất phi nông nghiệp", [passage], 2026)
    assert [n["ngay"] for n in notes] == ["2026-10-31"], notes  # 2/11 là thứ Hai, 31/3/2026 là thứ Ba
    assert "thứ Bảy" in notes[0]["ghi_chu"] and "02/11/2026" in notes[0]["ghi_chu"]
    assert DEADLINE_WORDS.search(remove_diacritics("Ngày 2-11 là hạn cuối nộp thuế"))
    assert DEADLINE_WORDS.search(remove_diacritics("Thời hạn nộp tờ khai quý"))
    assert not DEADLINE_WORDS.search(remove_diacritics("Thuế suất thuế thu nhập doanh nghiệp là bao nhiêu?"))
    assert not DEADLINE_WORDS.search(remove_diacritics("năm 2026 có được gia hạn nộp thuế GTGT, TNCN, TNDN"))
    added = with_calendar_notes("Hạn nộp chậm nhất là ngày 31 tháng 10.", "Hạn nộp thuế đất?", notes, 2026)
    assert added.endswith("tính là thứ Hai 02/11/2026."), added
    assert with_calendar_notes("Thuế suất 20%.", "Thuế suất?", notes, 2026) == "Thuế suất 20%."
    assert with_calendar_notes("Đúng.", "Ngày 2-11 là hạn cuối?", notes, 2026).endswith("02/11/2026."), "ngày lùi trong câu hỏi"
    noisy = calendar_notes("Hạn nộp thuế đất phi nông nghiệp?", [passage + "; chậm nhất là ngày 31 tháng 5"], 2026)
    assert [n["ngay"] for n in noisy] == ["2026-10-31", "2026-05-31"], "không nêu ngày → giữ mọi ngày nghỉ"
    wrong = ("Ngày 31/10/2026 là Chủ nhật nên hạn là thứ Hai 01/11/2026. "
             "Hạn chậm nhất ngày 31 tháng 10 năm 2026 (thứ Bảy), lùi sang 02/11/2026 là thứ Hai.")
    problems = dates_without_basis(wrong, [passage], notes, 2026)
    assert problems == ["31/10/2026 là Chủ nhật (đúng là thứ Bảy)", "01/11/2026"], problems
    print("PASS")


if __name__ == "__main__":
    if "--check" in sys.argv:
        self_check()
