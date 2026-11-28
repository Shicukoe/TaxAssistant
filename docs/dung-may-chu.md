# Dựng máy chủ trên máy HP (Windows 10 + WSL2)

Viết 28/11/2026 (cập nhật cùng ngày: thêm LFM3-1.7B, image llama.cpp b12352 cho model viết) cho **Claude Code chạy trên máy HP** và người dùng. Làm lần lượt từ phần A tới F, ghi kết quả từng bước vào `E:\taxassistant\nhat-ky-dung-may.md` (lệnh đã chạy, kết quả, lỗi) — người dùng mang file này về laptop để cập nhật `progress-tracker.md`.

## Đọc trước

**Dự án:** TaxAssistant — chatbot tra cứu luật thuế Việt Nam cho mẹ người dùng (kế toán). Mọi câu trả lời trích nguyên văn Điều luật và được kiểm bằng code. Chi tiết: `CLAUDE.md` (chép tay, không có trong git) → `docs/architecture.md` → `docs/progress-tracker.md`.

**Vì sao có máy này:** laptop (nơi viết code, có GPU) không bật thường xuyên. Máy HP cũ bật 24/7 làm máy chủ. **Bắt buộc tự host** — không dùng API model bên ngoài. Mẹ chờ tối đa **1–2 phút** một câu.

**Máy HP:** HP 23-q167d all-in-one (không lắp được card rời), Core i5-6400T 4 nhân 4 luồng 2,2 GHz (có AVX2, không AVX-512), **8 GB RAM**, Intel HD 530 + AMD R7 A360 2 GB (driver cũ, không dùng), Windows 10 Home 22H2 (build 19045). Ổ: C: SSD còn ~6,8 GB, D: SSD còn ~0,6 GB, **E: HDD 1 TB còn ~400 GB** — mọi thứ mới đặt ở E:.

**Quy tắc — không được phá:**
1. **Không xoá, di chuyển, đổi tên, định dạng** bất cứ thứ gì trên C:, D:, E: ngoài `E:\wsl\`, `E:\taxassistant\`, `E:\taxassistant-bench\`, `E:\taxassistant-backup\`. Máy còn nhiều thư mục quan trọng của chủ máy. Không gỡ chương trình nào.
2. **Mọi lệnh git** (kể cả `git status`) đi qua người dùng; người dùng tự commit / push. `git clone` ở bước C1 do người dùng chạy hoặc đồng ý.
3. **Không đọc, in, ghi** `.env`, mật khẩu, khoá. Người dùng tự điền `.env`.
4. Lệnh cần quyền quản trị: nói trước lệnh gì, vì sao; người dùng chạy trong PowerShell "Run as administrator".
5. Trước khi chạy lệnh quản trị chưa có trong file này, **đọc tài liệu gốc** (Microsoft Learn, docs.docker.com, tailscale.com/kb) và ghi link vào nhật ký.
6. Bước nào đánh dấu **[chưa thử]** — chưa ai làm trên Windows 10: làm xong phải kiểm theo dòng "Kiểm", ghi kết quả.

**Trạng thái lúc viết:**
- Code đã chạy bằng Docker trên laptop (chế độ CPU, 17/11/2026): restore database, web, vector khớp. Chưa chạy pipeline đầy đủ trong Docker.
- **Model chưa chốt** — ba ứng viên, chọn theo số đo ở phần D: **LFM3-1.7B**, **Qwen3.5-4B**, **Qwen3.5-2B**. Mốc trên laptop (4 luồng CPU):
  - LFM3-1.7B: cả luồng trả lời trên bộ đo 22 câu trung bình 35 giây, chậm nhất 52 giây; 12/22 câu có trích dẫn đạt.
  - Qwen3.5-4B: đọc 46 token/giây, viết 5,7 token/giây; chưa đo cả luồng trên bộ 22 câu.
  - Qwen3.5-2B: đọc 127, viết 16 token/giây.
  - Máy HP có lẽ chậm hơn laptop 2–2,5 lần.
- **Chưa cho mẹ dùng chính thức:** harness trả lời đang được dựng lại trên laptop (`ke-hoach-harness.md`) — trích dẫn của model nhỏ còn bị bỏ nhiều, câu cần so khoảng / tính ngày còn sai. Dựng máy, đo, chạy thử thì được; mẹ dùng thật sau giai đoạn 2 của kế hoạch đó.

## Sơ đồ

```
Windows 10 (máy HP)
├─ Tailscale (cài trên Windows) ── tailscale serve: https://<tên-máy>.<tailnet>.ts.net → http://localhost:8000
├─ OpenSSH Server (cổng 22, chỉ nhận từ mạng Tailscale 100.64.0.0/10)
└─ WSL2: Ubuntu 24.04, ổ đĩa ảo ở E:\wsl\ubuntu
   ├─ ~/taxassistant   repo (git clone) + data/ + .env
   ├─ ~/models         lfm3-1.7b/, qwen3.5-4b/, qwen3.5-2b/, bge-m3/, nli-onnx/
   ├─ ~/tika           Apache Tika 4.1.0 (cho pipeline)
   └─ Docker Engine: db · llm (llama.cpp b12352) · embed (b11804) · web (127.0.0.1:8000 → Windows localhost:8000)
E:\taxassistant-backup\   bản sao database hằng đêm (Windows thấy được, còn nếu WSL hỏng)
```

Tailscale cài trên **Windows, không cài trong WSL2**: tài liệu Tailscale (kb/1295) khuyên vậy — chạy cả hai thì gói tin lồng nhau không vừa. Hệ quả: không có Tailscale SSH (chỉ chạy trên Linux/macOS) → dùng OpenSSH có sẵn của Windows.

Code, model, dữ liệu để **trong ổ Linux của WSL** (file `.vhdx` nằm trên E:), không để ở `/mnt/e/...`: đọc file Windows từ WSL qua lớp chuyển đổi chậm hơn nhiều.

## A. Trên laptop (người dùng làm)

1. **Commit và push** mọi thay đổi đang có trên laptop (máy HP lấy code bằng `git clone`).
2. **Chép ra USB / ổ cứng ngoài**, thư mục `taxassistant-chuyen\` (~8 GB):

   | Chép | Từ laptop | SHA-256 để kiểm sau khi chép |
   |---|---|---|
   | `models\qwen3.5-4b\Qwen3.5-4B-Q4_K_M.gguf` | `D:\models\qwen3.5-4b\` | `00fe7986ff5f6b463e62455821146049db6f9313603938a70800d1fb69ef11a4` |
   | `models\qwen3.5-2b\Qwen3.5-2B-Q4_K_M.gguf` | `D:\models\qwen3.5-2b\` | `aaf42c8b7c3cab2bf3d69c355048d4a0ee9973d48f16c731c0520ee914699223` |
   | `models\lfm3-1.7b\LFM3-1.7B-Q4_K_M.gguf` | `D:\models\lfm3-1.7b\` | `3793e1e6e2266919d6e015287221b41100175a98eddaba92e111aed3b05c93c4` |
   | `models\bge-m3\bge-m3-f16.gguf` | `D:\models\bge-m3\` | `cc9c3b684dd859939aed417d975706c1d75dfd90afaf922333919531ea0439d8` |
   | `models\nli-onnx\mdeberta-fp32\` (cả thư mục) | `D:\models\nli-onnx\` | `model.onnx`: `af43c04cb326eec0629bb8de8ccd4d8a73db6030272047c5f03f66277d059437` |
   | `tika\` (cả thư mục: jar + `lib\` + `plugins\`) | `D:\tools\tika\` | — |
   | `data\raw\`, `data\converted\` | thư mục repo | — |
   | `CLAUDE.md` | thư mục repo (bị `.gitignore` chặn) | — |
   | `taxassistant.dump` | lệnh dưới | — |

   Ba file model viết (4B, 2B, LFM3) tải được thẳng trên máy HP (script ở phần D tự tải, kiểm SHA-256) — BGE-M3 và NLI thì **phải chép**: hai file tự chuyển đổi trên laptop, không có bản tải sẵn.

   Dump database (cmd hoặc PowerShell trên laptop; psql hỏi mật khẩu của taxassistant):
   ```
   "C:\Program Files\PostgreSQL\18\bin\pg_dump.exe" -Fc -h 127.0.0.1 -U taxassistant -f taxassistant.dump taxassistant
   ```
   File dump chứa tài khoản và lịch sử hỏi đáp của mẹ — xoá khỏi USB sau khi restore xong (bước C5).
3. **Chuẩn bị giá trị cho `.env`** (tự gõ ở bước C3, không gửi qua chat): `AUTH_SECRET`, `SMTP_USER`, `SMTP_PASSWORD` dùng lại như laptop; `PGPASSWORD`, `POSTGRES_ADMIN_PASSWORD` đặt mới.

## B. Windows trên máy HP (một lần)

**B1. Không cho máy ngủ** (PowerShell quản trị):
```powershell
powercfg /change standby-timeout-ac 0
powercfg /change hibernate-timeout-ac 0
powercfg /hibernate off
```
Trong BIOS (người dùng, lúc khởi động): bật tự bật máy khi có điện lại (tên thường là "After Power Loss: Power On"). Windows Update vẫn có thể tự khởi động lại máy — đặt "Active hours" rộng nhất; bước B7 lo việc tự chạy lại sau khởi động.

**B2. Cài WSL** (PowerShell quản trị), rồi khởi động lại máy:
```powershell
wsl --install --no-distribution
```
Sau khởi động lại: `wsl --update`, `wsl --version` (cần WSL 2.x).

**B3. Cấu hình WSL** — tạo `%UserProfile%\.wslconfig` (tài liệu: learn.microsoft.com/windows/wsl/wsl-config):
```ini
[wsl2]
memory=6GB
processors=4
swap=4GB
swapFile=E:\\wsl\\swap.vhdx

[general]
distributionInstallPath=E:\\wsl
instanceIdleTimeout=-1
```
- `memory=6GB`: chừa ~2 GB cho Windows. `instanceIdleTimeout=-1`: Ubuntu không tự tắt khi không có cửa sổ nào mở (mặc định tắt sau 15 giây). `vmIdleTimeout` chỉ có trên Windows 11 — không dùng.
- Tạo thư mục `E:\wsl` trước. Sau khi sửa: `wsl --shutdown`.

**B4. Cài Ubuntu 24.04 lên E:** **[chưa thử]**
```powershell
wsl --install -d Ubuntu-24.04 --location E:\wsl\ubuntu
```
Đặt tên người dùng Linux và mật khẩu khi được hỏi. Nếu `--location` không được nhận: đã có `distributionInstallPath` ở B3; nếu vẫn cài vào ổ C:, dùng `wsl --export` rồi `wsl --import` sang `E:\wsl\ubuntu` (basic-commands trên Microsoft Learn) — ổ C: chỉ còn ~6,8 GB, đừng để Ubuntu lớn dần trên C:.
- **Kiểm:** `wsl -l -v` → `Ubuntu-24.04` cột VERSION là `2`; file `ext4.vhdx` nằm trong `E:\wsl\ubuntu`.

**B5. systemd trong Ubuntu** **[chưa thử — tài liệu Microsoft nói hai kiểu về Windows 10]**
Trong Ubuntu: `cat /etc/wsl.conf`. Nếu chưa có, ghi:
```ini
[boot]
systemd=true
```
`wsl --shutdown` (PowerShell), mở lại Ubuntu.
- **Kiểm:** `ps -p 1 -o comm=` ra `systemd`. Nếu ra `init`: systemd không chạy trên máy này → ghi nhật ký; ở B7 khởi động Docker bằng `service docker start`, ở E thay systemd timer bằng cron + `service cron start`.

**B6. Docker Engine trong Ubuntu** (docs.docker.com/engine/install/ubuntu, đọc 28/11/2026):
```bash
sudo apt update
sudo apt install ca-certificates curl
sudo install -m 0755 -d /etc/apt/keyrings
sudo curl -fsSL https://download.docker.com/linux/ubuntu/gpg -o /etc/apt/keyrings/docker.asc
sudo chmod a+r /etc/apt/keyrings/docker.asc
sudo tee /etc/apt/sources.list.d/docker.sources <<EOF
Types: deb
URIs: https://download.docker.com/linux/ubuntu
Suites: $(. /etc/os-release && echo "${UBUNTU_CODENAME:-$VERSION_CODENAME}")
Components: stable
Architectures: $(dpkg --print-architecture)
Signed-By: /etc/apt/keyrings/docker.asc
EOF
sudo apt update
sudo apt install docker-ce docker-ce-cli containerd.io docker-buildx-plugin docker-compose-plugin
sudo usermod -aG docker $USER
```
Đóng Ubuntu, `wsl --shutdown`, mở lại. **Kiểm:** `docker run hello-world` không cần sudo.

**B7. Tự chạy Ubuntu + Docker khi bật máy** **[chưa thử]**
Task Scheduler → Create Task:
- General: chạy bằng tài khoản Windows đã cài Ubuntu; chọn "Run whether user is logged on or not".
- Trigger: At startup (trễ 1 phút).
- Action: `C:\Windows\System32\wsl.exe`, đối số `-d Ubuntu-24.04 -u root --exec service docker start` (có systemd thì Docker tự chạy, lệnh này vô hại).
- Settings: bỏ chọn "Stop the task if it runs longer than".

Container có `restart: unless-stopped` nên Docker chạy là app chạy.
- **Kiểm:** khởi động lại máy, **không đăng nhập Windows**, đợi 3 phút, từ laptop mở địa chỉ `ts.net` (sau bước C6). Không được: bật tự đăng nhập Windows (`netplwiz`) và đổi trigger thành "At log on" — ghi lại cách nào chạy được.

**B8. Tailscale trên Windows**: tải bản Windows ở tailscale.com/download, đăng nhập **cùng tài khoản** với laptop. Bật chạy không cần đăng nhập Windows (tuỳ chọn "Run unattended" trong menu Tailscale) **[chưa thử]**. Ghi tên máy trong tailnet.

**B9. OpenSSH Server trên Windows** (để quản trị từ laptop; đọc learn.microsoft.com "OpenSSH for Windows" trước khi chạy):
```powershell
Add-WindowsCapability -Online -Name OpenSSH.Server~~~~0.0.1.0
Set-Service -Name sshd -StartupType Automatic
Start-Service sshd
Set-NetFirewallRule -Name OpenSSH-Server-In-TCP -RemoteAddress 100.64.0.0/10
```
Dòng cuối: chỉ nhận SSH từ máy trong tailnet. Khoá SSH của laptop: theo tài liệu Microsoft (tài khoản quản trị dùng `C:\ProgramData\ssh\administrators_authorized_keys`, phải đặt quyền file đúng như tài liệu).
- **Kiểm:** từ laptop `ssh <user-windows>@<tên-máy-hp>` vào được, gõ `wsl` vào Ubuntu.

## C. Đưa app lên (trong Ubuntu)

**C1. Lấy code** (người dùng chạy hoặc đồng ý; repo private thì cần token GitHub):
```bash
cd ~ && git clone https://github.com/Shicukoe/TaxAssistant.git taxassistant
```

**C2. Chép từ USB** (USB hiện ở Windows là ổ `F:` chẳng hạn → trong Ubuntu là `/mnt/f`):
```bash
cp -r /mnt/f/taxassistant-chuyen/models ~/models
cp -r /mnt/f/taxassistant-chuyen/tika ~/tika
cp -r /mnt/f/taxassistant-chuyen/data ~/taxassistant/data
cp /mnt/f/taxassistant-chuyen/CLAUDE.md ~/taxassistant/
sha256sum ~/models/*/*.gguf ~/models/nli-onnx/mdeberta-fp32/model.onnx
```
**Kiểm:** SHA-256 khớp bảng ở phần A.

**C3. `.env`** — `cp .env.example .env`, **người dùng tự điền** (Claude không mở file này):
- `PGPASSWORD`, `POSTGRES_ADMIN_PASSWORD` (mới), `AUTH_SECRET`, `SMTP_USER`, `SMTP_PASSWORD`
- `MODELS_DIR=/home/<user-linux>/models`, `TIKA_DIR=/home/<user-linux>/tika`
- `WEB_PUBLIC_ORIGIN=https://<tên-máy-hp>.<tailnet>.ts.net`
- `LLM_MODEL_FILE` + `LLM_MODEL`: để mặc định 4B tới khi có số đo phần D. Đổi sang LFM3 thì đổi cả lấy mẫu — xem chú thích trong `.env.example` (`LLM_ANSWER_TEMPERATURE=0.1`, `LLM_TOP_K=50`, `LLM_TOP_P=1.0`)
- Các dòng `D:/...` của laptop không ảnh hưởng: Docker ghi đè đường dẫn trong container.

**C4. Dựng database từ bản dump** (restore **trước** khi bật web — web tự tạo bảng khi khởi động, restore sau sẽ trùng):
```bash
cd ~/taxassistant
docker compose up -d --wait db
docker compose cp /mnt/f/taxassistant-chuyen/taxassistant.dump db:/tmp/taxassistant.dump
docker compose exec db pg_restore -U taxassistant -d taxassistant --no-owner --no-comments /tmp/taxassistant.dump
docker compose exec db rm /tmp/taxassistant.dump
docker compose run --rm web python -m app.db.setup_database
docker compose run --rm web python -m app.db.check_database
```
**Kiểm:** `pg_restore` không báo lỗi; `check_database` in `PASS`.

**C5. Bật app:**
```bash
docker compose up -d
docker compose ps
curl -s -o /dev/null -w "%{http_code}\n" http://127.0.0.1:8000/dang-nhap
```
**Kiểm:** `db`, `llm`, `embed` healthy; web trả `200`. Rồi **xoá `taxassistant.dump` khỏi USB**.

**C6. Mở ra tailnet** (PowerShell trên Windows):
```powershell
curl.exe -s -o NUL -w "%{http_code}" http://localhost:8000/dang-nhap
tailscale serve --bg 8000
```
Dòng đầu phải ra `200` (WSL chuyển tiếp `localhost` sang Windows). **Kiểm:** từ laptop / điện thoại mở `https://<tên-máy-hp>.<tailnet>.ts.net`, đăng nhập được. **[chưa thử]**

**C7.** Người dùng: trong trang quản trị Tailscale, chia sẻ máy HP cho tài khoản của mẹ; mẹ mở địa chỉ mới, đăng nhập lại một lần.

## D. Đo và chọn model

1. **Đo tốc độ** cả ba model (PowerShell trên Windows, trong thư mục repo — đường dẫn Windows của repo: `\\wsl$\Ubuntu-24.04\home\<user>\taxassistant`; hoặc chép riêng file script ra `E:\taxassistant-bench\`):
   ```powershell
   powershell -ExecutionPolicy Bypass -File scripts\measure_model_speed.ps1
   ```
   Chép trước ba file `.gguf` model viết từ USB vào `E:\taxassistant-bench\` để khỏi tải lại. Script dùng llama.cpp b12359 (LFM3 cần ≥ b11960). Tạm dừng app (`docker compose stop llm embed web`) để số đo không bị chia CPU; xong thì `docker compose start`.
2. **Ước tính thời gian một câu** từ `ket_qua.txt`: `số token ngữ cảnh / pp2048 + 500 / tg128` giây. Ngữ cảnh đã rút gọn theo khoản: 2.500–4.100 token mỗi câu (bộ đo 22 câu); model viết 300–1.000 token.
3. **Đo thật qua web** với từng model đạt ở bước 2: đổi `LLM_MODEL_FILE`, `LLM_MODEL` (và lấy mẫu, nếu là LFM3) trong `.env`, `docker compose up -d llm web`, hỏi 3 câu (môn bài, chậm nộp 75 ngày, một câu ngắn) — dòng "Đã kiểm qua 9 bước · X giây" là tổng thời gian. Ghi cả `docker stats --no-stream` (RAM).
4. **Chưa chốt model trên máy HP.** Ghi số đo cả ba vào nhật ký; laptop chọn bằng hai số: thời gian trên máy HP (≤ 120 giây) và chất lượng trên bộ đo 22 câu (`ke-hoach-harness.md`, giai đoạn 2). Trong lúc chờ, để chạy model nhanh nhất mà ≤ 120 giây.

## E. Vận hành

**Xem log:** `docker compose logs -f web` (hoặc `llm`, `db`); `docker compose ps`; `docker stats`.

**Sao lưu database hằng đêm + cập nhật dữ liệu hằng tuần** — `crontab -e` trong Ubuntu (cần dịch vụ cron đang chạy; không có systemd thì thêm `service cron start` vào task B7):
```cron
# 2:00 hằng đêm: sao lưu database ra ổ E (Windows), giữ 14 ngày
0 2 * * * cd ~/taxassistant && mkdir -p /mnt/e/taxassistant-backup && docker compose exec -T db pg_dump -U taxassistant -Fc taxassistant > /mnt/e/taxassistant-backup/taxassistant-$(date +\%F).dump && find /mnt/e/taxassistant-backup -name 'taxassistant-*.dump' -mtime +14 -delete
# Thứ Hai 3:00: pipeline dữ liệu, log theo ngày
0 3 * * 1 cd ~/taxassistant && mkdir -p logs && docker compose --profile pipeline run --rm pipeline >> logs/pipeline-$(date +\%F).log 2>&1
```
- Lần đầu chạy pipeline phải build image: `docker compose --profile pipeline build pipeline`.
- Pipeline và model cùng chạy trên 8 GB RAM: theo dõi lần đầu bằng `docker stats`; nếu thiếu RAM, cho pipeline chạy lúc 3:00 sáng khi không ai hỏi (đã đặt) và ghi lại.
- Lỗi của pipeline: cuối file `logs/pipeline-<ngày>.log` có tóm tắt từng công đoạn (`docs/pipeline-du-lieu.md`); lịch sử chạy trong `dagster_home/`.

**Cập nhật code** (sau khi người dùng push từ laptop):
```bash
cd ~/taxassistant && git pull
docker compose build web && docker compose run --rm web python -m app.db.setup_database && docker compose up -d
```

**Khôi phục từ bản sao lưu:** như bước C4, file lấy từ `/mnt/e/taxassistant-backup/`.

## F. Kiểm tra cuối

- [ ] Khởi động lại máy, không đăng nhập Windows → sau 3 phút web mở được từ laptop qua `ts.net`.
- [ ] SSH từ laptop vào được; `wsl` vào Ubuntu; `docker compose ps` đủ 4 dịch vụ.
- [ ] Mẹ đăng nhập, thấy lịch sử cũ.
- [ ] Một câu hỏi trả lời trong thời gian đã đo; trích dẫn hiện đúng.
- [ ] Sáng hôm sau có file sao lưu trong `E:\taxassistant-backup\`.
- [ ] Ổ C:, D: không bị đầy thêm (so với lúc bắt đầu).
- [ ] Nhật ký `E:\taxassistant\nhat-ky-dung-may.md` ghi đủ các bước **[chưa thử]**: được hay không, đã làm cách nào.
