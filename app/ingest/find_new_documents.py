"""Tìm văn bản thuế mới cho kho bằng hai đường độc lập; không đường nào làm dừng pipeline
(docs/pipeline-du-lieu.md, "Phát hiện văn bản mới không phụ thuộc một sitemap").

Chạy (trong pipeline: công đoạn moj_document_list):
    python -m app.ingest.find_new_documents
    python -m app.ingest.find_new_documents --check     (bài tự kiểm, không gọi mạng)

Đường 1 — sitemap vbpl.vn: link có tên văn bản nên lọc thô được theo chữ thuế trên link. Đọc mọi file con mà
    sitemap.xml liệt kê; chú thích mục chỉ để biết lấy ứng viên ở file nào ("Trung ương"). Không nhận ra mục → lấy
    ứng viên ở mọi file (văn bản địa phương lọt vào sẽ bị lọc theo orgType khi nạp).
Đường 2 — sitemap phapluat.gov.vn: chỉ có mã + ngày ban hành. Mã ban hành gần đây mà đường 1 không liệt kê và chưa
    từng xem → tải JSON từ cổng Bộ Tư pháp để phân loại. Văn bản thuế trung ương → vào danh sách (JSON lưu luôn);
    văn bản khác → JSON lưu ở out_of_scope/ (giữ bản gốc; đã xem thì lần sau không tải lại).
Kết quả gộp vào data/raw/moj/sitemap.tsv (chỉ thêm, không xoá). Một đường hỏng chỉ ghi vào báo cáo; bài kiểm của
Dagster (app/pipeline/definitions.py) quyết có báo lỗi hay không.
"""

import json
import logging
import re
import sys
import tempfile
import time
import unicodedata
import uuid
import xml.etree.ElementTree as ET
from collections.abc import Callable, Iterable
from datetime import date, datetime, timedelta, timezone
from pathlib import Path
from urllib.parse import urlparse

from app import config
from app.ingest import download_moj_documents as moj
from app.ingest.check_sources import is_source_alive
from app.ingest.stage_report import StageReport

log = logging.getLogger(__name__)

VBPL_SITEMAP_INDEX_URL = "https://vbpl.vn/sitemap.xml"
# sitemap.xml chia file con bằng chú thích (<!-- Trung ương -->, <!-- Địa phương -->). Số và tên file đổi theo thời
# gian (11/2026: 1–12 trung ương; 12/2026: 1–2) nên đọc theo chú thích, không theo số (docs/nguon-du-lieu.md).
CENTRAL_GOVERNMENT_SECTION = "trung ương"
# Lọc thô trên link (không dấu) nên "thue" khớp cả "thuê bao", "cho thuê". Lệ phí môn bài, trước bạ, phí và lệ phí,
# tiền sử dụng đất: tên không có chữ "thuế" (docs/nguon-du-lieu.md, Mở rộng phạm vi). Không lọc "le-phi" chung —
# phần lớn là lệ phí cấp phép, đăng ký không liên quan.
TAX_WORDS_IN_URL = re.compile(r"thue|hoa-don|mon-bai|le-phi-truoc-ba|phi-va-le-phi|tien-su-dung-dat")

PHAPLUAT_SITEMAP_INDEX_URL = "https://phapluat.gov.vn/sitemap.xml"
PHAPLUAT_DOCUMENT_URL = "https://phapluat.gov.vn/legal-documents/{}"
PHAPLUAT_DOCUMENT_LINK = re.compile(r"https://phapluat\.gov\.vn/legal-documents/([^/?#]+)")
# lastmod của sitemap phapluat.gov.vn là ngày ban hành; văn bản lên cổng trễ tới 76 ngày (đo 27/12/2026) → nhìn 90 ngày.
PHAPLUAT_LOOKBACK_DAYS = 90
# Lúc thường chỉ vài chục mã mỗi tuần (27/12/2026: 13 mã trong 90 ngày không có trên sitemap vbpl.vn). Khi đường 1
# hỏng, đường 2 phải xem cả nghìn mã → mỗi lượt tối đa bấy nhiêu (× 2 giây ≈ 30 phút), mới nhất trước.
PHAPLUAT_MAX_CHECKS_PER_RUN = 800
OUT_OF_SCOPE_DIR = moj.MOJ_RAW_DIR / "out_of_scope"

# Mã UUID phiên bản 1 của cổng mang thời điểm văn bản được tạo trên cổng (100 ns tính từ 15/10/1582).
UUID_EPOCH = datetime(1582, 10, 15, tzinfo=timezone.utc)


def sitemap_entries(body: bytes) -> list[tuple[str, str]]:
    """(link, lastmod) của mọi <url> / <sitemap> trong một file sitemap. Không phụ thuộc namespace."""
    entries = []
    for element in ET.fromstring(body).iter():
        if element.tag.rsplit("}", 1)[-1] in ("url", "sitemap"):
            fields = {child.tag.rsplit("}", 1)[-1]: (child.text or "").strip() for child in element}
            if fields.get("loc"):
                entries.append((fields["loc"], fields.get("lastmod", "")))
    return entries


def is_on_host(url: str, host: str) -> bool:
    """Chỉ đi theo link trên đúng trang đó — sitemap trỏ sang tên miền lạ thì bỏ (đã gặp với phapluat.gov.vn)."""
    name = (urlparse(url).hostname or "").lower()
    return name == host or name.endswith("." + host)


def vbpl_sitemap_sections(index: str) -> dict[str, list[str]]:
    """Tên mục (chữ thường, NFC) → link file con dưới mục đó. File đứng trước mọi chú thích nằm ở mục ""."""
    parts = re.split(r"<!--\s*(.*?)\s*-->", index)  # [trước, tên 1, phần 1, tên 2, phần 2, ...]
    names = [""] + [unicodedata.normalize("NFC", name).casefold() for name in parts[1::2]]
    sections: dict[str, list[str]] = {}
    for name, body in zip(names, parts[0::2], strict=True):
        files = [url for url in re.findall(r"<loc>\s*([^<\s]+)\s*</loc>", body) if is_on_host(url, "vbpl.vn")]
        sections.setdefault(name, []).extend(files)
    return sections


def read_vbpl_sitemap(report: StageReport, get: Callable[[str], bytes] = moj.http_get,
                      delay_seconds: float | None = None) -> tuple[dict[str, str], set[str]]:
    """Đường 1. Trả (ứng viên thuế: mã → link, mọi mã sitemap liệt kê). File lỗi thì ghi vào báo cáo, đọc tiếp."""
    delay = config.FETCH_DELAY_SECONDS if delay_seconds is None else delay_seconds
    sections = vbpl_sitemap_sections(get(VBPL_SITEMAP_INDEX_URL).decode())
    central = set(sections.get(CENTRAL_GOVERNMENT_SECTION, []))
    report.count("vbpl_nhan_ra_muc_trung_uong", int(bool(central)))
    if not central:
        log.warning("[vbpl_sitemap] sitemap.xml không còn mục \"Trung ương\" — lấy ứng viên ở mọi file con")
    candidates: dict[str, str] = {}
    listed: set[str] = set()
    for file_url in dict.fromkeys(url for files in sections.values() for url in files):
        time.sleep(delay)
        try:
            entries = sitemap_entries(get(file_url))
        except Exception as e:  # mạng, XML hỏng — file khác vẫn đọc
            report.fail(file_url, e, log)
            report.count("file_sitemap_loi")
            continue
        take_candidates = not central or file_url in central
        for url, _ in entries:
            doc_id = moj.document_id_from_url(url)
            if not doc_id:
                continue
            listed.add(doc_id)
            if take_candidates and (TAX_WORDS_IN_URL.search(url) or doc_id in moj.EXTRA_TAX_DOCUMENTS):
                candidates.setdefault(doc_id, url)
        log.info("[vbpl_sitemap] %s: %d ứng viên tới giờ", file_url, len(candidates))
    report.count("vbpl_ung_vien", len(candidates))
    return candidates, listed


def read_phapluat_sitemap(report: StageReport, today: date, get: Callable[[str], bytes] = moj.http_get,
                          delay_seconds: float | None = None) -> dict[str, str]:
    """Đường 2, phần danh sách. Trả mã văn bản → ngày ban hành (YYYY-MM-DD)."""
    delay = config.FETCH_DELAY_SECONDS if delay_seconds is None else delay_seconds
    files = [url for url, _ in sitemap_entries(get(PHAPLUAT_SITEMAP_INDEX_URL)) if is_on_host(url, "phapluat.gov.vn")]
    # File văn bản tên "legal-N.xml" (12/2026); đổi tên thì đọc mọi file, chỉ giữ link trang văn bản.
    legal_files = [url for url in files if "legal" in url.rsplit("/", 1)[-1]] or files
    issued: dict[str, str] = {}
    for file_url in legal_files:
        time.sleep(delay)
        try:
            entries = sitemap_entries(get(file_url))
        except Exception as e:
            report.fail(file_url, e, log)
            report.count("file_sitemap_loi")
            continue
        for url, lastmod in entries:
            match = PHAPLUAT_DOCUMENT_LINK.fullmatch(url)
            if match and moj.VALID_DOCUMENT_ID.fullmatch(match.group(1)):
                issued[match.group(1)] = lastmod[:10]
    month_ago = (today - timedelta(days=30)).isoformat()
    report.count("phapluat_ban_hanh_30_ngay", sum(1 for day in issued.values() if day >= month_ago))
    return issued


def ids_to_check(issued: dict[str, str], seen: set[str], today: date,
                 limit: int | None = None) -> tuple[list[str], int]:
    """Mã ban hành trong PHAPLUAT_LOOKBACK_DAYS ngày, chưa thấy ở đâu, mới nhất trước. Trả (mã sẽ xem, số mã cần xem)."""
    limit = PHAPLUAT_MAX_CHECKS_PER_RUN if limit is None else limit
    since = (today - timedelta(days=PHAPLUAT_LOOKBACK_DAYS)).isoformat()
    waiting = sorted(((day, doc_id) for doc_id, day in issued.items() if day >= since and doc_id not in seen),
                     reverse=True)
    return [doc_id for _, doc_id in waiting[:limit]], len(waiting)


def check_documents(ids: Iterable[str], report: StageReport, raw_dir: Path = moj.MOJ_RAW_DIR,
                    out_of_scope_dir: Path = OUT_OF_SCOPE_DIR,
                    fetch: Callable[[str], bytes] = moj.fetch_document_json,
                    delay_seconds: float | None = None) -> dict[str, str]:
    """Đường 2, phần phân loại: tải JSON từng mã. Trả mã → link bản gốc của văn bản thuế trung ương được thêm.
    Lỗi liên tiếp MAX_CONSECUTIVE_FAILURES lần → dừng đường này ở lượt này (cổng có thể đang chặn)."""
    delay = config.FETCH_DELAY_SECONDS if delay_seconds is None else delay_seconds
    added: dict[str, str] = {}
    failures_in_a_row = 0
    for doc_id in ids:
        time.sleep(delay)
        try:
            body = fetch(doc_id)
            doc = json.loads(body)["data"]
        except Exception as e:
            report.fail(f"[phapluat → moj_gateway] {doc_id}", e, log)
            failures_in_a_row += 1
            if failures_in_a_row >= moj.MAX_CONSECUTIVE_FAILURES:
                report.fail("phapluat_sitemap", f"{failures_in_a_row} lỗi liên tiếp — dừng xem mã ở lượt này", log)
                break
            continue
        failures_in_a_row = 0
        if moj.is_central_tax_document(doc):
            moj.write_atomically(raw_dir / f"{doc_id}.json", body)
            added[doc_id] = PHAPLUAT_DOCUMENT_URL.format(doc_id)
            report.count("phapluat_them")
            log.info("[phapluat_sitemap] thêm %s — %s", doc.get("docNum"), (doc.get("title") or "")[:100])
        else:
            moj.write_atomically(out_of_scope_dir / f"{doc_id}.json", body)
            report.count("phapluat_ngoai_pham_vi")
    return added


def saved_document_ids(raw_dir: Path = moj.MOJ_RAW_DIR, out_of_scope_dir: Path = OUT_OF_SCOPE_DIR) -> set[str]:
    return {path.stem for folder in (raw_dir, out_of_scope_dir) for path in folder.glob("*.json")}


def posted_at(doc_id: str) -> datetime | None:
    """Thời điểm văn bản được tạo trên cổng, đọc từ mã UUID phiên bản 1. Mã số (văn bản cũ) → None."""
    try:
        value = uuid.UUID(doc_id)
    except ValueError:
        return None
    return UUID_EPOCH + timedelta(microseconds=value.time // 10) if value.version == 1 else None


def days_since_newest_document(doc_ids: Iterable[str], now: datetime) -> int | None:
    """Số ngày từ lúc văn bản mới nhất trong danh sách lên cổng. Không mã nào đọc được thời điểm → None."""
    times = [moment for doc_id in doc_ids if (moment := posted_at(doc_id))]
    return (now - max(times)).days if times else None


def _run_route(name: str, report: StageReport, route: Callable[[], object], empty: object) -> object:
    """Một đường hỏng (kể cả lỗi code) chỉ ghi vào báo cáo — đường kia và các công đoạn sau vẫn chạy."""
    if not is_source_alive(name):
        report.fail(name, "source_health báo nguồn chết — bỏ qua đường này ở lượt này", log)
        return empty
    try:
        return route()
    except (OSError, ET.ParseError, moj.SourceUnavailableError) as e:  # mạng, trang trả rác — một dòng là đủ
        report.fail(name, e, log)
        return empty
    except Exception as e:  # lỗi code: in đủ traceback để sửa
        log.exception("[%s] đường này hỏng", name)
        report.fail(name, e, log)
        return empty


def update_document_list(today: date | None = None) -> StageReport:
    """Gộp ứng viên của hai đường vào sitemap.tsv. Không xoá dòng cũ: văn bản rơi khỏi sitemap vẫn giữ link gốc."""
    today = today or date.today()
    report = StageReport("danh_sach_van_ban")
    vbpl_found, vbpl_listed = _run_route("vbpl_sitemap", report, lambda: read_vbpl_sitemap(report), ({}, set()))
    issued = _run_route("phapluat_sitemap", report, lambda: read_phapluat_sitemap(report, today), {})
    known = moj.read_source_urls()
    to_check, waiting = ids_to_check(issued, vbpl_listed | known.keys() | saved_document_ids(), today)
    report.count("phapluat_can_xem", waiting)
    added = _run_route("moj_gateway", report, lambda: check_documents(to_check, report), {}) if to_check else {}

    merged = {**known, **added, **vbpl_found}  # link vbpl.vn (có tên văn bản) thắng link phapluat.gov.vn
    report.count("ung_vien_moi", len(merged.keys() - known.keys()))
    report.count("tong_trong_danh_sach", len(merged))
    days = days_since_newest_document(merged, datetime.now(timezone.utc))
    if days is not None:
        report.count("ngay_tu_van_ban_moi_nhat", days)
    moj.MOJ_RAW_DIR.mkdir(parents=True, exist_ok=True)
    moj.write_atomically(moj.SOURCE_URLS_FILE, "".join(f"{i}\t{u}\n" for i, u in merged.items()).encode("utf-8"))
    log.info(report.summary())
    return report


def self_check() -> None:
    logging.getLogger(__name__).disabled = True
    index = """<sitemapindex xmlns="http://www.sitemaps.org/schemas/sitemap/0.9">
  <!-- Trang tĩnh -->
  <sitemap><loc>https://vbpl.vn/sitemap/0.xml</loc></sitemap>
  <!-- Trung ương -->
  <sitemap><loc>https://vbpl.vn/sitemap/1.xml</loc></sitemap>
  <sitemap><loc>https://vbpl.vn/sitemap/2.xml</loc></sitemap>
  <!-- Địa phương -->
  <sitemap><loc>https://vbpl.vn/sitemap/3.xml</loc></sitemap>
  <sitemap><loc>https://la.example/sitemap/9.xml</loc></sitemap>
</sitemapindex>"""
    sections = vbpl_sitemap_sections(index)
    assert sections["trung ương"] == ["https://vbpl.vn/sitemap/1.xml", "https://vbpl.vn/sitemap/2.xml"]
    assert sections["địa phương"] == ["https://vbpl.vn/sitemap/3.xml"], "không đi theo link sang tên miền khác"
    assert vbpl_sitemap_sections(unicodedata.normalize("NFD", index))["trung ương"], "chú thích viết chữ tổ hợp"
    no_comments = re.sub(r"<!--.*?-->", "", index)
    assert vbpl_sitemap_sections(no_comments) == {"": [f"https://vbpl.vn/sitemap/{n}.xml" for n in range(4)]}

    def url(slug: str, doc_id: str) -> str:
        return f"https://vbpl.vn/van-ban/chi-tiet/{slug}--{doc_id}"

    def urlset(*links: str, namespace: bool = True) -> bytes:
        xmlns = ' xmlns="http://www.sitemaps.org/schemas/sitemap/0.9"' if namespace else ""
        rows = "".join(f"<url><loc>{link}</loc><lastmod>2026-12-20</lastmod></url>" for link in links)
        return f"<urlset{xmlns}>{rows}</urlset>".encode()

    assert sitemap_entries(urlset("https://a/b", namespace=False)) == [("https://a/b", "2026-12-20")], "không namespace"
    pages = {
        VBPL_SITEMAP_INDEX_URL: index.encode(),
        "https://vbpl.vn/sitemap/0.xml": urlset("https://vbpl.vn/gioi-thieu"),
        "https://vbpl.vn/sitemap/1.xml": urlset(url("nghi-dinh-quy-dinh-ve-hoa-don", "11"), url("luat-dat-dai", "12")),
        "https://vbpl.vn/sitemap/2.xml": urlset(url("luat-thue-gia-tri-gia-tang", "13")),
        "https://vbpl.vn/sitemap/3.xml": urlset(url("quyet-dinh-bang-gia-tinh-thue-tai-nguyen", "31")),
    }
    report = StageReport("thử")
    found, listed = read_vbpl_sitemap(report, pages.__getitem__, delay_seconds=0)
    assert set(found) == {"11", "13"}, "chỉ lấy ứng viên ở mục Trung ương"
    assert listed == {"11", "12", "13", "31"}, "mã mục Địa phương vẫn tính là đã liệt kê (đường 2 khỏi xem lại)"
    assert report.counts["vbpl_nhan_ra_muc_trung_uong"] == 1 and report.counts["vbpl_ung_vien"] == 2

    pages[VBPL_SITEMAP_INDEX_URL] = no_comments.encode()
    del pages["https://vbpl.vn/sitemap/2.xml"]  # một file hỏng
    report = StageReport("thử")
    found, _ = read_vbpl_sitemap(report, lambda u: pages[u], delay_seconds=0)
    assert set(found) == {"11", "31"}, "mất chú thích → lấy ứng viên ở mọi file, không dừng"
    assert report.counts["vbpl_nhan_ra_muc_trung_uong"] == 0 and report.counts["file_sitemap_loi"] == 1

    today = date(2026, 12, 27)
    phapluat_index = b"""<sitemapindex><sitemap><loc>https://phapluat.gov.vn/sitemaps/news-1.xml</loc></sitemap>
<sitemap><loc>https://phapluat.gov.vn/sitemaps/legal-1.xml</loc></sitemap></sitemapindex>"""
    legal = b"""<urlset xmlns="http://www.sitemaps.org/schemas/sitemap/0.9">
<url><loc>https://phapluat.gov.vn/legal-documents/2c9d2f80-004c-11f2-b47b-45b722e67b7d</loc>
<lastmod>2026-12-23T00:00:00.000Z</lastmod></url>
<url><loc>https://phapluat.gov.vn/legal-documents/10042</loc><lastmod>1994-10-24T00:00:00.000Z</lastmod></url>
<url><loc>https://phapluat.gov.vn/legal-documents/..%2Fx</loc><lastmod>2026-12-23</lastmod></url>
</urlset>"""
    fetched = []
    report = StageReport("thử")
    issued = read_phapluat_sitemap(report, today, lambda u: fetched.append(u) or
                                   {PHAPLUAT_SITEMAP_INDEX_URL: phapluat_index}.get(u, legal), delay_seconds=0)
    assert issued == {"2c9d2f80-004c-11f2-b47b-45b722e67b7d": "2026-12-23", "10042": "1994-10-24"}, "mã lạ bị bỏ"
    assert "https://phapluat.gov.vn/sitemaps/news-1.xml" not in fetched, "không đọc file tin tức"
    assert report.counts["phapluat_ban_hanh_30_ngay"] == 1

    issued = {"a1": "2026-12-20", "a2": "2026-12-25", "a3": "2026-09-01", "a4": "2026-12-26", "a5": "2026-11-01"}
    assert ids_to_check(issued, {"a4"}, today) == (["a2", "a1", "a5"], 3), "đã thấy thì bỏ, quá 90 ngày thì bỏ"
    assert ids_to_check(issued, set(), today, limit=2) == (["a4", "a2"], 4), "mới nhất trước, có trần"

    def document(org_type: str, title: str) -> bytes:
        return json.dumps({"success": True, "data": {"title": title, "docNum": "x",
                                                     "organization": {"orgType": org_type}}}).encode()

    documents = {"t": document("0", "Nghị định quy định về hóa đơn"),
                 "l": document("1", "Quyết định ban hành bảng giá tính lệ phí trước bạ tỉnh A"),
                 "n": document("0", "Nghị định về quản lý biên giới")}
    with tempfile.TemporaryDirectory() as tmp:
        raw, out = Path(tmp) / "moj", Path(tmp) / "moj" / "out_of_scope"
        report = StageReport("thử")
        added = check_documents(["t", "l", "n"], report, raw, out, documents.__getitem__, delay_seconds=0)
        assert added == {"t": PHAPLUAT_DOCUMENT_URL.format("t")}, "chỉ thêm văn bản thuế trung ương"
        assert (raw / "t.json").exists() and (out / "l.json").exists() and (out / "n.json").exists()
        assert saved_document_ids(raw, out) == {"t", "l", "n"}, "đã xem (cả ngoài phạm vi) thì không tải lại"

        def broken(_: str) -> bytes:
            raise RuntimeError("cổng lỗi")

        report = StageReport("thử")
        check_documents([str(n) for n in range(moj.MAX_CONSECUTIVE_FAILURES + 5)], report, raw, out, broken,
                        delay_seconds=0)
        assert report.failure_count == moj.MAX_CONSECUTIVE_FAILURES + 1, "lỗi liên tiếp → dừng đường này"

    posted = posted_at("2c9d2f80-004c-11f2-b47b-45b722e67b7d")
    assert posted is not None and posted.date().isoformat().startswith("2026-12"), posted
    assert posted_at("10042") is None and posted_at(str(uuid.uuid4())) is None
    now = posted + timedelta(days=40)
    assert days_since_newest_document(["10042", "2c9d2f80-004c-11f2-b47b-45b722e67b7d"], now) == 40
    assert days_since_newest_document(["10042"], now) is None

    report = StageReport("thử")
    assert _run_route("?", report, lambda: 1 / 0, "rỗng") == "rỗng" and report.failure_count == 1, "lỗi code không lan"
    print("PASS")


def main() -> None:
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s: %(message)s")
    print(update_document_list().summary())


if __name__ == "__main__":
    self_check() if "--check" in sys.argv else main()
