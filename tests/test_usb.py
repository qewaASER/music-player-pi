"""Tests for lsblk parsing and volume discovery."""

from __future__ import annotations

import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from app.usb import Volume, _candidates  # noqa: E402


def disk(name, tran=None, rm=False, fstype=None, children=None):
    return {
        "name": name,
        "path": f"/dev/{name}",
        "type": "disk",
        "fstype": fstype,
        "label": None,
        "mountpoint": None,
        "tran": tran,
        "rm": rm,
        "size": 32_000_000_000,
        "children": children or [],
    }


def part(name, fstype="vfat", label="MUSIC", mountpoint=None):
    return {
        "name": name,
        "path": f"/dev/{name}",
        "type": "part",
        "fstype": fstype,
        "label": label,
        "mountpoint": mountpoint,
        "tran": None,
        "rm": False,
        "size": 31_000_000_000,
    }


class CandidateTest(unittest.TestCase):
    def test_usb_partition_is_detected(self) -> None:
        nodes = [disk("sda", tran="usb", children=[part("sda1")]), disk("mmcblk0")]
        candidates = _candidates(nodes)
        self.assertEqual(len(candidates), 1)
        self.assertEqual(candidates[0]["device"], "/dev/sda1")
        self.assertEqual(candidates[0]["fstype"], "vfat")
        self.assertEqual(candidates[0]["label"], "MUSIC")

    def test_superfloppy_filesystem(self) -> None:
        nodes = [disk("sdb", tran="usb", fstype="exfat")]
        candidates = _candidates(nodes)
        self.assertEqual([c["device"] for c in candidates], ["/dev/sdb"])
        self.assertEqual(candidates[0]["fstype"], "exfat")

    def test_sd_card_is_ignored(self) -> None:
        nodes = [disk("mmcblk0", children=[part("mmcblk0p1", fstype="ext4", label="root")])]
        self.assertEqual(_candidates(nodes), [])

    def test_existing_mountpoint_is_kept(self) -> None:
        nodes = [disk("sdc", tran="usb", children=[part("sdc1", mountpoint="/media/pi/MUSIC")])]
        candidates = _candidates(nodes)
        self.assertEqual(candidates[0]["mountpoint"], "/media/pi/MUSIC")

    def test_volume_display_and_fs_label(self) -> None:
        volume = Volume("/dev/sda1", "", "/media/MUSIC", "vfat")
        self.assertEqual(volume.display, "MUSIC")
        self.assertEqual(volume.name, "MUSIC")
        self.assertEqual(volume.fs_display, "FAT32")
        self.assertEqual(Volume("/dev/sda1", "我的音乐", "/media/x", "exfat").display, "我的音乐")


if __name__ == "__main__":
    unittest.main()
