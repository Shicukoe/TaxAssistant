"""Tài khoản mới chờ duyệt (docs/thanh-phan/ung-dung-web.md, Bảo mật). Ai được duyệt do middleware quyết (ADMIN_PATHS
trong server.py — chỉ quản trị), file này không kiểm quyền.

Đăng ký xong → email báo mọi quản trị kèm link trang duyệt; duyệt → email báo người đăng ký; từ chối → khoá tài khoản,
không gửi gì — email đó không đăng ký lại được, nên không ai dội yêu cầu duyệt bằng cùng một email.

Chạy bài tự kiểm: python -m app.web.approve_accounts --check
"""

import logging
import sys
from dataclasses import dataclass
from datetime import datetime
from email.message import EmailMessage

import psycopg

from app import config
from app.web.authenticate_users import normalize_email
from app.web.email_admins import ADMIN_EMAILS_SQL, admin_message
from app.web.send_email_codes import send_in_background

log = logging.getLogger(__name__)


@dataclass(frozen=True)
class PendingAccount:
    id: int
    email: str
    display_name: str
    created_at: datetime


def app_address() -> str:
    """Link trong email: địa chỉ internet khi có (người đăng ký mới không ở trong mạng riêng), không thì mạng riêng."""
    return config.WEB_INTERNET_ORIGIN or config.WEB_PUBLIC_ORIGIN


def new_account_email(email: str, display_name: str, recipients: list[str]) -> EmailMessage:
    return admin_message("Có tài khoản mới chờ duyệt",
                         f"{display_name} ({email}) vừa đăng ký và đang chờ duyệt.\n"
                         f"Duyệt hoặc từ chối tại: {app_address()}/duyet-tai-khoan\n"
                         "Không biết người này thì bấm Từ chối.", recipients)


def approved_email(email: str) -> EmailMessage:
    message = EmailMessage()
    message["From"] = config.SMTP_USER
    message["To"] = email
    message["Subject"] = "Tax Assistant: tài khoản đã được duyệt"
    message.set_content("Tài khoản Tax Assistant của bạn đã dùng được.\n"
                        f"Đăng nhập tại: {app_address()}/dang-nhap")
    return message


async def announce_new_account(email_text: str, display_name: str) -> None:
    """Gọi sau khi đăng ký xong — báo mọi quản trị. Lỗi đọc database chỉ ghi log: tài khoản đã tạo, vẫn thấy ở trang
    duyệt; người đăng ký không phải thấy lỗi."""
    try:
        async with await psycopg.AsyncConnection.connect(config.DATABASE_CONNECTION) as conn:
            recipients = [row[0] for row in await (await conn.execute(ADMIN_EMAILS_SQL)).fetchall()]
    except psycopg.Error as error:
        log.error("Không đọc được email quản trị để báo đăng ký mới: %s", type(error).__name__)
        return
    if not recipients:
        log.warning("Có tài khoản mới chờ duyệt nhưng không có quản trị nào — đặt bằng manage_users --quan-tri")
        return
    send_in_background(new_account_email(normalize_email(email_text), " ".join(display_name.split()), recipients))


async def list_pending_accounts() -> list[PendingAccount]:
    async with await psycopg.AsyncConnection.connect(config.DATABASE_CONNECTION) as conn:
        rows = await (await conn.execute(
            "select id, email, display_name, created_at from users "
            "where approved_at is null and disabled_at is null order by created_at")).fetchall()
    return [PendingAccount(*row) for row in rows]


async def approve_account(user_id: int) -> bool:
    """False nếu tài khoản không còn chờ (đã duyệt, đã từ chối, không có) — bấm hai lần không gửi hai email."""
    async with await psycopg.AsyncConnection.connect(config.DATABASE_CONNECTION) as conn:
        row = await (await conn.execute(
            "update users set approved_at = now() where id = %s and approved_at is null and disabled_at is null "
            "returning email", (user_id,))).fetchone()
    if row is None:
        return False
    log.info("Đã duyệt tài khoản %s", user_id)
    send_in_background(approved_email(row[0]))
    return True


async def reject_account(user_id: int) -> bool:
    """Từ chối = khoá. Tài khoản chờ duyệt chưa có phiên nào (find_session đòi đã duyệt) nên không cần xoá phiên."""
    async with await psycopg.AsyncConnection.connect(config.DATABASE_CONNECTION) as conn:
        cursor = await conn.execute(
            "update users set disabled_at = now() where id = %s and approved_at is null and disabled_at is null",
            (user_id,))
    if cursor.rowcount == 1:
        log.info("Đã từ chối (khoá) tài khoản %s", user_id)
    return cursor.rowcount == 1


def self_check() -> None:
    config.WEB_PUBLIC_ORIGIN, config.WEB_INTERNET_ORIGIN = "https://app.example", ""
    message = new_account_email("moi@example.com", "Người mới", ["qt1@example.com", "qt2@example.com"])
    assert message["To"] == "qt1@example.com, qt2@example.com"
    assert message["Subject"] == "[TaxAssistant] Có tài khoản mới chờ duyệt"
    assert "https://app.example/duyet-tai-khoan" in message.get_content() and "moi@example.com" in message.get_content()
    assert approved_email("moi@example.com")["To"] == "moi@example.com"
    assert "https://app.example/dang-nhap" in approved_email("moi@example.com").get_content()
    config.WEB_INTERNET_ORIGIN = "https://ngoai.example"
    assert "https://ngoai.example/dang-nhap" in approved_email("moi@example.com").get_content()
    print("PASS")


if __name__ == "__main__":
    if "--check" in sys.argv:
        sys.stdout.reconfigure(encoding="utf-8")
        self_check()
