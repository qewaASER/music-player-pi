"""USB mass storage detection and (read only) mounting.

The player runs as root in its systemd unit, so it can mount partitions itself.
Everything is mounted read-only: the USB stick is never modified, which also
makes yanking it out much less dangerous.  When the service does not run as
root, ``udisksctl`` is used as a fallback.
"""

from __future__ import annotations

import json
import logging
import os
import re
import subprocess
import threading
from dataclasses import dataclass
from pathlib import Path

from app.library import count_audio

LOG = logging.getLogger(__name__)

SUPPORTED_FSTYPES = {
    "vfat",
    "fat",
    "fat32",
    "exfat",
    "ntfs",
    "ntfs3",
    "ext4",
    "ext3",
    "ext2",
}

FS_LABELS = {
    "vfat": "FAT32",
    "fat": "FAT",
    "fat32": "FAT32",
    "exfat": "exFAT",
    "ntfs": "NTFS",
    "ntfs3": "NTFS",
    "ext4": "ext4",
    "ext3": "ext3",
    "ext2": "ext2",
}


@dataclass(frozen=True)
class Volume:
    device: str
    label: str
    mountpoint: str
    fstype: str

    @property
    def name(self) -> str:
        return os.path.basename(self.mountpoint.rstrip("/")) or self.device

    @property
    def display(self) -> str:
        return self.label or self.name

    @property
    def fs_display(self) -> str:
        return FS_LABELS.get(self.fstype, self.fstype or "?")


class MountError(RuntimeError):
    pass


def _run(cmd: list[str], timeout: float = 20) -> subprocess.CompletedProcess:
    return subprocess.run(cmd, capture_output=True, text=True, timeout=timeout, check=False)


def _lsblk() -> list[dict]:
    result = _run(
        [
            "lsblk",
            "-J",
            "-b",
            "-o",
            "NAME,PATH,TYPE,FSTYPE,LABEL,MOUNTPOINT,TRAN,RM,SIZE,MODEL",
        ],
        timeout=10,
    )
    if result.returncode != 0:
        raise RuntimeError(result.stderr.strip() or "lsblk 执行失败")
    data = json.loads(result.stdout or "{}")
    return data.get("blockdevices", []) or []


def _fs_nodes(node: dict):
    """Yield leaf filesystem nodes of a block device tree."""
    children = node.get("children") or []
    if not children:
        if node.get("fstype"):
            yield node
        return
    for child in children:
        if child.get("type") == "part":
            if child.get("fstype"):
                yield child
            else:
                LOG.debug("分区 %s 没有可识别的文件系统", child.get("path"))
        else:
            yield from _fs_nodes(child)


def _candidates(nodes: list[dict]) -> list[dict]:
    out: list[dict] = []
    for disk in nodes:
        tran = (disk.get("tran") or "").lower()
        removable = disk.get("rm") in (True, 1, "1")
        if tran != "usb" and not removable:
            continue
        for fs in _fs_nodes(disk):
            fstype = (fs.get("fstype") or "").lower()
            out.append(
                {
                    "device": fs.get("path") or f"/dev/{fs.get('name')}",
                    "fstype": fstype,
                    "label": (fs.get("label") or "").strip(),
                    "mountpoint": fs.get("mountpoint") or "",
                    "size": int(fs.get("size") or 0),
                    "model": (disk.get("model") or "").strip(),
                }
            )
    return out


class UsbManager(threading.Thread):
    """Polls ``lsblk`` and keeps a list of mounted, readable USB volumes."""

    def __init__(self, cfg, on_event):
        super().__init__(name="usb-monitor", daemon=True)
        self.cfg = cfg
        self.on_event = on_event
        self._stop = threading.Event()
        self._wake = threading.Event()
        self._lock = threading.Lock()
        self._volumes: dict[str, Volume] = {}
        self._owned: set[str] = set()
        self._reported_errors: set[str] = set()

    # -- public -------------------------------------------------------- #
    @property
    def volumes(self) -> list[Volume]:
        with self._lock:
            return sorted(self._volumes.values(), key=lambda v: (v.display.lower(), v.device))

    def rescan(self) -> None:
        self._wake.set()

    def stop(self) -> None:
        self._stop.set()
        self._wake.set()
        if self.is_alive():
            self.join(timeout=5)
        for device in list(self._owned):
            vol = self._volumes.get(device)
            if vol:
                self._unmount(vol)
        self._owned.clear()

    # -- thread -------------------------------------------------------- #
    def run(self) -> None:
        LOG.info("USB 监视已启动 (轮询间隔 %.1fs)", self.cfg.usb_poll_interval)
        while not self._stop.is_set():
            try:
                self.scan()
            except Exception:  # noqa: BLE001 - keep the monitor alive
                LOG.exception("扫描 USB 设备失败")
            self._wake.wait(max(0.5, self.cfg.usb_poll_interval))
            self._wake.clear()

    def scan(self) -> None:
        nodes = _lsblk()
        candidates = _candidates(nodes)
        current: dict[str, Volume] = {}

        for cand in candidates:
            fstype = cand["fstype"]
            if fstype not in SUPPORTED_FSTYPES:
                self._report_error(cand["device"], f"不支持的文件系统: {fstype or '未知'}")
                continue
            mountpoint = cand["mountpoint"]
            if mountpoint == "/":
                # Never expose the running system's root filesystem as a USB stick.
                continue
            if not mountpoint:
                try:
                    mountpoint = self._mount(cand)
                except MountError as exc:
                    self._report_error(cand["device"], str(exc))
                    continue
            current[cand["device"]] = Volume(
                device=cand["device"],
                label=cand["label"],
                mountpoint=mountpoint,
                fstype=fstype,
            )

        # volumes that disappeared
        with self._lock:
            known = dict(self._volumes)
        for device, vol in known.items():
            if device not in current:
                LOG.info("USB 已移除: %s", vol.mountpoint)
                if device in self._owned:
                    self._unmount(vol)
                    self._owned.discard(device)
                with self._lock:
                    self._volumes.pop(device, None)
                self._reported_errors.discard(device)
                self.on_event("removed", vol)

        # newly mounted volumes
        for device, vol in current.items():
            with self._lock:
                existing = self._volumes.get(device)
                self._volumes[device] = vol
            if existing is None:
                LOG.info("USB 已挂载: %s -> %s", device, vol.mountpoint)
                self._reported_errors.discard(device)
                has_audio = self._probe_audio(vol.mountpoint)
                self.on_event("added", (vol, has_audio))
            elif existing.mountpoint != vol.mountpoint:
                self.on_event("removed", existing)
                self.on_event("added", (vol, self._probe_audio(vol.mountpoint)))

    # -- helpers ------------------------------------------------------- #
    def _probe_audio(self, mountpoint: str) -> bool:
        try:
            return count_audio(mountpoint, self.cfg.audio_extensions) > 0
        except OSError:
            return False

    def _report_error(self, device: str, message: str) -> None:
        if device in self._reported_errors:
            return
        self._reported_errors.add(device)
        LOG.warning("%s: %s", device, message)
        self.on_event("error", f"{Path(device).name}: {message}")

    def _target_dir(self, label: str, device: str) -> Path:
        base = Path(self.cfg.mount_root)
        base.mkdir(parents=True, exist_ok=True)
        stem = re.sub(r"[^0-9A-Za-z_\-]+", "_", label).strip("_") or Path(device).name
        target = base / stem
        suffix = 2
        taken = {v.mountpoint for v in self._volumes.values()}
        while str(target) in taken or (os.path.ismount(target) and str(target) not in taken):
            target = base / f"{stem}_{suffix}"
            suffix += 1
        return target

    def _mount(self, cand: dict) -> str:
        if os.geteuid() != 0:
            return self._mount_udisks(cand["device"])

        device = cand["device"]
        label = cand["label"]
        fstype = cand["fstype"]
        target = self._target_dir(label, device)
        target.mkdir(parents=True, exist_ok=True)

        opts = [o for o in self.cfg.mount_options.split(",") if o]
        if fstype in ("vfat", "exfat", "ntfs", "ntfs3"):
            opts.append("iocharset=utf8")
        options = ",".join(dict.fromkeys(opts))

        types = [fstype]
        if fstype in ("ntfs", "ntfs3"):
            types += ["ntfs3", "ntfs", "ntfs-3g"]
        elif fstype == "exfat":
            types += ["exfat-fuse"]

        last_error = ""
        for fs in dict.fromkeys(types):
            result = _run(["mount", "-t", fs, "-o", options, device, str(target)])
            if result.returncode == 0 and os.path.ismount(target):
                self._owned.add(device)
                return str(target)
            last_error = (result.stderr or result.stdout or "").strip()
            LOG.debug("mount -t %s %s 失败: %s", fs, device, last_error)

        try:
            target.rmdir()
        except OSError:
            pass
        raise MountError(f"挂载失败: {last_error or '未知错误'}")

    def _mount_udisks(self, device: str) -> str:
        result = _run(["udisksctl", "mount", "-b", device, "-o", "ro"], timeout=25)
        text = (result.stdout or "") + (result.stderr or "")
        match = re.search(r"at (/[^\s.]+)", text)
        if result.returncode == 0 and match:
            return match.group(1)
        raise MountError(f"udisksctl 挂载失败: {text.strip() or '未知错误'}")

    def _unmount(self, vol: Volume) -> None:
        for cmd in (["umount", vol.mountpoint], ["umount", "-l", vol.mountpoint]):
            try:
                result = _run(cmd, timeout=15)
            except (OSError, subprocess.SubprocessError) as exc:
                LOG.warning("卸载 %s 失败: %s", vol.mountpoint, exc)
                continue
            if result.returncode == 0 and not os.path.ismount(vol.mountpoint):
                try:
                    os.rmdir(vol.mountpoint)
                except OSError:
                    pass
                return
        LOG.warning("无法卸载 %s", vol.mountpoint)
