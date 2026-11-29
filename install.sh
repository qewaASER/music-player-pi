#!/usr/bin/env bash
# ==========================================================================
# rpi-touch-player installer for Raspberry Pi OS (Bullseye / Bookworm)
#
#   sudo bash install.sh                 # normal install
#   sudo bash install.sh --overlay piscreen
#   sudo bash install.sh --no-boot-config --no-apt
#
# The script is idempotent: re-running it updates the application but keeps
# /etc/rpi-touch-player.conf unless --force is given.
# ==========================================================================
set -euo pipefail

APP_NAME="rpi-touch-player"
APP_DIR="/opt/rpi-touch-player"
CONFIG_FILE="/etc/rpi-touch-player.conf"
SERVICE_FILE="/etc/systemd/system/${APP_NAME}.service"
STATE_DIR="/var/lib/rpi-touch-player"
CACHE_DIR="/var/cache/rpi-touch-player"

OVERLAY="waveshare35a"
INSTALL_PKGS=1
EDIT_BOOT=1
FORCE=0

REPO_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"

log()  { printf '\033[1;32m==>\033[0m %s\n' "$*"; }
warn() { printf '\033[1;33m[!]\033[0m %s\n' "$*"; }
die()  { printf '\033[1;31m[x]\033[0m %s\n' "$*" >&2; exit 1; }

usage() {
    cat <<EOF
用法: sudo bash install.sh [选项]

选项:
  --overlay NAME      显示 overlay 名称（默认 waveshare35a）
  --no-apt            跳过 apt 安装软件包
  --no-boot-config    不修改 config.txt（只安装程序和服务）
  --force             覆盖已有配置和 overlay
  -h, --help          显示帮助
EOF
}

while [[ $# -gt 0 ]]; do
    case "$1" in
        --overlay) OVERLAY="${2:-}"; [[ -n "$OVERLAY" ]] || die "--overlay 需要一个参数"; shift 2 ;;
        --no-apt) INSTALL_PKGS=0; shift ;;
        --no-boot-config) EDIT_BOOT=0; shift ;;
        --force) FORCE=1; shift ;;
        -h|--help) usage; exit 0 ;;
        *) die "未知参数: $1" ;;
    esac
done

# --------------------------------------------------------------------------
# sanity checks
# --------------------------------------------------------------------------
[[ $EUID -eq 0 ]] || die "请用 root 运行: sudo bash install.sh"

if [[ -f /etc/os-release ]]; then
    # shellcheck disable=SC1091
    . /etc/os-release
    log "系统: ${PRETTY_NAME:-unknown}"
else
    warn "无法读取 /etc/os-release，继续尝试安装"
fi

if [[ -f /boot/firmware/config.txt ]]; then
    BOOT_CONFIG=/boot/firmware/config.txt
elif [[ -f /boot/config.txt ]]; then
    BOOT_CONFIG=/boot/config.txt
else
    BOOT_CONFIG=""
fi
OVERLAY_DIR="${BOOT_CONFIG%/*}/overlays"

[[ -f "$REPO_DIR/app/main.py" ]] || die "找不到 app/main.py，请在项目目录内运行本脚本"
[[ -f "$REPO_DIR/overlays/${OVERLAY}-overlay.dts" ]] \
    || warn "没有 overlays/${OVERLAY}-overlay.dts，将保留系统已有的 ${OVERLAY}.dtbo"

# --------------------------------------------------------------------------
# packages
# --------------------------------------------------------------------------
if [[ $INSTALL_PKGS -eq 1 ]]; then
    log "安装依赖软件包（可能需要几分钟）…"
    export DEBIAN_FRONTEND=noninteractive
    apt-get update -qq || warn "apt-get update 失败，继续尝试安装"
    apt-get install -y --no-install-recommends \
        python3 python3-pil python3-mutagen python3-numpy \
        mpv alsa-utils fonts-wqy-zenhei device-tree-compiler \
        exfatprogs ntfs-3g dosfstools \
        || die "核心软件包安装失败，请检查网络或软件源"
    apt-get install -y --no-install-recommends python3-spidev >/dev/null 2>&1 \
        || warn "python3-spidev 未安装（仅影响 spidev 触摸后备方案）"
else
    log "跳过 apt 安装"
fi

command -v mpv >/dev/null 2>&1 || die "找不到 mpv，请先安装: sudo apt install mpv"
command -v python3 >/dev/null 2>&1 || die "找不到 python3"

# --------------------------------------------------------------------------
# application files
# --------------------------------------------------------------------------
log "安装程序到 ${APP_DIR}"
install -d -m 0755 "$APP_DIR" "$STATE_DIR" "$CACHE_DIR"
rm -rf "$APP_DIR/app" "$APP_DIR/tools" "$APP_DIR/config" "$APP_DIR/overlays" "$APP_DIR/systemd" "$APP_DIR/preview"
cp -a "$REPO_DIR/app" "$REPO_DIR/tools" "$REPO_DIR/config" "$REPO_DIR/overlays" "$APP_DIR/"
cp -a "$REPO_DIR/systemd" "$APP_DIR/"
[[ -f "$REPO_DIR/README.md" ]] && cp -a "$REPO_DIR/README.md" "$APP_DIR/" || true
[[ -d "$REPO_DIR/preview" ]] && cp -a "$REPO_DIR/preview" "$APP_DIR/" || true
find "$APP_DIR" -name '__pycache__' -type d -prune -exec rm -rf {} + 2>/dev/null || true
chmod 0755 "$APP_DIR/tools"/*.py "$APP_DIR/tools"/*.sh 2>/dev/null || true
install -m 0755 "$REPO_DIR/image/configure-boot.py" "$APP_DIR/tools/configure-boot.py"

if [[ -f "$CONFIG_FILE" && $FORCE -eq 0 ]]; then
    warn "保留已有配置 $CONFIG_FILE（--force 可覆盖）"
else
    install -m 0644 "$REPO_DIR/config.example.ini" "$CONFIG_FILE"
    log "写入配置 $CONFIG_FILE"
fi

# --------------------------------------------------------------------------
# display overlay
# --------------------------------------------------------------------------
if [[ -n "$BOOT_CONFIG" ]]; then
    if [[ -f "$OVERLAY_DIR/${OVERLAY}.dtbo" && $FORCE -eq 0 ]]; then
        warn "已存在 ${OVERLAY}.dtbo，跳过编译（--force 可重新编译）"
    elif [[ -f "$REPO_DIR/overlays/${OVERLAY}-overlay.dts" ]]; then
        command -v dtc >/dev/null 2>&1 || die "缺少 dtc，请安装 device-tree-compiler"
        install -d -m 0755 "$OVERLAY_DIR"
        dtc -@ -I dts -O dtb -o "$OVERLAY_DIR/${OVERLAY}.dtbo" \
            "$REPO_DIR/overlays/${OVERLAY}-overlay.dts"
        log "编译显示 overlay: ${OVERLAY}.dtbo"
    else
        warn "跳过 overlay 编译，请确认 /boot 里已有 ${OVERLAY}.dtbo"
    fi
fi

# --------------------------------------------------------------------------
# boot configuration
# --------------------------------------------------------------------------
if [[ $EDIT_BOOT -eq 1 && -n "$BOOT_CONFIG" ]]; then
    cp -a "$BOOT_CONFIG" "${BOOT_CONFIG}.bak-${APP_NAME}"
    python3 "$APP_DIR/tools/configure-boot.py" "$BOOT_CONFIG" "$OVERLAY"
    log "已在 ${BOOT_CONFIG} 中启用 ${OVERLAY}，并关闭 dtparam=spi=on"
else
    warn "未修改启动配置；请自行确认 dtoverlay=${OVERLAY} 与 dtparam=audio=on"
fi

# --------------------------------------------------------------------------
# ALSA: default to the onboard headphone jack
# --------------------------------------------------------------------------
if [[ -f /etc/asound.conf ]]; then
    warn "/etc/asound.conf 已存在，未修改（如需强制板载耳机口请手动合并 config/asound.conf）"
elif aplay -L 2>/dev/null | grep -q 'CARD=Headphones'; then
    install -m 0644 "$REPO_DIR/config/asound.conf" /etc/asound.conf
    log "ALSA 默认输出已设为板载耳机口 (Headphones)"
else
    warn "没有找到 Headphones 声卡，跳过 /etc/asound.conf（检查 dtparam=audio=on）"
fi
amixer -q -c Headphones sset 'PCM' 100% unmute >/dev/null 2>&1 || true

# --------------------------------------------------------------------------
# systemd service
# --------------------------------------------------------------------------
log "安装 systemd 服务"
install -m 0644 "$REPO_DIR/systemd/${APP_NAME}.service" "$SERVICE_FILE"
systemctl daemon-reload
systemctl enable "${APP_NAME}.service" >/dev/null
if [[ -e /dev/fb1 ]]; then
    systemctl restart "${APP_NAME}.service" || warn "服务启动失败，请查看 journalctl -u ${APP_NAME} -e"
    log "服务已启动"
else
    warn "当前还没有 /dev/fb1，重启后服务会随驱动一起启动"
fi

# --------------------------------------------------------------------------
cat <<EOF

============================================================
 安装完成
============================================================
 程序目录 : ${APP_DIR}
 配置文件 : ${CONFIG_FILE}
 服务名称 : ${APP_NAME}.service

 接下来:
   1. sudo reboot              # 让显示 overlay 生效
   2. 屏幕出现界面后，进入 设置 -> 校准触摸
   3. 插入 U 盘，等待自动挂载

 常用命令:
   systemctl status ${APP_NAME}
   journalctl -u ${APP_NAME} -f
   sudo systemctl restart ${APP_NAME}
   sudo python3 ${APP_DIR}/tools/diagnose.py

 如果屏幕黑屏或花屏，请看 README.md 的「显示排错」一节。
EOF
