"""Chạy pipeline cập nhật dữ liệu một lần, ghi kết quả, báo cho tài khoản quản trị khi lỗi (docs/pipeline-du-lieu.md,
Báo khi cập nhật lỗi).

Trên máy chủ, cron chạy lệnh này lúc không ai trông (docker compose --profile pipeline run --rm pipeline) → lỗi chỉ nằm
trong log trên máy chủ, không ai biết. Lệnh này:
  1. chạy job cap_nhat_du_lieu (app/pipeline/definitions.py) trong tiến trình, lịch sử ghi vào DAGSTER_HOME như cách
     chạy bằng dagster;
  2. ghi kết quả vào data/pipeline_status.json — trang Hiệu năng đọc file này;
  3. có công đoạn hỏng, hoặc bài kiểm mức lỗi (ERROR — loại chặn công đoạn sau lẫn loại không chặn) không qua → gửi
     email cho mọi tài khoản is_admin. Bài kiểm mức cảnh báo (WARN, ví dụ còn văn bản cách ly) chỉ ghi vào file.
Không gửi nội dung văn bản hay bí mật — chỉ tên công đoạn, tên bài kiểm, mã lần chạy.

Chạy:  python -m app.pipeline.run_weekly_update        (bash scripts/run_pipeline.sh cũng gọi lệnh này)
Bài tự kiểm: python -m app.pipeline.run_weekly_update --check
"""

import json
import logging
import sys
from datetime import datetime

import dagster as dg

from app import config
from app.web.email_admins import email_admins

log = logging.getLogger(__name__)


def summarize_run(success: bool, run_id: str, failed_steps: list[str], checks: list[tuple[str, bool, str]]) -> dict:
    """Kết quả một lần chạy. checks: (tên 'asset:bài_kiểm', đạt, mức 'ERROR' | 'WARN')."""
    errors = sorted(name for name, passed, severity in checks if not passed and severity == "ERROR")
    warnings = sorted(name for name, passed, severity in checks if not passed and severity != "ERROR")
    return {"luc": datetime.now().isoformat(timespec="seconds"), "run_id": run_id,
            "dat": success and not failed_steps and not errors,
            "cong_doan_loi": sorted(failed_steps), "bai_kiem_loi_khong_dat": errors,
            "bai_kiem_canh_bao": warnings}


def alert_text(status: dict) -> tuple[str, str]:
    """(tiêu đề, nội dung) email báo quản trị."""
    lines = [f"Lần cập nhật dữ liệu lúc {status['luc']} không đạt (mã lần chạy {status['run_id']})."]
    if status["cong_doan_loi"]:
        lines += ["", "Công đoạn hỏng:"] + [f"- {name}" for name in status["cong_doan_loi"]]
    if status["bai_kiem_loi_khong_dat"]:
        lines += ["", "Bài kiểm mức lỗi không qua:"] + [f"- {name}" for name in status["bai_kiem_loi_khong_dat"]]
    lines += ["", "Xem log: logs/pipeline-<ngày>.log trên máy chủ, hoặc giao diện Dagster (Runs → mã lần chạy).",
              "Câu trả lời của bot vẫn chạy bằng dữ liệu của lần cập nhật đạt gần nhất."]
    return f"Cập nhật dữ liệu lỗi — {status['luc'][:10]}", "\n".join(lines)


def write_status(status: dict) -> None:
    """Ghi nguyên tử: .tmp rồi đổi tên (docs/code-standards.md) — trang Hiệu năng không đọc phải file dở."""
    path = config.PIPELINE_STATUS_FILE
    path.parent.mkdir(parents=True, exist_ok=True)
    temporary = path.with_suffix(".tmp")
    temporary.write_text(json.dumps(status, ensure_ascii=False, indent=1), encoding="utf-8")
    temporary.replace(path)


def run_update() -> dict:
    from app.pipeline.definitions import defs  # nạp Dagster definitions chỉ khi chạy thật (bài tự kiểm không cần)

    result = defs.get_job_def("cap_nhat_du_lieu").execute_in_process(instance=dg.DagsterInstance.get(),
                                                                       raise_on_error=False)
    checks = [(f"{evaluation.asset_key.to_user_string()}:{evaluation.check_name}", evaluation.passed,
               evaluation.severity.value) for evaluation in result.get_asset_check_evaluations()]
    status = summarize_run(result.success, result.run_id, list(result.get_failed_step_keys()), checks)
    write_status(status)
    log.info("Cập nhật dữ liệu: %s", "đạt" if status["dat"] else "KHÔNG ĐẠT")
    if not status["dat"]:
        email_admins(*alert_text(status))  # không gửi được thì email_admins đã ghi log; file trạng thái vẫn có
    return status


def self_check() -> None:
    checks = [("moj_documents:ty_le_loi", True, "ERROR"), ("database_documents:van_ban_cach_ly", False, "WARN")]
    status = summarize_run(True, "abc", [], checks)
    assert status["dat"] and status["bai_kiem_canh_bao"] == ["database_documents:van_ban_cach_ly"], "cảnh báo không làm hỏng"
    status = summarize_run(True, "abc", [], [("moj_document_list:vbpl_sitemap", False, "ERROR")])
    assert not status["dat"], "bài kiểm mức lỗi không chặn vẫn làm lượt chạy không đạt → có email"
    status = summarize_run(False, "abc", ["moj_documents"], [("moj_document_list:vbpl_sitemap", False, "ERROR")])
    assert not status["dat"] and status["cong_doan_loi"] == ["moj_documents"]
    assert status["bai_kiem_loi_khong_dat"] == ["moj_document_list:vbpl_sitemap"]
    subject, body = alert_text(status)
    assert "moj_documents" in body and "vbpl_sitemap" in body and "abc" in body
    assert subject.startswith("Cập nhật dữ liệu lỗi")
    print("PASS")


def main() -> None:
    if "--check" in sys.argv:
        self_check()
        return
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s: %(message)s")
    status = run_update()
    print(json.dumps(status, ensure_ascii=False, indent=1))
    sys.exit(0 if status["dat"] else 1)  # cron / docker thấy mã lỗi


if __name__ == "__main__":
    main()
