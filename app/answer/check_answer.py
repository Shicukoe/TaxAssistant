"""Tầng kiểm — guardrail tất định cho câu trả lời (docs/danh-gia.md, mục 5 — Guardrail khi chạy). Hợp đồng: bản nháp
+ gói ngữ cảnh (pack_context.ContextPackage) → CheckedAnswer. Chỉ đọc database, không ghi.

a. đoạn trích là chữ gốc của khối theo mã model ghi, code cắt từ Điều đã lưu (write_answer.build_context); vẫn kiểm lại
   khớp từng chữ trước khi hiện — không khớp thì bỏ (quy tắc bất biến số 1). Nhánh tra định nghĩa đưa sẵn nguyên văn
   (`trich_dan`) — cùng phép kiểm;
b. mã khối phải thuộc bảng mã của câu hỏi này (grammar đã ép, kiểm lại); dấu [n] trong câu trả lời được đánh lại theo
   thứ tự căn cứ hiện ra, dấu trỏ tới căn cứ không có thì bỏ;
b3. câu đầu trả lời thẳng theo ý định (answer_policies) — chế độ đo;
b4. có dữ kiện khoảng mà câu trả lời không dẫn khối khớp khoảng — chế độ đo;
b5. mã khối có dấu chấm nằm ngoài ngoặc vuông trong chữ ("theo khoản 1.4.a"; mã trong ngoặc: tầng viết đã đổi) → đổi
    thành dấu [n], mã chưa có trong căn cứ thì thêm vào; "khoản 2" để nguyên (chỗ dẫn của luật);
b6. đầu câu trả lời / giải thích chép dòng nguồn hoặc chỗ dẫn ("Nghị định 252/2026/NĐ-CP — 3. …") — chế độ đo: ghi
    phần chép, không sửa chữ. Nhận diện bằng mẫu chung (read_legal_expressions.COPIED_SOURCE_PIECES) và tên Điều có
    trong ngữ cảnh của chính câu hỏi;
d. không có căn cứ (không trích dẫn nào đối chiếu đạt; cờ co_can_cu của model chỉ ghi lại) → kết luận là câu mẫu nói
   thật, kèm gợi ý hỏi rõ hơn; không hiện chữ model đoán, không hiện trích dẫn;
c. con số trong câu trả lời phải có trong đoạn trích đã kiểm (so chuỗi, và so theo giá trị với con số có đơn vị: "8 triệu"
   = "8.000.000 đồng") — không thì gắn cờ; trừ số trong câu hỏi, năm của mốc, số hiệu văn bản, số của chỗ dẫn ("khoản 1
   Điều 9"), số thứ tự đầu dòng, dữ kiện code tính. Căn cứ của một điểm gồm cả câu dẫn của khoản chứa nó và phần đầu
   Điều — mức phạt thường nằm ở câu dẫn ("4. Phạt tiền từ 8.000.000 đồng … đối với một trong các hành vi sau:"), điểm
   chỉ nêu hành vi; thứ trong tuần ghi sai cạnh một ngày đủ năm thì code sửa;
e. chữ OCR không bao giờ được trích — chỉ hiện số hiệu + link (quy tắc bất biến số 2).

Mỗi phép kiểm ghi một dòng cùng dạng vào guardrail_checks (guardrail_result): tầng (1 hành vi theo ý định, 2 ngữ
nghĩa, 3 trường hợp biên — docs/danh-gia.md), tên, đạt hay không, hành động đã làm, chi tiết. Tầng và hành động của
từng phép kiểm khai báo ở một bảng: GUARDRAILS. Bộ đo đếm lỗi theo từng
phép kiểm (measure_answers) — biết ngay lỗi nằm ở tầng nào, bước nào.

Bài tự kiểm: python -m app.answer.check_answer --check
"""

import re
from dataclasses import dataclass
from datetime import date

import psycopg

from app import config
from app.answer.answer_policies import BY_INTENT
from app.answer.answer_simple_questions import NO_BASIS_ANSWER
from app.answer.compute_facts import dates_without_basis, fix_weekdays, with_calendar_notes
from app.answer.find_named_documents import is_status_question
from app.answer.load_articles import expiry_note, label_position, load_chunk_texts
from app.answer.pack_context import ContextPackage
from app.answer.present_answer import SHOWN_STATES
from app.answer.read_legal_expressions import (
    COPIED_SOURCE_PIECES, FOREIGN_SCRIPT, NUMBER_PATTERN, REFERENCE_NUMBERS, REFERENCE_WORDS, SOURCE_OPENING, Quantity,
    find_quantities, find_ranges, readable_number,
)
from app.answer.write_answer import conclusion_text

MAX_QUOTE_CHARS = 1500  # khối rất dài (Điều không chia khoản): hiện phần đầu — vẫn là chữ gốc liền một mạch
SOURCE_MARK = re.compile(r"\[(\d+(?:\s*,\s*\d+)*)\]")
MENTION_PREFIX = r"(?:(?:theo|tại|ở)\s+)?(?:quy định tại\s+)?(?:khoản|điểm|khối|mã|đoạn|điều)\s+"
# Dấu giữ chỗ model chép nguyên từ hướng dẫn ("[n]", "[N]") — không trỏ tới căn cứ nào
PLACEHOLDER_MARK = re.compile(r"\s*\[[nN]\]")
NESTED_MARK = re.compile(r"\[\s*(\[\d+(?:\s*,\s*\d+)*\])\s*\]")  # "[[2]]" → "[2]"
# Dấu đứng đầu câu do b5 đổi "Theo Điều 1.4.a, phạt …" → "[1], phạt …": chuyển dấu về cuối câu
LEADING_MARK = re.compile(r"(^|(?<=[.!?] ))(\[\d+(?:\s*,\s*\d+)*\]),?\s+([^.!?]+)([.!?]?)")

def clean_model_text(text: str) -> tuple[str, list[str]]:
    """Bỏ dấu giữ chỗ [n] và ký tự ngoài chữ Latin / tiếng Việt; dấu căn cứ trong ngoặc lồng ("[[2]]") thành "[2]".
    Trả (chữ đã sạch, các ký tự lạ đã bỏ)."""
    foreign = FOREIGN_SCRIPT.findall(text)
    text = NESTED_MARK.sub(r"\1", PLACEHOLDER_MARK.sub("", text))
    return FOREIGN_SCRIPT.sub("", text), foreign


MEASURE_ONLY = "chi_do"  # ghi lại, không đổi câu trả lời


@dataclass(frozen=True)
class Guardrail:
    layer: int  # 1 hành vi theo ý định, 3 trường hợp biên (docs/danh-gia.md)
    action: str  # việc code làm khi không đạt; MEASURE_ONLY: chỉ ghi lại
    question: str  # phép kiểm hỏi gì


# Mọi guardrail của tầng kiểm — một chỗ biết phép kiểm nào sửa câu trả lời, phép nào chỉ đo. Thêm phép kiểm = thêm một
# dòng ở đây, một dòng trong check_citations và một dòng trong docs/danh-gia.md (mục 5)
GUARDRAILS = {
    "co_can_cu": Guardrail(1, "tra_loi_khong_co_can_cu", "d: có ít nhất một trích dẫn đối chiếu đạt"),
    "a_khop_nguyen_van": Guardrail(3, "bo_trich_dan", "đoạn trích đúng từng chữ với Điều đã lưu"),
    "b_ma_khoi_co_that": Guardrail(3, "bo_trich_dan", "mã khối thuộc bảng mã của câu hỏi"),
    "b2_dau_tro_can_cu": Guardrail(3, "bo_dau", "dấu [n] trỏ tới căn cứ có thật"),
    "b3_cau_dau_thang": Guardrail(1, MEASURE_ONLY, "câu đầu trả lời thẳng theo ý định"),
    "b4_dan_khoi_khop_khoang": Guardrail(1, MEASURE_ONLY, "có dữ kiện khoảng thì dẫn khối khớp khoảng"),
    "b5_ma_khoi_trong_chu": Guardrail(3, "doi_thanh_dau", "không còn mã khối nằm ngoài ngoặc trong chữ"),
    "b6_khong_chep_nguon": Guardrail(1, MEASURE_ONLY, "đầu câu không chép dòng nguồn"),
    "c_con_so_co_can_cu": Guardrail(3, "gan_co", "mọi con số, ngày có trong căn cứ"),
    "c2_thu_trong_tuan": Guardrail(3, "sua", "thứ trong tuần đúng với ngày"),
    "c3_chu_la": Guardrail(3, "bo_ky_tu", "không có ký tự ngoài chữ Latin / tiếng Việt"),
}


def guardrail_result(name: str, passed: bool, detail: object = None) -> dict:
    """Một dòng kết quả guardrail — cùng dạng cho mọi phép kiểm; tầng và hành động lấy từ GUARDRAILS."""
    rule = GUARDRAILS[name]
    return {"tang": rule.layer, "ten": name, "dat": passed, "hanh_dong": "" if passed else rule.action,
            "chi_tiet": detail}


def cite_mentioned_codes(draft: dict, table: dict) -> tuple[dict, list[str]]:
    """Mã khối có dấu chấm model ghi vào chữ ("theo khoản 1.4.a") → dấu [k] trỏ tới căn cứ đó; mã chưa có trong can_cu
    thì thêm vào. Mã chỉ là một số ("khoản 2") để nguyên: thường là chỗ dẫn của luật ("khoản 2 Nghị định này"), đổi
    thành dấu thì ra chữ hỏng ("[2] Nghị định này"). Dấu đứng đầu câu ("[1], phạt …") chuyển về cuối câu."""
    dotted = sorted((code for code in table if "." in code), key=len, reverse=True)
    if not dotted:
        return draft, []
    pattern = re.compile(rf"(?:{MENTION_PREFIX})?(?<![\w.])({'|'.join(map(re.escape, dotted))})(?!\w|\.\w)",
                         re.IGNORECASE)
    sources = list(draft.get("can_cu", []))
    mentioned = []

    def replace(match: re.Match) -> str:
        code = next(group for group in match.groups() if group)
        mentioned.append(code)
        positions = [i for i, item in enumerate(sources, 1) if item.get("ma") == code]
        if not positions:
            sources.append({"ma": code})
            positions = [len(sources)]
        return f"[{positions[0]}]"

    def rewrite(text: str) -> str:  # mã trong ngoặc ("[1.4.a]") → "[[1]]" → gộp ngoặc lồng; dấu lặp liền nhau → một
        text = re.sub(r"(\[\d+\])(?:\s*\1)+", r"\1", NESTED_MARK.sub(r"\1", pattern.sub(replace, text)))
        return LEADING_MARK.sub(lambda m: f"{m[1]}{m[3][:1].upper()}{m[3][1:]} {m[2]}{m[4]}", text)

    updated = dict(draft)
    for key in ("tra_loi", "giai_thich", "ket_luan"):
        if updated.get(key):
            updated[key] = rewrite(updated[key])
    if updated.get("tung_y"):
        updated["tung_y"] = [{**part, "tra_loi": rewrite(part["tra_loi"])} for part in updated["tung_y"]]
    updated["can_cu"] = sources
    return updated, list(dict.fromkeys(mentioned))


MIN_REMAINING_WORDS = 3  # bỏ xong mà còn ít hơn thì không sửa — câu đó chỉ là dòng nguồn, để b3 / người đọc thấy
SENTENCE_END = re.compile(r"[.!?](?=\s|$)")


def strip_copied_source(text: str, titles: list[str]) -> tuple[str, str]:
    """Bỏ phần chép dòng nguồn / chỗ dẫn ở đầu `text`; dấu [n] bị bỏ chuyển về cuối câu đầu. `titles`: tên các Điều
    trong ngữ cảnh (model chép "Thời hạn nộp hồ sơ khai thuế —"). Trả (chữ đã sửa, phần đã bỏ — rỗng nếu không sửa)."""
    rest, marks = text.lstrip(), []
    while True:
        before = rest
        if (opening := SOURCE_OPENING.match(rest)) and REFERENCE_WORDS.search(opening.group()):
            rest = rest[opening.end():]
        for piece in COPIED_SOURCE_PIECES:
            if match := piece.match(rest):
                marks += re.findall(r"\[\d+(?:\s*,\s*\d+)*\]", match.group())
                rest = rest[match.end():]
        for title in titles:
            if title and rest.lower().startswith(title.lower()) and re.match(r"\s*(?:[—–:\[(]|$)", rest[len(title):]):
                rest = rest[len(title):]
        rest = rest.lstrip()
        if rest == before:
            break
    removed = text[:len(text) - len(rest)].strip() if text.endswith(rest) else ""
    if not removed or len(rest.split()) < MIN_REMAINING_WORDS:
        return text, ""
    rest = rest[0].upper() + rest[1:]
    if marks:
        end = SENTENCE_END.search(rest)
        position = end.start() if end else len(rest)
        rest = f"{rest[:position]} {' '.join(dict.fromkeys(marks))}{rest[position:]}"
    return rest, removed


def strip_copied_sources(draft: dict, titles: list[str], parts: list[str]) -> tuple[dict, list[str]]:
    """b6 cho mọi phần chữ của câu trả lời; có sửa thì dựng lại ket_luan (write_answer.conclusion_text)."""
    updated, removed = dict(draft), []
    for key in ("tra_loi", "giai_thich"):
        if updated.get(key):
            updated[key], cut = strip_copied_source(updated[key], titles)
            removed += [cut] if cut else []
    if updated.get("tung_y"):
        answers = [strip_copied_source(part["tra_loi"], titles) for part in updated["tung_y"]]
        updated["tung_y"] = [{**part, "tra_loi": text} for part, (text, _) in zip(updated["tung_y"], answers)]
        removed += [cut for _, cut in answers if cut]
    if removed:
        updated["ket_luan"] = conclusion_text(updated, parts)
    return updated, removed


def lead_in(code: str, table: dict, articles: list[dict], texts: dict[int, str]) -> list[str]:
    """Chữ gốc phải đọc cùng một khối: phần đầu Điều ('N') và câu dẫn của khoản ('N.k') chứa điểm 'N.k.d'."""
    parts = code.split(".")
    parents = [parts[0]] + ([".".join(parts[:2])] if len(parts) == 3 else [])
    pieces = []
    for parent in parents:
        if parent != code and parent in table:
            number, start, end = table[parent]
            pieces.append(texts[articles[number - 1]["chunk_id"]][start:end].strip())
    return pieces


def collapse_whitespace(text: str) -> tuple[str, list[int]]:
    """Gộp mọi khoảng trắng liên tiếp thành một dấu cách; trả kèm vị trí gốc của từng ký tự."""
    chars, origins = [], []
    previous_was_space = False
    for position, char in enumerate(text):
        if char.isspace():
            if previous_was_space:
                continue
            chars.append(" ")
            previous_was_space = True
        else:
            chars.append(char)
            previous_was_space = False
        origins.append(position)
    return "".join(chars), origins


def find_quote(quote: str, article_text: str) -> int | None:
    """Vị trí bắt đầu (trong chữ gốc) của đoạn trích, hoặc None nếu không khớp."""
    quote = quote.strip().strip('"“”')
    if len(quote) < 10:  # quá ngắn thì khớp ở đâu cũng được — không coi là căn cứ
        return None
    position = article_text.find(quote)
    if position >= 0:
        return position
    collapsed_text, origins = collapse_whitespace(article_text)
    collapsed_quote, _ = collapse_whitespace(quote)
    position = collapsed_text.find(collapsed_quote)
    return origins[position] if position >= 0 else None


def unit_quote(text: str, start: int, end: int) -> str:
    """Chữ gốc của một khối, bỏ khoảng trắng hai đầu; khối quá dài → phần đầu, cắt ở cuối câu."""
    quote = text[start:end].strip()
    if len(quote) <= MAX_QUOTE_CHARS:
        return quote
    head = quote[:MAX_QUOTE_CHARS]
    cut = max(head.rfind(mark) for mark in (". ", "; ", ".\n", ";\n"))
    return head[:cut + 1] if cut > MAX_QUOTE_CHARS // 2 else head


def values_of(text: str) -> set[Quantity]:
    """Con số có đơn vị, kể cả hai đầu của khoảng ("từ 5 đến 8 triệu đồng" → 5 triệu, 8 triệu)."""
    values = set(find_quantities(text))
    for found in find_ranges(text):
        values |= {Quantity(v, found.unit) for v in (found.low, found.high) if v is not None}
    return values


def numbers_without_basis(conclusion: str, verified_quotes: str, known: list[str]) -> list[str]:
    """Con số trong câu trả lời không có trong đoạn trích đã kiểm. `known`: chữ mà con số trong đó không cần căn cứ —
    câu hỏi, năm của mốc, số hiệu văn bản được dẫn, dữ kiện code tính. So khớp nguyên số ("1" không miễn "15"), rồi so
    theo giá trị các con số có đơn vị ("8 triệu" có căn cứ khi đoạn trích ghi "8.000.000 đồng")."""
    known_numbers = {n.strip() for text in known for n in NUMBER_PATTERN.findall(text)}
    without = [n.strip() for n in NUMBER_PATTERN.findall(REFERENCE_NUMBERS.sub(" ", conclusion))
               if n.strip().rstrip("%").strip() not in verified_quotes and n.strip() not in known_numbers]
    basis = values_of(verified_quotes) | {v for text in known for v in values_of(text)}
    for value in sorted(values_of(conclusion) - basis, key=lambda v: (v.unit, v.value)):
        shown = readable_number(value.value, value.unit) + {"ngay": " ngày", "thang": " tháng", "nam": " năm",
                                                            "dong": " đồng", "phan_tram": "%"}[value.unit]
        if shown not in without:
            without.append(shown)
    return without


def renumber_marks(text: str, mapping: dict[int, int]) -> tuple[str, int]:
    """[n] theo thứ tự model ghi → [m] theo thứ tự căn cứ hiện ra; dấu trỏ tới căn cứ không có thì bỏ. Trả (chữ, số dấu
    bị bỏ)."""
    dropped = 0

    def replace(match: re.Match) -> str:
        nonlocal dropped
        written = [int(n) for n in re.findall(r"\d+", match[1])]
        dropped += sum(n not in mapping for n in written)
        return "".join(f"[{n}]" for n in dict.fromkeys(mapping[n] for n in written if n in mapping))
    if not SOURCE_MARK.search(text):
        return text, 0
    return re.sub(r"[ \t]+(?=[.,;:]|$)", "", SOURCE_MARK.sub(replace, text)), dropped


def resolve_items(draft: dict, table: dict, articles: list[dict], texts: dict[int, str]) -> list[dict]:
    """Mỗi căn cứ model ghi → {số đoạn, nguyên văn}. Mã khối tra bảng mã (write_answer); `trich_dan` (nhánh định nghĩa)
    giữ nguyên. Mã không có trong bảng → số đoạn None."""
    resolved = []
    for item in draft.get("can_cu", []):
        if "ma" in item:
            entry = table.get(item["ma"])
            if entry is None:
                resolved.append({**item, "doan": None})
                continue
            number, start, end = entry
            text = texts[articles[number - 1]["chunk_id"]]
            resolved.append({**item, "doan": number, "trich_dan": unit_quote(text, start, end),
                             "cau_dan": lead_in(item["ma"], table, articles, texts)})
        else:
            resolved.append(dict(item))
    return resolved


@dataclass
class CheckedAnswer:
    draft: dict  # bản nháp đã làm sạch, đánh lại dấu [n]; không có căn cứ → ket_luan là câu mẫu nói thật
    citations: list[dict]  # mọi căn cứ model ghi, kèm trang_thai (dat / bo_…); chỉ trạng thái SHOWN_STATES được hiện
    unverified_numbers: list[str]  # con số / ngày chưa có căn cứ — gắn cờ khi hiện
    has_cause: bool  # có ít nhất một trích dẫn đối chiếu đạt
    guardrail_checks: list[dict]  # mỗi phép kiểm một dòng (guardrail_result)


async def check_citations(draft: dict, package: ContextPackage) -> CheckedAnswer:
    """Kiểm bản nháp với gói ngữ cảnh model đã đọc (bảng mã khối, Điều, dữ kiện code tính)."""
    table = package.unit_table
    draft, foreign = dict(draft), []
    for key in ("tra_loi", "giai_thich", "ket_luan"):
        if draft.get(key):
            draft[key], removed = clean_model_text(draft[key])
            foreign += removed if key == "ket_luan" else []
    if draft.get("tung_y"):
        draft["tung_y"] = [{**part, "tra_loi": clean_model_text(part["tra_loi"])[0]} for part in draft["tung_y"]]
    draft, mentioned = cite_mentioned_codes(draft, table)
    articles = package.articles
    # b6 chế độ đo: chỉ ghi phần chép, không sửa chữ của model
    _, copied = strip_copied_sources(draft, [a.get("dieu_ten") or "" for a in articles], package.parts)
    texts = await load_chunk_texts([a["chunk_id"] for a in articles])
    citations, mapping, shown = [], {}, 0
    async with await psycopg.AsyncConnection.connect(config.DATABASE_CONNECTION) as conn:
        for position, item in enumerate(resolve_items(draft, table, articles, texts), 1):
            number = item.get("doan")
            if not isinstance(number, int) or not 1 <= number <= len(articles):
                citations.append({**item, "trang_thai": "bo_doan_khong_ton_tai"})
                continue
            article = articles[number - 1]
            base = {**item, "so_hieu": article["so_hieu"], "tieu_de": article.get("tieu_de"),
                    "document_id": article.get("document_id"), "link": article["source_url"]}
            if article["text_origin"] == "ocr":
                citation = {**base, "trang_thai": "bo_chu_ocr"}
            elif article.get("ly_do_cach_ly"):  # chữ chưa qua kiểm chất lượng — như OCR: số hiệu + link, không trích
                citation = {**base, "trang_thai": "bo_cach_ly", "ly_do": article["ly_do_cach_ly"]}
            elif (offset := find_quote(item.get("trich_dan", ""), texts[article["chunk_id"]])) is None:
                citation = {**base, "trang_thai": "bo_khong_khop"}
            else:
                same = next((i for i, c in enumerate(citations) if c.get("chunk_id") == article["chunk_id"]
                             and c.get("vi_tri_ky_tu") == offset), None)
                if same is not None:  # model dẫn cùng một khối hai lần — hiện một lần
                    mapping[position] = mapping_of(citations, same)
                    continue
                citation = {**base, "trang_thai": "dat", "loai": article["loai"],
                            "vi_tri": await label_position(conn, article["chunk_id"], offset),
                            "can_kiem_hieu_luc": bool(article.get("can_kiem_hieu_luc")),
                            "het_hieu_luc": expiry_note(article["het_hieu_luc"]) if article.get("het_hieu_luc") else None,
                            "sap_thay_doi": article.get("sap_thay_doi"),  # use_text_in_force
                            "chunk_id": article["chunk_id"], "vi_tri_ky_tu": offset}
            citations.append(citation)
            if citation["trang_thai"] in SHOWN_STATES:
                shown += 1
                mapping[position] = shown

    dropped_marks = 0
    for key in ("tra_loi", "giai_thich", "ket_luan"):
        if draft.get(key):
            draft[key], dropped = renumber_marks(draft[key], mapping)
            dropped_marks += dropped if key == "ket_luan" else 0
    if draft.get("tung_y"):
        draft["tung_y"] = [{**part, "tra_loi": renumber_marks(part["tra_loi"], mapping)[0]} for part in draft["tung_y"]]
    conclusion, weekday_fixes = fix_weekdays(draft.get("ket_luan", ""))
    draft["ket_luan"] = conclusion

    verified = [c for c in citations if c["trang_thai"] == "dat"]
    notes = package.calendar_notes
    range_facts = package.range_facts
    question = package.question
    as_of = date.fromisoformat(str(package.as_of_date)[:10])
    # ngày trong dòng lịch, dữ kiện khoảng do code tính — không cần đoạn trích làm căn cứ
    basis = " ".join([c["trich_dan"] for c in verified] + [piece for c in verified for piece in c.get("cau_dan") or []])
    unmarked = SOURCE_MARK.sub(" ", conclusion)  # "[2]" là dấu trỏ căn cứ, không phải con số
    unverified_numbers = numbers_without_basis(
        unmarked, basis,
        # câu tìm: hỏi nối tiếp thì con số nằm ở câu trước ("vậy còn thuế TNCN với trường hợp trên?")
        known=[question, package.understood, f"{as_of:%d/%m/%Y}"] + [c["so_hieu"] or "" for c in verified]
        + [note["ghi_chu"] for note in notes] + [fact["chu"] for fact in range_facts] + package.document_notes)
    # ngày đủ năm kiểm cả ngày, thứ trong tuần kiểm bằng lịch — kiểm từng số rời không bắt được ngày sai
    unverified_numbers += dates_without_basis(
        unmarked, question, [basis, package.understood, f"{as_of:%d/%m/%Y}", *package.document_notes], notes, as_of)
    # có căn cứ = có trích dẫn đã đối chiếu đạt — code quyết bằng bằng chứng; cờ co_can_cu của model nhỏ không đáng tin
    # (đo 29/11/2026: 5/22 câu có trích dẫn đạt mà model vẫn ghi false)
    has_cause = bool(verified)
    if notes and has_cause:
        draft["ket_luan"] = with_calendar_notes(draft["ket_luan"], question, notes, as_of)
    intent = package.intent
    first = draft.get("tra_loi") or (draft.get("tung_y") or [{}])[0].get("tra_loi", "")
    cited_codes = {c.get("ma") for c in verified}
    states = [c["trang_thai"] for c in citations]
    checks = [
        guardrail_result("co_can_cu", has_cause, {"y_dinh": intent}),
        guardrail_result("a_khop_nguyen_van", "bo_khong_khop" not in states, states.count("bo_khong_khop")),
        guardrail_result("b_ma_khoi_co_that", "bo_doan_khong_ton_tai" not in states,
                         states.count("bo_doan_khong_ton_tai")),
        guardrail_result("b2_dau_tro_can_cu", dropped_marks == 0, dropped_marks),
        guardrail_result("b5_ma_khoi_trong_chu", not mentioned, mentioned),
        guardrail_result("b6_khong_chep_nguon", not copied, copied),
        guardrail_result("c_con_so_co_can_cu", not unverified_numbers, unverified_numbers),
        guardrail_result("c2_thu_trong_tuan", not weekday_fixes, weekday_fixes),
        guardrail_result("c3_chu_la", not foreign, foreign),
    ]
    if intent in BY_INTENT and has_cause:
        checks.append(guardrail_result("b3_cau_dau_thang", BY_INTENT[intent].answers_directly(first),
                                       {"y_dinh": intent, "cau_dau": first[:120]}))
    if range_facts:
        checks.append(guardrail_result("b4_dan_khoi_khop_khoang", bool(cited_codes & {f["ma"] for f in range_facts}),
                                       [f["ma"] for f in range_facts]))
    if not has_cause:  # d: nói thật, không hiện chữ model đoán (vẫn lưu trong model_calls để xem lại)
        draft = {**draft, "ket_luan": NO_BASIS_ANSWER}
        unverified_numbers = []
    draft["ket_luan"] = with_document_notes(draft["ket_luan"], package.document_notes, has_cause,
                                            is_status_question(question))
    return CheckedAnswer(draft, citations, unverified_numbers, has_cause, checks)


def with_document_notes(conclusion: str, notes: list[str], has_cause: bool, only_status: bool = False) -> str:
    """Dòng hiệu lực của văn bản được gọi tên, do code viết từ dữ liệu — luôn hiện để người đọc đối chiếu. Không có căn cứ
    khác thì dòng này đứng trước câu mẫu: nó là phần trả lời được. Câu chỉ hỏi hiệu lực thì dòng này đã là câu trả lời,
    không kèm câu mẫu "chưa tìm thấy"."""
    if not notes:
        return conclusion
    line = "Hiệu lực: " + ". ".join(notes) + "."
    if not has_cause and only_status:
        return line
    return f"{conclusion}\n\n{line}" if has_cause else f"{line}\n\n{conclusion}"


def mapping_of(citations: list[dict], index: int) -> int:
    """Số thứ tự hiện ra của căn cứ thứ `index` trong danh sách (chỉ đếm căn cứ được hiện)."""
    return sum(c["trang_thai"] in SHOWN_STATES for c in citations[:index + 1])


def self_check() -> None:
    status = ["Thông tư 78/2021/TT-BTC đã hết hiệu lực từ 01/06/2025"]
    assert with_document_notes("Không.", status, True) == f"Không.\n\nHiệu lực: {status[0]}."
    assert with_document_notes("Chưa tìm thấy.", status, False).startswith("Hiệu lực: Thông tư 78/2021/TT-BTC")
    assert with_document_notes("Chưa tìm thấy.", status, False, only_status=True) == f"Hiệu lực: {status[0]}."
    assert with_document_notes("Phạt 5 triệu.", [], True) == "Phạt 5 triệu."
    quote = "Hộ kinh doanh có mức doanh thu năm từ 01 tỷ đồng trở xuống thuộc đối tượng không chịu thuế"
    known = ["Năm 2026 hộ kinh doanh có doanh thu bao nhiêu thì không phải nộp thuế?", "2026", "25/2026/VBHN-BTC"]
    conclusion = "Nếu hộ kinh doanh có doanh thu năm 2026 từ 01 tỷ đồng trở xuống thì không phải nộp thuế"
    assert numbers_without_basis(conclusion, quote, known) == [], "năm của câu hỏi / mốc không cần căn cứ"
    assert numbers_without_basis("Áp dụng từ năm 2027", quote, known) == ["2027"], "năm khác vẫn phải có căn cứ"
    assert numbers_without_basis("Phạt 15 triệu", "phạt 5 triệu", ["khoản 1"]) == ["15", "15 triệu đồng"]
    conclusion = "1. Chi phí: theo khoản 1 Điều 9 của 19/VBHN-BTC và Điều 12 Nghị định 252/2026/NĐ-CP, phạt 20%"
    assert numbers_without_basis(conclusion, "Phạt 20% số tiền thuế", []) == [], "số của chỗ dẫn không cần căn cứ"
    assert numbers_without_basis("Hạn là 30 ngày . 4. Ngày làm việc liền kề.", "chậm nhất 30 ngày", []) == [], \
        "số thứ tự ý model đánh giữa đoạn không phải dữ kiện"
    assert numbers_without_basis("Hạn là 30 ngày, phạt 4 triệu.", "chậm nhất 30 ngày", []) != [], "số thật vẫn kiểm"
    source = "Phạt tiền từ 8.000.000 đồng đến 15.000.000 đồng đối với hành vi quá thời hạn từ 61 ngày đến 90 ngày"
    assert numbers_without_basis("Bị phạt từ 8 đến 15 triệu đồng.", source, []) == [], "so theo giá trị"
    assert numbers_without_basis("Bị phạt từ 5 đến 8 triệu đồng.", source, []) == ["5 triệu đồng"], \
        "mức của khoản khác (5 triệu): so chuỗi bỏ lọt vì '5' nằm trong '15.000.000', so theo giá trị bắt được"
    assert find_quote("Thuế suất là 20%.", "Điều 10.\n1. Thuế   suất\nlà 20%.") == 12, "khoảng trắng khác nhau vẫn khớp"
    assert find_quote("ngắn", "rất ngắn") is None
    assert renumber_marks("Phạt 8–15 triệu [2]. Nếu chậm hơn [1, 3].", {1: 2, 2: 1}) == \
        ("Phạt 8–15 triệu [1]. Nếu chậm hơn [2].", 1), "đánh lại số, bỏ dấu trỏ tới căn cứ không có"
    assert renumber_marks("Không có dấu.", {}) == ("Không có dấu.", 0)
    table = {"1": [1, 0, 9], "1.4": [1, 9, 40], "1.4.a": [1, 40, 80], "2.1": [2, 0, 10], "5": [5, 0, 5]}
    draft = {"can_cu": [{"ma": "1.4.a"}],
             "giai_thich": "Chậm 61 đến 90 ngày theo khoản 1.4.a [1]. Xem thêm điểm 2.1. Mức 5 triệu theo khoản 5."}
    updated, mentioned = cite_mentioned_codes(draft, table)
    assert updated["giai_thich"] == "Chậm 61 đến 90 ngày [1]. Xem thêm [2]. Mức 5 triệu theo khoản 5.",         "mã có dấu chấm → dấu; 'khoản 5' để nguyên (chỗ dẫn của luật)"
    assert [s["ma"] for s in updated["can_cu"]] == ["1.4.a", "2.1"] and mentioned == ["1.4.a", "2.1"]
    assert cite_mentioned_codes({"can_cu": [], "tra_loi": "Miễn thuế theo khoản 2 Nghị định này."}, table)[0][
        "tra_loi"] == "Miễn thuế theo khoản 2 Nghị định này.", "lỗi thật 29/11: '[2] Nghị định này'"
    assert cite_mentioned_codes({"can_cu": [], "giai_thich": "Hạn 30 ngày [1.4.a]."}, table)[0]["giai_thich"] == \
        "Hạn 30 ngày [1].", "mã trong ngoặc → một dấu, không ngoặc lồng"
    assert cite_mentioned_codes({"can_cu": [], "tra_loi": "Phạt 1.400.000 đồng, 5 triệu"}, table)[1] == [], \
        "số tiền, số trần không phải mã"
    article = "Điều 13. Xử phạt\n4. Phạt tiền từ 8.000.000 đồng đối với:\na) Nộp hồ sơ chậm 61 ngày;\n"
    spans_table = {"1": [1, 0, 17], "1.4": [1, 17, article.index("a) ")], "1.4.a": [1, article.index("a) "), len(article)]}
    assert lead_in("1.4.a", spans_table, [{"chunk_id": 7}], {7: article}) == \
        ["Điều 13. Xử phạt", "4. Phạt tiền từ 8.000.000 đồng đối với:"], "điểm đọc cùng câu dẫn của khoản"
    assert guardrail_result("b2_dau_tro_can_cu", True)["hanh_dong"] == "", "đạt thì không có hành động"
    assert guardrail_result("c3_chu_la", False, ["宅"]) == {
        "tang": 3, "ten": "c3_chu_la", "dat": False, "hanh_dong": "bo_ky_tu", "chi_tiet": ["宅"]}
    assert clean_model_text("TNCN (thu nhập宅 tạm nộp) là 20% [n].") == ("TNCN (thu nhập tạm nộp) là 20%.", ["宅"])
    assert clean_model_text("Phạt 8 triệu [1].") == ("Phạt 8 triệu [1].", []), "dấu thật giữ nguyên"
    assert clean_model_text("Hạn 30 ngày [[2]]. Xem [[1, 3]].")[0] == "Hạn 30 ngày [2]. Xem [1, 3].", "ngoặc lồng"
    assert numbers_without_basis("Hạn là 30 ngày . 4.", "chậm nhất 30 ngày", []) == [], "số thứ tự cuối đoạn"
    assert clean_model_text("Thuế thu nhập cá nhân đ ư ơ ă â ê ô") [1] == [], "chữ tiếng Việt không phải chữ lạ"
    updated, _ = cite_mentioned_codes({"can_cu": [], "giai_thich": "Theo Điều 1.4.a, phạt 8 triệu."}, table)
    assert updated["giai_thich"] == "Phạt 8 triệu [1].", updated["giai_thich"]
    text = "Điều 13.\n1. Phạt cảnh cáo.\n4. Phạt tiền từ 8.000.000 đồng.\n"
    articles = [{"chunk_id": 7}]
    table = {"1.4": [1, text.index("4. "), len(text)]}
    items = resolve_items({"can_cu": [{"ma": "1.4"}, {"ma": "9.9"}]}, table, articles, {7: text})
    assert items[0]["trich_dan"] == "4. Phạt tiền từ 8.000.000 đồng." and items[0]["doan"] == 1, "chữ gốc theo mã"
    assert items[1]["doan"] is None, "mã không có trong bảng"
    assert find_quote(items[0]["trich_dan"], text) is not None
    titles = ["Thời hạn nộp hồ sơ khai thuế, nộp thuế", "Xử phạt"]
    cases = {  # câu model đã viết thật (bộ đo 22 câu) → câu sau khi sửa
        "Nghị định [3]: 3. Đối với loại thuế khai theo quý, thời hạn chậm nhất là ngày cuối cùng của tháng đầu.":
            "Đối với loại thuế khai theo quý, thời hạn chậm nhất là ngày cuối cùng của tháng đầu [3].",
        "Theo Nghị định 252/2026/NĐ-CP, đối với thuế khai theo quý, thời hạn là ngày cuối cùng.":
            "Đối với thuế khai theo quý, thời hạn là ngày cuối cùng.",
        "[1], phạt 8 triệu đồng. Nếu chậm hơn thì phạt nặng hơn.": "Phạt 8 triệu đồng [1]. Nếu chậm hơn thì phạt nặng hơn.",
        "Văn bản hợp nhất 25/2026/VBHN-BTC — Thời hạn nộp hồ sơ khai thuế, nộp thuế — 3. Chậm nhất ngày 30 tháng sau.":
            "Chậm nhất ngày 30 tháng sau.",
        "[2], mục 1 quy định thuế suất 2% cho chuyển nhượng bất động sản.":
            "Quy định thuế suất 2% cho chuyển nhượng bất động sản [2].",  # "mục 1" cũng là chỗ dẫn
    }
    for written, expected in cases.items():
        assert strip_copied_source(written, titles)[0] == expected, strip_copied_source(written, titles)
    unchanged = ["Phạt từ 8 đến 15 triệu đồng [1].", "Theo đó, mức phạt là 5 triệu đồng.", "Xử phạt từ 5 triệu đồng.",
                 "Luật Quản lý thuế quy định thời hạn 30 ngày.", "Nghị định 252/2026/NĐ-CP — [3]",
                 "Gồm: tờ khai, hoá đơn [1]."]
    for written in unchanged:
        assert strip_copied_source(written, titles) == (written, ""), (written, strip_copied_source(written, titles))
    draft = {"tra_loi": "[1], phạt 8 triệu đồng.", "giai_thich": "Chậm 61–90 ngày [1].", "ket_luan": "cũ"}
    fixed, cut = strip_copied_sources(draft, titles, [])
    assert fixed["ket_luan"] == "Phạt 8 triệu đồng [1].\n\nChậm 61–90 ngày [1]." and cut == ["[1],"], (fixed, cut)
    long_text = "Câu một dài. " * 200
    assert len(unit_quote(long_text, 0, len(long_text))) <= MAX_QUOTE_CHARS
    assert long_text.startswith(unit_quote(long_text, 0, len(long_text))), "phần đầu vẫn là chữ gốc liền mạch"
    print("PASS")


if __name__ == "__main__":
    self_check()
