#!/usr/bin/env python3
"""Render every screen of the player to PNG, without any Raspberry Pi hardware.

Usage::

    python3 tools/preview.py --out preview
"""

from __future__ import annotations

import argparse
import sys
from dataclasses import dataclass
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from PIL import Image  # noqa: E402

from app.fonts import FontBook, find_fonts  # noqa: E402
from app.library import Entry  # noqa: E402
from app.ui import CalibrationView, Renderer, UiModel  # noqa: E402
from app.usb import Volume  # noqa: E402


@dataclass
class Nav:
    label: str
    path: str


def track(number: int, title: str, artist: str, duration: float, album: str = "叶惠美") -> Entry:
    name = f"{number:02d} - {title}.mp3"
    return Entry(
        path=f"/media/USB/周杰伦/叶惠美/{name}",
        name=name,
        is_dir=False,
        title=title,
        artist=artist,
        album=album,
        duration=duration,
        meta_loaded=True,
    )


def volume_entry(volume: Volume) -> Entry:
    return Entry(
        path=volume.mountpoint,
        name=volume.display,
        is_dir=True,
        title=volume.display,
        subtitle=f"U 盘 · {volume.fs_display}",
        meta_loaded=True,
    )


def album_entries() -> list[Entry]:
    return [
        track(1, "以父之名", "周杰伦", 342),
        track(2, "懦夫", "周杰伦", 228),
        track(3, "晴天", "周杰伦", 269),
        track(4, "三年二班", "周杰伦", 280),
        track(5, "东风破", "周杰伦", 315),
        track(6, "你听得到", "周杰伦", 230),
        track(7, "同一种调调", "周杰伦", 232),
        track(8, "她的睫毛", "周杰伦", 225),
    ]


def base_library_model(entries: list[Entry]) -> UiModel:
    volumes = [Volume("/dev/sda1", "MUSIC", "/media/USB", "vfat")]
    return UiModel(
        tab="library",
        volumes=volumes,
        nav=[Nav("音乐", "/media/USB"), Nav("周杰伦", "/media/USB/周杰伦"), Nav("叶惠美", "/media/USB/周杰伦/叶惠美")],
        entries=entries,
        item_count=f"{len(entries)} 首",
        scroll=0,
        queue_len=len(entries),
        index=2,
        playing_path=entries[2].path,
        now_title=entries[2].title,
        now_artist=entries[2].artist,
        now_album=entries[2].album,
        next_title=entries[3].title,
        pos=138.0,
        duration=entries[2].duration,
        paused=False,
        volume=68,
        clock="21:47",
    )


def scenes() -> list[tuple[str, UiModel]]:
    entries = album_entries()
    library = base_library_model(entries)

    toast = base_library_model(entries)
    toast.toast = "已挂载 MUSIC"

    now = base_library_model(entries)
    now.tab = "now"
    now.pos = 138.0
    now.paused = False

    volumes = [
        Volume("/dev/sda1", "MUSIC", "/media/USB", "vfat"),
        Volume("/dev/sdb1", "备份盘", "/media/备份盘", "exfat"),
    ]
    root = UiModel(
        tab="library",
        volumes=volumes,
        entries=[volume_entry(v) for v in volumes],
        item_count=f"{len(volumes)} 个设备",
        volume=68,
        clock="21:47",
    )

    settings = base_library_model(entries)
    settings.tab = "now"
    settings.settings_open = True
    settings.volume = 65
    settings.repeat = "all"
    settings.shuffle = True

    calibration = UiModel(
        calibration=CalibrationView(step=1, total=3, targets=((40, 84), (440, 84), (40, 236))),
    )

    empty = UiModel(tab="library", volume=68, clock="21:47")

    empty_folder = UiModel(
        tab="library",
        volumes=[Volume("/dev/sda1", "MUSIC", "/media/USB", "vfat")],
        nav=[Nav("音乐", "/media/USB"), Nav("空文件夹", "/media/USB/empty")],
        entries=[],
        item_count="0 首",
        volume=68,
        clock="21:47",
    )

    return [
        ("library", library),
        ("toast", toast),
        ("root", root),
        ("now_playing", now),
        ("settings", settings),
        ("calibration", calibration),
        ("empty_usb", empty),
        ("empty_folder", empty_folder),
    ]


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="渲染播放器界面预览图")
    parser.add_argument("--out", default=str(ROOT / "preview"), help="输出目录")
    parser.add_argument("--scale", type=int, default=2, help="额外输出的放大倍数")
    args = parser.parse_args(argv)

    out = Path(args.out)
    out.mkdir(parents=True, exist_ok=True)

    fonts = FontBook(*find_fonts())
    print(f"字体: {fonts.describe()}")
    renderer = Renderer(fonts)

    for name, model in scenes():
        image, regions = renderer.render(model)
        path = out / f"{name}.png"
        image.save(path)
        if args.scale > 1:
            big = image.resize((image.width * args.scale, image.height * args.scale), Image.NEAREST)
            big.save(out / f"{name}@{args.scale}x.png")
        print(f"{path}  ({len(regions)} 个点击区域)")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
