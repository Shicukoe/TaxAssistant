"""Bài tự kiểm cho database. Chạy: python -m app.db.check_database  (in ra PASS nếu ổn)
"""

import psycopg

from app import config
from app.db.setup_database import apply_migrations

EXPECTED_TABLES = [
    "documents",
    "document_relations",
    "provisions",
    "chunks",
    "chunk_positions",
    "amendments",
    "embeddings",
    "questions",
    "answers",
    "usage_log",
    "users",
    "sessions",
    "email_codes",
    "login_attempts",
    "conversations",
    "model_calls",
    "answer_feedback",
    "public_holidays",
]


def check_migrations_run_once() -> None:
    apply_migrations()
    assert apply_migrations() == [], "chạy migration lần hai phải không làm gì — hiện có làm"
    print("ok  migration chỉ chạy một lần")


def check_tables_and_extensions(conn: psycopg.Connection) -> None:
    found = {
        r[0]
        for r in conn.execute(
            "select table_name from information_schema.tables where table_schema = 'public'"
        )
    }
    missing = [t for t in EXPECTED_TABLES if t not in found]
    assert not missing, f"thiếu bảng: {missing}"

    exts = {r[0] for r in conn.execute("select extname from pg_extension")}
    for e in ("vector", "unaccent", "pg_trgm"):
        assert e in exts, f"thiếu extension {e}"
    print(f"ok  {len(EXPECTED_TABLES)} bảng + 3 extension")


def check_save_and_read_back(conn: psycopg.Connection) -> None:
    """Ghi rồi đọc lại xuyên documents → provisions → chunks → chunk_positions.

    Rollback ở cuối nên DB không bị bẩn.
    """
    try:
        with conn.transaction():
            doc_id = conn.execute(
                """
                insert into documents (source, source_uuid, source_url, so_hieu, loai,
                                       doc_group, text_origin, eff_from)
                values ('moj_gateway', 'selfcheck', 'https://example.invalid',
                        '00/2026/TT-BTC', 'Thông tư', 'VBQPPL', 'native', '2026-01-01')
                returning id
                """
            ).fetchone()[0]

            dieu_id = conn.execute(
                """
                insert into provisions (document_id, level, so, ten, ordinal, text, parsed_by)
                values (%s, 'dieu', '13', 'Xử phạt hành vi vi phạm về thời hạn nộp hồ sơ khai thuế',
                        1, 'Điều 13. ... Phạt tiền đối với hành vi lập hóa đơn không đúng quy định',
                        'markup')
                returning id
                """,
                (doc_id,),
            ).fetchone()[0]

            khoan_id = conn.execute(
                """
                insert into provisions (document_id, level, so, parent_id, ordinal, text, parsed_by)
                values (%s, 'khoan', '4', %s, 2, 'Phạt tiền từ 8.000.000 đồng đến 15.000.000 đồng',
                        'regex')
                returning id
                """,
                (doc_id, dieu_id),
            ).fetchone()[0]

            chunk_text = (
                "Điều 13. Xử phạt hành vi vi phạm về thời hạn nộp hồ sơ khai thuế\n"
                "4. Phạt tiền từ 8.000.000 đồng đến 15.000.000 đồng đối với hành vi "
                "lập hóa đơn không đúng quy định"
            )
            chunk_id = conn.execute(
                """
                insert into chunks (document_id, dieu_provision_id, text, token_count)
                values (%s, %s, %s, 42) returning id
                """,
                (doc_id, dieu_id, chunk_text),
            ).fetchone()[0]

            conn.execute(
                """
                insert into chunk_positions (chunk_id, provision_id, level, so,
                                             char_start, char_end)
                values (%s, %s, 'khoan', '4', 66, %s)
                """,
                (chunk_id, khoan_id, len(chunk_text)),
            )

            # Đối chiếu vị trí: đây là cơ chế chống trích dẫn bịa.
            span = conn.execute(
                """
                select substring(c.text from p.char_start + 1 for p.char_end - p.char_start)
                from chunk_positions p join chunks c on c.id = p.chunk_id
                where p.chunk_id = %s
                """,
                (chunk_id,),
            ).fetchone()[0]
            assert "8.000.000" in span, f"span đọc ra không đúng: {span!r}"

            # Full-text bỏ dấu: truy vấn KHÔNG dấu phải tìm được văn bản CÓ dấu.
            # Nếu assert này fail thì toàn bộ hướng full-text tiếng Việt sai từ gốc.
            hit = conn.execute(
                """
                select 1 from chunks
                where id = %s
                  and fts @@ to_tsquery('simple', f_unaccent('hoa') || ' & ' || f_unaccent('don'))
                """,
                (chunk_id,),
            ).fetchone()
            assert hit, "full-text không match 'hoa don' với text 'hóa đơn' — unaccent sai"

            # embeddings: cột vector để không chiều (chưa chọn model)
            conn.execute(
                """
                insert into embeddings (chunk_id, model_name, model_version, dim, vec)
                values (%s, 'selfcheck', 'v0', 3, '[0.1,0.2,0.3]')
                """,
                (chunk_id,),
            )

            raise psycopg.Rollback
    except psycopg.Rollback:
        pass

    left = conn.execute(
        "select count(*) from documents where source_uuid = 'selfcheck'"
    ).fetchone()[0]
    assert left == 0, "rollback không sạch — DB còn dữ liệu của self-check"
    print("ok  round-trip documents→provisions→chunks→chunk_positions, đối chiếu span, unaccent")


def check_constraints_reject_bad_data(conn: psycopg.Connection) -> None:
    """Các CHECK phải thật sự cắn. Constraint không cắn là constraint không tồn tại."""
    # Tự tạo văn bản tạm ngay trong câu lệnh: "select ... from documents limit 1" trên DB rỗng
    # chèn 0 dòng, không vi phạm gì, và bài kiểm báo sai là constraint không cắn.
    temp_document = """with d as (insert into documents (source, source_url, doc_group)
                                  values ('selfcheck', 'x', 'VBQPPL') returning id)"""
    temp_user = """u as (insert into users (email, display_name, password_hash)
                         values ('selfcheck@example.invalid', 'x', '$argon2id$x') returning id)"""
    temp_question = "q as (insert into questions (text) values ('selfcheck') returning id)"
    temp_answer = f"""{temp_question}, a as (insert into answers (question_id, text, model, has_cause)
                                            select id, 'x', 'm', false from q returning id)"""
    cases = [
        (
            "khoản không được có tên (Luật 64/2025 Điều 7 khoản 2)",
            f"""{temp_document}
               insert into provisions (document_id, level, so, ten, ordinal, text, parsed_by)
               select id, 'khoan', '1', 'tên sai', 1, 'x', 'markup' from d""",
        ),
        (
            "text_origin chỉ nhận native|ocr|none (chữ OCR phải được đánh dấu)",
            """insert into documents (source, source_url, doc_group, text_origin)
               values ('x', 'y', 'VBQPPL', 'guessed')""",
        ),
        (
            "sửa đổi đọc từ chú thích phải chỉ vào một phần chữ có thật",
            f"""{temp_document},
               p as (insert into provisions (document_id, level, so, ordinal, text, parsed_by)
                     select id, 'dieu', '1', 1, 'x', 'regex' from d returning id, document_id),
               c as (insert into chunks (document_id, dieu_provision_id, text)
                     select document_id, id, 'x' from p returning id)
               insert into amendments (chunk_id, char_start, char_end, footnote_index, footnote_text)
               select id, 5, 5, 1, 'fn' from c""",
        ),
        (
            "email của tài khoản lưu chữ thường (so khớp không phân biệt hoa thường)",
            """insert into users (email, display_name, password_hash)
               values ('Me@Example.vn', 'x', '$argon2id$x')""",
        ),
        (
            "mật khẩu chỉ lưu dạng băm Argon2id, không bao giờ dạng gốc",
            """insert into users (email, display_name, password_hash)
               values ('me@example.vn', 'x', 'mat-khau-goc')""",
        ),
        (
            "phiên chỉ lưu SHA-256 (32 byte) của mã, không lưu mã",
            f"""with {temp_user}
               insert into sessions (token_sha256, user_id, csrf_token, expires_at)
               select convert_to('ma-phien-goc', 'UTF8'), id, repeat('x', 32), now() from u""",
        ),
        (
            "mã OTP chỉ có hai mục đích: dang_ky | dat_lai_mat_khau",
            """insert into email_codes (email, purpose, expires_at) values ('me@example.vn', 'khac', now())""",
        ),
        (
            "mã OTP chỉ lưu HMAC-SHA256 (32 byte)",
            """insert into email_codes (email, purpose, code_hmac, expires_at)
               values ('me@example.vn', 'dang_ky', convert_to('123456', 'UTF8'), now())""",
        ),
        (
            "câu hỏi chỉ nằm trong cuộc hội thoại đã có (có chủ hoặc từ terminal)",
            """insert into questions (text, thread_id) values ('selfcheck', 'khong-ton-tai')""",
        ),
        (
            "model_calls.request phải có messages (đúng ngữ cảnh model đã nhận)",
            f"""with {temp_question}
               insert into model_calls (question_id, step, model, request, output)
               select id, 'write_answer', 'm', '{{}}'::jsonb, 'x' from q""",
        ),
        (
            "đánh giá chỉ nhận dung | sai | chua_du",
            f"""with {temp_answer}, {temp_user}
               insert into answer_feedback (answer_id, user_id, verdict)
               select a.id, u.id, 'tot' from a, u""",
        ),
        (
            "lịch nghỉ không nhận thứ Bảy, Chủ nhật là ngày nghỉ riêng (đã nghỉ sẵn — ghi vào là nhầm ngày)",
            """insert into public_holidays (day, name, source) values ('2027-02-06', 'nghỉ Tết', 'selfcheck')""",
        ),
    ]
    for label, sql in cases:
        try:
            with conn.transaction():
                conn.execute(sql)
                raise AssertionError(f"constraint KHÔNG cắn: {label}")
        except (psycopg.errors.CheckViolation, psycopg.errors.NotNullViolation, psycopg.errors.ForeignKeyViolation):
            pass
    print(f"ok  {len(cases)} constraint đều cắn")


def main() -> None:
    check_migrations_run_once()
    with psycopg.connect(config.DATABASE_CONNECTION) as conn:
        check_tables_and_extensions(conn)
        check_save_and_read_back(conn)
        check_constraints_reject_bad_data(conn)
    print("\nPASS")


if __name__ == "__main__":
    main()
