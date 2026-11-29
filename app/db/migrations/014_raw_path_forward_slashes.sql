-- Đường dẫn bản gốc nạp trên Windows ghi dấu "\" (data\raw\moj\123.json). Database chuyển sang máy chủ Linux thì
-- Python không mở được file đó: bước liên kết văn bản hợp nhất báo thiếu file, trang văn bản không có nút tải bản gốc.
-- Dấu "/" mở được trên cả hai hệ điều hành; app/ingest/save_to_database.py từ nay cũng ghi dấu "/".
UPDATE documents SET raw_path = replace(raw_path, '\', '/') WHERE strpos(raw_path, '\') > 0;
