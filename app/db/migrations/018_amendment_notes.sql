-- Sửa đổi đọc từ chú thích của văn bản hợp nhất (app/ingest/read_amendment_notes.py): phần chữ nào của Điều, từ ngày nào.
-- Văn bản hợp nhất chứa cả quy định chưa tới ngày áp dụng — tầng tìm Điều dùng bảng này để đưa đúng chữ đang áp dụng.
-- Dựng lại bảng của migration 001: bảng đó chưa code nào ghi. Vị trí theo ký tự trong Điều, không theo provisions, vì khoản
-- chèn thêm ("14b") và đoạn mở đầu không phải một provision riêng.
DROP TABLE amendments;

CREATE TABLE amendments (
    id              bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    chunk_id        bigint NOT NULL REFERENCES chunks(id) ON DELETE CASCADE,
    char_start      integer NOT NULL CHECK (char_start >= 0),
    char_end        integer NOT NULL,
    label           text,               -- 'khoản 14b', 'điểm b3 khoản 2'; NULL = cả Điều
    eff_from        date,               -- ngày áp dụng của lần sửa muộn nhất; NULL = chú thích không ghi ngày
    previous_eff_from date,             -- ngày áp dụng của lần sửa liền trước, khi chú thích ghi nhiều lần sửa
    changed_by      text,               -- 'Luật số 33/2026/QH16'
    footnote_index  integer NOT NULL,
    footnote_text   text NOT NULL,
    CONSTRAINT amendments_range_not_empty CHECK (char_end > char_start)
);

CREATE INDEX amendments_chunk_idx ON amendments (chunk_id);

-- Bộ tách mới nhận ra khoản 1 viết "1.2 Cá nhân cư trú …" (số chú thích dính vào nhãn): Điều 7 của 112/VBHN-VPQH trước đây
-- không có khoản nào. Bỏ dấu phiên bản để lần nạp sau chỉ nạp lại văn bản này, không phải cả kho (PARSER_VERSION giữ nguyên).
UPDATE documents SET parser_version = NULL WHERE so_hieu = '112/VBHN-VPQH';
