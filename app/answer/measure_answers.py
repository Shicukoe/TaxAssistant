"""Đo cả luồng trả lời trên bộ câu hỏi của measure_search (docs/danh-gia.md, mục 5 — Bài đo cả luồng).

Mỗi câu chạy đủ các tầng như trên web (model thật, guardrail thật) nhưng không ghi database: gọi
answer_question.answer_question, không qua bước lưu; câu hỏi nối tiếp nhận lượt trước từ khung của câu ngay trước.
Chỉ số:
  - câu có ít nhất một trích dẫn đạt (guardrail a, b);
  - câu dẫn đúng văn bản cần có (Điều đúng trong bộ đo);
  - trích dẫn bị bỏ;
  - link căn cứ trỏ đúng chỗ: link của mỗi trích dẫn đạt (present_answer.citation_view) phải mở đúng văn bản chứa
    đoạn trích, và chỗ nó trỏ tới (khoản / điểm) phải có trên trang văn bản (read_library.load_document);
  - thời gian từng câu (trung bình, chậm nhất), câu lỗi;
  - tốc độ: token vào / ra của lần gọi viết câu trả lời, giây tới khi kết luận bắt đầu hiện (chữ đầu tiên của tra_loi
    chạy ra giao diện). Trên CPU, thời gian ≈ token vào / tốc độ đọc + token ra / tốc độ sinh (docs/danh-gia.md);
  - văn phong: số từ của câu trả lời, số câu mở đầu bằng "Theo" / "Căn cứ", số câu mà đoạn đầu còn chép dòng nguồn /
    chỗ dẫn sau mọi guardrail (COPIED_SOURCE_LEFT).

  - phiên bản prompt (call_model.prompt_version) của từng lời gọi — biết số đo ứng với prompt nào.

Chạy (cần model viết, server embedding, Postgres):
    python -m app.answer.measure_answers                          in từng câu và bảng tổng
    python -m app.answer.measure_answers --out ket_qua.json       ghi thêm chi tiết từng câu (để so giữa hai lần đo)
    python -m app.answer.measure_answers --luu-goi <thư mục>      ghi khung + gói ngữ cảnh + bản nháp của từng câu —
                                                                  đầu vào cố định cho measure_writing (đo riêng tầng
                                                                  viết và tầng kiểm, không tìm lại)
    python -m app.answer.measure_answers bo_cau.json              bộ câu khác, cùng dạng {"cau_hoi": [{"hoi", "dung"?,
                                                                  "noi_tiep"?}]} — noi_tiep: hỏi tiếp câu ngay trước
Nơi gọi model theo LLM_PROVIDERS (config.provider_order); đo một model ngoài thì đặt riêng nơi đó, vd.
LLM_PROVIDERS=cloudflare, để lỗi không bị nơi dự phòng che. File kết quả để ngoài repo, hoặc xoá sau khi so.

Bài tự kiểm: python -m app.answer.measure_answers --check
"""

import argparse
import asyncio
import json
import re
import sys
import time
from collections import Counter
from dataclasses import asdict
from datetime import date, datetime
from decimal import Decimal
from pathlib import Path

import psycopg

from app import config
from app.answer.answer_question import AnsweredQuestion, answer_question
from app.answer.call_model import prompt_version, providers
from app.answer.check_answer import CheckedAnswer
from app.answer.frame_question import QuestionFrame
from app.answer.pack_context import ContextPackage
from app.answer.write_answer import Draft
from app.answer.present_answer import citation_view, is_dropped
from app.web import read_library

DEFAULT_FILE = Path(__file__).with_name("search_eval_questions.json")
OPENS_WITH_SOURCE = re.compile(r"\s*(Theo|Căn cứ)\b")  # quy tắc văn phong: không mở đầu bằng tên văn bản
# Đoạn đầu câu trả lời (sau mọi guardrail) còn dấu vết chép dòng nguồn / chỗ dẫn — đo, độc lập với cách b6 sửa
COPIED_SOURCE_LEFT = re.compile(r"—|Văn bản hợp nhất|^(?:Nghị định|Thông tư|Luật|Quyết định)\b|dẫn chiếu từ đoạn"
                                r"|^\s*\[\d|^\s*Gồm \[|Điều \d+\.\s|chỉ đưa các khối|ĐÃ HẾT HIỆU LỰC", re.MULTILINE)
CHUNK_DOCUMENTS_SQL = "select id, document_id::text from chunks where id = any(%s)"


def citation_link_problems(citations: list[dict], chunk_documents: dict[int, str],
                           page_anchors: dict[str, set[str]]) -> list[str]:
    """Trích dẫn đạt mà link không mở đúng văn bản chứa đoạn trích, hoặc trỏ tới chỗ không có trên trang văn bản."""
    problems = []
    for citation in citations:
        if citation.get("trang_thai") != "dat":
            continue
        link = citation_view(citation)["link"] or ""
        page, _, anchor = link.removeprefix("/van-ban/").partition("#")
        document_id = page.partition("?")[0]
        where = f"{citation.get('so_hieu')} {citation.get('vi_tri')}: {link or 'không có link'}"
        if document_id != chunk_documents.get(citation.get("chunk_id")):
            problems.append(f"{where} — không phải văn bản chứa đoạn trích")
        elif anchor not in page_anchors.get(document_id, set()):
            problems.append(f"{where} — trang văn bản không có chỗ này")
    return problems


async def anchors_of_pages(document_ids: set[str]) -> dict[str, set[str]]:
    """Mọi địa chỉ (Điều, khoản, điểm) có trên trang văn bản, dựng bằng đúng hàm của trang Tra cứu."""
    anchors = {}
    for document_id in document_ids:
        document = await read_library.load_document(document_id) or {"phan": []}
        anchors[document_id] = {part["neo"] for part in document["phan"]} | {
            line["neo"] for part in document["phan"] for line in part["dong"] if line["neo"]}
    return anchors


def result_fields(checked: CheckedAnswer, draft: Draft | None, package: ContextPackage | None,
                  model_calls: list[dict]) -> dict:
    """Các ô bộ đo đọc từ kết quả các tầng (cả luồng: result_of; chỉ tầng viết + kiểm: measure_writing)."""
    return {"citations": checked.citations, "write_calls": draft.model_calls if draft else [],
            "guardrail_checks": checked.guardrail_checks, "draft": checked.draft, "has_cause": checked.has_cause,
            "intent": package.intent if package else None, "unverified_numbers": checked.unverified_numbers,
            "prompt_versions": {call["step"]: prompt_version(call["request"]) for call in model_calls
                                if call.get("request")}}


def result_of(answered: AnsweredQuestion | None) -> dict:
    """Các ô bộ đo đọc từ kết quả của luồng; câu lỗi → rỗng."""
    if answered is None:
        return {}
    return result_fields(answered.checked, answered.draft, answered.package, answered.model_calls())


# --- Lưu / đọc đầu vào cố định của tầng viết ---

def to_json(value: object) -> str:
    """JSON giữ được ngày (Điều mang ngày hiệu lực, ngày ban hành) để đọc lại đúng kiểu."""
    def default(item: object) -> object:
        if isinstance(item, datetime):
            return {"__datetime__": item.isoformat()}
        if isinstance(item, date):
            return {"__date__": item.isoformat()}
        if isinstance(item, Decimal):
            return float(item)
        raise TypeError(f"không ghi được {type(item).__name__}")
    return json.dumps(value, ensure_ascii=False, default=default)


def from_json(text: str) -> object:
    def restore(item: dict) -> object:
        if item.keys() == {"__date__"}:
            return date.fromisoformat(item["__date__"])
        if item.keys() == {"__datetime__"}:
            return datetime.fromisoformat(item["__datetime__"])
        return item
    return json.loads(text, object_hook=restore)


def save_turn(folder: Path, index: int, item: dict, answered: AnsweredQuestion | None) -> None:
    """Một câu của bộ đo: câu hỏi, khung, gói ngữ cảnh, bản nháp — measure_writing đọc lại."""
    saved = {"item": item, "frame": answered.frame.saved() if answered else None,
             "package": asdict(answered.package) if answered and answered.package else None,
             "draft": answered.draft.content if answered and answered.draft else None}
    (folder / f"{index:02d}.json").write_text(to_json(saved), encoding="utf-8")


def load_turn(path: Path) -> dict:
    """Đọc lại một câu đã lưu: item, frame (QuestionFrame), package (ContextPackage | None), draft (dict | None)."""
    saved = from_json(path.read_text(encoding="utf-8"))
    return {"item": saved["item"], "frame": QuestionFrame(**saved["frame"]) if saved["frame"] else None,
            "package": ContextPackage(**saved["package"]) if saved["package"] else None, "draft": saved["draft"]}


def question_row(item: dict, state: dict, seconds: float, error: str | None, link_problems: list[str],
                 first_text_seconds: float | None = None) -> dict:
    """Kết quả một câu (state: result_of) — đủ để so giữa hai lần đo (kết luận, từng trích dẫn)."""
    citations = state.get("citations") or []
    verified = [c for c in citations if c.get("trang_thai") == "dat"]
    expected = {reference.split("|")[0] for reference in item.get("dung", [])}
    write = next(iter(state.get("write_calls") or []), {})
    checks = {c["ten"]: c["dat"] for c in state.get("guardrail_checks") or []}
    conclusion = (state.get("draft") or {}).get("ket_luan") or ""
    return {
        "hoi": item["hoi"], "nguon": item.get("nguon"), "dap_an": item.get("dap_an"), "loi": error,
        "giay": round(seconds, 1), "giay_viet": round(write.get("duration_ms", 0) / 1000, 1),
        "giay_thay_ket_luan": round(first_text_seconds, 1) if first_text_seconds is not None else None,
        "token_vao": write.get("input_tokens"), "token_ra": write.get("output_tokens"),
        # model đã viết; du_phong: lý do không dùng được nơi gọi đầu (call_model.fallback_note)
        "model": write.get("model"), "du_phong": write.get("fallback_reason"),
        "so_tu": len(conclusion.split()), "mo_dau_theo": bool(OPENS_WITH_SOURCE.match(conclusion)),
        "cau_dau_chep_nguon": bool(COPIED_SOURCE_LEFT.search(conclusion.split("\n\n")[0])),
        "trich_dan_dat": len(verified), "trich_dan_bo": sum(is_dropped(c) for c in citations),
        "dan_dung_van_ban": bool(expected & {c.get("so_hieu") for c in verified}),
        "co_can_cu": state.get("has_cause"), "link_sai": link_problems,
        "y_dinh": state.get("intent"), "phien_ban_prompt": state.get("prompt_versions") or {},
        "cau_dau_thang": checks.get("b3_cau_dau_thang"),
        "dan_khoi_khop_khoang": checks.get("b4_dan_khoi_khop_khoang"),
        # tên phép kiểm không đạt — đếm theo tầng ở summarize
        "guardrail_khong_dat": [f"{c['tang']}:{c['ten']}" for c in state.get("guardrail_checks") or [] if not c["dat"]],
        "con_so_chua_can_cu": state.get("unverified_numbers"),
        "ket_luan": conclusion or None,
        "trich_dan": [{key: c.get(key) for key in ("ma", "doan", "trang_thai", "so_hieu", "vi_tri", "y", "trich_dan")}
                      for c in citations],
    }


def average(values: list) -> float | None:
    values = [value for value in values if value is not None]
    return round(sum(values) / len(values), 1) if values else None


def summarize(rows: list[dict]) -> dict:
    seconds = [row["giay"] for row in rows if not row["loi"]]
    written = [row for row in rows if not row["loi"] and row.get("token_ra")]  # câu có gọi model viết
    return {
        "so_cau": len(rows),
        "co_trich_dan_dat": sum(row["trich_dan_dat"] > 0 for row in rows),
        "dan_dung_van_ban": sum(row["dan_dung_van_ban"] for row in rows),
        "trich_dan_bo": sum(row["trich_dan_bo"] for row in rows),
        "link_sai": sum(len(row["link_sai"]) for row in rows),
        # câu đầu trả lời thẳng / số câu có căn cứ (guardrail b3); dẫn khối khớp khoảng / số câu có dữ kiện khoảng (b4)
        "cau_dau_thang": f"{sum(row.get('cau_dau_thang') is True for row in rows)}/"
                         f"{sum(row.get('cau_dau_thang') is not None for row in rows)}",
        "dan_khoi_khop_khoang": f"{sum(row.get('dan_khoi_khop_khoang') is True for row in rows)}/"
                                f"{sum(row.get('dan_khoi_khop_khoang') is not None for row in rows)}",
        # số câu không đạt từng phép kiểm, "tầng:tên" — chỉ ra lỗi nằm ở tầng nào, bước nào
        "guardrail_khong_dat": dict(sorted(Counter(name for row in rows for name in row.get("guardrail_khong_dat", []))
                                           .items())),
        "cau_loi": sum(bool(row["loi"]) for row in rows),
        "model": dict(Counter(row.get("model") for row in written)),
        "du_phong": sum(bool(row.get("du_phong")) for row in rows),
        "giay_trung_binh": round(sum(seconds) / len(seconds), 1) if seconds else None,
        "giay_cham_nhat": max(seconds, default=None),
        "giay_thay_ket_luan": average([row.get("giay_thay_ket_luan") for row in written]),
        "token_vao": average([row["token_vao"] for row in written]),
        "token_ra": average([row["token_ra"] for row in written]),
        "so_tu": average([row.get("so_tu") for row in written]),
        "mo_dau_theo": sum(bool(row.get("mo_dau_theo")) for row in rows),
        "cau_dau_chep_nguon": sum(bool(row.get("cau_dau_chep_nguon")) for row in rows),
        # "bước:băm" → số câu: hai lần đo so được khi biết mỗi lần chạy prompt nào
        "phien_ban_prompt": dict(sorted(Counter(f"{step}:{version}" for row in rows
                                                for step, version in (row.get("phien_ban_prompt") or {}).items())
                                        .items())),
    }


async def chunk_documents_of(states: list[dict]) -> dict[int, str]:
    chunk_ids = list({c["chunk_id"] for state in states for c in state.get("citations") or [] if c.get("chunk_id")})
    if not chunk_ids:
        return {}
    async with await psycopg.AsyncConnection.connect(config.DATABASE_CONNECTION) as conn:
        return dict(await (await conn.execute(CHUNK_DOCUMENTS_SQL, (chunk_ids,))).fetchall())


async def checked_row(item: dict, state: dict, seconds: float, error: str | None,
                      first_text_seconds: float | None = None) -> dict:
    """question_row kèm kiểm link căn cứ (đọc database) — dùng chung cho đo cả luồng và đo tầng viết."""
    citations = state.get("citations") or []
    chunk_documents = await chunk_documents_of([state])
    anchors = await anchors_of_pages({c["document_id"] for c in citations if c.get("trang_thai") == "dat"})
    return question_row(item, state, seconds, error, citation_link_problems(citations, chunk_documents, anchors),
                        first_text_seconds)


PRINTED_FIELDS = ("hoi", "giay", "giay_thay_ket_luan", "token_vao", "token_ra", "trich_dan_dat", "trich_dan_bo",
                  "dan_dung_van_ban", "y_dinh", "cau_dau_thang", "link_sai", "model", "du_phong", "loi")


async def measure(path: Path, out: Path | None, save_folder: Path | None = None) -> dict:
    questions = json.loads(path.read_text(encoding="utf-8"))["cau_hoi"]
    rows, answered = [], None
    for item in questions:
        # "noi_tiep": câu hỏi nối tiếp câu ngay trước — lượt trước là khung của câu đó (như questions.khung trên web)
        previous = answered.frame.next_turn() if item.get("noi_tiep") and answered else None
        started, answered, first_text = time.perf_counter(), None, None

        def on_text(text: str, started: float = started) -> None:  # bản đang viết — đo lúc kết luận bắt đầu hiện
            nonlocal first_text
            if first_text is None and text:
                first_text = time.perf_counter() - started

        try:
            answered = await answer_question(item["hoi"], previous, on_text=on_text)
            error = None
        except Exception as exc:  # một câu lỗi không dừng cả bộ đo
            error = f"{type(exc).__name__}: {exc}"
        seconds = time.perf_counter() - started
        state = result_of(answered)
        if save_folder:
            save_turn(save_folder, len(rows), item, answered)
        row = await checked_row(item, state, seconds, error, first_text)
        rows.append(row)
        print(json.dumps({key: row[key] for key in PRINTED_FIELDS}, ensure_ascii=False), flush=True)
        if out:
            out.write_text(json.dumps(rows, ensure_ascii=False, indent=1), encoding="utf-8")
    return summarize(rows)


def self_check() -> None:
    citation = {"trang_thai": "dat", "so_hieu": "125/2020/NĐ-CP", "vi_tri": "khoản 3 Điều 13", "document_id": "abc",
                "chunk_id": 7}
    page = {"abc": {"dieu-13", "khoan-3-dieu-13"}}
    assert citation_link_problems([citation], {7: "abc"}, page) == []
    assert len(citation_link_problems([citation], {7: "khac"}, page)) == 1, "đoạn trích thuộc văn bản khác"
    assert len(citation_link_problems([citation], {7: "abc"}, {"abc": {"dieu-13"}})) == 1, "trang không có khoản này"
    assert citation_link_problems([{**citation, "trang_thai": "bo_khong_khop"}], {}, {}) == [], "chỉ kiểm trích dẫn đạt"
    item = {"hoi": "Chậm 75 ngày phạt bao nhiêu?", "dung": ["125/2020/NĐ-CP|13"]}
    state = {"citations": [citation, {"trang_thai": "bo_khong_khop"}], "has_cause": True, "draft": {"ket_luan": "x"}}
    row = question_row(item, state, 30.04, None, [])
    assert row["trich_dan_dat"] == 1 and row["trich_dan_bo"] == 1 and row["dan_dung_van_ban"] and row["giay"] == 30.0
    failed = question_row(item, {}, 5, "ConnectError: x", [])
    total = summarize([row, failed])
    assert total == {"so_cau": 2, "co_trich_dan_dat": 1, "dan_dung_van_ban": 1, "trich_dan_bo": 1, "link_sai": 0,
                     "cau_dau_thang": "0/0", "dan_khoi_khop_khoang": "0/0", "guardrail_khong_dat": {},
                     "cau_loi": 1, "model": {}, "du_phong": 0, "giay_trung_binh": 30.0, "giay_cham_nhat": 30.0, "giay_thay_ket_luan": None,
                     "token_vao": None, "token_ra": None, "so_tu": None, "mo_dau_theo": 0,
                     "cau_dau_chep_nguon": 0, "phien_ban_prompt": {}}, total
    written = question_row(item, {**state, "write_calls": [{"input_tokens": 3000, "output_tokens": 200, "model": "m",
                                                             "fallback_reason": "Cloudflare: hết lượt"}],
                                  "draft": {"ket_luan": "Theo Điều 13, phạt 8 triệu."}}, 40, None, [], 12.34)
    assert written["giay_thay_ket_luan"] == 12.3 and written["so_tu"] == 6 and written["mo_dau_theo"]
    assert summarize([written])["token_ra"] == 200
    assert summarize([written])["model"] == {"m": 1} and summarize([written])["du_phong"] == 1, "đếm câu dùng dự phòng"
    versioned = question_row(item, {**state, "prompt_versions": {"write_answer": "ab12cd34"}}, 1, None, [])
    assert summarize([versioned, versioned])["phien_ban_prompt"] == {"write_answer:ab12cd34": 2}
    value = {"ngay": date(2026, 1, 1), "luc": datetime(2026, 1, 1, 7, 30), "diem": Decimal("0.5"), "ma": {"1": [1, 0, 9]}}
    assert from_json(to_json(value)) == {**value, "diem": 0.5}, "ngày đọc lại đúng kiểu"
    print("PASS")


def main() -> None:
    parser = argparse.ArgumentParser(description="Đo cả luồng trả lời trên bộ câu hỏi")
    parser.add_argument("file", nargs="?", type=Path, default=DEFAULT_FILE)
    parser.add_argument("--out", type=Path, help="ghi chi tiết từng câu ra file JSON")
    parser.add_argument("--luu-goi", type=Path, help="thư mục ghi khung + gói ngữ cảnh + bản nháp của từng câu")
    parser.add_argument("--check", action="store_true", help="chạy bài tự kiểm")
    args = parser.parse_args()
    if args.luu_goi:
        args.luu_goi.mkdir(parents=True, exist_ok=True)
    if args.check:
        self_check()
        return
    loop_factory = asyncio.SelectorEventLoop if sys.platform == "win32" else None  # psycopg async (code-standards.md)
    total = asyncio.run(measure(args.file, args.out, args.luu_goi), loop_factory=loop_factory)
    print("\nthứ tự gọi: " + " → ".join(f"{provider.name} ({provider.model}, thông số "
                                       f"{config.sampling_of(provider.model)})" for provider in providers()))
    print(json.dumps(total, ensure_ascii=False))


if __name__ == "__main__":
    main()
