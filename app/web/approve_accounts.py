"""Tài khoản mới chờ duyệt (docs/thanh-phan/ung-dung-web.md, Bảo mật).

Một người duyệt duy nhất: tài khoản có email ACCOUNT_APPROVER_EMAIL trong .env. Đăng ký xong → email báo người duyệt
kèm link trang duyệt; duyệt → email báo người đăng ký; từ chối → khoá tài khoản, không gửi gì — email đó không đăng ký
lại được, nên không ai dội yêu cầu duyệt bằng cùng một email.

Chạy bài tự kiểm: python -m app.web.approve_accounts --check
"""

import sys
from dataclasses import dataclass
from datetime import datetime
from email.message import EmailMessage

import psycopg

from app import config
from app.web.authenticate_users import User, normalize_email
from app.web.send_email_codes import send_in_background


@dataclass(frozen=True)
class PendingAccount:
    id: int
    email: str
    display_name: str
    created_at: datetime


def is_approver(user: User) -> bool:
    """Chưa cấu hình người duyệt thì không ai duyệt được (không mặc định cho tài khoản quản trị)."""
    return bool(config.ACCOUNT_APPROVER_EMAIL) and user.email == config.ACCOUNT_APPROVER_EMAIL


def new_account_email(email: str, display_name: str) -> EmailMessage:
    message = EmailMessage()
    message["From"] = config.SMTP_USER
    message["To"] = config.ACCOUNT_APPROVER_EMAIL
    message["Subject"] = "Tax Assistant: có tài khoản mới chờ duyệt"
    message.set_content(
        f"{display_name} ({email}) vừa đăng ký và đang chờ duyệt.\n"
        f"Duyệt hoặc từ chối tại: {config.WEB_PUBLIC_ORIGIN}/duyet-tai-khoan\n"
        "Không biết người này thì bấm Từ chối.")
    return message


def approved_email(email: str) -> EmailMessage:
    message = EmailMessage()
    message["From"] = config.SMTP_USER
    message["To"] = email
    message["Subject"] = "Tax Assistant: tài khoản đã được duyệt"
    message.set_content("Tài khoản Tax Assistant của bạn đã dùng được.\n"
                        f"Đăng nhập tại: {config.WEB_PUBLIC_ORIGIN}/dang-nhap")
    return message


def announce_new_account(email_text: str, display_name: str) -> None:
    """Gọi sau khi đăng ký xong — báo người duyệt."""
    send_in_background(new_account_email(normalize_email(email_text), " ".join(display_name.split())))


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
    send_in_background(approved_email(row[0]))
    return True


async def reject_account(user_id: int) -> bool:
    """Từ chối = khoá. Tài khoản chờ duyệt chưa có phiên nào (find_session đòi đã duyệt) nên không cần xoá phiên."""
    async with await psycopg.AsyncConnection.connect(config.DATABASE_CONNECTION) as conn:
        cursor = await conn.execute(
            "update users set disabled_at = now() where id = %s and approved_at is null and disabled_at is null",
            (user_id,))
    return cursor.rowcount == 1


def self_check() -> None:
    config.ACCOUNT_APPROVER_EMAIL, config.WEB_PUBLIC_ORIGIN = "duyet@example.com", "https://app.example"
    assert is_approver(User(1, "duyet@example.com", "Người duyệt", True))
    assert not is_approver(User(2, "khac@example.com", "Người khác", True)), "quản trị không tự thành người duyệt"
    message = new_account_email("moi@example.com", "Người mới")
    assert message["To"] == "duyet@example.com"
    assert "https://app.example/duyet-tai-khoan" in message.get_content() and "moi@example.com" in message.get_content()
    assert approved_email("moi@example.com")["To"] == "moi@example.com"
    assert "https://app.example/dang-nhap" in approved_email("moi@example.com").get_content()
    config.ACCOUNT_APPROVER_EMAIL = ""
    assert not is_approver(User(1, "duyet@example.com", "Người duyệt", True)), "chưa cấu hình thì không ai duyệt được"
    print("PASS")


if __name__ == "__main__":
    if "--check" in sys.argv:
        sys.stdout.reconfigure(encoding="utf-8")
        self_check()
