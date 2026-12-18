#!/usr/bin/env bash
# ==============================================================================
# Auto-Installer: AiScore Live & Redroid Android on Ubuntu 24.04 LTS (ARM64/x64)
# Tích hợp an toàn cùng Trading Desk hiện có trên cùng 1 VPS (Nginx subpath /aiscore/)
# Hỗ trợ truy cập mượt từ trình duyệt điện thoại Android & iOS (Safari/Chrome)
# ==============================================================================
set -euo pipefail

APP_ROOT="/opt/aiscore"
APP_DIR="${APP_ROOT}/app"
VENV_DIR="${APP_ROOT}/venv"
REDROID_DATA="${APP_ROOT}/redroid-data"
BACKUP_DIR="${APP_ROOT}/backups"
ENV_FILE="${APP_ROOT}/.env"
REPO_URL="${AISCORE_REPO_URL:-https://github.com/haihoangbui287/du-doan-bong-da-cloud.git}"
AISCORE_PORT="${AISCORE_PORT:-8765}"
SCREEN_PORT="${SCREEN_PORT:-8000}"
REDROID_CONTAINER="aiscore-redroid"
REDROID_IMAGE="${REDROID_IMAGE:-redroid/redroid:12.0.0_64only-latest}"
INJECT_TRADING_BTN="${INJECT_TRADING_BTN:-1}"

log()  { printf "\033[1;36m[AiScore-VPS]\033[0m %s\n" "$*"; }
ok()   { printf "\033[1;32m[OK]\033[0m %s\n" "$*"; }
warn() { printf "\033[1;33m[CẢNH BÁO]\033[0m %s\n" "$*"; }
err()  { printf "\033[1;31m[LỖI]\033[0m %s\n" "$*" >&2; }

if [[ "${EUID:-$(id -u)}" -ne 0 ]]; then
  err "Vui lòng chạy script với quyền root: sudo bash install_vps_aiscore.sh"
  exit 1
fi

ARCH="$(uname -m)"
CORES="$(nproc)"
TOTAL_RAM_MB="$(awk '/MemTotal/ {print int($2/1024)}' /proc/meminfo)"
log "Hệ thống phát hiện: $(lsb_release -ds 2>/dev/null || uname -sr) | Arch: ${ARCH} | CPU: ${CORES} OCPU | RAM: ${TOTAL_RAM_MB} MB"

if [[ "${CORES}" -lt 2 || "${TOTAL_RAM_MB}" -lt 7000 ]]; then
  warn "VPS hiện có ${CORES} OCPU / ${TOTAL_RAM_MB} MB RAM. Redroid vẫn chạy được với giới hạn RAM 3GB (không ảnh hưởng trading-desk),"
  warn "nhưng trên Oracle Always Free (VM.Standard.A1.Flex) bạn có thể nâng miễn phí lên 2-4 OCPU & 12-16 GB RAM để quét AiScore cực mượt!"
fi

mkdir -p "${APP_ROOT}" "${REDROID_DATA}" "${BACKUP_DIR}"

# ------------------------------------------------------------------------------
# BƯỚC 1: Cài đặt gói hệ thống, Docker, ADB, Python & module kernel binder_linux
# ------------------------------------------------------------------------------
log "Bước 1/7: Cài đặt Docker, ADB, Python3, Nginx và module kernel binder_linux..."
export DEBIAN_FRONTEND=noninteractive
apt-get update -y
apt-get install -y \
  ca-certificates curl git unzip jq \
  docker.io android-tools-adb \
  python3 python3-venv python3-pip \
  nginx

KERNEL_REL="$(uname -r)"
if ! modinfo binder_linux >/dev/null 2>&1; then
  log "Cài đặt linux-modules-extra-${KERNEL_REL} để bật binder_linux cho Redroid..."
  apt-get install -y "linux-modules-extra-${KERNEL_REL}" || warn "Không cài được linux-modules-extra-${KERNEL_REL} (sẽ kiểm tra binder có sẵn trong kernel)."
fi

cat >/etc/modules-load.d/redroid.conf <<'EOF'
binder_linux
EOF

cat >/etc/modprobe.d/redroid.conf <<'EOF'
options binder_linux devices="binder,hwbinder,vndbinder"
EOF

modprobe binder_linux devices="binder,hwbinder,vndbinder" 2>/dev/null || true
modprobe ashmem_linux 2>/dev/null || true

if [[ ! -e /dev/binder && ! -e /dev/binderfs/binder ]]; then
  warn "Chưa thấy /dev/binder. Đang thử mount binderfs..."
  mkdir -p /dev/binderfs
  mount -t binder binder /dev/binderfs 2>/dev/null || true
fi

systemctl enable --now docker
ok "Docker, ADB, Python và kernel module đã sẵn sàng."

# ------------------------------------------------------------------------------
# BƯỚC 2: Khởi chạy Redroid Android 12 ARM64 (chỉ mở ADB nội bộ 127.0.0.1:5555)
# ------------------------------------------------------------------------------
log "Bước 2/7: Khởi chạy container Android Redroid (${REDROID_IMAGE})..."
docker pull "${REDROID_IMAGE}"

if docker ps -a --format '{{.Names}}' | grep -qx "${REDROID_CONTAINER}"; then
  log "Container ${REDROID_CONTAINER} đã tồn tại — đảm bảo đang chạy..."
  docker start "${REDROID_CONTAINER}" >/dev/null
else
  # Giới hạn RAM tối đa cho Redroid để bảo vệ trading-desk chạy 24/7
  REDROID_MEM="3g"
  if [[ "${TOTAL_RAM_MB}" -ge 10000 ]]; then
    REDROID_MEM="5g"
  fi
  docker run -itd --privileged \
    --name "${REDROID_CONTAINER}" \
    --restart unless-stopped \
    --memory="${REDROID_MEM}" \
    -v "${REDROID_DATA}:/data" \
    -p 127.0.0.1:5555:5555 \
    "${REDROID_IMAGE}" \
    androidboot.redroid_gpu_mode=guest \
    androidboot.redroid_width=1080 \
    androidboot.redroid_height=1920 \
    androidboot.redroid_dpi=420 \
    ro.product.locale=vi-VN >/dev/null
fi

log "Đang chờ Android Redroid khởi động và mở ADB 127.0.0.1:5555..."
ADB_READY=0
for i in $(seq 1 30); do
  adb connect 127.0.0.1:5555 >/dev/null 2>&1 || true
  BOOT_OK="$(adb -s 127.0.0.1:5555 shell getprop sys.boot_completed 2>/dev/null | tr -d '\r\n' || true)"
  if [[ "${BOOT_OK}" == "1" ]]; then
    ADB_READY=1
    break
  fi
  sleep 2
done

if [[ "${ADB_READY}" -eq 1 ]]; then
  # Giữ màn hình Redroid luôn sáng để uiautomator2 không bị ngủ
  adb -s 127.0.0.1:5555 shell settings put system screen_off_timeout 2147483647 >/dev/null 2>&1 || true
  adb -s 127.0.0.1:5555 shell svc power stayon true >/dev/null 2>&1 || true
  ok "Android Redroid đã khởi động hoàn tất trên 127.0.0.1:5555."
else
  warn "Redroid vẫn đang boot lần đầu (có thể mất thêm 30-60s trên 1 OCPU). Bạn có thể kiểm tra sau bằng: adb connect 127.0.0.1:5555 && adb devices"
fi

# ------------------------------------------------------------------------------
# BƯỚC 3: Tải mã nguồn AiScore Sync & cài đặt Python venv + uiautomator2
# ------------------------------------------------------------------------------
log "Bước 3/7: Cài đặt mã nguồn AiScore Sync tại ${APP_DIR}..."
SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
if [[ -f "${SCRIPT_DIR}/local_aiscore_sync.py" && -f "${SCRIPT_DIR}/ldplayer_aiscore_sync.py" && "${SCRIPT_DIR}" != "${APP_DIR}" ]]; then
  mkdir -p "${APP_DIR}"
  cp -f "${SCRIPT_DIR}/local_aiscore_sync.py" "${SCRIPT_DIR}/ldplayer_aiscore_sync.py" "${APP_DIR}/"
  [[ -f "${SCRIPT_DIR}/apps_script_webapp.gs" ]] && cp -f "${SCRIPT_DIR}/apps_script_webapp.gs" "${APP_DIR}/"
  ok "Đã sao chép mã nguồn cục bộ vào ${APP_DIR}."
elif [[ -d "${APP_DIR}/.git" ]]; then
  git -C "${APP_DIR}" pull --ff-only || warn "Không thể git pull tự động, giữ nguyên mã nguồn hiện tại."
else
  rm -rf "${APP_DIR}"
  git clone --depth 1 "${REPO_URL}" "${APP_DIR}"
fi

if [[ ! -d "${VENV_DIR}" ]]; then
  python3 -m venv "${VENV_DIR}"
fi
"${VENV_DIR}/bin/pip" install --upgrade pip >/dev/null
"${VENV_DIR}/bin/pip" install --quiet requests uiautomator2 google-genai Pillow

if [[ "${ADB_READY}" -eq 1 ]]; then
  log "Khởi tạo uiautomator2 agent trên Redroid..."
  "${VENV_DIR}/bin/python" -m uiautomator2 init --addr 127.0.0.1:5555 >/dev/null 2>&1 || \
    "${VENV_DIR}/bin/python" -m uiautomator2 init >/dev/null 2>&1 || true
fi
ok "Môi trường Python venv & uiautomator2 đã sẵn sàng."

# ------------------------------------------------------------------------------
# BƯỚC 4: Tạo màn hình điều khiển Android từ xa siêu nhẹ (/aiscore/screen/)
# Tương thích 100% iOS Safari & Android Chrome qua HTTP, chỉ tốn ~15 MB RAM
# ------------------------------------------------------------------------------
log "Bước 4/7: Cài đặt Web Remote điều khiển màn hình Android (tương thích iOS & Android)..."
cat >"${APP_ROOT}/android_remote.py" <<'PYEOF'
#!/usr/bin/env python3
"""Màn hình điều khiển Android Redroid từ xa siêu nhẹ (chạy tốt trên iPhone Safari & Android Chrome)."""
import hashlib
import hmac
import io
import json
import os
import subprocess
import sys
import time
from http.cookies import SimpleCookie
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import urlsplit

ADB_SERIAL = os.environ.get("ADB_SERIAL", "127.0.0.1:5555")
PORT = int(os.environ.get("SCREEN_PORT", "8000"))
APP_DIR = os.environ.get("APP_DIR", "/opt/aiscore/app")
AISCORE_PKG = "com.onesports.score"
SESSION_COOKIE_NAME = "aiscore_sess"


def _is_screen_authorized(headers):
    if os.environ.get("AISCORE_TRUST_PROXY_AUTH", "").strip().lower() in ("1", "true", "yes", "on"):
        return True
    pin = os.environ.get("AISCORE_ACCESS_PIN", "").strip()
    if not pin:
        pin_file = os.path.join(APP_DIR, "aiscore_pin.txt")
        if os.path.exists(pin_file):
            try:
                pin = open(pin_file, "r", encoding="utf-8").read().strip()
            except OSError:
                pin = ""
    if not pin:
        return True
    sec = os.environ.get("AISCORE_SESSION_SECRET", "").strip()
    if not sec:
        sec_file = os.path.join(APP_DIR, ".session_secret")
        if os.path.exists(sec_file):
            try:
                sec = open(sec_file, "r", encoding="utf-8").read().strip()
            except OSError:
                sec = ""
    if not sec:
        return False
    cookie_hdr = headers.get("Cookie", "")
    if not cookie_hdr:
        return False
    c = SimpleCookie()
    try:
        c.load(cookie_hdr)
    except Exception:
        return False
    morsel = c.get(SESSION_COOKIE_NAME)
    if not morsel or "." not in morsel.value:
        return False
    exp_str, sig = morsel.value.split(".", 1)
    if not exp_str.isdigit() or int(exp_str) < int(time.time()):
        return False
    key = hashlib.sha256(f"{sec}:{pin}".encode("utf-8")).digest()
    expected = hmac.new(key, exp_str.encode("utf-8"), hashlib.sha256).hexdigest()
    return hmac.compare_digest(sig, expected)

HTML_PAGE = """<!doctype html>
<html lang="vi">
<head>
  <meta charset="utf-8" />
  <meta name="viewport" content="width=device-width,initial-scale=1,maximum-scale=1,user-scalable=no,viewport-fit=cover" />
  <meta name="theme-color" content="#0f172a" />
  <title>📱 Màn hình Android — AiScore VPS</title>
  <style>
    * { box-sizing:border-box; -webkit-user-select:none; user-select:none; }
    body { margin:0; background:#0b1220; color:#e2e8f0; font-family:system-ui,-apple-system,sans-serif; display:flex; flex-direction:column; min-height:100vh; }
    .bar { display:flex; flex-wrap:wrap; gap:6px; padding:8px 10px; background:#1e293b; border-bottom:1px solid #334155; align-items:center; justify-content:space-between; }
    .bar-grp { display:flex; flex-wrap:wrap; gap:6px; align-items:center; }
    button, a.btn { background:#334155; color:#f8fafc; border:none; border-radius:7px; padding:7px 11px; font-size:13px; font-weight:700; cursor:pointer; text-decoration:none; }
    button.pri { background:#22c55e; color:#052e16; }
    button.blue { background:#38bdf8; color:#082f49; }
    .stage { flex:1; display:flex; align-items:center; justify-content:center; padding:8px; overflow:hidden; position:relative; }
    #screenImg { max-height:calc(100vh - 115px); max-width:100%; border:2px solid #334155; border-radius:12px; touch-action:none; cursor:pointer; background:#000; }
    .hint { text-align:center; font-size:12px; color:#94a3b8; padding:4px 8px 10px; }
  </style>
</head>
<body>
  <div class="bar">
    <div class="bar-grp">
      <a class="btn" href="../">← Bảng AiScore</a>
      <button class="pri" onclick="act('open_aiscore')">⚽ Mở AiScore</button>
      <button class="blue" onclick="refreshImg()">🔄 Làm mới</button>
    </div>
    <div class="bar-grp">
      <button onclick="act('back')">◀ Quay lại</button>
      <button onclick="act('home')">⌂ Home</button>
      <button onclick="act('swipe_up')">▲ Cuộn xuống</button>
      <button onclick="act('swipe_down')">▼ Cuộn lên</button>
      <button onclick="sendText()">⌨️ Nhập chữ</button>
    </div>
  </div>
  <div class="stage">
    <img id="screenImg" alt="Android Screen" draggable="false" />
  </div>
  <div class="hint" id="statusTxt">Chạm trực tiếp vào ảnh để bấm, hoặc kéo thả để vuốt trên app AiScore (tự làm mới mỗi 1.8 giây).</div>
<script>
const img = document.getElementById('screenImg');
const st = document.getElementById('statusTxt');
let devW = 1080, devH = 1920;
let startPt = null;
let busy = false;

function refreshImg() {
  if (busy) return;
  busy = true;
  const next = new Image();
  next.onload = () => {
    img.src = next.src;
    if (next.naturalWidth > 0) { devW = next.naturalWidth; devH = next.naturalHeight; }
    busy = false;
  };
  next.onerror = () => {
    st.textContent = 'Chưa nhận được ảnh từ Redroid (đang chờ ADB 127.0.0.1:5555)...';
    busy = false;
  };
  next.src = 'frame.jpg?t=' + Date.now();
}

function imgCoords(e) {
  const rect = img.getBoundingClientRect();
  const pt = e.changedTouches ? e.changedTouches[0] : e;
  const rx = Math.max(0, Math.min(1, (pt.clientX - rect.left) / rect.width));
  const ry = Math.max(0, Math.min(1, (pt.clientY - rect.top) / rect.height));
  return { x: Math.round(rx * devW), y: Math.round(ry * devH) };
}

async function postAction(payload) {
  st.textContent = 'Đang gửi thao tác tới Android...';
  try {
    await fetch('action', {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify(payload)
    });
    setTimeout(refreshImg, 450);
    st.textContent = 'Đã thực thi thao tác.';
  } catch (e) {
    st.textContent = 'Lỗi gửi thao tác: ' + e;
  }
}

function act(type) { postAction({ type }); }

function sendText() {
  const txt = window.prompt('Nhập chữ cần gõ (không dấu/email/tìm kiếm):');
  if (txt) postAction({ type: 'text', text: txt });
}

function onDown(e) { startPt = imgCoords(e); }
function onUp(e) {
  if (!startPt) return;
  const endPt = imgCoords(e);
  const dx = Math.abs(endPt.x - startPt.x);
  const dy = Math.abs(endPt.y - startPt.y);
  if (dx < 25 && dy < 25) {
    postAction({ type: 'tap', x: endPt.x, y: endPt.y });
  } else {
    postAction({ type: 'swipe', x1: startPt.x, y1: startPt.y, x2: endPt.x, y2: endPt.y });
  }
  startPt = null;
}

img.addEventListener('mousedown', onDown);
img.addEventListener('mouseup', onUp);
img.addEventListener('touchstart', (e) => { e.preventDefault(); onDown(e); }, { passive: false });
img.addEventListener('touchend', (e) => { e.preventDefault(); onUp(e); }, { passive: false });

refreshImg();
setInterval(refreshImg, 1800);
</script>
</body>
</html>
"""


def adb_cmd(*args, timeout=8):
    subprocess.run(["adb", "connect", ADB_SERIAL], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, timeout=3)
    return subprocess.run(["adb", "-s", ADB_SERIAL, *args], capture_output=True, timeout=timeout)


def capture_jpeg():
    res = adb_cmd("exec-out", "screencap", "-p", timeout=8)
    if res.returncode != 0 or not res.stdout:
        return None
    try:
        from PIL import Image
        im = Image.open(io.BytesIO(res.stdout)).convert("RGB")
        # Nén JPEG chất lượng 68% để xem mượt trên 4G điện thoại
        buf = io.BytesIO()
        im.save(buf, format="JPEG", quality=68, optimize=True)
        return buf.getvalue()
    except Exception:
        return res.stdout


class RemoteHandler(BaseHTTPRequestHandler):
    def log_message(self, fmt, *args):
        return

    def do_GET(self):
        path = urlsplit(self.path).path
        if not _is_screen_authorized(self.headers):
            if path.endswith("/frame.jpg") or path == "/frame.jpg":
                self.send_error(401, "Unauthorized")
            else:
                self.send_response(302)
                self.send_header("Location", "../")
                self.send_header("Content-Length", "0")
                self.end_headers()
            return
        if path.endswith("/frame.jpg") or path == "/frame.jpg":
            data = capture_jpeg()
            if not data:
                self.send_error(503, "Android screen unavailable")
                return
            ctype = "image/jpeg" if data[:2] == b"\xff\xd8" else "image/png"
            self.send_response(200)
            self.send_header("Content-Type", ctype)
            self.send_header("Cache-Control", "no-store")
            self.send_header("Content-Length", str(len(data)))
            self.end_headers()
            self.wfile.write(data)
            return
        body = HTML_PAGE.encode("utf-8")
        self.send_response(200)
        self.send_header("Content-Type", "text/html; charset=utf-8")
        self.send_header("Cache-Control", "no-store")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def do_POST(self):
        if not _is_screen_authorized(self.headers):
            resp = b'{"ok":false,"error":"Unauthorized"}'
            self.send_response(401)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(resp)))
            self.end_headers()
            self.wfile.write(resp)
            return
        try:
            n = int(self.headers.get("Content-Length", "0") or 0)
            data = json.loads(self.rfile.read(n).decode("utf-8") or "{}")
            t = data.get("type", "")
            if t == "tap":
                adb_cmd("shell", "input", "tap", str(int(data["x"])), str(int(data["y"])))
            elif t == "swipe":
                adb_cmd("shell", "input", "swipe", str(int(data["x1"])), str(int(data["y1"])), str(int(data["x2"])), str(int(data["y2"])), "260")
            elif t == "swipe_up":
                adb_cmd("shell", "input", "swipe", "540", "1450", "540", "520", "280")
            elif t == "swipe_down":
                adb_cmd("shell", "input", "swipe", "540", "520", "540", "1450", "280")
            elif t == "back":
                adb_cmd("shell", "input", "keyevent", "4")
            elif t == "home":
                adb_cmd("shell", "input", "keyevent", "3")
            elif t == "open_aiscore":
                adb_cmd("shell", "monkey", "-p", AISCORE_PKG, "-c", "android.intent.category.LAUNCHER", "1")
            elif t == "text":
                safe = str(data.get("text", "")).replace(" ", "%s").replace("'", "").replace('"', "")
                if safe:
                    adb_cmd("shell", "input", "text", safe)
            resp = b'{"ok":true}'
            self.send_response(200)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(resp)))
            self.end_headers()
            self.wfile.write(resp)
        except Exception as ex:
            resp = json.dumps({"ok": False, "error": str(ex)}).encode("utf-8")
            self.send_response(500)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(resp)))
            self.end_headers()
            self.wfile.write(resp)


if __name__ == "__main__":
    srv = ThreadingHTTPServer(("127.0.0.1", PORT), RemoteHandler)
    print(f"Android Web Remote listening on http://127.0.0.1:{PORT}", flush=True)
    srv.serve_forever()
PYEOF
chmod +x "${APP_ROOT}/android_remote.py"

# ------------------------------------------------------------------------------
# BƯỚC 5: Phát hiện bảo mật của Trading Desk & cấu hình /opt/aiscore/.env + systemd
# ------------------------------------------------------------------------------
log "Bước 5/7: Phát hiện cấu hình Nginx & bảo mật hiện có của Trading Desk..."
NGINX_SITE=""
for f in /etc/nginx/sites-enabled/*; do
  if [[ -f "${f}" ]] && grep -qE "listen\s+80\b|proxy_pass" "${f}"; then
    NGINX_SITE="${f}"
    break
  fi
done
if [[ -z "${NGINX_SITE}" ]]; then
  for f in /etc/nginx/conf.d/*.conf; do
    if [[ -f "${f}" ]] && grep -qE "listen\s+80\b|proxy_pass" "${f}"; then
      NGINX_SITE="${f}"
      break
    fi
  done
fi

EXISTING_AUTH_LINES=""
AUTO_TRUST_PROXY="0"
if [[ -n "${NGINX_SITE}" ]]; then
  if grep -qE "^\s*auth_basic(_user_file)?\s+" "${NGINX_SITE}"; then
    EXISTING_AUTH_LINES="$(grep -E "^\s*auth_basic(_user_file)?\s+" "${NGINX_SITE}" | head -n 4)"
    AUTO_TRUST_PROXY="1"
    ok "Phát hiện Trading Desk đang dùng Nginx auth_basic — sẽ kế thừa tự động cho /aiscore/!"
  elif grep -qE "^\s*auth_request\s+" "${NGINX_SITE}"; then
    EXISTING_AUTH_LINES="$(grep -E "^\s*auth_request\s+" "${NGINX_SITE}" | head -n 2)"
    AUTO_TRUST_PROXY="1"
    ok "Phát hiện Trading Desk đang dùng Nginx auth_request — sẽ kế thừa tự động cho /aiscore/!"
  else
    log "Trading Desk quản lý đăng nhập ở tầng ứng dụng (không dùng Nginx auth_basic). Sẽ bật thêm lớp khóa PIN 30 ngày cho /aiscore/ để bảo mật tuyệt đối."
  fi
fi

# Đọc hoặc tạo .env (không ghi đè cấu hình người dùng đã lưu nếu chạy lại script)
if [[ -f "${ENV_FILE}" ]]; then
  # shellcheck disable=SC1090
  source "${ENV_FILE}" || true
fi

AISCORE_TRUST_PROXY_AUTH="${AISCORE_TRUST_PROXY_AUTH:-${AUTO_TRUST_PROXY}}"
if [[ -z "${AISCORE_ACCESS_PIN:-}" && "${AISCORE_TRUST_PROXY_AUTH}" != "1" ]]; then
  if [[ -t 0 ]]; then
    read -r -p "Nhập mã PIN bảo mật cho mục /aiscore/ (Enter để tự tạo PIN ngẫu nhiên): " INPUT_PIN || true
    AISCORE_ACCESS_PIN="${INPUT_PIN}"
  fi
  if [[ -z "${AISCORE_ACCESS_PIN:-}" ]]; then
    AISCORE_ACCESS_PIN="$(python3 -c 'import secrets; print(secrets.token_hex(4))')"
  fi
fi

if [[ -z "${WEBAPP_URL:-}" && -t 0 ]]; then
  read -r -p "Dán Google Apps Script WEBAPP_URL (Enter để nhập sau trên web): " INPUT_WEBAPP || true
  WEBAPP_URL="${INPUT_WEBAPP}"
fi

if [[ -z "${GEMINI_API_KEY:-}" && -t 0 ]]; then
  read -r -p "Dán GEMINI_API_KEY (Enter để bỏ qua hoặc nhập sau trên web): " INPUT_GEM || true
  GEMINI_API_KEY="${INPUT_GEM}"
fi

cat >"${ENV_FILE}" <<EOF
AISCORE_HOST=127.0.0.1
AISCORE_PORT=${AISCORE_PORT}
AISCORE_BASE_PATH=/aiscore
AISCORE_TRADING_URL=/
AISCORE_SCREEN_URL=/aiscore/screen/
ADB_ENDPOINTS=127.0.0.1:5555
AISCORE_TRUST_PROXY_AUTH=${AISCORE_TRUST_PROXY_AUTH}
AISCORE_ACCESS_PIN=${AISCORE_ACCESS_PIN:-}
WEBAPP_URL=${WEBAPP_URL:-}
GEMINI_API_KEY=${GEMINI_API_KEY:-}
EOF
chmod 600 "${ENV_FILE}"

cat >/etc/systemd/system/aiscore-sync.service <<EOF
[Unit]
Description=AiScore Live & Redroid Football Collector Web UI
After=network.target docker.service

[Service]
Type=simple
WorkingDirectory=${APP_DIR}
EnvironmentFile=${ENV_FILE}
ExecStart=${VENV_DIR}/bin/python ${APP_DIR}/local_aiscore_sync.py --ui --no-browser --host 127.0.0.1 --port ${AISCORE_PORT} --base-path /aiscore --trading-url / --screen-url /aiscore/screen/
Restart=always
RestartSec=3

[Install]
WantedBy=multi-user.target
EOF

cat >/etc/systemd/system/aiscore-screen.service <<EOF
[Unit]
Description=AiScore Android Redroid Lightweight Web Remote
After=network.target docker.service aiscore-sync.service

[Service]
Type=simple
WorkingDirectory=${APP_ROOT}
EnvironmentFile=${ENV_FILE}
Environment=ADB_SERIAL=127.0.0.1:5555
Environment=SCREEN_PORT=${SCREEN_PORT}
Environment=APP_DIR=${APP_DIR}
ExecStart=${VENV_DIR}/bin/python ${APP_ROOT}/android_remote.py
Restart=always
RestartSec=3

[Install]
WantedBy=multi-user.target
EOF

systemctl daemon-reload
systemctl enable --now aiscore-sync.service aiscore-screen.service
ok "Đã khởi chạy 2 dịch vụ systemd: aiscore-sync (127.0.0.1:${AISCORE_PORT}) và aiscore-screen (127.0.0.1:${SCREEN_PORT})."

# ------------------------------------------------------------------------------
# BƯỚC 6: Gắn Nginx subpath /aiscore/ & nút chuyển từ Trading Desk -> AiScore (An toàn, tự rollback nếu lỗi)
# ------------------------------------------------------------------------------
log "Bước 6/7: Tích hợp Nginx subpath /aiscore/ (có sao lưu & tự khôi phục nếu lỗi)..."
TS="$(date +%Y%m%d_%H%M%S)"
NGINX_BAK="${BACKUP_DIR}/nginx_${TS}"
mkdir -p "${NGINX_BAK}" /etc/nginx/snippets
cp -a /etc/nginx/sites-enabled "${NGINX_BAK}/" 2>/dev/null || true
cp -a /etc/nginx/conf.d "${NGINX_BAK}/" 2>/dev/null || true

cat >/etc/nginx/snippets/aiscore_vps.conf <<EOF
# Tự động tạo bởi install_vps_aiscore.sh — Phân tách mảng Bóng Đá (/aiscore/) tách biệt Trading Desk (/)
location = /aiscore {
    return 301 /aiscore/;
}

location = /aiscore/screen {
    return 301 /aiscore/screen/;
}

location /aiscore/screen/ {
${EXISTING_AUTH_LINES}
    proxy_pass http://127.0.0.1:${SCREEN_PORT}/;
    proxy_http_version 1.1;
    proxy_set_header Host \$host;
    proxy_set_header X-Real-IP \$remote_addr;
    proxy_set_header X-Forwarded-For \$proxy_add_x_forwarded_for;
    proxy_set_header X-Forwarded-Proto \$scheme;
    proxy_read_timeout 120s;
}

location /aiscore/ {
${EXISTING_AUTH_LINES}
    proxy_pass http://127.0.0.1:${AISCORE_PORT}/;
    proxy_http_version 1.1;
    proxy_set_header Host \$host;
    proxy_set_header X-Real-IP \$remote_addr;
    proxy_set_header X-Forwarded-For \$proxy_add_x_forwarded_for;
    proxy_set_header X-Forwarded-Proto \$scheme;
    proxy_set_header X-Forwarded-Prefix /aiscore;
    proxy_read_timeout 300s;
    proxy_buffering off;
}
EOF

# Nút nổi gọn gàng chỉ xuất hiện SAU KHI đăng nhập vào Trading Desk (tự ẩn ở trang Login & trên /aiscore/)
cat >/etc/nginx/snippets/trading_desk_aiscore_btn.conf <<'EOF'
# Nút chuyển nhanh sang mảng Bóng Đá (/aiscore/) sau khi đã đăng nhập Trading Desk
sub_filter_once on;
sub_filter_types text/html;
sub_filter '</body>' '<script>(function(){if(location.pathname.indexOf("/aiscore")===0)return;function syncBtn(){var isLogin=!!document.querySelector("input[type=password]")||/login|signin|auth/i.test(location.pathname);var ex=document.getElementById("__aiscore_switch_btn");if(isLogin){if(ex)ex.remove();return;}if(ex)return;var a=document.createElement("a");a.id="__aiscore_switch_btn";a.href="/aiscore/";a.textContent="\u26bd AiScore B\u00f3ng \u0110\u00e1";a.style.cssText="position:fixed;right:14px;bottom:14px;z-index:2147483000;background:linear-gradient(135deg,#0ea5e9,#22c55e);color:#041c14;font:700 13px/1 system-ui,-apple-system,sans-serif;padding:10px 14px;border-radius:999px;text-decoration:none;box-shadow:0 8px 24px rgba(0,0,0,.38);border:1px solid rgba(255,255,255,.25);";document.body.appendChild(a);}if(document.readyState==="loading"){document.addEventListener("DOMContentLoaded",syncBtn);}else{syncBtn();}new MutationObserver(syncBtn).observe(document.documentElement,{childList:true,subtree:true});})();</script></body>';
EOF

if [[ -n "${NGINX_SITE}" ]]; then
  REAL_SITE="$(readlink -f "${NGINX_SITE}")"
  cp -a "${REAL_SITE}" "${NGINX_BAK}/$(basename "${REAL_SITE}").orig"
  python3 - "${REAL_SITE}" "${INJECT_TRADING_BTN}" <<'PYEOF'
import sys
path = sys.argv[1]
inject_btn = sys.argv[2] == "1"
with open(path, "r", encoding="utf-8") as f:
    text = f.read()

changed = False
inc_aiscore = "    include /etc/nginx/snippets/aiscore_vps.conf;\n"
inc_btn = "    proxy_set_header Accept-Encoding \"\";\n    include /etc/nginx/snippets/trading_desk_aiscore_btn.conf;\n"

if "aiscore_vps.conf" not in text:
    idx = text.rfind("}")
    if idx != -1:
        text = text[:idx] + "\n" + inc_aiscore + text[idx:]
        changed = True

if inject_btn and "trading_desk_aiscore_btn.conf" not in text:
    idx = text.rfind("}")
    if idx != -1:
        text = text[:idx] + inc_btn + text[idx:]
        changed = True

if changed:
    with open(path, "w", encoding="utf-8") as f:
        f.write(text)
PYEOF

  if nginx -t >/dev/null 2>&1; then
    if systemctl is-active --quiet nginx; then
      systemctl reload nginx
    else
      systemctl enable --now nginx || warn "Nginx chưa khởi động được (có thể dịch vụ khác đang giữ cổng 80). AiScore vẫn đang chạy tại http://127.0.0.1:${AISCORE_PORT}/aiscore/."
    fi
    ok "Đã gắn Nginx subpath /aiscore/ và nút chuyển Trading Desk ↔ AiScore thành công!"
  else
    err "nginx -t báo lỗi! Đang TỰ ĐỘNG KHÔI PHỤC cấu hình Nginx gốc để bảo vệ Trading Desk..."
    cp -a "${NGINX_BAK}/$(basename "${REAL_SITE}").orig" "${REAL_SITE}"
    nginx -t && systemctl reload nginx || true
    warn "Đã khôi phục Nginx gốc an toàn. Hãy thêm thủ công dòng: include /etc/nginx/snippets/aiscore_vps.conf; vào block server{} trong ${REAL_SITE}."
  fi
else
  warn "Không tìm thấy site Nginx có sẵn — tạo site mặc định tại /etc/nginx/sites-available/aiscore-only."
  cat >/etc/nginx/sites-available/aiscore-only <<'EOF'
server {
    listen 80;
    server_name _;
    include /etc/nginx/snippets/aiscore_vps.conf;
}
EOF
  ln -sf /etc/nginx/sites-available/aiscore-only /etc/nginx/sites-enabled/aiscore-only
  if nginx -t >/dev/null 2>&1; then
    systemctl reload nginx 2>/dev/null || systemctl enable --now nginx || warn "Cổng 80 đang bận (có thể trading-desk chạy trực tiếp trên cổng 80). Hãy proxy /aiscore/ -> http://127.0.0.1:${AISCORE_PORT}/."
  fi
fi

# ------------------------------------------------------------------------------
# BƯỚC 7: Tạo script tiện ích cài APK AiScore (.apk / .xapk / .apkm) chỉ bằng 1 lệnh
# ------------------------------------------------------------------------------
log "Bước 7/7: Tạo tiện ích cài đặt app AiScore APK vào Redroid..."
cat >"${APP_ROOT}/install_aiscore_apk.sh" <<'EOF'
#!/usr/bin/env bash
set -euo pipefail
TARGET="${1:-}"
if [[ -z "${TARGET}" ]]; then
  echo "Cách dùng: sudo /opt/aiscore/install_aiscore_apk.sh <duong_dan_file_apk_hoac_xapk_hoac_link_tai>"
  exit 1
fi
TMPDIR="$(mktemp -d)"
trap 'rm -rf "${TMPDIR}"' EXIT
FILE="${TARGET}"
if [[ "${TARGET}" =~ ^https?:// ]]; then
  FILE="${TMPDIR}/aiscore_download.pkg"
  curl -fL -A "Mozilla/5.0" "${TARGET}" -o "${FILE}"
fi
adb connect 127.0.0.1:5555 >/dev/null
if unzip -l "${FILE}" 2>/dev/null | grep -qE '\.apk$'; then
  unzip -q "${FILE}" -d "${TMPDIR}/unpacked"
  mapfile -t APKS < <(find "${TMPDIR}/unpacked" -type f -name '*.apk')
  echo "Phát hiện gói split APK (${#APKS[@]} file), đang cài bằng adb install-multiple..."
  adb -s 127.0.0.1:5555 install-multiple -r -g "${APKS[@]}"
else
  adb -s 127.0.0.1:5555 install -r -g "${FILE}"
fi
echo "✅ Đã cài đặt xong app AiScore! Đang mở app trên Redroid..."
adb -s 127.0.0.1:5555 shell monkey -p com.onesports.score -c android.intent.category.LAUNCHER 1 >/dev/null 2>&1 || true
EOF
chmod +x "${APP_ROOT}/install_aiscore_apk.sh"

PUBLIC_IP="$(curl -4 -fsS --max-time 4 https://ifconfig.me 2>/dev/null || hostname -I | awk '{print $1}')"
echo ""
echo "=============================================================================="
ok "HOÀN TẤT CÀI ĐẶT AISCORE + REDROID ANDROID TRÊN VPS UBUNTU 24.04!"
echo "=============================================================================="
echo "1) Trading Desk (giữ nguyên 24/7):  http://${PUBLIC_IP}/"
echo "   → Sau khi đăng nhập Trading Desk, bấm nút nổi [⚽ AiScore Bóng Đá] góc dưới phải."
echo "2) Khu vực AiScore Bóng Đá:         http://${PUBLIC_IP}/aiscore/"
echo "3) Màn hình Android (iOS/Android):  http://${PUBLIC_IP}/aiscore/screen/"
if [[ "${AISCORE_TRUST_PROXY_AUTH}" == "1" ]]; then
  echo "4) Bảo mật:                         Tự động kế thừa đăng nhập từ Nginx của Trading Desk."
else
  echo "4) Mã PIN mở khóa /aiscore/:        ${AISCORE_ACCESS_PIN}"
  echo "   (Lưu tại ${ENV_FILE} — nhập 1 lần trên iPhone/Android sẽ nhớ 30 ngày)"
fi
echo ""
echo "👉 VIỆC DUY NHẤT CẦN LÀM ĐỂ CÀI APP AISCORE VÀO REDROID:"
echo "   Tải file AiScore APK (ARM64-v8a từ APKPure/APKMirror) lên VPS rồi chạy:"
echo "   sudo /opt/aiscore/install_aiscore_apk.sh /duong/dan/AiScore.apk"
echo ""
echo "👉 Lệnh kiểm tra nhanh trạng thái dịch vụ:"
echo "   sudo systemctl status aiscore-sync aiscore-screen --no-pager"
echo "   sudo docker ps | grep ${REDROID_CONTAINER}"
echo "   adb devices"
echo "=============================================================================="
