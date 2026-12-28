"""Nạp văn bản thuế từ bản gốc trên đĩa vào database: documents → provisions → chunks → chunk_positions.

Chạy (sau download_moj_documents, cần .env; trong pipeline: công đoạn save_documents_to_database):
    python -m app.ingest.save_to_database

Chỉ nạp văn bản mới hoặc đã đổi: mỗi dòng documents ghi raw_sha256 (bản gốc) và parser_version
(bộ tách) — giống cả hai thì bỏ qua. Văn bản đổi thì xoá rồi nạp lại trong một transaction.
Một văn bản lỗi chỉ được ghi vào báo cáo, các văn bản khác vẫn nạp.
Văn bản không có Điều được cắt theo mục hoặc theo độ dài (split_articles) — cột level phân biệt.
JSON rỗng → chữ lấy từ file đính kèm (read_attachments): Word/RTF là 'native', PDF là 'ocr'.
Văn bản chưa có chữ (PDF scan, file chưa chuyển) vẫn có dòng trong documents với
text_origin='none' — biết là nó tồn tại, chỉ chưa tìm/trích được.
Cổng đăng một văn bản nhiều lần dưới ID khác nhau → gộp thành một dòng (find_reposted_copies;
docs/thanh-phan/du-lieu-luat.md, Mô hình văn bản).

Bài tự kiểm (không cần database): python -m app.ingest.save_to_database --check
"""

import hashlib
import json
import logging
import re
import sys
import uuid
from dataclasses import dataclass
from datetime import date
from pathlib import Path

import psycopg

from app import config
from app.db.setup_database import apply_migrations
from app.ingest import download_moj_documents as moj
from app.ingest import read_attachments
from app.ingest.check_document_quality import CheckResult, check_document
from app.ingest.link_consolidated_documents import normalize_number
from app.ingest.read_amendment_notes import save_amendments
from app.ingest.split_articles import PARSER_VERSION, Article, TextLine, html_to_text_lines, split_into_articles
from app.ingest.stage_report import StageReport

log = logging.getLogger(__name__)

# Bản trùng nào ghi hết hiệu lực thì tin bản đó: cổng thường chỉ cập nhật một bản (30 nhóm có bản đăng sau ghi
# "còn hiệu lực" trong khi bản trước ghi "hết hiệu lực từ 01/09/2003"). Mã khác (CHL, trống) xếp 0.
EXPIRY_RANK = {"HHL": 3, "TNHL": 2, "HHL1P": 1}


@dataclass
class PostedCopy:
    """Một lần cổng đăng văn bản — đủ để chọn bản lấy chữ và bản lấy hiệu lực."""
    path: Path
    id: str
    text_quality: int  # 3 HTML của cổng, 2 file Word, 1 PDF, 0 không có chữ
    status: dict | None
    eff_from: str | None
    eff_to: str | None

    @property
    def posting_order(self) -> tuple[int, int]:
        """ID số là văn bản cũ của cổng (số lớn đăng sau); UUID v1 mang thời điểm tạo — luôn sau ID số."""
        if self.id.isdigit():
            return (0, int(self.id))
        try:
            return (1, uuid.UUID(self.id).time)
        except ValueError:
            return (1, 0)


@dataclass
class RepostedDocument:
    text_copy: PostedCopy  # bản được nạp: chữ, số hiệu, link
    validity_copy: PostedCopy  # bản cho hiệu lực
    copies: list[PostedCopy]  # mọi bản, kể cả hai bản trên — băm cả nhóm


def same_document_key(doc: dict) -> tuple | None:
    """Số hiệu chuẩn hoá + ngày ban hành + loại + cơ quan. "Không số" hay thiếu ngày → None: không đủ để coi là một."""
    number = normalize_number(doc.get("docNum") or "")
    if not re.search(r"\d", number) or not doc.get("issueDate"):
        return None
    return number, doc["issueDate"][:10], (doc.get("docType") or {}).get("name"), doc.get("agencyName")


def text_quality(doc: dict) -> int:
    if moj.has_text_content(doc):
        return 3
    attachment = read_attachments.find_attachment(doc)
    return 0 if attachment is None else 2 if attachment.text_origin == "native" else 1


def choose_copies(copies: list[PostedCopy]) -> RepostedDocument:
    """Chữ tốt nhất (ngang nhau thì bản đăng sau); hiệu lực: bản ghi hết hiệu lực, có ngày hết hiệu lực, đăng sau."""
    text_copy = max(copies, key=lambda c: (c.text_quality, c.posting_order))
    validity_copy = max(copies, key=lambda c: (EXPIRY_RANK.get((c.status or {}).get("code"), 0),
                                               c.eff_to is not None, c.posting_order))
    return RepostedDocument(text_copy, validity_copy, copies)


def find_reposted_copies(paths: list[Path]) -> dict[str, RepostedDocument]:
    """ID của mọi bản trong một nhóm đăng trùng → cách gộp nhóm đó. Văn bản chỉ đăng một lần không có trong kết quả."""
    groups: dict[tuple, list[PostedCopy]] = {}
    for path in paths:
        try:
            doc = json.loads(path.read_bytes())["data"]
        except (OSError, ValueError, KeyError):
            continue  # vòng nạp chính sẽ ghi lỗi của file này
        if not moj.is_central_tax_document(doc) or (key := same_document_key(doc)) is None:
            continue
        groups.setdefault(key, []).append(PostedCopy(path, doc["id"], text_quality(doc), doc.get("effStatus"),
                                                     doc.get("effFrom"), doc.get("effTo")))
    plan = {}
    for copies in groups.values():
        if len(copies) > 1:
            merged = choose_copies(copies)
            plan.update({c.id: merged for c in copies})
    return plan


def with_validity_of(doc: dict, validity_copy: PostedCopy) -> dict:
    """Văn bản của bản lấy chữ, mang hiệu lực của bản lấy hiệu lực."""
    return {**doc, "effStatus": validity_copy.status, "effTo": validity_copy.eff_to,
            "effFrom": doc.get("effFrom") or validity_copy.eff_from}


def _to_date(value: str | None) -> date | None:
    return date.fromisoformat(value[:10]) if value else None


def _citation_numbers(articles: list[Article]) -> list[str]:
    """Số Điều dùng để trích dẫn, phân biệt Điều của văn bản kèm theo.

    Quyết định "ban hành kèm theo Quy chế" có Điều 1–3 của quyết định rồi Điều 1… của quy chế
    → hai "Điều 1" trong cùng văn bản. Khi số Điều lặp lại, coi như sang văn bản kèm theo.
    Điều của phần kèm theo lưu so = "QC1.5" (Điều 5 của văn bản kèm theo thứ nhất).
    """
    numbers, attached_part, seen = [], 0, set()
    for a in articles:
        if a.number in seen:
            attached_part, seen = attached_part + 1, set()
        seen.add(a.number)
        numbers.append(f"QC{attached_part}.{a.number}" if attached_part else a.number)
    return numbers


def read_document_text(doc: dict, attachment: read_attachments.Attachment | None
                       ) -> tuple[list[TextLine], list[Article], str]:
    """Chữ của văn bản: HTML của cổng; JSON rỗng thì file đính kèm. Trả về (các dòng, các Điều, text_origin).

    Chữ từ PDF, hoặc từ Word nhưng còn sót mã TCVN3, là 'ocr' — chỉ để tìm, không trích (quy tắc bất biến số 2).
    """
    if attachment is None:
        lines = html_to_text_lines(doc["documentContent"]["content"]) if moj.has_text_content(doc) else []
        origin = "native"
    else:
        lines = read_attachments.read_attachment_lines(attachment)
        garbled = attachment.text_origin == "native" and read_attachments.looks_garbled(lines)
        origin = "ocr" if attachment.text_origin == "ocr" or garbled else "native"
    articles = split_into_articles(lines, quotes_reliable=not (attachment and attachment.text_origin == "ocr"))
    return lines, articles, origin if articles else "none"


def save_document(conn: psycopg.Connection, doc: dict, source_url: str, raw_sha256: str,
                  articles: list[Article], text_origin: str, checks: list[CheckResult]) -> None:
    """Nạp một văn bản (xoá bản cũ nếu có) cùng kết quả kiểm chất lượng, trong một transaction."""
    doc_group = doc.get("docGroup") or ("CV" if doc.get("isAdministrativeDocument") else "UNKNOWN")

    with conn.transaction():
        conn.execute(
            "delete from documents where source = 'moj_gateway' and source_uuid = %s", (doc["id"],)
        )
        document_id = conn.execute(
            """
            insert into documents (source, source_uuid, source_url, so_hieu, loai, doc_group, co_quan,
                                   linh_vuc, ngay_ban_hanh, eff_from, eff_to, eff_status_code,
                                   is_consolidated, is_administrative, text_origin, raw_path,
                                   raw_sha256, parser_version, tieu_de)
            values ('moj_gateway', %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s)
            returning id
            """,
            (
                doc["id"], source_url, doc.get("docNum"), (doc.get("docType") or {}).get("name"), doc_group,
                doc.get("agencyName"), [f["name"] for f in doc.get("documentFields") or []] or None,
                _to_date(doc.get("issueDate")), _to_date(doc.get("effFrom")), _to_date(doc.get("effTo")),
                (doc.get("effStatus") or {}).get("code"), bool(doc.get("isConsolidatedDocument")),
                bool(doc.get("isAdministrativeDocument")), text_origin,
                # dấu "/" kể cả trên Windows: database chuyển qua máy Linux vẫn mở được (migration 014)
                (moj.MOJ_RAW_DIR / f"{doc['id']}.json").relative_to(config.PROJECT_ROOT).as_posix(),
                raw_sha256, PARSER_VERSION, (doc.get("title") or "").strip() or None,
            ),
        ).fetchone()[0]

        provision_rows = []  # một dòng cho mỗi Điều/khoản/điểm
        per_article = []  # (Điều, số trích dẫn, id provision của Điều, [(id provision, khoản/điểm)])
        ordinal = 0
        for article, citation_number in zip(articles, _citation_numbers(articles)):
            article_id = uuid.uuid4()
            ordinal += 1
            provision_rows.append((
                article_id, document_id, article.markup_id, article.level, citation_number, article.title,
                None, ordinal, article.text, article.found_by,
            ))
            part_ids = []
            for part in article.clauses_and_points:
                part_id = uuid.uuid4()
                part_ids.append(part_id)
                ordinal += 1
                parent_id = part_ids[part.parent_clause_index] if part.parent_clause_index is not None else article_id
                provision_rows.append((
                    part_id, document_id, part.markup_id, part.level, part.number, None,
                    parent_id, ordinal, article.text_of(part), part.found_by,
                ))
            per_article.append((article, citation_number, article_id, list(zip(part_ids, article.clauses_and_points))))

        with conn.cursor() as cur:
            cur.executemany(
                "insert into document_checks (document_id, check_name, passed, severity, detail) values (%s, %s, %s, %s, %s)",
                [(document_id, c.name, c.passed, c.severity, c.detail or None) for c in checks],
            )
            cur.executemany(
                """insert into provisions (id, document_id, provision_uuid, level, so, ten, parent_id,
                                           ordinal, text, parsed_by)
                   values (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s)""",
                provision_rows,
            )
            # chunk tham chiếu provision của Điều → chèn sau khi provisions đã có.
            for article, citation_number, article_id, parts in per_article:
                chunk_id = cur.execute(
                    "insert into chunks (document_id, dieu_provision_id, text) values (%s, %s, %s) returning id",
                    (document_id, article_id, article.text),
                ).fetchone()[0]
                position_rows = [(chunk_id, article_id, article.level, citation_number, 0, len(article.text))]
                position_rows += [(chunk_id, pid, p.level, p.number, p.start, p.end) for pid, p in parts]
                cur.executemany(
                    """insert into chunk_positions (chunk_id, provision_id, level, so, char_start, char_end)
                       values (%s, %s, %s, %s, %s, %s)""",
                    position_rows,
                )
        if doc_group == "VBHN" and text_origin == "native":
            save_amendments(conn, document_id, doc.get("docNum"), doc)


def save_documents_to_database() -> StageReport:
    """Nạp mọi văn bản thuế mới hoặc đã đổi. Mỗi văn bản một transaction riêng."""
    report = StageReport("database")
    apply_migrations()
    source_urls = moj.read_source_urls()
    # autocommit: mỗi conn.transaction() trong save_document là một transaction thật, commit ngay —
    # dừng giữa chừng thì các văn bản đã nạp vẫn còn.
    with psycopg.connect(config.DATABASE_CONNECTION, autocommit=True) as conn:
        loaded = dict(conn.execute(
            "select source_uuid, coalesce(raw_sha256, '') || '|' || coalesce(parser_version, '') "
            "from documents where source = 'moj_gateway'"
        ).fetchall())
        paths = sorted(moj.MOJ_RAW_DIR.glob("*.json"))
        reposted = find_reposted_copies(paths)
        for path in paths:
            try:
                body = path.read_bytes()
                doc = json.loads(body)["data"]
                if not moj.is_central_tax_document(doc):
                    continue
                merged = reposted.get(doc["id"])
                if merged and merged.text_copy.id != doc["id"]:
                    report.count("ban_dang_trung_da_gop")
                    continue
                # Băm cả file đính kèm: file mới tải hoặc mới chuyển .docx xong thì văn bản được nạp lại.
                attachment = None if moj.has_text_content(doc) else read_attachments.find_attachment(doc)
                fingerprint = body + (attachment.source.read_bytes() if attachment else b"")
                if merged:  # bản nào của nhóm trên cổng đổi (chữ hay hiệu lực) thì nạp lại
                    fingerprint += b"".join(c.path.read_bytes() for c in merged.copies if c.id != doc["id"])
                    doc = with_validity_of(doc, merged.validity_copy)
                raw_sha256 = hashlib.sha256(fingerprint).hexdigest()
                if loaded.get(doc["id"]) == f"{raw_sha256}|{PARSER_VERSION}":
                    report.count("khong_doi")
                    continue
                lines, articles, text_origin = read_document_text(doc, attachment)
                consolidated = doc.get("docGroup") == "VBHN"
                checks = check_document(lines, articles, _citation_numbers(articles), consolidated) if articles else []
                save_document(conn, doc, source_urls.get(doc["id"], ""), raw_sha256, articles, text_origin, checks)
                for check in checks:
                    report.count(f"truot_{check.name}", not check.passed)
                report.count("nap_lai" if doc["id"] in loaded else "nap_moi")
                report.count("so_dieu_da_nap", len(articles))
                report.count("van_ban_chua_tach_duoc", not articles)
                if attachment and articles:
                    report.count("chu_tu_file_word" if text_origin == "native" else "chu_tu_file_chi_de_tim")
            except Exception as e:  # một văn bản lỗi không được chặn các văn bản khác
                report.fail(path.name, e, log)
            done = sum(report.counts[k] for k in ("khong_doi", "nap_lai", "nap_moi")) + report.failure_count
            if done and done % 500 == 0:
                log.info("%d văn bản — %s", done, report.summary())
        merged_away = [i for i, m in reposted.items() if m.text_copy.id != i and i in loaded]
        if merged_away:  # bản đã gộp mà còn dòng cũ (nạp trước khi có bước gộp) → xoá; đoạn, khoản xoá theo
            conn.execute("delete from documents where source = 'moj_gateway' and source_uuid = any(%s)", (merged_away,))
            report.count("xoa_dong_ban_trung", len(merged_away))
    log.info(report.summary())
    return report


def self_check() -> None:
    def copy(id_, quality, code=None, eff_to=None):
        return PostedCopy(Path(f"{id_}.json"), id_, quality, {"code": code} if code else None, None, eff_to)

    old, new = copy("10052", 3, "HHL", "2003-09-01"), copy("107811", 0, "CHL")
    merged = choose_copies([new, old])
    assert merged.text_copy is old, "bản đăng sau không có chữ → lấy chữ của bản trước"
    assert merged.validity_copy is old, "bản ghi hết hiệu lực kèm ngày thắng bản ghi còn hiệu lực"
    a, b = copy("110934", 3, "CHL"), copy("f4609710-b181-11f1-b5b6-278a44e1dbf1", 3, "HHL")
    merged = choose_copies([a, b])
    assert merged.text_copy is b and merged.validity_copy is b, "chữ ngang nhau → bản đăng sau (UUID sau ID số)"
    assert copy("8420", 0).posting_order < copy("107344", 0).posting_order
    doc = with_validity_of({"id": "x", "effStatus": {"code": "CHL"}, "effFrom": "1994-01-01", "effTo": None},
                           copy("y", 0, "HHL", "2003-09-01"))
    assert doc["effStatus"] == {"code": "HHL"} and doc["effTo"] == "2003-09-01" and doc["effFrom"] == "1994-01-01"
    base = {"issueDate": "1994-11-21T00:00:00", "docType": {"name": "Thông tư"}, "agencyName": "Bộ Tài chính"}
    assert same_document_key({**base, "docNum": "99/TC-TCT"}) == same_document_key({**base, "docNum": "99-TC/TCT"})
    assert same_document_key({**base, "docNum": "Không số"}) is None, "không có số → không gộp"
    other_agency = same_document_key({**base, "docNum": "99/TC-TCT", "agencyName": "Bộ Thương mại"})
    assert other_agency != same_document_key({**base, "docNum": "99/TC-TCT"}), "khác cơ quan → khác văn bản"
    print("PASS")


def main() -> None:
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s: %(message)s")
    print(save_documents_to_database().summary())


if __name__ == "__main__":
    self_check() if "--check" in sys.argv else main()
