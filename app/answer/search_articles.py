"""Tìm Điều luật: kết hợp từ khoá (full-text) + theo nghĩa (BGE-M3, pgvector), gộp bằng reciprocal rank fusion
(docs/thanh-phan/luong-tra-loi.md). Chưa có reranker. Câu SQL chung và bộ lọc hiệu lực tại mốc: load_articles.
"""

import re
import sys
from dataclasses import dataclass

import httpx
import psycopg
from psycopg.rows import dict_row

from app import config
from app.answer.call_model import embed_texts
from app.answer.load_articles import FILTER_SQL, FROM_SQL, SELECT_COLUMNS
from app.answer.read_legal_expressions import TAX_NAME, TIME_EXPRESSION, remove_diacritics

RESULT_LIMIT = 5  # khớp chỉ số đo recall@5 (measure_search) — đưa model đúng số Điều đã đo
# Câu hỏi nhiều ý (frame_question, các ý của lời gọi phân tích): mỗi ý lấy tối đa PER_PART Điều, lần lượt từng ý, tổng tối đa MAX_SPLIT_RESULTS
PER_PART = 2
MAX_SPLIT_RESULTS = 8
# Từ chức năng (đã bỏ dấu) — không giúp tìm, chỉ làm truy vấn OR nhiễu.
STOP_WORDS = set(
    "la bao nhieu thi the nao cua va co duoc cho cac nhung mot toi can hoi ve ra sao gi khong voi nay do khi neu bi "
    "phai theo hay hoac thuoc tai trong tren duoi nhu vay con nua a oi a nhe a".split()
)
# Từ khoá: khớp nội dung (chia 1 + log độ dài — cờ 1 của ts_rank_cd, tài liệu Postgres 18 mục 12.3.3; không thì Điều
# dài nhiều từ trùng luôn thắng) + khớp tên Điều × 2 (tên Điều là tín hiệu mạnh: "Điều 10. Thuế suất").
# Tên Điều khớp theo cả truy vấn, không theo từng từ (OR): khớp từng từ đẩy tên Điều không liên quan lên.
KEYWORD_MATCH_SQL = f"""
    select {SELECT_COLUMNS},
           ts_rank_cd(ch.fts, q.query, 1)
           + 2.0 * ts_rank_cd(to_tsvector('simple', f_unaccent(coalesce(p.ten, ''))), q.query) as diem
    {FROM_SQL}
    cross join (select to_tsquery('simple', %(tsquery)s) as query) q
    where ch.fts @@ q.query and {FILTER_SQL}"""
# Postgres không cho dùng tên cột tự đặt (diem, uu_tien) trong biểu thức ORDER BY → bọc thêm một lớp select.
KEYWORD_SQL = f"""
    select * from ({KEYWORD_MATCH_SQL}) matched
    order by diem * uu_tien desc
    limit %(limit)s"""
# Theo nghĩa: khoảng cách cosine của pgvector (<=>), tìm chính xác — không chỉ mục; ~17.000 đoạn vẫn nhanh và không
# sót kết quả khi có bộ lọc (chỉ mục xấp xỉ lấy ứng viên trước rồi mới lọc → có thể thiếu).
VECTOR_SQL = f"""
    select {SELECT_COLUMNS}, 1 - (e.vec <=> %(vector)s::vector) as diem
    {FROM_SQL}
    join embeddings e on e.chunk_id = ch.id and e.model_name = %(model)s and e.model_version = %(version)s
    where {FILTER_SQL}
    order by e.vec <=> %(vector)s::vector
    limit %(limit)s"""
CANDIDATES = 20  # số ứng viên mỗi đường tìm (từ khoá, theo nghĩa) trước khi gộp
RRF_K = 60  # reciprocal rank fusion: điểm = tổng 1 / (60 + thứ hạng) — Cormack, Clarke, Büttcher, SIGIR 2009


def build_tsqueries(text: str) -> list[str]:
    """Hai truy vấn: mọi từ phải có (AND), rồi nới ra chỉ cần một từ (OR). Bỏ dấu giống cột fts (f_unaccent).

    Cụm chỉ thời gian bị bỏ: mốc thời gian đã lấy riêng (understand_question) và lọc ở SQL theo hiệu lực. Để lại thì
    AND đòi Điều luật chứa chữ "năm 2026" — Điều đúng thường không chứa nên bị loại.
    """
    plain = TIME_EXPRESSION.sub(" ", remove_diacritics(text))
    words = [w for w in re.findall(r"[a-z0-9]+", plain) if w not in STOP_WORDS]
    words = list(dict.fromkeys(words))
    if not words:
        return []
    return [" & ".join(words), " | ".join(words)]


async def keyword_candidates(conn, search_text: str, as_of) -> list[dict]:
    """AND trước; ít hơn CANDIDATES thì thêm kết quả OR (bỏ trùng)."""
    rows: list[dict] = []
    for tsquery in build_tsqueries(search_text):
        seen = {row["chunk_id"] for row in rows}
        cursor = await conn.execute(KEYWORD_SQL, {"tsquery": tsquery, "as_of": as_of, "limit": CANDIDATES})
        rows += [row for row in await cursor.fetchall() if row["chunk_id"] not in seen]
        if len(rows) >= CANDIDATES:
            break
    return rows[:CANDIDATES]


async def vector_candidates(conn, search_text: str, as_of) -> list[dict]:
    [vector] = await embed_texts([search_text])
    cursor = await conn.execute(VECTOR_SQL, {"vector": str(vector), "as_of": as_of, "limit": CANDIDATES,
                                             "model": config.EMBEDDING_MODEL, "version": config.EMBEDDING_MODEL_VERSION})
    return await cursor.fetchall()


def fuse(ranked_lists: dict[str, list[dict]]) -> list[dict]:
    """Gộp các danh sách bằng RRF × uu_tien. Văn bản đã bị thay xếp cuối, rồi tới văn bản "cần kiểm hiệu lực"."""
    merged: dict[int, dict] = {}
    for source, rows in ranked_lists.items():
        for rank, row in enumerate(rows, start=1):
            item = merged.setdefault(row["chunk_id"], {**row, "score": 0.0, "nguon": []})
            item["score"] += 1 / (RRF_K + rank)
            item["nguon"].append(f"{source} #{rank}")
    for item in merged.values():
        item["score"] = round(item["score"] * float(item.pop("uu_tien")), 5)
        item.pop("diem", None)
    return sorted(merged.values(),
                  key=lambda item: (item["het_hieu_luc"] is not None, item["can_kiem_hieu_luc"], -item["score"]))


async def search(search_text: str, as_of, mode: str = "ket_hop") -> tuple[list[dict], str | None]:
    """mode: 'tu_khoa' | 'nghia' | 'ket_hop'. Trả (kết quả, lỗi tìm theo nghĩa nếu có — để hiện ở debug)."""
    lists, vector_error = {}, None
    async with await psycopg.AsyncConnection.connect(config.DATABASE_CONNECTION, row_factory=dict_row) as conn:
        if mode in ("tu_khoa", "ket_hop"):
            lists["tu_khoa"] = await keyword_candidates(conn, search_text, as_of)
        if mode in ("nghia", "ket_hop"):
            try:
                lists["nghia"] = await vector_candidates(conn, search_text, as_of)
            except httpx.HTTPError as e:  # server embedding tắt → vẫn trả lời bằng từ khoá
                vector_error = f"{type(e).__name__}: server embedding chưa chạy (bash scripts/run_embedding_server.sh)"
    return fuse(lists), vector_error


def interleave(result_lists: list[list[dict]]) -> list[dict]:
    """Lần lượt từng ý lấy Điều kế tiếp CHƯA có trong danh sách, mỗi ý tối đa PER_PART Điều — ý trùng kết quả với ý
    trước vẫn góp Điều của riêng nó ("điều kiện hóa đơn" và "chi phí được trừ" cùng ra Điều 9, 10 trước tiên)."""
    picked, seen = [], set()
    unseen = [iter(results) for results in result_lists]
    for _ in range(PER_PART):
        for part, results in enumerate(unseen, start=1):
            article = next((a for a in results if a["chunk_id"] not in seen), None)
            if article is not None and len(picked) < MAX_SPLIT_RESULTS:
                seen.add(article["chunk_id"])
                picked.append({**article, "nguon": [f"y{part}"] + article["nguon"]})
    return picked


@dataclass
class SearchResult:
    articles: list[dict]  # id và thông tin văn bản, Điều — không có chữ luật (tầng sau đọc lại bằng load_articles)
    ceased_sources: list[dict]  # chỗ tuyên bố chấm dứt khoản thu của các ứng viên (add_referenced_articles kéo vào)
    search_warning: str | None  # tìm theo nghĩa lỗi (server embedding tắt) → chỉ còn từ khoá
    search_parts: list[str]  # các ý phải trả lời — đã gộp nếu cùng một quy định (is_one_rule)


def is_one_rule(search_parts: list[str], result_lists: list[list[dict]]) -> bool:
    """Các ý chỉ khác nhau tên sắc thuế mà cùng tìm ra một văn bản đứng đầu ("gia hạn nộp thuế GTGT", "gia hạn nộp thuế
    TNCN") → một quy định: trả lời từng ý thì ba lần cùng một câu. Khác văn bản ("thuế suất GTGT", "thuế suất TNDN" —
    hai luật) → giữ từng ý. Model hay tách loại này dù prompt dặn, nên code quyết bằng kết quả tìm."""
    if len(search_parts) < 2 or not all(result_lists):
        return False
    wordings = {" ".join(TAX_NAME.sub(" ", remove_diacritics(part)).split()) for part in search_parts}
    return len(wordings) == 1 and len({results[0]["document_id"] for results in result_lists}) == 1


async def search_articles(search_parts: list[str], as_of_date: str, whole_question: str = "") -> SearchResult:
    """Tìm kết hợp — mỗi ý của câu hỏi một lần (frame_question: search_parts). `whole_question`: câu tìm cả câu, thay
    các ý khi chúng là cùng một quy định."""
    found = [await search(part, as_of_date) for part in search_parts]
    vector_error = next((error for _, error in found if error), None)
    result_lists = [results for results, _ in found]
    articles = result_lists[0][:RESULT_LIMIT] if len(search_parts) == 1 else interleave(result_lists)
    if whole_question and is_one_rule(search_parts, result_lists):
        articles, search_parts = articles[:RESULT_LIMIT], [whole_question]
    return SearchResult(articles, ceased_sources(found), vector_error, search_parts)


def ceased_sources(found: list[tuple[list[dict], str | None]]) -> list[dict]:
    """Chỗ tuyên bố chấm dứt khoản thu của MỌI ứng viên tìm được, kể cả ngoài các Điều đưa model — văn bản bị chấm dứt
    xếp cuối nên thường bị cắt, còn Điều tuyên bố dài, gom nhiều chính sách nên ít khi tự lên top (docs/architecture.md,
    Khoản thu bị chấm dứt). add_referenced_articles kéo đúng khoản đó vào ngữ cảnh."""
    sources = {}
    for results, _ in found:
        for article in results:
            replaced = article.get("het_hieu_luc") or {}
            if replaced.get("loai_quan_he") == "cham_dut":
                sources.setdefault((replaced["theo_id"], replaced["vi_tri"]), {
                    "document_id": replaced["theo_id"], "vi_tri": replaced["vi_tri"]})
    return list(sources.values())


def self_check() -> None:
    same = [[{"document_id": "245/2026"}], [{"document_id": "245/2026"}]]
    extension = ["Gia hạn nộp thuế giá trị gia tăng năm 2026", "Gia hạn nộp thuế thu nhập cá nhân năm 2026"]
    assert is_one_rule(extension, same), "một nghị định gia hạn cho nhiều sắc thuế"
    assert not is_one_rule(extension, [same[0], [{"document_id": "khác"}]]), "mỗi sắc thuế một văn bản → giữ từng ý"
    assert not is_one_rule(["Hồ sơ hoàn thuế GTGT", "Thời hạn hoàn thuế GTGT"], same), "hai việc khác nhau"
    assert not is_one_rule(extension, [same[0], []]) and not is_one_rule(extension[:1], same[:1])
    print("PASS")


if __name__ == "__main__":
    if "--check" in sys.argv:
        self_check()
