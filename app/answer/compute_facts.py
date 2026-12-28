"""Dữ kiện code tính thay model (quy tắc bất biến số 12, docs/architecture.md — Luồng trả lời):
  - match_ranges: con số trong câu hỏi thuộc khoảng của khối luật nào ("75 ngày thuộc khối 2.4.a: từ 61 đến 90 ngày");
  - thời hạn rơi vào ngày nghỉ (dưới đây); fix_weekdays sửa thứ trong tuần model ghi sai.

Văn bản ghi "chậm nhất là ngày 31 tháng 10"; năm 2026 ngày đó là thứ Bảy, nên theo quy tắc ngày nghỉ (Điều 3 Nghị định
252/2026/NĐ-CP) hạn là thứ Hai 02/11/2026. Model nhỏ không tự tính thứ trong tuần → code tính (quy tắc bất biến số 12):
  - add_deadline_rule (trước khi đóng gói ngữ cảnh): câu hỏi về thời hạn → thêm Điều quy tắc ngày nghỉ còn hiệu lực tại mốc vào
    ngữ cảnh, tính sẵn lịch cho ngày "D tháng M" trong các đoạn tìm được (và ngày trong câu hỏi) ở năm của mốc;
  - with_calendar_notes (gọi trong check_answer): kết luận nhắc một ngày nghỉ mà chưa nêu ngày lùi → thêm dòng lịch.
Lịch: thứ Bảy, Chủ nhật, ngày lễ dương lịch cố định (FIXED_HOLIDAYS) và ngày nghỉ riêng của từng năm trong bảng
public_holidays (Tết Âm lịch, Giỗ Tổ, nghỉ bù, làm bù). Năm chưa có trong bảng thì ghi chú nói rõ là chưa tính.

Chạy bài tự kiểm: python -m app.answer.compute_facts --check
"""

import re
import sys
from collections.abc import Callable
from dataclasses import dataclass, field
from datetime import date, timedelta

import psycopg
from psycopg.rows import dict_row

from app import config
from app.answer.load_articles import FILTER_SQL, FROM_SQL, SELECT_COLUMNS, load_chunk_texts
from app.answer.read_legal_expressions import (
    DATED, LONG_DATE, SHORT_DATE, find_quantities, find_ranges, readable_number, remove_diacritics, time_points,
    without_document_mentions,
)

# Câu hỏi về thời hạn (đã bỏ dấu): "thời hạn", "hạn cuối", "hạn nộp", "là hạn", "chậm nhất", "đến hạn", "quá hạn"
# "gia hạn nộp" không phải câu hỏi về ngày cuối cùng của thời hạn
DEADLINE_WORDS = re.compile(
    r"\b(?:thoi han|(?<!gia )han (?:cuoi|chot|nop|khai)|la han|cham nhat|den han|qua han|ngay cuoi)\b")
# Ngày lễ dương lịch cố định → năm đầu tiên được nghỉ (0: từ trước). Bộ luật Lao động 2019, Điều 112: Tết Dương lịch,
# 30/4, 1/5, Quốc khánh 2/9; Nghị quyết 28/2026/QH16, Điều 2: Ngày Văn hóa Việt Nam 24/11, hiệu lực 01/7/2026
FIXED_HOLIDAYS = {(1, 1): 0, (30, 4): 0, (1, 5): 0, (2, 9): 0, (24, 11): 2026}
# Khoảng ngày (tháng, ngày) kỳ nghỉ Tết Âm lịch có thể rơi vào: mùng Một từ 21/1 tới 20/2, nghỉ từ trước một, hai ngày
TET_WINDOW = ((1, 19), (2, 27))
# "ngày 31 tháng 01 năm sau", "… của năm tiếp theo" trong văn bản luật
FOLLOWING_YEAR = re.compile(r"\s+(?:của\s+)?năm\s+(?:sau|tiếp theo|kế tiếp|liền kề|liền sau)\b")
WEEKDAYS = ["thứ Hai", "thứ Ba", "thứ Tư", "thứ Năm", "thứ Sáu", "thứ Bảy", "Chủ nhật"]
MAX_NOTES = 5
HOLIDAY_RULE_SQL = f"""
    select {SELECT_COLUMNS}
    {FROM_SQL}
    where {FILTER_SQL}
      and ch.text like '%%ngày cuối cùng của thời hạn%%trùng với ngày nghỉ%%'
    order by d.ngay_ban_hanh desc nulls last
    limit 1"""


@dataclass(frozen=True)
class WorkCalendar:
    """Lịch làm việc của cơ quan nhà nước. Hai bảng rỗng: chỉ biết cuối tuần và ngày lễ cố định."""
    days_off: dict[date, str] = field(default_factory=dict)  # ngày trong tuần được nghỉ → tên
    worked_weekends: frozenset[date] = frozenset()  # ngày cuối tuần đi làm bù

    def is_working_day(self, day: date) -> bool:
        if day in self.worked_weekends:
            return True
        return day.weekday() < 5 and day not in self.days_off and not is_fixed_holiday(day)

    def next_working_day(self, day: date) -> date:
        day += timedelta(days=1)
        while not self.is_working_day(day):
            day += timedelta(days=1)
        return day

    def knows_year(self, year: int) -> bool:
        return any(day.year == year for day in self.days_off)


def is_fixed_holiday(day: date) -> bool:
    first_year = FIXED_HOLIDAYS.get((day.day, day.month))
    return first_year is not None and day.year >= first_year


def next_occurrence(day: int, month: int, start: date) -> date:
    """Lần đầu ngày D/M rơi vào `start` hoặc sau đó."""
    for year in range(start.year, start.year + 9):  # 29/2 cách nhau tối đa 8 năm
        try:
            if (candidate := date(year, month, day)) >= start:
                return candidate
        except ValueError:
            continue
    raise ValueError(f"{day}/{month} không phải ngày")


def full_date_reader(question: str, as_of: date) -> Callable[..., date]:
    """Hàm (ngày, tháng) → ngày đủ năm, cho ngày không ghi năm. Câu hỏi nêu năm → năm của mốc. Không nêu → lần gần mốc
    nhất: hỏi cuối tháng 12 về hạn 31/1 là hỏi hạn sắp tới, không phải hạn đã qua 11 tháng. in_following_year (luật ghi
    "ngày 31 tháng 01 năm sau") → lần kế tiếp tính từ mốc: hạn của kỳ năm 2025 là 31/01/2026."""
    years = [as_of.year] if time_points(question) else [as_of.year, as_of.year + 1, as_of.year - 1]

    def full_date(day: int, month: int, in_following_year: bool = False) -> date:
        if in_following_year:
            return next_occurrence(day, month, as_of)
        candidates = []
        for year in years:
            try:
                candidates.append(date(year, month, day))
            except ValueError:  # 29/2 chỉ có ở năm nhuận
                continue
        if not candidates:
            raise ValueError(f"{day}/{month} không phải ngày")
        return min(candidates, key=lambda candidate: abs(candidate - as_of))

    return full_date


def find_dates(text: str, full_date: Callable[..., date], patterns: tuple[re.Pattern, ...],
               yearless_only: bool = False) -> list[date]:
    """Ngày trong chữ; không ghi năm thì `full_date` chọn năm. yearless_only: bỏ ngày có ghi năm (trong văn bản luật đó
    là mốc lịch sử, không phải thời hạn lặp lại hằng năm)."""
    found = []
    for pattern in patterns:
        for match in pattern.finditer(text):
            day, month, written_year = match.groups()
            if yearless_only and written_year:
                continue
            try:
                found.append(date(int(written_year), int(month), int(day)) if written_year
                             else full_date(int(day), int(month), bool(FOLLOWING_YEAR.match(text, match.end()))))
            except ValueError:  # "31/2", "1/13" — không phải ngày
                continue
    return found


def asked_dates(question: str, full_date: Callable[..., date]) -> list[date]:
    """Ngày người hỏi nêu; ngày ban hành viết kèm số hiệu văn bản không phải ngày được hỏi."""
    return find_dates(without_document_mentions(question), full_date, (LONG_DATE, SHORT_DATE))


def calendar_note(day: date, calendar: WorkCalendar) -> dict | None:
    """Ghi chú lịch cho ngày nghỉ, hoặc None nếu là ngày làm việc. Ngày trong tuần có thể rơi vào kỳ nghỉ Tết của năm chưa
    có lịch → ghi chú nói là chưa biết, để câu trả lời không coi nó là ngày làm việc."""
    if calendar.is_working_day(day):
        if calendar.knows_year(day.year) or not TET_WINDOW[0] <= (day.month, day.day) <= TET_WINDOW[1]:
            return None
        return {"ngay": day.isoformat(), "ngay_lui": day.isoformat(),
                "ghi_chu": f"{day:%d/%m/%Y} là {WEEKDAYS[day.weekday()]}, có thể rơi vào kỳ nghỉ Tết Âm lịch — chưa có lịch "
                           f"nghỉ năm {day.year} để tính"}
    shifted = calendar.next_working_day(day)
    name = "ngày lễ" if is_fixed_holiday(day) else calendar.days_off.get(day)
    missing = "" if calendar.knows_year(day.year) else (
        f" (chưa tính Tết Âm lịch, Giỗ Tổ, nghỉ bù: chưa có lịch nghỉ năm {day.year})")
    return {"ngay": day.isoformat(), "ngay_lui": shifted.isoformat(),
            "ghi_chu": f"{day:%d/%m/%Y} là {WEEKDAYS[day.weekday()]}{f' ({name})' if name else ''} → ngày cuối cùng của "
                       f"thời hạn tính là {WEEKDAYS[shifted.weekday()]} {shifted:%d/%m/%Y}{missing}"}


def calendar_notes(question: str, passages: list[str], as_of: date, calendar: WorkCalendar) -> list[dict]:
    """Ngày nghỉ trong câu hỏi (cả dạng "2-11") và trong các đoạn luật (chỉ dạng "ngày D tháng M" không ghi năm).
    Câu hỏi nêu ngày → chỉ giữ ghi chú có ngày đó (là ngày nghỉ, hoặc là ngày lùi tới): ghi chú thừa làm model lấy
    nhầm thứ của ngày khác."""
    full_date = full_date_reader(question, as_of)
    asked = asked_dates(question, full_date)
    days = list(asked)
    for text in passages:
        days += find_dates(text, full_date, (LONG_DATE,), yearless_only=True)
    notes = [note for day in dict.fromkeys(days) if (note := calendar_note(day, calendar))]
    asked_iso = {day.isoformat() for day in asked}
    related = [note for note in notes if note["ngay"] in asked_iso or note["ngay_lui"] in asked_iso]
    return (related or notes)[:MAX_NOTES]


def dates_without_basis(conclusion: str, question: str, sources: list[str], notes: list[dict],
                        as_of: date) -> list[str]:
    """Ngày ghi đủ năm trong kết luận mà không có trong câu hỏi, nguồn (đoạn trích, mốc) hay lịch đã tính, và câu "ngày X
    là thứ Y" sai thứ. Kiểm cả ngày — kiểm từng số rời thì "01/11/2026" lọt vì "01", "11" có ở chỗ khác."""
    full_date = full_date_reader(question, as_of)
    allowed = {day for text in [question, *sources] for day in find_dates(text, full_date, (LONG_DATE, SHORT_DATE))}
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
        special_days = await (await conn.execute("select day, name, is_day_off from public_holidays")).fetchall()
    if rule is not None and rule["chunk_id"] not in {a["chunk_id"] for a in articles}:
        articles = articles + [{**rule, "score": 0.0, "nguon": ["quy_tac_ngay_nghi"]}]
    texts = await load_chunk_texts([a["chunk_id"] for a in articles])
    calendar = WorkCalendar({row["day"]: row["name"] for row in special_days if row["is_day_off"]},
                            frozenset(row["day"] for row in special_days if not row["is_day_off"]))
    as_of = date.fromisoformat(str(as_of_date)[:10])
    return articles, calendar_notes(question, list(texts.values()), as_of, calendar)


def with_calendar_notes(conclusion: str, question: str, notes: list[dict], as_of: date) -> str:
    """Kết luận nhắc một ngày nghỉ, hoặc câu hỏi nêu ngày nghỉ / ngày lùi tới → thêm dòng lịch do code tính ở cuối,
    kể cả khi model đã tự viết ngày lùi: dòng này là bản tính tất định để người đọc đối chiếu."""
    full_date = full_date_reader(question, as_of)
    in_conclusion = set(find_dates(conclusion, full_date, (LONG_DATE, SHORT_DATE)))
    in_question = set(asked_dates(question, full_date))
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
    # lịch: cuối tuần, ngày lễ cố định, ngày nghỉ riêng của năm, làm bù
    plain = WorkCalendar()
    calendar = WorkCalendar(
        {date(2027, 2, day): "nghỉ Tết Âm lịch" for day in (4, 5, 8, 9, 10)} | {date(2027, 5, 3): "nghỉ bù ngày 1/5"}
        | {date(2026, 8, 31): "nghỉ Quốc khánh", date(2026, 9, 1): "nghỉ Quốc khánh"}, frozenset({date(2026, 8, 22)}))
    assert not plain.is_working_day(date(2026, 10, 31)) and plain.next_working_day(date(2026, 10, 31)) == date(2026, 11, 2)
    assert plain.next_working_day(date(2026, 4, 30)) == date(2026, 5, 4), "30/4 thứ Năm, 1/5 thứ Sáu → thứ Hai 4/5"
    assert calendar.next_working_day(date(2027, 2, 4)) == date(2027, 2, 11), "cả kỳ nghỉ Tết 2027"
    assert calendar.next_working_day(date(2027, 4, 30)) == date(2027, 5, 4), "30/4, 1/5, Chủ nhật, nghỉ bù 3/5"
    assert calendar.next_working_day(date(2026, 8, 31)) == date(2026, 9, 3)
    assert calendar.is_working_day(date(2026, 8, 22)) and not plain.is_working_day(date(2026, 8, 22)), "thứ Bảy làm bù"
    assert plain.is_working_day(date(2025, 11, 24)) and not plain.is_working_day(date(2026, 11, 24)), "24/11 từ 2026"
    tet = calendar_note(date(2027, 2, 5), calendar)
    assert tet["ghi_chu"] == ("05/02/2027 là thứ Sáu (nghỉ Tết Âm lịch) → ngày cuối cùng của thời hạn tính là thứ Năm "
                              "11/02/2027"), tet
    assert "chưa có lịch nghỉ năm 2028" in calendar_note(date(2028, 1, 1), calendar)["ghi_chu"]
    unknown_tet = calendar_note(date(2028, 1, 31), calendar)
    assert unknown_tet["ngay_lui"] == "2028-01-31" and "có thể rơi vào kỳ nghỉ Tết" in unknown_tet["ghi_chu"], unknown_tet
    assert calendar_note(date(2028, 3, 31), calendar) is None and calendar_note(date(2027, 2, 24), calendar) is None
    # ngày không ghi năm
    in_2026 = full_date_reader("hạn năm 2026", date(2026, 10, 23))
    december = full_date_reader("Hạn nộp ngày 31/1 là thứ mấy", date(2026, 12, 28))
    assert december(31, 1) == date(2027, 1, 31) and december(31, 10) == date(2026, 10, 31), "lần gần mốc nhất"
    assert full_date_reader("ngày 31/1 năm 2026", date(2026, 12, 28))(31, 1) == date(2026, 1, 31), "nêu năm → đúng năm đó"
    assert full_date_reader("hạn 31/12", date(2027, 1, 5))(31, 12) == date(2026, 12, 31)
    for question, mark, day in (("Hạn nộp hồ sơ kỳ năm 2025", date(2025, 12, 31), date(2026, 1, 31)),
                                ("Hạn nộp hồ sơ tháng 1/2026", date(2026, 1, 31), date(2026, 1, 31)),
                                ("Hạn nộp hồ sơ năm 2026", date(2026, 10, 23), date(2027, 1, 31)),
                                ("Hạn nộp hồ sơ", date(2026, 3, 10), date(2027, 1, 31))):
        for text in ("chậm nhất là ngày 31 tháng 01 năm sau", "chậm nhất là ngày 31 tháng 01 của năm tiếp theo"):
            assert find_dates(text, full_date_reader(question, mark), (LONG_DATE,), yearless_only=True) == [day], question
    assert next_occurrence(29, 2, date(2026, 3, 1)) == date(2028, 2, 29)
    assert asked_dates("Nghị định 125/2020/NĐ-CP ngày 19/10/2020, hạn 2-11", in_2026) == [date(2026, 11, 2)]
    assert find_dates("hạn 29/2", december, (SHORT_DATE,)) == [], "không năm nào quanh mốc có 29/2"
    assert find_dates("Ngày 2-11 là hạn cuối", in_2026, (LONG_DATE, SHORT_DATE)) == [date(2026, 11, 2)]
    assert find_dates("theo 25/2026/VBHN-BTC, giảm 1/13", in_2026, (SHORT_DATE,)) == []
    passage = "chậm nhất là ngày 31 tháng 10; có hiệu lực từ ngày 01 tháng 7 năm 2026; ngày 31 tháng 3 năm dương lịch"
    assert find_dates(passage, in_2026, (LONG_DATE,), yearless_only=True) == [date(2026, 10, 31), date(2026, 3, 31)]
    as_of = date(2026, 10, 23)
    notes = calendar_notes("Ngày 2-11 là hạn cuối nộp thuế sử dụng đất phi nông nghiệp", [passage], as_of, calendar)
    assert [n["ngay"] for n in notes] == ["2026-10-31"], notes  # 2/11 là thứ Hai, 31/3/2026 là thứ Ba
    assert "thứ Bảy" in notes[0]["ghi_chu"] and notes[0]["ghi_chu"].endswith("02/11/2026"), notes
    upcoming = calendar_notes("Hạn nộp hồ sơ là khi nào?", ["chậm nhất là ngày 31 tháng 01"], date(2026, 12, 28), calendar)
    assert [n["ngay"] for n in upcoming] == ["2027-01-31"] and "thứ Hai 01/02/2027" in upcoming[0]["ghi_chu"], upcoming
    assert DEADLINE_WORDS.search(remove_diacritics("Ngày 2-11 là hạn cuối nộp thuế"))
    assert DEADLINE_WORDS.search(remove_diacritics("Thời hạn nộp tờ khai quý"))
    assert not DEADLINE_WORDS.search(remove_diacritics("Thuế suất thuế thu nhập doanh nghiệp là bao nhiêu?"))
    assert not DEADLINE_WORDS.search(remove_diacritics("năm 2026 có được gia hạn nộp thuế GTGT, TNCN, TNDN"))
    added = with_calendar_notes("Hạn nộp chậm nhất là ngày 31 tháng 10.", "Hạn nộp thuế đất?", notes, as_of)
    assert added.endswith("tính là thứ Hai 02/11/2026."), added
    assert with_calendar_notes("Thuế suất 20%.", "Thuế suất?", notes, as_of) == "Thuế suất 20%."
    assert with_calendar_notes("Đúng.", "Ngày 2-11 là hạn cuối?", notes, as_of).endswith("02/11/2026."), "ngày lùi trong câu hỏi"
    noisy = calendar_notes("Hạn nộp thuế đất phi nông nghiệp năm 2026?",
                           [passage + "; chậm nhất là ngày 31 tháng 5"], as_of, calendar)
    assert [n["ngay"] for n in noisy] == ["2026-10-31", "2026-05-31"], "không nêu ngày → giữ mọi ngày nghỉ"
    wrong = ("Ngày 31/10/2026 là Chủ nhật nên hạn là thứ Hai 01/11/2026. "
             "Hạn chậm nhất ngày 31 tháng 10 năm 2026 (thứ Bảy), lùi sang 02/11/2026 là thứ Hai.")
    problems = dates_without_basis(wrong, "Hạn nộp thuế đất?", [passage], notes, as_of)
    assert problems == ["31/10/2026 là Chủ nhật (đúng là thứ Bảy)", "01/11/2026"], problems
    print("PASS")


if __name__ == "__main__":
    if "--check" in sys.argv:
        self_check()
