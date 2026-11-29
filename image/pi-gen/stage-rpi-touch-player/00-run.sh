#!/bin/bash -e
# Runs on the pi-gen build host with ROOTFS_DIR pointing at the target rootfs.

SRC="${STAGE_DIR}/files"
if [ ! -f "${SRC}/app/main.py" ]; then
    echo "stage files missing: expected ${SRC}/app/main.py" >&2
    echo "Populate it with image/build-image.sh or the GitHub workflow." >&2
    exit 1
fi

rm -rf "${ROOTFS_DIR}/opt/rpi-touch-player-src"
install -d "${ROOTFS_DIR}/opt/rpi-touch-player-src"
cp -a "${SRC}/." "${ROOTFS_DIR}/opt/rpi-touch-player-src/"
rm -rf "${ROOTFS_DIR}/opt/rpi-touch-player-src/__pycache__"
