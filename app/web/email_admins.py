"""Email cho mọi tài khoản quản trị (docs/thanh-phan/ung-dung-web.md, Vai trò): người đăng ký mới chờ duyệt, pipeline
lỗi (app/pipeline/run_weekly_update.py), tự cập nhật máy chủ lỗi (scripts/deploy_new_commits.sh gọi lệnh bên dưới).

Quản trị = is_admin, chưa khoá, đã duyệt. Không có quản trị nào hoặc chưa cấu hình SMTP → không gửi, chỉ ghi log cảnh báo:
việc gọi (đăng ký, pipeline, tự cập nhật) vẫn chạy tiếp, lỗi gửi email không làm hỏng việc chính.

Chạy:  echo "nội dung" | python -m app.web.email_admins "tiêu đề"
Bài tự kiểm: python -m app.web.email_admins --check
"""

import logging
import sys
from email.message import EmailMessage

import psycopg

from app import config
from app.web.send_email_codes import send_email

log = logging.getLogger(__name__)

ADMIN_EMAILS_SQL = "select email from users where is_admin and disabled_at is null and approved_at is not null"
SUBJECT_PREFIX = "[TaxAssistant] "


def admin_emails() -> list[str]:
    with psycopg.connect(config.DATABASE_CONNECTION) as conn:
        return [row[0] for row in conn.execute(ADMIN_EMAILS_SQL).fetchall()]


def admin_message(subject: str, text: str, recipients: list[str]) -> EmailMessage:
    message = EmailMessage()
    message["From"] = config.SMTP_USER
    message["To"] = ", ".join(recipients)
    message["Subject"] = subject if subject.startswith(SUBJECT_PREFIX) else SUBJECT_PREFIX + subject
    message.set_content(text)
    return message


def email_admins(subject: str, text: str) -> bool:
    """Gửi (đồng bộ) cho mọi quản trị. False nếu không gửi — lý do đã ghi log."""
    try:
        recipients = admin_emails()
    except psycopg.Error as error:  # database hỏng có thể chính là lỗi cần báo — không có ai để gửi, chỉ log được
        log.error("Không đọc được email quản trị: %s", type(error).__name__)
        return False
    if not recipients:
        log.warning("Không có tài khoản quản trị nào để báo: %s", subject)
        return False
    if not config.SMTP_USER:
        log.warning("Chưa cấu hình SMTP_USER — không gửi được: %s", subject)
        return False
    return send_email(admin_message(subject, text, recipients))


def self_check() -> None:
    message = admin_message("Tự cập nhật hỏng", "dòng 1\ndòng 2", ["a@example.com", "b@example.com"])
    assert message["Subject"] == "[TaxAssistant] Tự cập nhật hỏng"
    assert message["To"] == "a@example.com, b@example.com" and "dòng 2" in message.get_content()
    assert admin_message("[TaxAssistant] Có sẵn", "x", ["a@example.com"])["Subject"] == "[TaxAssistant] Có sẵn"
    assert "is_admin" in ADMIN_EMAILS_SQL and "disabled_at is null" in ADMIN_EMAILS_SQL
    print("PASS")


def main() -> None:
    sys.stdout.reconfigure(encoding="utf-8")
    if "--check" in sys.argv:
        self_check()
        return
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s: %(message)s")
    if len(sys.argv) != 2:
        raise SystemExit(__doc__)
    sent = email_admins(sys.argv[1], sys.stdin.read())
    print("đã gửi" if sent else "không gửi (xem log)")


if __name__ == "__main__":
    main()
