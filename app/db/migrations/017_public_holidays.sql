-- Ngày nghỉ riêng của từng năm (docs/thanh-phan/luong-tra-loi.md, Lịch ngày nghỉ) — để tính thời hạn rơi vào ngày nghỉ.
-- Chỉ ghi ngày khác lịch thường: ngày trong tuần được nghỉ, hoặc ngày cuối tuần đi làm bù. Ngày lễ dương lịch cố định
-- (1/1, 30/4, 1/5, 2/9, 24/11) nằm trong app/answer/compute_facts.py, không ghi lại ở đây.
-- Lịch theo cơ quan nhà nước: hạn nộp hồ sơ, nộp thuế phụ thuộc ngày cơ quan thuế làm việc.
CREATE TABLE public_holidays (
    day         date PRIMARY KEY,
    name        text NOT NULL CHECK (name <> ''),
    is_day_off  boolean NOT NULL DEFAULT true,  -- false: ngày cuối tuần đi làm bù cho ngày đã hoán đổi
    source      text NOT NULL CHECK (source <> ''),  -- văn bản công bố
    CONSTRAINT only_days_unlike_normal_weeks CHECK (is_day_off = (extract(isodow FROM day) < 6))
);

INSERT INTO public_holidays (day, name, is_day_off, source) VALUES
    ('2026-01-02', 'nghỉ Tết Dương lịch, hoán đổi với thứ Bảy 10/1', true, 'Thông báo 12590/TB-BNV ngày 25/12/2025'),
    ('2026-01-10', 'làm bù cho thứ Sáu 2/1', false, 'Thông báo 12590/TB-BNV ngày 25/12/2025'),
    ('2026-02-16', 'nghỉ Tết Âm lịch', true, 'Thông báo 9441/TB-BNV ngày 16/10/2025'),
    ('2026-02-17', 'nghỉ Tết Âm lịch', true, 'Thông báo 9441/TB-BNV ngày 16/10/2025'),
    ('2026-02-18', 'nghỉ Tết Âm lịch', true, 'Thông báo 9441/TB-BNV ngày 16/10/2025'),
    ('2026-02-19', 'nghỉ Tết Âm lịch', true, 'Thông báo 9441/TB-BNV ngày 16/10/2025'),
    ('2026-02-20', 'nghỉ Tết Âm lịch', true, 'Thông báo 9441/TB-BNV ngày 16/10/2025'),
    ('2026-04-27', 'nghỉ bù Giỗ Tổ Hùng Vương', true, 'Bộ luật Lao động 2019, khoản 3 Điều 111 (10/3 âm lịch là Chủ nhật 26/4)'),
    ('2026-08-22', 'làm bù cho thứ Hai 31/8', false, 'Thông báo 9441/TB-BNV ngày 16/10/2025'),
    ('2026-08-31', 'nghỉ Quốc khánh, hoán đổi với thứ Bảy 22/8', true, 'Thông báo 9441/TB-BNV ngày 16/10/2025'),
    ('2026-09-01', 'nghỉ Quốc khánh', true, 'Thông báo 9441/TB-BNV ngày 16/10/2025'),
    ('2027-02-04', 'nghỉ Tết Âm lịch', true, 'Thông báo 11483/TB-BNV ngày 09/10/2026'),
    ('2027-02-05', 'nghỉ Tết Âm lịch', true, 'Thông báo 11483/TB-BNV ngày 09/10/2026'),
    ('2027-02-08', 'nghỉ Tết Âm lịch', true, 'Thông báo 11483/TB-BNV ngày 09/10/2026'),
    ('2027-02-09', 'nghỉ bù Tết Âm lịch', true, 'Thông báo 11483/TB-BNV ngày 09/10/2026'),
    ('2027-02-10', 'nghỉ bù Tết Âm lịch', true, 'Thông báo 11483/TB-BNV ngày 09/10/2026'),
    ('2027-04-16', 'Giỗ Tổ Hùng Vương', true, 'Bộ luật Lao động 2019, điểm e khoản 1 Điều 112 (10/3 âm lịch)'),
    ('2027-05-03', 'nghỉ bù ngày 1/5', true, 'Bộ luật Lao động 2019, khoản 3 Điều 111 (1/5 là thứ Bảy)'),
    ('2027-09-03', 'nghỉ Quốc khánh', true, 'Thông báo 11483/TB-BNV ngày 09/10/2026');
