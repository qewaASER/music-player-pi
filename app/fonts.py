"""Font discovery and caching.

The UI is localised in Chinese, so a CJK capable font is required.  Raspberry
Pi OS does not ship one by default; ``install.sh`` installs
``fonts-wqy-zenhei``.  Noto CJK, Windows/macOS system fonts and DejaVu are
used as fallbacks so that the app can also be previewed on a development
machine.
"""

from __future__ import annotations

import logging
import shutil
import subprocess
from pathlib import Path

from PIL import ImageFont

LOG = logging.getLogger(__name__)

REGULAR_CANDIDATES = (
    "/usr/share/fonts/truetype/wqy/wqy-zenhei.ttc",
    "/usr/share/fonts/truetype/wqy/wqy-microhei.ttc",
    "/usr/share/fonts/opentype/noto/NotoSansCJK-Regular.ttc",
    "/usr/share/fonts/truetype/noto/NotoSansCJK-Regular.ttc",
    "/usr/share/fonts/opentype/noto/NotoSansSC-Regular.otf",
    "/usr/share/fonts/truetype/dejavu/DejaVuSans.ttf",
    "/usr/share/fonts/truetype/liberation/LiberationSans-Regular.ttf",
    "C:/Windows/Fonts/msyh.ttc",
    "C:/Windows/Fonts/simhei.ttf",
    "C:/Windows/Fonts/arial.ttf",
    "/System/Library/Fonts/PingFang.ttc",
)

BOLD_CANDIDATES = (
    "/usr/share/fonts/opentype/noto/NotoSansCJK-Bold.ttc",
    "/usr/share/fonts/truetype/noto/NotoSansCJK-Bold.ttc",
    "/usr/share/fonts/truetype/wqy/wqy-zenhei.ttc",
    "/usr/share/fonts/truetype/dejavu/DejaVuSans-Bold.ttf",
    "C:/Windows/Fonts/msyhbd.ttc",
    "C:/Windows/Fonts/simhei.ttf",
    "C:/Windows/Fonts/arialbd.ttf",
    "/System/Library/Fonts/PingFang.ttc",
)


def _fc_match(pattern: str) -> str | None:
    """Ask fontconfig for a font file; returns None when unavailable."""
    if not shutil.which("fc-match"):
        return None
    try:
        out = subprocess.run(
            ["fc-match", "-f", "%{file}", pattern],
            capture_output=True,
            text=True,
            timeout=3,
            check=False,
        )
    except (OSError, subprocess.SubprocessError):
        return None
    path = out.stdout.strip()
    return path if path and Path(path).is_file() else None


def _first_existing(candidates: tuple[str, ...]) -> str | None:
    for item in candidates:
        if item and Path(item).is_file():
            return item
    return None


def find_fonts(regular: str = "", bold: str = "") -> tuple[str, str]:
    """Return ``(regular_path, bold_path)``, raising if nothing is usable."""
    reg = regular or _first_existing(REGULAR_CANDIDATES)
    if not reg:
        reg = _fc_match("Noto Sans CJK SC") or _fc_match("sans-serif:lang=zh-cn")
    if not reg:
        reg = _fc_match("sans-serif")
    if not reg:
        raise RuntimeError(
            "找不到可用字体，请安装 fonts-wqy-zenhei 或在配置文件中设置 font_regular"
        )

    bold_path = bold or _first_existing(BOLD_CANDIDATES)
    if not bold_path:
        bold_path = reg
    return reg, bold_path


def _face_index(path: str) -> int:
    """Pick the Simplified Chinese face of the Noto CJK collections."""
    name = Path(path).name
    if "NotoSansCJK" in name and name.endswith((".ttc", ".otc")):
        return 2  # JP, KR, SC, TC, HK
    return 0


class FontBook:
    """Caches ``ImageFont`` objects per (size, weight)."""

    def __init__(self, regular_path: str, bold_path: str):
        self.regular_path = regular_path
        self.bold_path = bold_path
        self._cache: dict[tuple[int, bool], ImageFont.FreeTypeFont] = {}

    def get(self, size: int, bold: bool = False) -> ImageFont.FreeTypeFont:
        key = (max(6, int(size)), bool(bold))
        font = self._cache.get(key)
        if font is not None:
            return font
        path = self.bold_path if bold else self.regular_path
        font = self._load(path, key[0])
        self._cache[key] = font
        return font

    @staticmethod
    def _load(path: str, size: int) -> ImageFont.FreeTypeFont:
        index = _face_index(path)
        try:
            return ImageFont.truetype(path, size, index=index)
        except (OSError, ValueError):
            try:
                return ImageFont.truetype(path, size)
            except OSError:
                LOG.warning("字体加载失败: %s，退回内置位图字体", path)
                return ImageFont.load_default()

    def describe(self) -> str:
        return f"{self.regular_path} (bold: {self.bold_path})"
