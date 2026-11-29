#!/usr/bin/env bash
# Remove rpi-touch-player.  Keeps /etc/asound.conf untouched.
set -euo pipefail

APP_NAME="rpi-touch-player"
APP_DIR="/opt/rpi-touch-player"
SERVICE_FILE="/etc/systemd/system/${APP_NAME}.service"
PURGE=0

log()  { printf '\033[1;32m==>\033[0m %s\n' "$*"; }
warn() { printf '\033[1;33m[!]\033[0m %s\n' "$*"; }

if [[ "${1:-}" == "--purge" ]]; then
    PURGE=1
elif [[ -n "${1:-}" ]]; then
    echo "用法: sudo bash uninstall.sh [--purge]" >&2
    exit 2
fi

[[ $EUID -eq 0 ]] || { echo "请用 root 运行" >&2; exit 1; }

log "停止并禁用服务"
systemctl disable --now "${APP_NAME}.service" >/dev/null 2>&1 || true
rm -f "$SERVICE_FILE"
systemctl daemon-reload

log "删除程序文件"
rm -rf "$APP_DIR"

if [[ $PURGE -eq 1 ]]; then
    log "删除配置与缓存"
    rm -f /etc/rpi-touch-player.conf
    rm -rf /var/lib/rpi-touch-player /var/cache/rpi-touch-player
fi

for cfg in /boot/firmware/config.txt /boot/config.txt; do
    [[ -f "$cfg" ]] || continue
    python3 - "$cfg" <<'PY'
import sys

path = sys.argv[1]
start = "# --- rpi-touch-player ---"
end = "# --- end rpi-touch-player ---"
with open(path, "r", encoding="utf-8") as fh:
    lines = fh.read().splitlines()
out, inside = [], False
for line in lines:
    if line.strip() == start:
        inside = True
        continue
    if inside and line.strip() == end:
        inside = False
        continue
    if not inside:
        out.append(line)
with open(path, "w", encoding="utf-8") as fh:
    fh.write("\n".join(out).rstrip() + "\n")
print(f"已清理 {path}")
PY
    break
done

warn "config.txt 中 dtparam=spi=on 的注释没有自动恢复，如需请手动取消注释"
warn "overlay 文件仍保留在 /boot/*/overlays/ 下，可手动删除"
log "卸载完成，重启后生效"
