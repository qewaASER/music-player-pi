#!/bin/bash -e
# pi-gen: copy the previous stage's rootfs before this stage modifies it.
if [ ! -d "${ROOTFS_DIR}" ]; then
    copy_previous
fi
