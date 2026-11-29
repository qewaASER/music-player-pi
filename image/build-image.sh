#!/usr/bin/env bash
# ==========================================================================
# Build a flashable Raspberry Pi OS image (.img.xz) with rpi-touch-player
# pre-installed, using the official pi-gen tool.
#
# Run on Linux (Debian/Ubuntu) or inside WSL2.  Docker mode also works on
# Windows/macOS with Docker Desktop, but it still needs a Linux kernel with
# binfmt_misc + qemu-user-static (WSL2 is the easy path).
#
#   bash image/build-image.sh --docker      # build inside pi-gen's container
#   sudo bash image/build-image.sh --native # build natively (Pi / Debian host)
#
# Result: image/dist/*.img.xz  (~700 MB, ~2.4 GB flashed)
# ==========================================================================
set -euo pipefail

REPO_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
PIGEN_DIR="${REPO_DIR}/image/.pi-gen"
RELEASE="bookworm"
MODE="auto"
PASSWORD="raspberry"
HOSTNAME="rpi-touch-player"
SSH=0
OUTPUT_DIR="${REPO_DIR}/dist"
CLEAN=0
DRY_RUN=0

log()  { printf '\033[1;32m==>\033[0m %s\n' "$*"; }
warn() { printf '\033[1;33m[!]\033[0m %s\n' "$*"; }
die()  { printf '\033[1;31m[x]\033[0m %s\n' "$*" >&2; exit 1; }

usage() {
    cat <<'EOF'
用法: bash image/build-image.sh [选项]

  --docker               在 pi-gen Docker 容器里构建（推荐 WSL2/Linux）
  --native               本机原生构建（需要 Debian 系系统 + root；在树莓派上可用）
  --release RELEASE      bookworm（默认）/ bullseye / trixie
  --password PASS        默认用户 pi 的密码（默认 raspberry，仅限字母数字._-）
  --hostname NAME        主机名（默认 rpi-touch-player）
  --ssh                  启用 SSH（默认关闭）
  --pi-gen-dir DIR       指定 pi-gen 检出目录（默认 image/.pi-gen）
  --output DIR           输出目录（默认 ./dist）
  --clean                构建前删除 pi-gen/work（释放空间，重新全量构建）
  --dry-run              只准备 stage 和 config 并检查，不执行构建
  -h, --help             显示帮助

依赖:
  Docker 模式: docker + git + 可用的 binfmt_misc/qemu-user-static
  原生模式  : Debian/Ubuntu 或 Raspberry Pi OS，pi-gen 的依赖包，
              至少 15 GB 空闲磁盘，建议在 64-bit 主机上构建 32-bit 镜像
EOF
}

while [[ $# -gt 0 ]]; do
    case "$1" in
        --docker) MODE=docker; shift ;;
        --native) MODE=native; shift ;;
        --release) RELEASE="${2:-}"; shift 2 ;;
        --password) PASSWORD="${2:-}"; shift 2 ;;
        --hostname) HOSTNAME="${2:-}"; shift 2 ;;
        --ssh) SSH=1; shift ;;
        --pi-gen-dir) PIGEN_DIR="${2:-}"; shift 2 ;;
        --output) OUTPUT_DIR="${2:-}"; shift 2 ;;
        --clean) CLEAN=1; shift ;;
        --dry-run) DRY_RUN=1; shift ;;
        -h|--help) usage; exit 0 ;;
        *) die "未知参数: $1（--help 查看用法）" ;;
    esac
done

[[ -n "$PIGEN_DIR" && -n "$OUTPUT_DIR" && -n "$HOSTNAME" ]] || die "参数不能为空"
[[ "$PASSWORD" =~ ^[A-Za-z0-9._-]{6,}$ ]] || die "密码至少 6 位，且只能包含字母、数字、点、下划线、减号"

case "$RELEASE" in
    bookworm) PIGEN_BRANCH="bookworm" ;;
    bullseye) PIGEN_BRANCH="bullseye" ;;
    trixie)   PIGEN_BRANCH="master" ;;
    *) die "不支持的 release: $RELEASE（bookworm / bullseye / trixie）" ;;
esac

# pi-gen refuses paths containing spaces (debootstrap limitation).
case "$REPO_DIR" in
    *" "*) die "项目路径包含空格，pi-gen/debootstrap 无法处理；请移动到无空格路径（如 ~/rpi-touch-player）" ;;
esac
case "$PIGEN_DIR" in
    *" "*) die "pi-gen 目录路径包含空格: $PIGEN_DIR" ;;
esac

command -v git >/dev/null 2>&1 || die "缺少 git"

# --------------------------------------------------------------------------
# pi-gen checkout
# --------------------------------------------------------------------------
if [[ ! -d "${PIGEN_DIR}/.git" ]]; then
    if [[ -e "$PIGEN_DIR" && -n "$(ls -A "$PIGEN_DIR" 2>/dev/null || true)" ]]; then
        die "${PIGEN_DIR} 已存在但不是 pi-gen 检出；请删除它或使用 --pi-gen-dir 指定其他目录"
    fi
    log "克隆 pi-gen (${PIGEN_BRANCH}) 到 ${PIGEN_DIR}"
    install -d "$(dirname "$PIGEN_DIR")"
    git clone --depth 1 --branch "$PIGEN_BRANCH" \
        https://github.com/RPi-Distro/pi-gen.git "$PIGEN_DIR" \
        || die "pi-gen 克隆失败，请检查网络"
else
    CURRENT_BRANCH="$(git -C "$PIGEN_DIR" rev-parse --abbrev-ref HEAD 2>/dev/null || true)"
    if [[ -n "$CURRENT_BRANCH" && "$CURRENT_BRANCH" != "$PIGEN_BRANCH" ]]; then
        warn "pi-gen 当前分支是 ${CURRENT_BRANCH}，需要 ${PIGEN_BRANCH}；继续使用现有检出"
    fi
fi

[[ -x "${PIGEN_DIR}/build.sh" ]] || die "pi-gen 不完整: ${PIGEN_DIR}/build.sh 不存在"

if [[ $CLEAN -eq 1 ]]; then
    log "删除旧的 work 目录"
    rm -rf "${PIGEN_DIR}/work"
fi

# --------------------------------------------------------------------------
# populate the custom stage
# --------------------------------------------------------------------------
STAGE_SRC="${REPO_DIR}/image/pi-gen/stage-rpi-touch-player"
STAGE_DST="${PIGEN_DIR}/stage-rpi-touch-player"
[[ -d "$STAGE_SRC" ]] || die "缺少 stage 目录: $STAGE_SRC"

log "准备 pi-gen 自定义 stage"
rm -rf "$STAGE_DST"
cp -a "$STAGE_SRC" "$STAGE_DST"
rm -rf "${STAGE_DST}/files"
install -d "${STAGE_DST}/files"

for item in app tools config overlays systemd README.md LICENSE config.example.ini; do
    [[ -e "${REPO_DIR}/${item}" ]] || die "项目缺少 ${item}"
    cp -a "${REPO_DIR}/${item}" "${STAGE_DST}/files/"
done
install -D -m 0755 "${REPO_DIR}/image/provision-rootfs.sh" \
    "${STAGE_DST}/files/image/provision-rootfs.sh"
install -D -m 0755 "${REPO_DIR}/image/configure-boot.py" \
    "${STAGE_DST}/files/image/configure-boot.py"
find "${STAGE_DST}/files" -name '__pycache__' -type d -prune -exec rm -rf {} + 2>/dev/null || true
find "${STAGE_DST}/files" -name '*.pyc' -delete 2>/dev/null || true

# pi-gen only runs executable 00-run.sh / prerun.sh scripts.
chmod 0755 "${STAGE_DST}/prerun.sh" "${STAGE_DST}"/*/*.sh 2>/dev/null || true

# --------------------------------------------------------------------------
# pi-gen config
# --------------------------------------------------------------------------
log "写入 pi-gen 配置（release=${RELEASE}, hostname=${HOSTNAME}, ssh=${SSH}）"
cat > "${PIGEN_DIR}/config" <<EOF
IMG_NAME='rpi-touch-player'
PI_GEN_RELEASE='rpi-touch-player'
RELEASE='${RELEASE}'
DEPLOY_COMPRESSION='xz'
COMPRESSION_LEVEL='6'
TARGET_HOSTNAME='${HOSTNAME}'
FIRST_USER_NAME='pi'
FIRST_USER_PASS='${PASSWORD}'
DISABLE_FIRST_BOOT_USER_RENAME='1'
ENABLE_SSH='${SSH}'
WPA_COUNTRY='CN'
TIMEZONE_DEFAULT='Asia/Shanghai'
LOCALE_DEFAULT='en_GB.UTF-8'
KEYBOARD_KEYMAP='us'
KEYBOARD_LAYOUT='English (US)'
STAGE_LIST="stage0 stage1 stage2 stage-rpi-touch-player"
EOF

# Do not export a second (plain Lite) image: only our stage should be exported.
touch "${PIGEN_DIR}/stage2/SKIP_IMAGES"

if [[ $DRY_RUN -eq 1 ]]; then
    log "dry-run 完成：stage 与 config 已准备"
    echo "  stage : ${STAGE_DST}"
    echo "  config: ${PIGEN_DIR}/config"
    echo "  files : $(find "${STAGE_DST}/files" -type f | wc -l) 个"
    exit 0
fi

# --------------------------------------------------------------------------
# build
# --------------------------------------------------------------------------
if [[ "$MODE" = "auto" ]]; then
    if command -v docker >/dev/null 2>&1 && docker info >/dev/null 2>&1; then
        MODE=docker
    else
        MODE=native
    fi
fi

if [[ "$MODE" = "docker" ]]; then
    command -v docker >/dev/null 2>&1 || die "没有 docker；请改用 --native 或在 WSL2 中安装 Docker"
    docker info >/dev/null 2>&1 || die "Docker 守护进程未运行（Windows 请先启动 Docker Desktop，并在 WSL2 中执行本脚本）"
    if [[ "$(uname -m)" == "x86_64" ]]; then
        command -v qemu-arm-static >/dev/null 2>&1 || warn "未找到 qemu-arm-static；Docker 构建可能失败（apt install qemu-user-static）"
    fi
    log "开始 Docker 构建（首次约 40~90 分钟，取决于网络与机器）"
    ( cd "$PIGEN_DIR" && ./build-docker.sh )
else
    [[ "$(id -u)" -eq 0 ]] || die "原生构建需要 root: sudo bash image/build-image.sh --native"
    log "开始原生构建（在树莓派上通常需要 1~3 小时）"
    ( cd "$PIGEN_DIR" && ./build.sh )
fi

# --------------------------------------------------------------------------
# collect result
# --------------------------------------------------------------------------
shopt -s nullglob
IMAGES=(
    "${PIGEN_DIR}"/deploy/*.img.xz
    "${PIGEN_DIR}"/deploy/*.img.gz
    "${PIGEN_DIR}"/deploy/*.img.zip
    "${PIGEN_DIR}"/deploy/*.img
)
[[ ${#IMAGES[@]} -gt 0 ]] || die "构建结束但 deploy/ 里没有镜像；查看 ${PIGEN_DIR}/deploy 与构建日志"

LATEST="$(ls -t "${IMAGES[@]}" | head -n 1)"
install -d "$OUTPUT_DIR"
cp -f "$LATEST" "$OUTPUT_DIR/"
BASENAME="$(basename "$LATEST")"
if command -v sha256sum >/dev/null 2>&1; then
    ( cd "$OUTPUT_DIR" && sha256sum "$BASENAME" > "${BASENAME}.sha256" )
fi

log "镜像已生成: ${OUTPUT_DIR}/${BASENAME}"
ls -lh "${OUTPUT_DIR}/${BASENAME}"
if [[ -f "${OUTPUT_DIR}/${BASENAME}.sha256" ]]; then
    cat "${OUTPUT_DIR}/${BASENAME}.sha256"
fi

cat <<EOF

用 Raspberry Pi Imager 的「使用自定义镜像」选择上面的文件即可刷写。
默认账号: pi / ${PASSWORD}（请登录后尽快修改）
SSH: $([[ "$SSH" == "1" ]] && echo 已启用 || echo 未启用（可在 boot 分区放一个名为 ssh 的空文件开启）)
时区: Asia/Shanghai   主机名: ${HOSTNAME}
首次启动会自动进入触摸校准；日志: journalctl -u rpi-touch-player -f
EOF
