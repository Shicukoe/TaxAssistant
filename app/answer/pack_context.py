"""Đóng gói ngữ cảnh — tầng giữa tìm Điều và viết (docs/thanh-phan/luong-tra-loi.md, Đưa căn cứ cho model). Hợp
đồng: khung câu hỏi + Điều + lịch ngày nghỉ → ContextPackage: đúng chữ model viết sẽ đọc, cùng bảng mã khối để bước
kiểm chèn nguyên văn. Không gọi model.

Mỗi Điều được chia thành khối có mã (load_articles.split_into_units): phần đầu 'N', khoản 'N.k', điểm 'N.k.d'. Model
chỉ ghi mã khối làm căn cứ; code chèn nguyên văn của khối (check_answer). Dữ kiện code tính (compute_facts): con số
trong câu hỏi thuộc khoảng của khối nào — khối có khoảng cùng đơn vị mà không chứa con số bị rút khỏi ngữ cảnh.

Chạy bài tự kiểm: python -m app.answer.pack_context --check
"""

import math
import re
from collections import Counter
from dataclasses import dataclass, field, replace

from app.answer.compute_facts import adjusted_level_notes, match_ranges
from app.answer.find_named_documents import is_status_question
from app.answer.frame_question import QuestionFrame
from app.answer.load_articles import (
    Unit, clean_text, expiry_note, load_chunk_texts, load_provision_spans, provision_label, split_into_units,
)
from app.answer.read_legal_expressions import ARTICLE_HEADING, CLAUSE_LABEL, remove_diacritics

# Ghi chú của khoản kéo vào vì chấm dứt một khoản thu (add_referenced_articles); lượt đã lưu không ghi sẵn thì dùng câu này
CEASED_CHARGE_NOTE = "quy định chấm dứt khoản thu: văn bản về khoản thu đó không còn áp dụng"

MAX_CHARS_PER_ARTICLE = 6000
MAX_REFERENCED_CHARS = 3000  # Điều được dẫn chiếu: chỉ để model thấy nửa còn lại của quy định
# Tổng chữ luật đưa model — trần cứng, tính cả phần đầu Điều (~3,3 ký tự/token; mỗi 1.000 ký tự thêm khoảng 2,5 neuron
# một câu). Điều dài chỉ đưa phần đầu và các khối khớp câu hỏi nhất (select_units); Điều đứng trước được phần lớn hơn
# (share_budget). Câu nhiều ý cần nhiều mảng luật hơn. Số đo so các mức: docs/danh-gia.md.
CONTEXT_CHAR_BUDGET = 9000
MULTI_PART_CONTEXT_CHAR_BUDGET = 13000
MAX_UNIT_CHARS = 2500  # một khối dài hơn (Điều không chia khoản) chỉ đưa phần đầu
MIN_UNIT_CHARS = 80  # phần còn lại của ngân sách ngắn hơn thì bỏ khối, không đưa một mẩu vô nghĩa
WORD = re.compile(r"[a-z0-9]+")
# Điểm khối trong một Điều: BM25 với hằng số thường dùng (k1 = 1,2; b = 0,75), tập văn bản là các khối của Điều đó
TERM_SATURATION, LENGTH_WEIGHT = 1.2, 0.75
FIRST_CLAUSE_BONUS = 0.6  # khoản 1 thường là quy tắc chung, chữ ngắn nên dễ thua khoản ngoại lệ: cộng 0,6 điểm cao nhất
# Câu gọi tên văn bản và hỏi nội dung: thiếu lời dặn này thì model chỉ báo văn bản đã hết hiệu lực rồi dừng
NAMED_DOCUMENT_NOTE = ("Câu hỏi hỏi nội dung quy định, không chỉ hỏi hiệu lực. Nếu văn bản được gọi tên đã hết hiệu lực thì vẫn "
                       "trả lời nội dung theo quy định đang áp dụng trong các đoạn, và nói rõ đó là quy định thay thế.")


@dataclass
class ContextPackage:
    """Mọi thứ tầng viết và tầng kiểm cần — tầng viết chỉ đọc gói này, nên gói lưu lại là đầu vào cố định để đo riêng
    tầng viết."""
    question: str  # câu gốc
    understood: str  # câu tìm (đã viết đủ chữ); bằng câu gốc nếu không viết lại
    as_of_date: str  # ISO
    parts: list[str]  # các câu tìm; câu nhiều ý > 1 → trả lời từng ý
    intent: str | None  # None: không qua tầng viết (câu định nghĩa) — không kiểm câu đầu
    articles: list[dict]  # thông tin Điều theo thứ tự đoạn 1..N
    context: str  # các khối <doan> đưa model
    unit_table: dict[str, list[int]]  # mã khối → [số đoạn, đầu, cuối] trong chữ gốc của Điều
    range_facts: list[dict]  # dữ kiện khoảng (compute_facts.match_ranges)
    calendar_notes: list[dict]  # hạn của kỳ, thời hạn rơi vào ngày nghỉ (compute_facts.add_deadline_rule)
    document_notes: list[str] = field(default_factory=list)  # hiệu lực của văn bản được gọi tên (find_named_documents)
    model_notes: list[str] = field(default_factory=list)  # lời dặn cho model suy từ dữ liệu của câu này, không hiện ra


def query_words(query: str) -> set[str]:
    return {word for word in WORD.findall(remove_diacritics(query)) if len(word) > 1}


def leading_clause(unit: Unit, by_code: dict[str, Unit]) -> Unit | None:
    """Khoản chứa điểm này (câu dẫn của điểm); khối không phải điểm → None."""
    return by_code.get(f"{unit.code.split('.')[0]}.{unit.clause}") if unit.level == "diem" else None


def score_units(units: list[Unit], texts: dict[str, str], query: str) -> dict[str, float]:
    """Điểm BM25 của từng khối với câu hỏi, có trừ hao độ dài: đếm từ chung thì khoản dài luôn thắng khoản ngắn chứa đúng
    quy tắc cần. Điểm được tính cùng câu dẫn của khoản chứa nó ("1. Thuế sử dụng đất phi nông nghiệp:" + "a) …")."""
    by_code, words = {u.code: u for u in units}, query_words(query)
    counts = {}
    for unit in units:
        lead = leading_clause(unit, by_code)
        counts[unit.code] = Counter(WORD.findall(remove_diacritics(
            (texts[lead.code] + " " if lead else "") + texts[unit.code])))
    average = sum(count.total() for count in counts.values()) / len(units) or 1
    frequency = {word: sum(word in count for count in counts.values()) for word in words}
    rarity = {word: math.log(1 + (len(units) - n + 0.5) / (n + 0.5)) for word, n in frequency.items()}
    scores = {}
    for code, count in counts.items():
        damping = TERM_SATURATION * (1 - LENGTH_WEIGHT + LENGTH_WEIGHT * count.total() / average)
        scores[code] = sum(rarity[word] * count[word] * (TERM_SATURATION + 1) / (count[word] + damping) for word in words)
    best = max(scores.values())
    return {code: score + (FIRST_CLAUSE_BONUS * best if code.split(".")[1:] == ["1"] else 0)
            for code, score in scores.items()}


def select_units(units: list[Unit], texts: dict[str, str], query: str, limit: int, keep: set[str]) -> list[Unit]:
    """Khối đưa model cho một Điều: cả Điều nếu vừa; không thì phần đầu + khối khớp `keep` (dữ kiện khoảng, hạn đã tính)
    + khối điểm cao nhất (score_units), giữ thứ tự gốc. Điểm được chọn kéo theo câu dẫn của khoản chứa nó."""
    if sum(len(texts[u.code]) for u in units) <= limit:
        return units
    scores, by_code = score_units(units, texts, query), {u.code: u for u in units}
    picked, used = set(), 0
    for unit in sorted(units, key=lambda u: (u.level != "dau", u.code not in keep, -scores[u.code], u.start)):
        lead = leading_clause(unit, by_code)
        group = [unit, lead] if lead else [unit]
        size = sum(len(texts[u.code]) for u in group if u.code not in picked)
        if used + size > limit and picked and unit.code not in keep:
            continue
        picked |= {u.code for u in group}
        used += size
    return [u for u in units if u.code in picked]


def share_budget(wants: list[int], budget: int) -> list[int]:
    """Chia `budget` ký tự cho các Điều theo thứ hạng: Điều hạng r được phần tỉ lệ 1/√r (Điều đứng đầu gần gấp ba Điều
    thứ tám). Điều cần ít lấy đủ, phần dư chia tiếp cho các Điều còn lại. Chia đều thì Điều đúng, đứng đầu mà dài, bị cắt
    mất khoản cần để nhường chỗ cho các Điều ít liên quan."""
    limits, left, waiting = [0] * len(wants), budget, set(range(len(wants)))
    while waiting:
        total = sum((index + 1) ** -0.5 for index in waiting)
        shares = {index: int(left * (index + 1) ** -0.5 / total) for index in waiting}
        satisfied = {index for index in waiting if wants[index] <= shares[index]}
        for index in satisfied or waiting:
            limits[index] = min(wants[index], shares[index])
        if not satisfied:
            break
        waiting -= satisfied
        left -= sum(limits[index] for index in satisfied)
    return limits


def unit_for_model(unit: Unit, text: str) -> str:
    """Chữ của khối không kèm nhãn đầu ("4.", "a)", "Điều 13.") — mã đã nói vị trí; nhãn là thứ model hay chép vào câu
    trả lời. Chỉ đổi chữ đưa model; trích dẫn hiện ra cắt từ chữ gốc theo bảng mã."""
    label = ARTICLE_HEADING if unit.level == "dau" else CLAUSE_LABEL
    return label.sub("", text, count=1) or text


def without_ranges(units: list[Unit], ranges: list[tuple[int, int]]) -> list[Unit]:
    """Bỏ phần chưa tới ngày áp dụng (use_text_in_force): khối nằm trong vùng thì bỏ, vùng bắt đầu giữa khối (khoản chèn
    thêm "14b" nằm trong khối của khoản 14) thì cắt khối tại đó."""
    for start, end in ranges:
        units = [replace(unit, end=start) if unit.start < start < unit.end else unit
                 for unit in units if not start <= unit.start < end]
    return units


def build_context(articles: list[dict], texts: dict[int, str], spans: dict[int, list], query: str,
                  question: str, budget: int,
                  deadline_phrases: tuple[str, ...] = ()) -> tuple[str, dict[str, list[int]], list[dict]]:
    """Ngữ cảnh đưa model, bảng mã khối → [số đoạn, đầu, cuối] (check_answer chèn nguyên văn theo bảng này), dữ kiện
    khoảng (compute_facts.match_ranges). Khối có cụm chữ đã dùng để tính hạn của kỳ luôn được giữ: thiếu nó thì model có
    ngày mà không có căn cứ để dẫn."""
    all_units, unit_texts = {}, {}
    for number, article in enumerate(articles, start=1):
        text = texts[article["chunk_id"]]
        units = split_into_units(number, text, spans.get(article["chunk_id"], []))
        if (reference := article.get("dan_chieu")) and reference["vi_tri"]:  # Điều được dẫn chiếu: chỉ khoản được nhắc
            start, end = reference["vi_tri"]
            units = [u for u in units if start <= u.start < end] or units
        units = without_ranges(units, article.get("chua_ap_dung") or [])
        all_units[number] = units
        for unit in units:
            unit_texts[unit.code] = clean_text(text[unit.start:unit.end])[:MAX_UNIT_CHARS]
    titles = {str(number): f"{provision_label(a['dieu_level'], a['dieu_so'])}. {a.get('dieu_ten') or ''}".strip(". ")
              for number, a in enumerate(articles, start=1)}
    facts, dropped = match_ranges(question, unit_texts, titles)
    matched = {fact["ma"] for fact in facts} | {
        code for code, text in unit_texts.items() if any(phrase in " ".join(text.split()) for phrase in deadline_phrases)}
    kept_units = {number: [u for u in all_units[number] if u.code not in dropped] for number in all_units}
    wants = [min(MAX_REFERENCED_CHARS if article.get("dan_chieu") else MAX_CHARS_PER_ARTICLE,
                 sum(len(unit_texts[u.code]) for u in kept_units[number]))
             for number, article in enumerate(articles, start=1)]
    limits = share_budget(wants, budget)
    blocks, table = [], {}
    for number, article in enumerate(articles, start=1):
        limit = limits[number - 1]
        # Nguồn đi trong thuộc tính, không viết thành câu, không có dấu [n] — model nhỏ chép nguyên chữ ở gần chỗ nó viết
        attributes = {"so": number, "van_ban": f"{article['loai']} {article['so_hieu']}",
                      "dieu": provision_label(article["dieu_level"], article["dieu_so"])}
        if reference := article.get("dan_chieu"):
            attributes["dieu"] += f", khoản {reference['khoan']}" if reference["vi_tri"] else ""
            attributes["ghi_chu"] = (f"được dẫn chiếu từ đoạn {reference['tu_doan']}" if reference["tu_doan"]
                                     else reference.get("ghi_chu") or CEASED_CHARGE_NOTE)
        if article.get("het_hieu_luc"):
            attributes["hieu_luc"] = f"ĐÃ HẾT HIỆU LỰC: {expiry_note(article['het_hieu_luc'])}"
        kept = select_units(kept_units[number], unit_texts, query, limit, matched)
        lines = ["<doan " + " ".join(f'{key}="{str(value).replace(chr(34), chr(39))}"'
                                     for key, value in attributes.items()) + ">"]
        room = limit  # trần cứng: phần đầu Điều và khối khớp khoảng cũng tính vào ngân sách
        for unit in kept:
            text = unit_for_model(unit, unit_texts[unit.code])
            if room < MIN_UNIT_CHARS and lines[1:] and unit.code not in matched:
                continue
            text = text if unit.code in matched else text[:max(room, MIN_UNIT_CHARS)]
            room -= len(text)
            lines.append(f'<khoan ma="{unit.code}">{text}</khoan>')
            table[unit.code] = [number, unit.start, unit.end]
        blocks.append("\n".join(lines + ["</doan>"]))
    return "\n\n".join(blocks), table, facts


def facts_block(range_facts: list[dict], calendar_notes: list[dict], document_notes: list[str],
                model_notes: list[str] | None = None) -> str:
    lines = document_notes + (model_notes or []) + [fact["chu"] for fact in range_facts]
    of_periods = [note for note in calendar_notes if "ky" in note]
    calendar_notes = [note for note in calendar_notes if "ky" not in note]
    if of_periods:  # compute_facts.period_notes: hạn của kỳ khai thuế được hỏi
        lines.append("Hạn của kỳ trong câu hỏi, tính từ chữ của luật và đã lùi qua ngày nghỉ. Lấy dòng có cụm chữ giống khối "
                     "áp dụng cho hồ sơ được hỏi, ghi rõ ngày:")
        lines += [note["ghi_chu"] for note in of_periods]
    if calendar_notes:  # compute_facts.add_deadline_rule: thời hạn rơi vào ngày nghỉ
        lines.append("Thời hạn trong luật rơi vào ngày nghỉ thì ngày cuối cùng là ngày làm việc liền kề sau, theo khối "
                     "quy định về ngày nghỉ ở trên. Câu hỏi nêu một ngày thì so ngày đó với thời hạn sau khi lùi:")
        lines += [note["ghi_chu"] for note in calendar_notes]
    if not lines:
        return ""
    return "<du_kien>\nDữ kiện code đã tính, đúng — dùng nguyên, không tự tính lại:\n" + "\n".join(
        f"- {line}" for line in lines) + "\n</du_kien>"


async def pack_context(frame: QuestionFrame, articles: list[dict], calendar_notes: list[dict],
                       document_notes: list[str], budget: int | None = None) -> ContextPackage:
    """Gói ngữ cảnh cho tầng viết. Không có Điều → gói rỗng (tầng viết không gọi model). `budget`: số ký tự ngữ cảnh —
    chỉ bộ đo đặt (so ngân sách, measure_writing --ngan-sach); mặc định theo số ý."""
    package = ContextPackage(
        question=frame.question, understood=frame.search_text or frame.question, as_of_date=frame.as_of_date,
        parts=frame.search_parts, intent=frame.intent, articles=articles, context="", unit_table={}, range_facts=[],
        calendar_notes=calendar_notes, document_notes=document_notes)
    if not articles:
        return package
    chunk_ids = [a["chunk_id"] for a in articles]
    texts, spans = await load_chunk_texts(chunk_ids), await load_provision_spans(chunk_ids)
    budget = budget or (MULTI_PART_CONTEXT_CHAR_BUDGET if len(frame.search_parts) > 1 else CONTEXT_CHAR_BUDGET)
    package.context, package.unit_table, package.range_facts = build_context(
        articles, texts, spans, " ".join([frame.question, *frame.search_parts]), frame.question, budget,
        tuple(phrase for note in calendar_notes for phrase in note.get("cum", [])))
    package.model_notes = adjusted_level_notes([texts[chunk_id] for chunk_id in chunk_ids]) + (
        [NAMED_DOCUMENT_NOTE] if document_notes and not is_status_question(frame.question) else [])
    # hạn của kỳ mà khối luật chứa cụm chữ không vào được ngữ cảnh (khối quá dài) → bỏ: model không có gì để dẫn
    context = " ".join(package.context.split())
    package.calendar_notes = [note for note in calendar_notes
                              if "cum" not in note or any(phrase in context for phrase in note["cum"])]
    return package


def self_check() -> None:
    first, second, third = share_budget([4000, 500, 4000], 6500)
    assert second == 500 and first > third > 2000 and first + third <= 6000, "Điều ngắn lấy đủ, phần dư nghiêng về Điều đầu"
    assert share_budget([100, 200], 6500) == [100, 200] and share_budget([], 6500) == []
    assert sum(share_budget([3000, 3000, 3000], 6500)) <= 6500
    article = ("Điều 13. Xử phạt hành vi vi phạm về thời hạn nộp hồ sơ khai thuế\n"
               "1. Phạt cảnh cáo đối với hành vi nộp hồ sơ khai thuế quá thời hạn từ 01 ngày đến 05 ngày.\n"
               "3. Phạt tiền từ 5.000.000 đồng đến 8.000.000 đồng đối với hành vi nộp hồ sơ quá thời hạn từ 31 ngày "
               "đến 60 ngày.\n"
               "4. Phạt tiền từ 8.000.000 đồng đến 15.000.000 đồng đối với một trong các hành vi sau:\n"
               "a) Nộp hồ sơ khai thuế quá thời hạn từ 61 ngày đến 90 ngày;\n"
               "b) Nộp hồ sơ khai thuế quá thời hạn từ 91 ngày trở lên nhưng không phát sinh số thuế phải nộp;\n")
    starts = {key: article.index("\n" + key) + 1 for key in ("1. ", "3. ", "4. ", "a) ", "b) ")}  # nhãn đầu dòng
    spans = [("khoan", "1", starts["1. "], starts["3. "]), ("khoan", "3", starts["3. "], starts["4. "]),
             ("khoan", "4", starts["4. "], len(article)), ("diem", "a", starts["a) "], starts["b) "]),
             ("diem", "b", starts["b) "], len(article))]
    articles = [{"chunk_id": 7, "loai": "Văn bản hợp nhất", "so_hieu": "27/2026/VBHN-NĐ-BTC", "dieu_level": "dieu",
                 "dieu_so": "13", "dieu_ten": "Xử phạt"}]
    question = "Nộp hồ sơ khai thuế chậm 75 ngày thì bị phạt bao nhiêu?"
    context, table, facts = build_context(articles, {7: article}, {7: spans}, question, question, 10_000)
    assert [f["ma"] for f in facts] == ["1.4.a"], facts
    assert '<khoan ma="1.4.a">Nộp hồ sơ khai thuế quá thời hạn từ 61 ngày đến 90 ngày;</khoan>' in context, context
    assert '<doan so="1" van_ban="Văn bản hợp nhất 27/2026/VBHN-NĐ-BTC" dieu="Điều 13">' in context, context
    assert '<khoan ma="1">Xử phạt hành vi vi phạm' in context and "[" not in context, "không nhãn Điều, không dấu [n]"
    assert 'ma="1.3"' not in context and 'ma="1.4.b"' not in context, "khối có khoảng ngày không chứa 75 bị rút"
    assert 'ma="1.4"' in context, "câu dẫn có mức tiền của khoản 4 giữ lại"
    assert article[table["1.4.a"][1]:table["1.4.a"][2]].startswith("a) Nộp hồ sơ"), "bảng mã → vị trí chữ gốc"
    assert "75 ngày trong câu hỏi thuộc khối 1.4.a" in facts_block(facts, [], [])
    deadline, holiday = ({"ky": ["quý", 4, 2026], "ghi_chu": "Kỳ quý 4/2026 …"}, {"ghi_chu": "31/10/2026 là thứ Bảy …"})
    assert "Hạn của kỳ" in facts_block([], [deadline], []) and "rơi vào ngày nghỉ" not in facts_block([], [deadline], [])
    assert "Hạn của kỳ" not in facts_block([], [holiday], []) and "31/10/2026" in facts_block([], [holiday], [])
    coming = [{**articles[0], "chua_ap_dung": [(starts["4. "] + len("4. Phạt"), starts["a) "]), (starts["b) "], len(article))]}]
    context, table, _ = build_context(coming, {7: article}, {7: spans}, question, "Thuế suất?", 10_000)
    assert "1.4.b" not in table and '<khoan ma="1.4">Phạt</khoan>' in context, "phần chưa tới ngày áp dụng không đưa model"
    small, _, _ = build_context(articles, {7: article}, {7: spans}, question, "Thuế suất?", 250)
    assert 'ma="1"' in small and 'ma="1.4.a"' not in small, "Điều dài: phần đầu + khối khớp câu hỏi"
    rule = ("Điều 57. Thuế thu nhập cá nhân từ chuyển nhượng bất động sản\n1. Thuế bằng giá chuyển nhượng nhân thuế suất 2%.\n"
            "2. " + "Trường hợp cá nhân chuyển nhượng quyền sử dụng đất, nhà ở mà giá ghi trên hợp đồng thấp. " * 6 + "\n")
    clause_starts = [rule.index("\n1. ") + 1, rule.index("\n2. ") + 1, len(rule)]
    units = split_into_units(1, rule, [("khoan", "1", *clause_starts[:2]), ("khoan", "2", *clause_starts[1:])])
    unit_texts = {u.code: rule[u.start:u.end] for u in units}
    assert [u.code for u in select_units(units, unit_texts, "Cá nhân bán nhà đất nộp thuế bao nhiêu", 300, set())] == [
        "1", "1.1"], "khoản 1 ngắn có mức thuế không thua khoản dài nhiều từ chung"
    print("PASS")


if __name__ == "__main__":
    self_check()
