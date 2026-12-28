"""Dữ kiện code tính thay model (quy tắc bất biến số 12, docs/architecture.md — Luồng trả lời):
  - match_ranges: con số trong câu hỏi thuộc khoảng của khối luật nào ("75 ngày thuộc khối 2.4.a: từ 61 đến 90 ngày");
  - period_notes: hạn của kỳ khai thuế trong câu hỏi ("quý 4/2026", luật ghi "ngày cuối cùng của tháng đầu của quý tiếp
    theo" → 31/01/2027 là Chủ nhật → thứ Hai 01/02/2027). Code chỉ đổi cụm chữ của luật thành ngày; cụm nào áp dụng cho
    hồ sơ được hỏi thì model chọn theo khối nó dẫn;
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
from app.answer.load_articles import (
    FILTER_SQL, FROM_SQL, REPLACED_BY_SQL, SELECT_COLUMNS, load_chunk_texts, provision_label, without_future_parts,
)
from app.answer.read_legal_expressions import (
    DATED, LONG_DATE, NEXT, SHORT_DATE, TaxPeriod, find_quantities, find_ranges, last_day_of_month, period_deadlines,
    readable_number, remove_diacritics, tax_periods, time_points, without_document_mentions,
)
from app.answer.use_text_in_force import use_text_in_force

# Câu hỏi về thời hạn (đã bỏ dấu): "thời hạn", "hạn cuối", "hạn nộp", "hạn quyết toán", "là hạn", "chậm nhất", "quá hạn"
# "gia hạn nộp" không phải câu hỏi về ngày cuối cùng của thời hạn
DEADLINE_WORDS = re.compile(
    r"\b(?:thoi han|(?<!gia )han (?:cuoi|chot|(?:tam )?nop|(?:ke )?khai|quyet toan|to khai|thong bao)|la han|cham nhat|den han"
    r"|(?:qua|tre) han|ngay cuoi)\b")
# Có nêu kỳ khai thuế thì nhận rộng hơn: "hạn quý 4 là ngày mấy", "deadline tờ khai tháng 12", hoặc hỏi ngày kèm chữ khai,
# nộp: "tờ khai quý 4 nộp đến ngày nào", "nộp quý 4 ngày 1/2 có kịp không"
PERIOD_DEADLINE_WORDS = re.compile(r"\b(?:deadline|(?<!gioi )(?<!huu )(?<!vo )han(?! (?:muc|che|ngach)))\b")
ASKS_WHEN = re.compile(r"\b(?:khi nao|bao gio|luc nao|ngay nao|ngay may|ngay bao nhieu|kip|tre|muon)\b")
FILING_WORDS = re.compile(r"\b(?:nop|dong|gui|khai|quyet toan)\b")
# "Được gia hạn nộp thuế quý 1 đến ngày nào": hạn mới nằm trong nghị định gia hạn, không phải hạn thường của kỳ
EXTENSION = re.compile(r"\bgia han(?: (?:them|nop|thoi han|tien|thue|to khai|ho so))*\b")
# Ngày lễ dương lịch cố định → năm đầu tiên được nghỉ (0: từ trước). Bộ luật Lao động 2019, Điều 112: Tết Dương lịch,
# 30/4, 1/5, Quốc khánh 2/9; Nghị quyết 28/2026/QH16, Điều 2: Ngày Văn hóa Việt Nam 24/11, hiệu lực 01/7/2026
FIXED_HOLIDAYS = {(1, 1): 0, (30, 4): 0, (1, 5): 0, (2, 9): 0, (24, 11): 2026}
# Khoảng ngày (tháng, ngày) kỳ nghỉ Tết Âm lịch có thể rơi vào: mùng Một từ 21/1 tới 20/2, nghỉ từ trước một, hai ngày
TET_WINDOW = ((1, 19), (2, 27))
# "ngày 31 tháng 01 năm sau", "… của năm tiếp theo", "… của năm dương lịch tiếp theo" trong văn bản luật
FOLLOWING_YEAR = re.compile(rf"\s+(?:của\s+)?năm\s+(?:dương lịch\s+)?(?:{NEXT}|liền kề|liền sau)\b")
WEEKDAYS = ["thứ Hai", "thứ Ba", "thứ Tư", "thứ Năm", "thứ Sáu", "thứ Bảy", "Chủ nhật"]
MAX_NOTES = 5  # dòng lịch ngày nghỉ
MAX_PERIOD_NOTES = 14  # dòng hạn của kỳ: đủ cho 12 tháng, hoặc hai năm quyết toán
# "Điều chỉnh mức giảm trừ gia cảnh quy định tại khoản 1 Điều 19 của Luật … như sau:"
ADJUSTED_LEVEL = re.compile(r"Điều chỉnh\s+(?P<level>mức\s[^.;:]{3,80}?)\s+quy định tại\s+"
                            r"(?P<place>(?:khoản\s+\d+\s+)?Điều\s+\d+\s+(?:của\s+)?(?:Luật|Nghị|Thông)[^.;:]{0,60}?"
                            r"\d+/\d{4}/[\w-]+)[^.;:]{0,200}\bnhư sau\s*:")
# Dòng luật nói về khai, nộp thuế: "ngày 10 của tháng sau" còn là hạn báo cáo kho ngoại quan, thời điểm lập hoá đơn
FILING_RULE_LINE = re.compile(r"khai thuế|nộp thuế|tạm nộp|quyết toán|tờ khai|nghĩa vụ thuế|thông báo doanh thu", re.IGNORECASE)
# Kỳ trong câu hỏi: ngày không ghi năm ("nộp quý 4/2026 ngày 1/2") là ngày quanh hạn của kỳ, chừng này ngày sau cuối kỳ
DAYS_FROM_PERIOD_TO_DEADLINE = 45
HOLIDAY_RULE_SQL = f"""
    select {SELECT_COLUMNS}
    {FROM_SQL}
    where {FILTER_SQL}
      and ch.text like '%%ngày cuối cùng của thời hạn%%trùng với ngày nghỉ%%'
    order by d.ngay_ban_hanh desc nulls last
    limit 1"""
# Điều "Thời hạn nộp hồ sơ khai thuế" chung cho mọi loại thuế tại mốc (Điều 10 Nghị định 252/2026/NĐ-CP; trước 01/7/2026
# là Điều 44 Luật Quản lý thuế 38/2019/QH14): Điều có hạn của cả kỳ tháng và kỳ quý, tên Điều nói về hạn nộp hồ sơ
FILING_RULE_SQL = f"""
    select {SELECT_COLUMNS}
    {FROM_SQL}
    where {FILTER_SQL}
      and ch.text like '%%tháng tiếp theo tháng phát sinh nghĩa vụ thuế%%'
      and ch.text like '%%quý tiếp theo quý phát sinh nghĩa vụ thuế%%'
      and p.ten ilike '%%thời hạn%%nộp hồ sơ khai thuế%%'
      and {REPLACED_BY_SQL} is null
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


def full_date_reader(question: str, as_of: date, periods: list[TaxPeriod] | None = None) -> Callable[..., date]:
    """Hàm (ngày, tháng) → ngày đủ năm, cho ngày không ghi năm. Câu hỏi nêu năm → năm của mốc. Không nêu → lần gần mốc
    nhất: hỏi cuối tháng 12 về hạn 31/1 là hỏi hạn sắp tới, không phải hạn đã qua 11 tháng. in_following_year (luật ghi
    "ngày 31 tháng 01 năm sau") → năm liền sau kỳ năm được hỏi; không có kỳ năm → lần kế tiếp tính từ mốc: hạn của kỳ
    năm 2025 là 31/01/2026. `periods`: kỳ khai thuế được hỏi → lần gần hạn của kỳ nhất ("nộp quý 4/2026 ngày 1/2" là
    01/02/2027)."""
    near, years = as_of, [as_of.year] if time_points(question) else [as_of.year, as_of.year + 1, as_of.year - 1]
    if periods:
        near = last_day_of_month(periods[-1].year, periods[-1].last_month) + timedelta(days=DAYS_FROM_PERIOD_TO_DEADLINE)
        years = [near.year, near.year + 1, near.year - 1]
    yearly = [period.year for period in periods or [] if period.kind == "năm"]

    def full_date(day: int, month: int, in_following_year: bool = False) -> date:
        if in_following_year:
            return date(yearly[-1] + 1, month, day) if yearly else next_occurrence(day, month, as_of)
        candidates = []
        for year in years:
            try:
                candidates.append(date(year, month, day))
            except ValueError:  # 29/2 chỉ có ở năm nhuận
                continue
        if not candidates:
            raise ValueError(f"{day}/{month} không phải ngày")
        return min(candidates, key=lambda candidate: abs(candidate - near))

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


def period_notes(periods: list[TaxPeriod], passages: list[tuple[str, str]], calendar: WorkCalendar) -> list[dict]:
    """Hạn của từng kỳ, tính từ cụm chữ trong các đoạn luật (tên Điều, chữ); một ngày một dòng, mỗi cụm chữ ghi Điều gặp
    đầu tiên. Khác ghi chú lịch: có khoá "ky" (loại, số, năm) và "cum" (để pack_context giữ khối có cụm đó), và có dòng cả
    khi hạn là ngày làm việc — chính ngày đó là điều người dùng hỏi."""
    notes = []
    for period in periods:
        name = f"Kỳ {period.name}" + (" (tính theo năm dương lịch)" if period.kind == "năm" else "")
        deadlines: dict[date, dict[str, str]] = {}  # ngày → {cụm chữ: Điều gặp đầu tiên}
        for source, text in passages:
            for found in period_deadlines(text, period):
                if FILING_RULE_LINE.search(found.line):
                    deadlines.setdefault(found.day, {}).setdefault(found.phrase, source)
        for day, phrases in deadlines.items():
            note = calendar_note(day, calendar) or {
                "ngay": day.isoformat(), "ngay_lui": day.isoformat(),
                "ghi_chu": f"{day:%d/%m/%Y} là {WEEKDAYS[day.weekday()]}, ngày làm việc"}
            basis = "; ".join(f'{source} ghi "{phrase}"' for phrase, source in phrases.items())
            notes.append({**note, "ky": [period.kind, period.number, period.year], "cum": list(phrases),
                          "ghi_chu": f"{name}, {basis}: {note['ghi_chu']}"})
    return notes[:MAX_PERIOD_NOTES]


def noted_periods(notes: list[dict]) -> list[TaxPeriod]:
    """Các kỳ đã tính hạn trong ghi chú — bước kiểm đọc lại từ đây, không đọc lại câu hỏi."""
    return list(dict.fromkeys(TaxPeriod(*note["ky"]) for note in notes if "ky" in note))


def deadline_question(question: str, understood: str, as_of: date,
                      inherited_year: int | None = None) -> tuple[bool, list[TaxPeriod]]:
    """(có hỏi về thời hạn không, các kỳ khai thuế được hỏi). `understood`: câu tìm đã viết đủ ý — hỏi nối tiếp "còn quý 4
    thì sao" chỉ thấy là hỏi hạn ở đó. `inherited_year`: năm của mốc lấy từ lượt trước, dùng cho kỳ không ghi năm."""
    asks = False
    for text in dict.fromkeys([question, understood]):
        plain = EXTENSION.sub(" ", remove_diacritics(text))
        hinted = f"{text} (năm {inherited_year})" if inherited_year and not time_points(text) else text
        periods = tax_periods(hinted, as_of)
        about_deadline = DEADLINE_WORDS.search(plain)
        asks = asks or bool(about_deadline)
        if periods and (about_deadline or PERIOD_DEADLINE_WORDS.search(plain)
                        or (ASKS_WHEN.search(plain) and FILING_WORDS.search(plain))):
            return True, periods
    return asks, []


def calendar_notes(question: str, passages: list[str], as_of: date, calendar: WorkCalendar,
                   periods: list[TaxPeriod] | None = None) -> list[dict]:
    """Ngày nghỉ trong câu hỏi (cả dạng "2-11") và trong các đoạn luật (chỉ dạng "ngày D tháng M" không ghi năm).
    Câu hỏi nêu ngày → chỉ giữ ghi chú có ngày đó (là ngày nghỉ, hoặc là ngày lùi tới): ghi chú thừa làm model lấy
    nhầm thứ của ngày khác."""
    full_date = full_date_reader(question, as_of, periods)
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
    full_date = full_date_reader(question, as_of, noted_periods(notes))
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


async def add_deadline_rule(question: str, understood: str, articles: list[dict], as_of_date: str,
                            inherited_year: int | None = None) -> tuple[list[dict], list[dict]]:
    """(Điều, dữ kiện về hạn): câu hỏi về thời hạn → thêm Điều quy tắc ngày nghỉ, tính lịch; có nêu kỳ khai thuế → thêm cả
    Điều thời hạn nộp hồ sơ khai thuế, tính hạn của kỳ. Không nói về thời hạn → giữ nguyên, dữ kiện rỗng."""
    as_of = date.fromisoformat(str(as_of_date)[:10])
    asks, periods = deadline_question(question, understood, as_of, inherited_year)
    if not asks:
        return articles, []
    async with await psycopg.AsyncConnection.connect(config.DATABASE_CONNECTION, row_factory=dict_row) as conn:
        filing_rule = (await (await conn.execute(FILING_RULE_SQL, {"as_of": as_of_date})).fetchone()) if periods else None
        holiday_rule = await (await conn.execute(HOLIDAY_RULE_SQL, {"as_of": as_of_date})).fetchone()
        special_days = await (await conn.execute("select day, name, is_day_off from public_holidays")).fetchall()
    have = {a["chunk_id"] for a in articles}
    rules = [{**rule, "score": 0.0, "nguon": [source]}
             for rule, source in ((filing_rule, "thoi_han_khai_thue"), (holiday_rule, "quy_tac_ngay_nghi"))
             if rule is not None and rule["chunk_id"] not in have]
    articles = articles + await use_text_in_force(rules, as_of_date)
    texts = {a["chunk_id"]: a for a in articles}
    texts = {chunk_id: without_future_parts(text, texts[chunk_id])
             for chunk_id, text in (await load_chunk_texts(list(texts))).items()}
    calendar = WorkCalendar({row["day"]: row["name"] for row in special_days if row["is_day_off"]},
                            frozenset(row["day"] for row in special_days if not row["is_day_off"]))
    # hạn của kỳ: Điều thời hạn chung đứng trước; chỉ từ văn bản trích dẫn được (không OCR, không cách ly) và còn dùng
    usable = [a for a in articles if a["chunk_id"] in texts and a["text_origin"] == "native"
              and not (a.get("ly_do_cach_ly") or a.get("het_hieu_luc") or a.get("can_kiem_hieu_luc"))]
    usable.sort(key=lambda a: filing_rule is None or a["dieu_ten"] != filing_rule["dieu_ten"])
    of_periods = period_notes(periods, [
        (f"{provision_label(a['dieu_level'], a['dieu_so'])} {a['loai']} {a['so_hieu']}", texts[a["chunk_id"]])
        for a in usable], calendar)
    known_days = {note["ngay"] for note in of_periods}
    # đã có hạn của kỳ thì chỉ thêm lịch cho ngày người dùng nêu: ngày nghỉ trong các đoạn khác là hạn của việc khác
    others = [note for note in calendar_notes(question, [] if of_periods else list(texts.values()), as_of, calendar,
                                              noted_periods(of_periods))
              if note["ngay"] not in known_days]
    return articles, of_periods + others


def with_calendar_notes(conclusion: str, question: str, notes: list[dict], as_of: date) -> str:
    """Kết luận nhắc một ngày nghỉ, hoặc câu hỏi nêu ngày nghỉ / ngày lùi tới → thêm dòng lịch do code tính ở cuối,
    kể cả khi model đã tự viết ngày lùi: dòng này là bản tính tất định để người đọc đối chiếu. Hạn theo kỳ: thêm dòng khi
    kết luận nhắc ngày đó mà nó bị lùi, hoặc chỉ chép cụm chữ của luật ("ngày cuối cùng của tháng đầu quý tiếp theo") mà
    không ghi ngày; ngày làm việc đã ghi đủ thì không nhắc lại. Câu hỏi nêu ngày nộp ("quý 4 nộp ngày 2/2/2027 có quá hạn
    không") mà kết luận không ghi hạn → thêm dòng để người đọc tự so, khi kỳ đó chỉ có một hạn."""
    full_date = full_date_reader(question, as_of, noted_periods(notes))
    in_conclusion = set(find_dates(conclusion, full_date, (LONG_DATE, SHORT_DATE)))
    in_question = set(asked_dates(question, full_date))

    def is_mentioned(note: dict) -> bool:
        day, shifted = date.fromisoformat(note["ngay"]), date.fromisoformat(note["ngay_lui"])
        if "ky" not in note:
            return day in in_conclusion | in_question or shifted in in_question
        if in_question and day not in in_conclusion and sum(other.get("ky") == note["ky"] for other in notes) == 1:
            return True
        in_words = any(found.day == day for found in period_deadlines(conclusion, TaxPeriod(*note["ky"])))
        if day == shifted:
            return in_words and day not in in_conclusion
        return in_words or bool({day, shifted} & (in_conclusion | in_question))

    lines = [note["ghi_chu"] for note in notes if is_mentioned(note)]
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


def adjusted_level_notes(article_texts: list[str]) -> list[str]:
    """Điều điều chỉnh một mức đã ghi ở văn bản khác ("Điều chỉnh mức giảm trừ gia cảnh quy định tại khoản 1 Điều 19 của
    Luật … như sau"): dặn model dùng mức ở đây. Luật và bản hợp nhất vẫn in mức cũ, đọc rời từng Điều thì hai mức trông
    ngang nhau. `article_texts`: chữ các Điều theo thứ tự đoạn."""
    return [f"Đoạn {number} điều chỉnh {' '.join(match['level'].split())} ghi tại {' '.join(match['place'].split())}: dùng "
            f"mức ở đoạn {number}, không dùng mức cũ mà các đoạn khác còn ghi."
            for number, text in enumerate(article_texts, start=1) if (match := ADJUSTED_LEVEL.search(text[:600]))]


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
    adjusting = ("Điều 1. Mức giảm trừ gia cảnh\nĐiều chỉnh mức giảm trừ gia cảnh quy định tại khoản 1 Điều 19 của Luật Thuế "
                 "thu nhập cá nhân số 04/2007/QH12 như sau:\n1. Mức giảm trừ đối với người nộp thuế là 11 triệu đồng/tháng;")
    assert adjusted_level_notes(["Điều 19. Giảm trừ gia cảnh\n1. 9 triệu đồng/tháng", adjusting]) == [
        "Đoạn 2 điều chỉnh mức giảm trừ gia cảnh ghi tại khoản 1 Điều 19 của Luật Thuế thu nhập cá nhân số 04/2007/QH12: "
        "dùng mức ở đoạn 2, không dùng mức cũ mà các đoạn khác còn ghi."]
    assert adjusted_level_notes(["Điều 2. Chính phủ trình điều chỉnh mức giảm trừ gia cảnh quy định tại khoản này."]) == []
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
            reader = full_date_reader(question, mark, tax_periods(question, mark))
            assert find_dates(text, reader, (LONG_DATE,), yearless_only=True) == [day], question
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
    # hạn theo kỳ khai thuế
    law = ("2. … chậm nhất là ngày thứ 20 của tháng tiếp theo tháng phát sinh nghĩa vụ thuế.\n3. … chậm nhất là ngày cuối cùng "
           "của tháng đầu của quý tiếp theo quý phát sinh nghĩa vụ thuế.\n5. … a) ngày cuối cùng của tháng thứ 03 kể từ ngày kết "
           "thúc kỳ quyết toán thuế; c) ngày cuối cùng của tháng thứ 04 kể từ ngày kết thúc năm dương lịch")
    today = date(2026, 12, 28)
    law = [("Điều 10 Nghị định 252/2026/NĐ-CP", law)]
    month, quarter, year = TaxPeriod("tháng", 12, 2026), TaxPeriod("quý", 4, 2026), TaxPeriod("năm", 1, 2026)
    quarterly = period_notes([quarter], law + [("Điều 8", law[0][1])], calendar)
    assert [n["ghi_chu"] for n in quarterly] == [
        'Kỳ quý 4/2026, Điều 10 Nghị định 252/2026/NĐ-CP ghi "ngày cuối cùng của tháng đầu của quý tiếp theo": 31/01/2027 '
        'là Chủ nhật → ngày cuối cùng của thời hạn tính là thứ Hai 01/02/2027'], quarterly
    monthly = period_notes([month], law + [("Điều 1", "báo cáo kho ngoại quan chậm nhất ngày 05 của tháng tiếp theo")], calendar)
    assert len(monthly) == 1 and monthly[0]["ghi_chu"].endswith("20/01/2027 là thứ Tư, ngày làm việc"), monthly
    yearly = period_notes([year], law, calendar)
    assert [n["ngay_lui"] for n in yearly] == ["2027-03-31", "2027-05-04"], yearly
    assert len(period_notes([TaxPeriod("tháng", n, 2026) for n in range(1, 13)], law, calendar)) == 12, "đủ 12 tháng"
    same_day = period_notes([year], law + [
        ("Điều 8 Nghị định 68/2026/NĐ-CP", "khai quyết toán thuế chậm nhất là ngày 31 tháng 3 của năm dương lịch tiếp theo")], calendar)
    assert len(same_day) == 2 and len(same_day[0]["cum"]) == 2 and "Điều 8 Nghị định 68" in same_day[0]["ghi_chu"], same_day
    question = "Hạn nộp tờ khai tháng 12/2026?"
    in_words = with_calendar_notes("Chậm nhất là ngày thứ 20 của tháng tiếp theo.", question, monthly, today)
    assert in_words.endswith("20/01/2027 là thứ Tư, ngày làm việc."), in_words
    assert with_calendar_notes("Chậm nhất là ngày 20/01/2027.", question, monthly, today) == "Chậm nhất là ngày 20/01/2027."
    question = "Hạn nộp tờ khai quý 4/2026?"
    assert with_calendar_notes("Hạn là 01/02/2027.", question, quarterly, today).endswith("thứ Hai 01/02/2027.")
    assert with_calendar_notes("Hạn là ngày thứ 20 của tháng tiếp theo.", question, quarterly, today).count("Lịch") == 0
    assert dates_without_basis("Hạn là 01/02/2027 (thứ Hai), không phải 30/01/2027.", question, [], quarterly, today) == ["30/01/2027"]
    # ngày không ghi năm trong câu hỏi về một kỳ là ngày quanh hạn của kỳ đó
    question = "Nộp tờ khai quý 4/2026 ngày 1/2 có quá hạn không?"
    assert calendar_notes(question, [], today, calendar, [quarter]) == [], "01/02/2027 là thứ Hai, không phải 01/02/2026"
    assert with_calendar_notes("Không quá hạn.", question, quarterly, today).count("Lịch") == 1
    late = "Tờ khai quý 4/2026 nộp ngày 2/2/2027 có quá hạn không?"
    assert with_calendar_notes("Không quá hạn.", late, quarterly, today).endswith("thứ Hai 01/02/2027."), "kết luận không ghi hạn"
    assert with_calendar_notes("Có.", "Tờ khai tháng 12/2026 nộp 21/1/2027 có trễ không?", monthly, today).count("Lịch") == 1
    for text, names in (("Tờ khai quý 4 nộp đến ngày nào?", ["quý 4/2026"]), ("Hạn tạm nộp thuế TNDN quý 4/2026?", ["quý 4/2026"]),
                        ("Hạn quyết toán thuế năm 2026", ["năm 2026"]), ("Khi nào phải nộp thuế GTGT?", None),
                        ("Quý 4 khai gì?", None), ("nộp quý 4/2026 ngày 1/2/2027 có bị trễ hạn không", ["quý 4/2026"]),
                        ("nộp tờ khai quý 4 ngày 1/2 có kịp không", ["quý 4/2026"]), ("deadline tờ khai tháng 12", ["tháng 12/2026"]),
                        ("Hạn quý 4 là 31/1/2027 hay 1/2/2027?", ["quý 4/2026"]), ("Hạn mức quý 4/2026 là bao nhiêu", None),
                        ("Được gia hạn nộp thuế GTGT quý 1/2025 đến ngày nào?", None),
                        ("Hạn nộp thuế GTGT quý 1/2025, có được gia hạn không?", ["quý 1/2025"]), ("Hạn nộp hồ sơ là khi nào", [])):
        asks, periods = deadline_question(text, text, today)
        assert (asks, [p.name for p in periods]) == (names is not None, names or []), (text, asks, periods)
    followed = deadline_question("Còn quý 4 thì sao?", "Hạn nộp tờ khai thuế giá trị gia tăng quý 4 là khi nào?", date(2026, 3, 31), 2026)
    assert followed == (True, [quarter]), followed
    household = "thông báo doanh thu chậm nhất là ngày 31 tháng 01 của năm dương lịch tiếp theo"
    for mark in (today, date(2026, 1, 10)):
        assert find_dates(household, full_date_reader("", mark, [year]), (LONG_DATE,), True) == [date(2027, 1, 31)], mark
    print("PASS")


if __name__ == "__main__":
    if "--check" in sys.argv:
        self_check()
