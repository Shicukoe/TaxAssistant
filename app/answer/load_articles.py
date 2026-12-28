"""Đọc chữ luật từ database cho tìm kiếm, các bước trả lời và trang Tra cứu (docs/architecture.md, Thư mục).

Câu SQL chung (cột, bộ lọc hiệu lực tại mốc, nhãn hiệu lực, thứ bậc) nằm ở một chỗ để tìm từ khoá, tìm theo nghĩa,
tra định nghĩa, Điều quy tắc ngày nghỉ và trang Tra cứu không lệch nhau.

Không lọc cứng "còn hiệu lực": 90/107 văn bản hợp nhất để trống trạng thái, luật gốc đang dùng thường là HHL1P
(docs/nguon-du-lieu.md). Lọc theo ngày hiệu lực tại mốc, và bỏ văn bản HHL không rõ ngày hết hiệu lực.

Chạy bài tự kiểm: python -m app.answer.load_articles --check
"""

import re
from dataclasses import dataclass
from datetime import date

import psycopg

from app import config
from app.answer.read_legal_expressions import FOOTNOTE_MARK, remove_diacritics

LEVEL_NAMES = {"diem": "điểm", "khoan": "khoản", "dieu": "Điều", "muc": "mục", "doan": "đoạn"}
PART_AND_SECTION = re.compile(r"([A-ZĐ])\.([IVXL]+)")  # 'B.II' = mục II phần B (split_articles)
# Xếp văn bản luật trước văn bản hướng dẫn, công văn sau cùng (docs/thanh-phan/luong-tra-loi.md).
AUTHORITY_WEIGHT_SQL = """
    case when d.doc_group = 'VBHN' then 1.4
         when d.loai in ('Luật', 'Bộ luật', 'Nghị quyết') then 1.4
         when d.loai = 'Nghị định' then 1.2
         when d.loai = 'Công văn' then 0.7
         else 1.0 end"""
# Chữ OCR (PDF) không được trích, chỉ hiện số hiệu + link. Đoạn PDF dài, ngắt dòng giữa câu, khớp truy vấn OR rất
# nhiều lần nên điểm từ khoá cao bất thường → hạ trọng số để không lấn các đoạn chữ gốc.
OCR_WEIGHT_SQL = "case when d.text_origin = 'ocr' then 0.3 else 1.0 end"
# "Cần kiểm hiệu lực" (docs/thanh-phan/du-lieu-luat.md): cổng ghi còn hiệu lực, không có ngày hết hiệu lực, ban hành
# trước mốc hỏi hơn 10 năm — hiệu lực ghi trên cổng không đáng tin ở văn bản cũ (NĐ 24/2007 về TNDN vẫn ghi "còn").
# Văn bản hợp nhất không áp (mang ngày ban hành mới). Văn bản mang nhãn xếp SAU mọi văn bản không mang nhãn — chỉ
# hạ trọng số thì văn bản cũ nhiều từ trùng vẫn đứng trước luật hiện hành.
NEEDS_VALIDITY_CHECK_SQL = """(d.doc_group <> 'VBHN' and d.eff_to is null
         and coalesce(d.eff_status_code, '') in ('CHL', 'HHL1P', '')
         and d.ngay_ban_hanh < %(as_of)s::date - interval '10 years')"""
# Văn bản bị văn bản mới tuyên bố hết hiệu lực tại mốc hỏi (view document_replacements, migration 009): vẫn tìm được
# — còn ngoại lệ "trừ …", quy định chuyển tiếp — nhưng xếp sau mọi văn bản khác và luôn mang nhãn ghi rõ văn bản nào
# tuyên bố, ở khoản nào. NULL = không bị thay tại mốc hỏi.
REPLACED_BY_SQL = """(
    select jsonb_build_object('tu_ngay', x.effective_from, 'theo_loai', n.loai, 'theo_so_hieu', n.so_hieu,
                              'vi_tri', x.source_label, 'con_ngoai_le', x.has_exceptions,
                              'van_ban_bi_thay', case when o.id <> d.id then o.so_hieu end,
                              'loai_quan_he', x.relation_type, 'nguyen_van', x.quote, 'theo_id', n.id::text)
    from document_replacements x
    join documents n on n.id = x.replaced_by
    join documents o on o.id = x.replaced_document
    where x.document_id = d.id and x.effective_from <= %(as_of)s
    order by x.effective_from desc limit 1)"""
# Văn bản chỉ áp dụng trong một năm: tiêu đề "… trong năm 2024" (nghị định gia hạn nộp thuế hằng năm) mà cổng không ghi
# ngày hết hiệu lực → hết hiệu lực từ 01/01 năm sau. Cổng có ghi thì dùng ngày của cổng (docs/thanh-phan/luong-tra-loi.md).
YEAR_ONLY_END_SQL = r"""(case when d.eff_to is null and d.tieu_de ~ 'trong năm \d{4}'
         then make_date(substring(d.tieu_de from 'trong năm (\d{4})')::int + 1, 1, 1) end)"""
# Chưa hết hiệu lực tại mốc. Ngày hết hiệu lực của cổng thua lời tuyên bố thay thế / bãi bỏ trong văn bản mới: cổng ghi
# Thông tư 78/2014 hết hiệu lực từ 2012, trong khi Thông tư 20/2026 mới thay nó từ 10/03/2026. Văn bản HHL mà không ghi
# ngày và không có lời tuyên bố nào thì không biết còn dùng được tại mốc hay không → coi như đã hết.
NOT_ENDED_SQL = """((d.eff_to is null and coalesce(d.eff_status_code, '') <> 'HHL') or d.eff_to > %(as_of)s
           or exists (select 1 from document_relations ended
                      where ended.to_doc = d.id and ended.relation_type in ('thay_the', 'bai_bo')
                        and ended.effective_from > %(as_of)s))"""
# Cột chung của một Điều làm căn cứ. uu_tien = thứ bậc × hệ số OCR, tìm kiếm nhân vào điểm sau khi gộp.
SELECT_COLUMNS = f"""
    ch.id as chunk_id, d.id::text as document_id, d.so_hieu, d.tieu_de, d.loai, d.text_origin, d.source_url,
    p.level as dieu_level, p.so as dieu_so, p.ten as dieu_ten,
    {NEEDS_VALIDITY_CHECK_SQL} as can_kiem_hieu_luc,
    {REPLACED_BY_SQL} as het_hieu_luc,
    qd.reasons as ly_do_cach_ly,
    ({AUTHORITY_WEIGHT_SQL}) * ({OCR_WEIGHT_SQL}) as uu_tien"""
FROM_SQL = """
    from chunks ch
    join documents d on d.id = ch.document_id
    join provisions p on p.id = ch.dieu_provision_id
    -- văn bản bị cách ly (docs/thanh-phan/du-lieu-luat.md) vẫn tìm được, nhưng check_answer không trích
    left join quarantined_documents qd on qd.document_id = d.id"""
# Bộ lọc chung: dùng được tại mốc hỏi. Giống nhau cho từ khoá và theo nghĩa — hai đường không được lệch nhau.
FILTER_SQL = f"""
          (d.eff_from is null or d.eff_from <= %(as_of)s)
      and {NOT_ENDED_SQL}
      and ({YEAR_ONLY_END_SQL} is null or {YEAR_ONLY_END_SQL} > %(as_of)s)
      -- JSON chứa văn bản khác (vd NĐ 125/2020 chứa công văn đính chính): trích sẽ ghi sai số hiệu
      and d.content_matches_number is not false
      -- bản hợp nhất ban hành sau mốc hỏi đã gộp cả sửa đổi đến sau → không dùng cho mốc này
      and (d.doc_group <> 'VBHN' or d.ngay_ban_hanh is null or d.ngay_ban_hanh <= %(as_of)s)
      -- ưu tiên văn bản hợp nhất: đã có bản hợp nhất có chữ tại mốc hỏi thì ẩn văn bản gốc ...
      and not exists (
          select 1 from document_relations r join documents v on v.id = r.from_doc
          where r.relation_type = 'hop_nhat' and r.to_doc = d.id
            and (v.ngay_ban_hanh is null or v.ngay_ban_hanh <= %(as_of)s)
            and exists (select 1 from chunks vc where vc.document_id = v.id))
      -- ... và ẩn bản hợp nhất cũ khi đã có bản hợp nhất mới hơn (cùng văn bản gốc) tại mốc hỏi
      and not exists (
          select 1 from document_relations mine
          join document_relations newer on newer.to_doc = mine.to_doc and newer.relation_type = 'hop_nhat'
          join documents v on v.id = newer.from_doc
          where mine.from_doc = d.id and mine.relation_type = 'hop_nhat' and newer.from_doc <> d.id
            and v.ngay_ban_hanh > d.ngay_ban_hanh and v.ngay_ban_hanh <= %(as_of)s
            and exists (select 1 from chunks vc where vc.document_id = v.id))"""
PROVISION_SPANS_SQL = """
    select chunk_id, level, so, char_start, char_end from chunk_positions
    where chunk_id = any(%s) and level in ('khoan', 'diem') order by chunk_id, char_start"""
# Vùng nhỏ nhất (điểm < khoản < Điều) chứa một vị trí ký tự
POSITION_SPANS_SQL = """
    select level, so, char_start, char_end from chunk_positions
    where chunk_id = %s and char_start <= %s and %s < char_end order by char_end - char_start"""
LEVEL_ORDER = {"diem": 0, "khoan": 1, "dieu": 2, "muc": 2, "doan": 2}


def provision_label(level: str, number: str) -> str:
    """'Điều 13', 'mục II phần B', 'đoạn 2' — cách gọi một phần văn bản khi trích dẫn."""
    if level == "muc" and (m := PART_AND_SECTION.fullmatch(number)):
        return f"mục {m[2]} phần {m[1]}"
    return f"{LEVEL_NAMES[level]} {number}"


def provision_anchor(label: str) -> str:
    """Địa chỉ một Điều / khoản / điểm trong trang văn bản, dựng từ nhãn vị trí: 'điểm a khoản 4 Điều 13' →
    'diem-a-khoan-4-dieu-13'. Link căn cứ (present_answer) và trang văn bản (read_library) cùng dùng hàm này. Theo vị
    trí trong văn bản, không theo mã đoạn: pipeline nạp lại văn bản thì đoạn có mã mới nhưng địa chỉ không đổi.
    Mỗi văn bản không có hai Điều cùng số (kiểm trên toàn kho), nên địa chỉ là duy nhất trong trang."""
    return "-".join(re.findall(r"[a-z0-9]+", remove_diacritics(label)))


def expiry_note(replaced: dict) -> str:
    """Nhãn cho người đọc: 'Đã hết hiệu lực từ 01/07/2026 theo khoản 3 Điều 52 Luật 108/2025/QH15 …'."""
    day = replaced["tu_ngay"]
    day = date.fromisoformat(day) if isinstance(day, str) else day
    if replaced.get("loai_quan_he") == "cham_dut":  # khoản thu bị chấm dứt — câu tuyên bố không nêu số hiệu văn bản này
        return (f"Không còn áp dụng từ {day:%d/%m/%Y} theo {replaced['vi_tri']} {replaced['theo_loai']} "
                f"{replaced['theo_so_hieu']}: \"{replaced['nguyen_van']}\"")
    whose = "" if replaced["van_ban_bi_thay"] is None else f" (bản hợp nhất của {replaced['van_ban_bi_thay']})"
    note = (f"Đã hết hiệu lực từ {day:%d/%m/%Y}{whose} theo {replaced['vi_tri']} {replaced['theo_loai']} "
            f"{replaced['theo_so_hieu']} — cổng dữ liệu chưa ghi ngày hết hiệu lực")
    return note + ("; một số quy định còn áp dụng theo ngoại lệ ghi tại đó" if replaced["con_ngoai_le"] else "")


async def load_chunk_texts(chunk_ids: list[int]) -> dict[int, str]:
    """Chữ của các Điều theo id — đọc lại từ database thay vì giữ trong state."""
    if not chunk_ids:
        return {}
    async with await psycopg.AsyncConnection.connect(config.DATABASE_CONNECTION) as conn:
        cursor = await conn.execute("select id, text from chunks where id = any(%s)", (chunk_ids,))
        return dict(await cursor.fetchall())


def without_future_parts(text: str, article: dict) -> str:
    """Chữ của Điều, phần chưa tới ngày áp dụng (use_text_in_force, `chua_ap_dung`) thay bằng khoảng trắng — vị trí ký tự
    giữ nguyên."""
    for start, end in article.get("chua_ap_dung") or []:
        text = f"{text[:start]}{' ' * (end - start - 1)}\n{text[end:]}"
    return text


@dataclass(frozen=True)
class Unit:
    """Một khối nhỏ nhất của Điều có mã để model trích (docs/thanh-phan/luong-tra-loi.md): phần đầu Điều 'N',
    khoản 'N.k' (cả khoản, hoặc câu dẫn của khoản có điểm), điểm 'N.k.d' (hoặc 'N.d' khi điểm nằm thẳng trong Điều).
    N là số đoạn trong ngữ cảnh. start, end là vị trí trong chữ gốc của Điều."""
    code: str
    start: int
    end: int
    level: str  # 'dau' | 'khoan' | 'diem'
    clause: str | None = None  # số khoản chứa khối (khoản hoặc điểm của khoản đó)


async def load_provision_spans(chunk_ids: list[int]) -> dict[int, list[tuple[str, str, int, int]]]:
    """(cấp, số, đầu, cuối) của từng khoản / điểm trong các Điều, theo thứ tự trong Điều."""
    spans: dict[int, list[tuple[str, str, int, int]]] = {chunk_id: [] for chunk_id in chunk_ids}
    if not chunk_ids:
        return spans
    async with await psycopg.AsyncConnection.connect(config.DATABASE_CONNECTION) as conn:
        for chunk_id, level, so, start, end in await (await conn.execute(PROVISION_SPANS_SQL, (chunk_ids,))).fetchall():
            spans[chunk_id].append((level, so, start, end))
    return spans


def split_into_units(number: int, text: str, spans: list[tuple[str, str, int, int]]) -> list[Unit]:
    """Các khối của một Điều theo thứ tự gốc. Điều không có khoản / điểm → một khối 'N' là cả Điều."""
    clauses = [s for s in spans if s[0] == "khoan"]
    points = [s for s in spans if s[0] == "diem"]
    head_end = min((s[2] for s in spans), default=len(text))
    units = [Unit(f"{number}", 0, head_end, "dau")] if text[:head_end].strip() else []
    for _, so, start, end in clauses:
        inside = [p for p in points if start <= p[2] < end]
        if not inside:
            units.append(Unit(f"{number}.{so}", start, end, "khoan", so))
            continue
        if text[start:inside[0][2]].strip():  # câu dẫn của khoản: "4. Phạt tiền … đối với một trong các hành vi sau:"
            units.append(Unit(f"{number}.{so}", start, inside[0][2], "khoan", so))
        units += [Unit(f"{number}.{so}.{p_so}", p_start, p_end, "diem", so) for _, p_so, p_start, p_end in inside]
    for _, so, start, end in points:
        if not any(c[2] <= start < c[3] for c in clauses):
            units.append(Unit(f"{number}.{so}", start, end, "diem"))
    seen, unique = set(), []
    for unit in sorted(units, key=lambda u: u.start):
        if unit.code not in seen:  # đánh số trùng trong văn bản lỗi: giữ khối đầu tiên
            seen.add(unit.code)
            unique.append(unit)
    return unique


def clean_text(text: str) -> str:
    """Chữ sạch cho model: bỏ số chú thích của văn bản hợp nhất, gộp khoảng trắng. Trích dẫn hiện ra vẫn là chữ gốc."""
    return " ".join(FOOTNOTE_MARK.sub("", text).split())


def position_label(spans: list[tuple[str, str, int, int]]) -> str:
    """Các vùng chứa một vị trí (nhỏ trước) → 'điểm a khoản 4 Điều 6'; mỗi cấp lấy vùng nhỏ nhất."""
    parts = {}
    for level, so, _, _ in spans:
        parts.setdefault(level, so)
    return " ".join(provision_label(level, parts[level]) for level in sorted(parts, key=LEVEL_ORDER.get))


async def label_position(conn: psycopg.AsyncConnection, chunk_id: int, position: int) -> str:
    """'điểm a khoản 4 Điều 6' — từ bảng chunk_positions, vùng nhỏ nhất chứa vị trí trích."""
    cursor = await conn.execute(POSITION_SPANS_SQL, (chunk_id, position, position))
    return position_label(await cursor.fetchall())


def self_check() -> None:
    assert provision_label("muc", "B.II") == "mục II phần B"
    assert provision_label("dieu", "13") == "Điều 13"
    spans = [("diem", "a", 50, 80), ("khoan", "4", 40, 200), ("dieu", "6", 0, 900)]
    assert position_label(spans) == "điểm a khoản 4 Điều 6"
    assert provision_anchor("điểm a khoản 4 Điều 6") == "diem-a-khoan-4-dieu-6"
    assert provision_anchor("mục II phần B") == "muc-ii-phan-b"
    assert provision_anchor("điểm đ khoản 2 Điều QC1.5") == "diem-d-khoan-2-dieu-qc1-5"
    article = "Điều 13. Xử phạt\n1. Phạt cảnh cáo.\n4. Phạt tiền đối với:\na) chậm 61 ngày;\nb) chậm 91 ngày.\nc) lẻ"
    spans = [("khoan", "1", 17, 35), ("khoan", "4", 35, 91), ("diem", "a", 57, 74), ("diem", "b", 74, 91)]
    units = split_into_units(2, article, spans)
    assert [u.code for u in units] == ["2", "2.1", "2.4", "2.4.a", "2.4.b"]
    assert article[units[2].start:units[2].end] == "4. Phạt tiền đối với:\n", "câu dẫn của khoản có điểm"
    assert article[units[3].start:units[3].end] == "a) chậm 61 ngày;\n"
    assert units[3].clause == "4"
    assert [u.code for u in split_into_units(1, "Điều 5. Không chia khoản", [])] == ["1"]
    assert clean_text("b)[85] Mức 01 tỷ đồng[3]\n  trở xuống") == "b) Mức 01 tỷ đồng trở xuống"
    replaced = {"tu_ngay": "2026-07-01", "vi_tri": "khoản 3 Điều 52", "theo_loai": "Luật",
                "theo_so_hieu": "108/2025/QH15", "van_ban_bi_thay": None, "con_ngoai_le": False}
    assert expiry_note(replaced).startswith("Đã hết hiệu lực từ 01/07/2026 theo khoản 3 Điều 52 Luật 108/2025/QH15")
    ceased = {**replaced, "loai_quan_he": "cham_dut", "nguyen_van": "chấm dứt thu lệ phí môn bài"}
    assert expiry_note(ceased).startswith("Không còn áp dụng từ 01/07/2026")
    print("PASS")


if __name__ == "__main__":
    self_check()
