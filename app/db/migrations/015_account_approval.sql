-- Tài khoản mới chờ người duyệt trước khi dùng được (docs/thanh-phan/ung-dung-web.md, Bảo mật).
-- approved_at trống: đang chờ duyệt — không đăng nhập được, phiên cũ (nếu có) không còn hợp lệ.
-- Tài khoản đã có từ trước là người được mời vào mạng riêng → coi như đã duyệt từ lúc tạo.
ALTER TABLE users ADD COLUMN approved_at timestamptz;
UPDATE users SET approved_at = created_at;
