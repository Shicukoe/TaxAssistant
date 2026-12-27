-- Khung câu hỏi của tầng hiểu câu hỏi (docs/thanh-phan/luong-tra-loi.md): mốc, loại, sắc thuế, câu tìm, các ý, ý định.
-- Câu hỏi nối tiếp đọc lượt trước từ đây — thay checkpoint của LangGraph. Câu lưu trước migration này để trống:
-- lượt sau dùng câu gốc làm câu tìm (answer_question.previous_turn_of).
ALTER TABLE questions ADD COLUMN khung jsonb;
