#!/bin/bash
# Máy chủ tự cập nhật từ GitHub (docs/thanh-phan/trien-khai.md, Tự cập nhật). Cron gọi 5 phút một lần:
#   */5 * * * * bash ~/taxassistant/scripts/deploy_new_commits.sh >> ~/taxassistant/logs/tu-cap-nhat.log 2>&1
#
# Chỉ lên commit mới của origin/main khi: mọi bài kiểm GitHub Actions đạt (.github/workflows/kiem-tra.yml), không ai
# hỏi trong 10 phút, pipeline không chạy. Build trước, web đang chạy không bị đụng; build hỏng (thường do mạng) thì lượt
# sau thử lại, 3 lần mới bỏ. Có migration mới → sao lưu database trước. Web không lên → quay về bản cũ. Bỏ một commit thì
# email cho quản trị. Mỗi quyết định ghi một dòng log; trạng thái lặp lại (đang chờ, mất mạng) chỉ ghi khi đổi.
#
#   bash scripts/deploy_new_commits.sh            chạy một lượt
#   bash scripts/deploy_new_commits.sh --chi-xem  in quyết định, không đổi gì
# Thư mục repo: TAXASSISTANT_DIR (mặc định thư mục cha của script); sao lưu: TAXASSISTANT_BACKUP_DIR.
#
# Toàn bộ thân nằm trong hàm main gọi ở dòng cuối: bash đọc hết hàm trước khi chạy, nên git thay file này giữa lượt
# (bước đổi code) không làm lượt đang chạy đọc nhầm dòng.

set -uo pipefail

QUIET_MINUTES=10          # có câu hỏi trong chừng này phút → chờ (khởi động lại web huỷ câu đang chạy)
WEB_READY_SECONDS=120     # web phải trả /dang-nhap 200 trong chừng này giây sau khi bật lại
BUILD_TRIES=3             # build một commit hỏng chừng này lần thì bỏ commit đó
INTERNET_READY_SECONDS=120  # địa chỉ internet (Vercel → Funnel) phải trả đúng bản mới trong chừng này giây

log() { echo "$(date '+%F %T') [tu-cap-nhat] $*"; }

main() {
  local dry_run=false
  [ "${1:-}" = "--chi-xem" ] && dry_run=true
  cd "${TAXASSISTANT_DIR:-$(dirname "$(readlink -f "$0")")/..}" || { log "không vào được thư mục repo"; exit 1; }
  mkdir -p logs
  local deployed_file=logs/tu-cap-nhat-da-len.txt failed_file=logs/tu-cap-nhat-hong.txt
  local build_failed_file=logs/tu-cap-nhat-build-hong.txt
  local state_file=logs/tu-cap-nhat-trang-thai.txt build_log=logs/tu-cap-nhat-build.log
  local backup_dir=${TAXASSISTANT_BACKUP_DIR:-/mnt/e/taxassistant-backup}

  # Ghi một trạng thái chỉ khi khác lần trước (cron 5 phút một lần — không để log phình vì "đang chờ").
  # Trả 0 khi trạng thái mới → người gọi biết lúc nào cần email.
  note() {
    if $dry_run; then log "$*"; return 0; fi
    [ "$(cat "$state_file" 2>/dev/null)" = "$*" ] && return 1
    echo "$*" > "$state_file"
    log "$*"
  }

  # Email mọi quản trị (app/web/email_admins.py). Web hỏng thì chạy container tạm. Gửi hỏng chỉ ghi log.
  alert() {
    local subject=$1 body=$2
    $dry_run && return 0
    if ! printf '%s\n' "$body" | docker compose exec -T web python -m app.web.email_admins "$subject" > /dev/null 2>&1 \
       && ! printf '%s\n' "$body" | docker compose run --rm -T web python -m app.web.email_admins "$subject" > /dev/null 2>&1
    then
      log "không gửi được email báo quản trị: $subject"
    fi
  }

  # Đưa code về đúng commit $1 và build image. Container đang chạy không bị đụng.
  build_images() {
    export APP_VERSION="${1:0:12}"  # Dockerfile gắn vào image → header X-App-Version
    git reset -q --hard "$1" && docker compose --profile pipeline build -q web pipeline
  }

  # Chạy image vừa build: migration, bật lại, chờ web trả lời.
  start_release() {
    docker compose run --rm -T web python -m app.db.setup_database \
      && docker compose up -d \
      && wait_for_web
  }

  wait_for_web() {
    local waited=0
    while [ "$waited" -lt "$WEB_READY_SECONDS" ]; do
      [ "$(curl -s -o /dev/null -w '%{http_code}' --max-time 5 http://127.0.0.1:8000/dang-nhap)" = 200 ] && return 0
      sleep 3; waited=$((waited + 3))
    done
    echo "web không trả /dang-nhap 200 sau ${WEB_READY_SECONDS} giây"
    docker compose logs --tail 40 web
    return 1
  }

  # Sau khi lên: gọi app qua địa chỉ internet (.env WEB_INTERNET_ORIGIN; trống → bỏ qua). Header X-App-Version phải là
  # commit vừa lên. Không đạt → log + email; không quay về vì bản mới đã chạy đúng trên máy, lỗi nằm ở Vercel / Funnel.
  check_internet_path() {
    local commit=$1 origin headers="" waited=0
    origin=$(grep -E '^WEB_INTERNET_ORIGIN=' .env 2>/dev/null | tail -n 1 | cut -d= -f2- | tr -d '\r"' | sed 's#/*$##')
    [ -n "$origin" ] || return 0
    while [ "$waited" -lt "$INTERNET_READY_SECONDS" ]; do
      headers=$(curl -s -D - -o /dev/null --max-time 15 "$origin/dang-nhap" | tr -d '\r')
      if grep -qi "^x-app-version: ${commit:0:12}$" <<< "$headers"; then
        log "qua internet ($origin): đúng bản ${commit:0:7}"; return 0
      fi
      sleep 5; waited=$((waited + 5))
    done
    local seen
    seen=$(grep -iE '^HTTP/|^x-app-version:|^x-vercel-error:' <<< "$headers" | tr '\n' ' ')
    log "qua internet ($origin) KHÔNG trả bản ${commit:0:7} sau ${INTERNET_READY_SECONDS} giây: ${seen:-không kết nối được}"
    alert "Địa chỉ internet không trả bản mới ${commit:0:7}" "Bản ${commit:0:7} đã lên máy chủ và chạy đúng trên 127.0.0.1, nhưng $origin không trả bản này sau ${INTERNET_READY_SECONDS} giây.
Thấy: ${seen:-không kết nối được}
Xem: trên Windows máy chủ 'tailscale funnel status' (phải có :8443 → http://127.0.0.1:8001); curl -I http://127.0.0.1:8001/dang-nhap (phải 403); trang Vercel của project. Mạng riêng (tailscale serve) không bị ảnh hưởng."
    return 1
  }

  # 1. Một lượt mỗi lúc; pipeline đang chạy thì để lượt sau (build và migration không chen vào lúc đang nạp dữ liệu)
  exec 9> /tmp/taxassistant-deploy.lock
  flock -n 9 || exit 0
  if ! flock -n /tmp/taxassistant-pipeline.lock true; then
    note "pipeline đang chạy — để lượt sau"; exit 0
  fi

  # 2. Có commit mới chưa (bản đang chạy ghi ở deployed_file; lần đầu = HEAD)
  local fetch_error
  if ! fetch_error=$(git fetch -q origin main 2>&1); then
    note "không lấy được commit từ GitHub: ${fetch_error:0:200}"; exit 0
  fi
  local target deployed
  target=$(git rev-parse origin/main)
  [ -s "$deployed_file" ] || { $dry_run || git rev-parse HEAD > "$deployed_file"; }
  deployed=$(cat "$deployed_file" 2>/dev/null || git rev-parse HEAD)
  if [ "$deployed" = "$target" ]; then
    note "đang chạy bản mới nhất ${target:0:7}"; exit 0
  fi
  local subject
  subject=$(git log -1 --format=%s "$target")

  # 3. Chỉ đi tiến, trên cây code không ai sửa tay
  if [ -n "$(git status --porcelain --untracked-files=no)" ] || ! git merge-base --is-ancestor HEAD "$target"; then
    note "code trên máy bị sửa tay hoặc lệch origin/main — không tự cập nhật, cần người xem" \
      && alert "Tự cập nhật dừng: code trên máy lệch GitHub" \
               "Máy chủ có thay đổi tay hoặc lịch sử lệch origin/main. Xem: cd ~/taxassistant && git status && git log -3"
    exit 1
  fi
  if grep -qx "$target" "$failed_file" 2>/dev/null; then
    note "bỏ qua ${target:0:7} — lần trước lên hỏng, chờ commit sửa"; exit 0
  fi

  # 4. Bài kiểm trên GitHub (API công khai, không cần đăng nhập; chỉ gọi khi có commit mới)
  local repo ci
  repo=$(git remote get-url origin | sed -E 's#^(https://github\.com/|git@github\.com:)##; s#\.git$##')
  ci=$(curl -fsSL --max-time 20 -H "Accept: application/vnd.github+json" \
         "https://api.github.com/repos/$repo/commits/$target/check-runs?per_page=100" | python3 -c '
import json, sys
runs = json.load(sys.stdin)["check_runs"]
if not runs or any(run["status"] != "completed" for run in runs):
    print("chua")
else:
    failed = [run["name"] for run in runs if run["conclusion"] not in ("success", "skipped", "neutral")]
    print("hong " + ", ".join(failed) if failed else "dat")') || ci="loi"
  case "$ci" in
    dat) ;;
    chua) note "chờ bài kiểm GitHub cho ${target:0:7} ($subject)"; exit 0 ;;
    loi) note "không hỏi được GitHub kết quả bài kiểm (mạng / giới hạn API) — để lượt sau"; exit 0 ;;
    *) $dry_run || echo "$target" >> "$failed_file"
       note "bài kiểm GitHub không đạt cho ${target:0:7} (${ci#hong }) — không cập nhật"; exit 0 ;;
  esac

  # 5. Không cắt ngang người đang hỏi
  nobody_is_asking() {
    local web_log
    if ! web_log=$(docker compose logs --since "${QUIET_MINUTES}m" web 2>&1); then
      note "không đọc được log web (Docker?): ${web_log:0:200}"; return 1
    fi
    if grep -q '"POST /api/hoi ' <<< "$web_log"; then
      note "có người hỏi trong ${QUIET_MINUTES} phút — chờ để lên ${target:0:7}"; return 1
    fi
  }
  nobody_is_asking || exit 0

  local migrations
  migrations=$(git diff --name-only --diff-filter=A "$deployed" "$target" -- app/db/migrations | xargs -r -n1 basename)
  if $dry_run; then
    log "sẽ lên ${deployed:0:7} → ${target:0:7} ($subject)${migrations:+; migration mới: $(echo "$migrations" | tr '\n' ' ')}"
    exit 0
  fi

  # 6. Build trước — vài phút khi phải cài lại thư viện, web vẫn chạy bản cũ. Hỏng thì trả code về bản đang chạy và để
  # lượt sau thử lại: mạng nghẽn giữa lúc tải thư viện không phải lỗi của commit.
  local started=$SECONDS
  if ! build_images "$target" > "$build_log" 2>&1; then
    git reset -q --hard "$deployed"
    echo "$target" >> "$build_failed_file"
    local tries
    tries=$(grep -cx "$target" "$build_failed_file")
    log "build ${target:0:7} hỏng lần $tries/$BUILD_TRIES — web vẫn chạy ${deployed:0:7} (chi tiết: $build_log)"
    [ "$tries" -lt "$BUILD_TRIES" ] && exit 1
    echo "$target" >> "$failed_file"
    alert "Tự cập nhật hỏng: không build được ${target:0:7}" "Build ${target:0:7} ($subject) hỏng $tries lần — bỏ commit này, chờ commit sửa. Web vẫn chạy ${deployed:0:7}, không bị đụng.

40 dòng cuối của $build_log:
$(tail -n 40 "$build_log")"
    exit 1
  fi
  # Trong lúc build có thể có người hỏi: chờ lượt sau, lúc đó build trúng cache nên chỉ mất vài giây
  if ! nobody_is_asking; then
    git reset -q --hard "$deployed"; exit 0
  fi

  # 7. Migration mới → sao lưu trước (migration chỉ đi tiến, không lùi được). Tên theo mẫu cron sao lưu xoá sau 14 ngày.
  local backup=""
  if [ -n "$migrations" ]; then
    backup="$backup_dir/taxassistant-truoc-cap-nhat-$(date +%F-%H%M)-${target:0:7}.dump"
    mkdir -p "$backup_dir"
    if ! docker compose exec -T db pg_dump -U taxassistant -Fc taxassistant > "$backup"; then
      rm -f "$backup"
      git reset -q --hard "$deployed"
      note "sao lưu trước migration hỏng — không cập nhật ${target:0:7}" \
        && alert "Tự cập nhật dừng: sao lưu hỏng" "Không sao lưu được database trước migration của ${target:0:7}."
      exit 1
    fi
    log "đã sao lưu database: $backup"
  fi

  # 8. Lên bản mới; hỏng thì quay về bản cũ và báo
  log "lên ${deployed:0:7} → ${target:0:7} ($subject)"
  if start_release >> "$build_log" 2>&1; then
    echo "$target" > "$deployed_file"
    note "đã lên ${target:0:7} sau $((SECONDS - started)) giây"
    check_internet_path "$target"
    # Dọn sau khi đã lên: image cũ mất tên khi build ra bản mới (image treo); cache build giữ tối đa 3 GB, xoá phần
    # lâu nhất. Không xoá theo thời gian: cache trúng không cập nhật mốc "dùng gần nhất", lớp thư viện đang dùng
    # trông như cũ. Không `image prune -a`: image pipeline không có container chạy nhưng lượt thứ Hai cần.
    docker image prune -f > /dev/null 2>&1 || log "không dọn được image cũ (không ảnh hưởng bản đang chạy)"
    docker buildx prune -f --max-used-space 3gb > /dev/null 2>&1 || log "không dọn được cache build (không ảnh hưởng)"
    exit 0
  fi
  echo "$target" >> "$failed_file"
  log "HỎNG khi lên ${target:0:7} — quay về ${deployed:0:7} (chi tiết: $build_log)"
  local outcome
  if build_images "$deployed" >> "$build_log" 2>&1 && start_release >> "$build_log" 2>&1; then
    outcome="Đã quay về ${deployed:0:7}, web chạy lại bình thường."
  else
    outcome="QUAY VỀ CŨNG HỎNG — web có thể đang tắt. Vào máy xem ngay: docker compose ps; docker compose logs web"
  fi
  log "$outcome"
  note "lên ${target:0:7} hỏng; $outcome"
  alert "Tự cập nhật hỏng: ${target:0:7}" "Máy chủ không lên được ${target:0:7} ($subject).
$outcome
${migrations:+Migration mới đã có thể chạy (không lùi được): $(echo "$migrations" | tr '\n' ' '); sao lưu: $backup}

40 dòng cuối của $build_log:
$(tail -n 40 "$build_log")"
  exit 1
}

main "$@"
