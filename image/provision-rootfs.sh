#!/usr/bin/env bash
# ==========================================================================
# provision-rootfs.sh
#
# Installs rpi-touch-player into a *target root filesystem* (the rootfs of a
# Raspberry Pi OS image).  It is meant to be executed **inside that rootfs**,
# normally from the pi-gen stage in image/pi-gen/stage-rpi-touch-player.
#
#   provision-rootfs.sh /opt/rpi-touch-player-src
#
# It does not call apt, systemctl or anything that needs a running system:
# packages must already be installed (see the stage's 00-packages), and the
# systemd service is enabled by creating the .wants symlink directly.
# ==========================================================================
set -euo pipefail

SRC="${1:-}"
if [[ -z "$SRC" ]]; then
    echo "用法: provision-rootfs.sh <项目源目录>" >&2
    exit 2
fi
SRC="$(cd "$SRC" && pwd)"
[[ -f "$SRC/app/main.py" ]] || { echo "源目录不完整（缺少 app/main.py）: $SRC" >&2; exit 1; }

APP_DIR="/opt/rpi-touch-player"
CONFIG_FILE="/etc/rpi-touch-player.conf"
OVERLAY="waveshare35a"

if [[ -d /boot/firmware ]]; then
    BOOT_DIR=/boot/firmware
else
    BOOT_DIR=/boot
fi

echo "==> 安装 rpi-touch-player 到 ${APP_DIR}"
install -d -m 0755 "$APP_DIR" /var/lib/rpi-touch-player /var/cache/rpi-touch-player
rm -rf "$APP_DIR/app" "$APP_DIR/tools" "$APP_DIR/config" "$APP_DIR/overlays" "$APP_DIR/systemd"
cp -a "$SRC/app" "$SRC/tools" "$SRC/config" "$SRC/overlays" "$SRC/systemd" "$APP_DIR/"
cp -a "$SRC/README.md" "$APP_DIR/" 2>/dev/null || true
cp -a "$SRC/LICENSE" "$APP_DIR/" 2>/dev/null || true
cp -a "$SRC/config.example.ini" "$APP_DIR/" 2>/dev/null || true
find "$APP_DIR" -name '__pycache__' -type d -prune -exec rm -rf {} + 2>/dev/null || true
find "$APP_DIR" -name '*.pyc' -delete 2>/dev/null || true
chmod 0755 "$APP_DIR/tools"/*.py "$APP_DIR/tools"/*.sh 2>/dev/null || true
install -m 0755 "$SRC/image/configure-boot.py" "$APP_DIR/tools/configure-boot.py"

install -m 0644 "$SRC/config.example.ini" "$CONFIG_FILE"

echo "==> 安装 systemd 服务"
install -m 0644 "$APP_DIR/systemd/rpi-touch-player.service" /etc/systemd/system/rpi-touch-player.service
install -d /etc/systemd/system/multi-user.target.wants
ln -sfn /etc/systemd/system/rpi-touch-player.service \
    /etc/systemd/system/multi-user.target.wants/rpi-touch-player.service

echo "==> 编译显示 overlay"
install -d -m 0755 "$BOOT_DIR/overlays"
dtc -@ -I dts -O dtb -o "$BOOT_DIR/overlays/${OVERLAY}.dtbo" \
    "$APP_DIR/overlays/${OVERLAY}-overlay.dts"

if [[ ! -f "$BOOT_DIR/config.txt" ]]; then
    : > "$BOOT_DIR/config.txt"
fi

echo "==> 配置 config.txt"
python3 "$SRC/image/configure-boot.py" "$BOOT_DIR/config.txt" "$OVERLAY"

echo "==> 设置 ALSA 默认输出为板载耳机口"
install -m 0644 "$APP_DIR/config/asound.conf" /etc/asound.conf

rm -rf /opt/rpi-touch-player-src

echo "==> rpi-touch-player 镜像内安装完成"
