"""Pillow renderer for the 480x320 touch UI.

The renderer is deliberately stateless: :meth:`Renderer.render` receives a
:class:`UiModel` snapshot and returns an image plus a list of :class:`Region`
hit boxes.  Keeping the drawing code free of hardware allows the whole UI to
be previewed on a desktop (see ``tools/preview.py``).
"""

from __future__ import annotations

import math
from dataclasses import dataclass, field
from typing import Any, Optional, Sequence

from PIL import Image, ImageDraw

from app.fonts import FontBook

SCREEN_W = 480
SCREEN_H = 320

TOP_H = 30
HEADER_H = 20
BOTTOM_H = 82
LIST_TOP = TOP_H
LIST_BODY_TOP = LIST_TOP + HEADER_H
LIST_BOTTOM = SCREEN_H - BOTTOM_H
LIST_BODY_H = LIST_BOTTOM - LIST_BODY_TOP
ROW_H = 47

# --- palette (tuned for the rather dim TN panels of cheap 3.5" LCDs) -------
BG = (8, 11, 16)
CARD = (16, 21, 29)
CARD2 = (20, 26, 35)
LINE = (33, 43, 56)
TEXT = (238, 243, 249)
MUTED = (148, 161, 178)
DIM = (101, 114, 131)
ACCENT = (45, 212, 191)
ACCENT_DEEP = (13, 62, 57)
ACCENT_DARK = (18, 46, 43)
WARN = (255, 184, 76)
DANGER = (240, 112, 112)
ROW_ALT = (13, 17, 24)
ROW_PLAYING = (16, 42, 39)


def fmt_time(seconds: float | None) -> str:
    if not seconds or seconds < 0 or math.isnan(seconds) or math.isinf(seconds):
        return "0:00"
    total = int(seconds)
    hours, rem = divmod(total, 3600)
    minutes, secs = divmod(rem, 60)
    if hours:
        return f"{hours}:{minutes:02d}:{secs:02d}"
    return f"{minutes}:{secs:02d}"


@dataclass
class Region:
    """A rectangular tap target in screen coordinates."""

    name: str
    x: int
    y: int
    w: int
    h: int
    data: Any = None

    def hit(self, px: float, py: float) -> bool:
        return self.x <= px < self.x + self.w and self.y <= py < self.y + self.h


@dataclass
class CalibrationView:
    step: int
    total: int
    targets: Sequence[tuple[int, int]]


@dataclass
class UiModel:
    """Everything the renderer needs to draw one frame."""

    tab: str = "library"                 # library | now
    settings_open: bool = False

    volumes: list = field(default_factory=list)
    nav: list = field(default_factory=list)      # breadcrumb (objects with .label)
    entries: list = field(default_factory=list)  # objects with .is_dir/.title/.artist/.duration/.name
    item_count: str = ""
    scroll: float = 0.0

    queue_len: int = 0
    index: int = -1
    playing_path: str = ""
    now_title: str = ""
    now_artist: str = ""
    now_album: str = ""
    next_title: str = ""

    pos: float = 0.0
    duration: float = 0.0
    paused: bool = True
    volume: int = 70
    repeat: str = "off"                  # off | all | one
    shuffle: bool = False

    clock: str = ""
    busy: str = ""
    error: str = ""
    toast: str = ""
    calibration: Optional[CalibrationView] = None

    @property
    def has_track(self) -> bool:
        return bool(self.now_title)


class Renderer:
    def __init__(self, fonts: FontBook):
        self.fonts = fonts
        self.W = SCREEN_W
        self.H = SCREEN_H
        self._scratch = Image.new("RGB", (4, 4))
        self._scratch_draw = ImageDraw.Draw(self._scratch)

    # ------------------------------------------------------------------ #
    # public API
    # ------------------------------------------------------------------ #
    def render(self, m: UiModel) -> tuple[Image.Image, list[Region]]:
        img = Image.new("RGB", (self.W, self.H), BG)
        d = ImageDraw.Draw(img)
        regions: list[Region] = []

        if m.calibration is not None:
            self._draw_calibration(d, m, regions)
            return img, regions

        if m.settings_open:
            self._draw_settings(d, m, regions)
            if m.toast:
                self._draw_toast(img, m.toast, self.H - 52)
            return img, regions

        self._draw_topbar(d, m, regions)
        if m.tab == "now":
            self._draw_now_playing(img, d, m, regions)
        else:
            self._draw_library(img, d, m, regions)
        self._draw_bottom(d, m, regions)

        if m.error:
            self._draw_error(img, d, m.error)
        if m.toast:
            self._draw_toast(img, m.toast, LIST_BOTTOM - 42)
        return img, regions

    # ------------------------------------------------------------------ #
    # primitives
    # ------------------------------------------------------------------ #
    def _font(self, size: int, bold: bool = False):
        return self.fonts.get(size, bold)

    def _fit(self, text: str, font, max_w: float) -> str:
        if max_w <= 2:
            return ""
        if font.getlength(text) <= max_w:
            return text
        ellipsis = "…"
        lo, hi = 0, len(text)
        while lo < hi:
            mid = (lo + hi + 1) // 2
            if font.getlength(text[:mid] + ellipsis) <= max_w:
                lo = mid
            else:
                hi = mid - 1
        return text[:lo] + ellipsis

    def _text(
        self,
        d: ImageDraw.ImageDraw,
        xy: tuple[float, float],
        text: str,
        size: int = 14,
        bold: bool = False,
        color: tuple[int, int, int] = TEXT,
        anchor: str = "lm",
        max_w: float | None = None,
    ) -> float:
        if not text:
            return 0.0
        font = self._font(size, bold)
        if max_w is not None:
            text = self._fit(text, font, max_w)
        d.text(xy, text, font=font, fill=color, anchor=anchor)
        return font.getlength(text)

    def _wrap(self, text: str, font, max_w: float, max_lines: int = 2) -> list[str]:
        lines: list[str] = []
        remaining = text.strip()
        while remaining and len(lines) < max_lines:
            if font.getlength(remaining) <= max_w:
                lines.append(remaining)
                remaining = ""
                break
            lo, hi = 0, len(remaining)
            while lo < hi:
                mid = (lo + hi + 1) // 2
                if font.getlength(remaining[:mid]) <= max_w:
                    lo = mid
                else:
                    hi = mid - 1
            cut = max(1, lo)
            space = remaining.rfind(" ", 0, cut)
            if space > cut // 2:
                cut = space
            lines.append(remaining[:cut].rstrip())
            remaining = remaining[cut:].lstrip()
        if remaining and lines:
            lines[-1] = self._fit(lines[-1] + remaining, font, max_w)
        return lines or [""]

    def _rrect(self, d, box, radius, fill=None, outline=None, width=1):
        try:
            d.rounded_rectangle(box, radius=radius, fill=fill, outline=outline, width=width)
        except (AttributeError, TypeError):  # Pillow < 8.2
            x0, y0, x1, y1 = box
            if fill:
                d.rectangle((x0 + radius, y0, x1 - radius, y1), fill=fill)
                d.rectangle((x0, y0 + radius, x1, y1 - radius), fill=fill)
                d.pieslice((x0, y0, x0 + 2 * radius, y0 + 2 * radius), 180, 270, fill=fill)
                d.pieslice((x1 - 2 * radius, y0, x1, y0 + 2 * radius), 270, 360, fill=fill)
                d.pieslice((x0, y1 - 2 * radius, x0 + 2 * radius, y1), 90, 180, fill=fill)
                d.pieslice((x1 - 2 * radius, y1 - 2 * radius, x1, y1), 0, 90, fill=fill)

    # ------------------------------------------------------------------ #
    # icons
    # ------------------------------------------------------------------ #
    def _icon_note(self, d, cx, cy, size, color):
        s = size / 2.0
        # head, stem and a slim flag
        d.ellipse((cx - s * 0.95, cy + s * 0.34, cx - s * 0.05, cy + s * 1.02), fill=color)
        d.rectangle((cx - s * 0.25, cy - s * 0.95, cx - s * 0.02, cy + s * 0.62), fill=color)
        d.polygon(
            [
                (cx - s * 0.28, cy - s * 0.95),
                (cx + s * 0.85, cy - s * 0.5),
                (cx + s * 0.85, cy - s * 0.05),
                (cx - s * 0.28, cy - s * 0.5),
            ],
            fill=color,
        )

    def _icon_folder(self, d, cx, cy, w, h, color):
        x0, y0 = cx - w / 2, cy - h / 2
        d.rectangle((x0, y0 + 1, x0 + w * 0.45, y0 + 5), fill=color)
        self._rrect(d, (x0, y0 + 4, x0 + w, y0 + h), 2, fill=color)

    def _icon_chevron(self, d, cx, cy, size, color, left=False, width=2):
        if left:
            d.line((cx + size * 0.4, cy - size, cx - size * 0.5, cy), fill=color, width=width)
            d.line((cx - size * 0.5, cy, cx + size * 0.4, cy + size), fill=color, width=width)
        else:
            d.line((cx - size * 0.4, cy - size, cx + size * 0.5, cy), fill=color, width=width)
            d.line((cx + size * 0.5, cy, cx - size * 0.4, cy + size), fill=color, width=width)

    def _icon_speaker(self, d, cx, cy, size, color):
        s = size / 2.0
        d.polygon(
            [
                (cx - s, cy - s * 0.45),
                (cx - s * 0.45, cy - s * 0.45),
                (cx + s * 0.15, cy - s * 0.95),
                (cx + s * 0.15, cy + s * 0.95),
                (cx - s * 0.45, cy + s * 0.45),
                (cx - s, cy + s * 0.45),
            ],
            fill=color,
        )
        d.arc((cx - s * 0.1, cy - s * 0.8, cx + s * 1.6, cy + s * 0.8), -55, 55, fill=color, width=2)

    def _icon_menu(self, d, cx, cy, color):
        for dy in (-6, 0, 6):
            d.rounded_rectangle((cx - 8, cy + dy - 1, cx + 8, cy + dy + 1), radius=1, fill=color)

    def _icon_usb(self, d, cx, cy, scale, color):
        w, h = 42 * scale, 52 * scale
        x0, y0 = cx - w / 2, cy - h / 2 + 12 * scale
        self._rrect(d, (x0, y0, x0 + w, y0 + h), 7 * scale, outline=color, width=2)
        plug_w = 18 * scale
        d.rectangle((cx - plug_w / 2, y0 - 11 * scale, cx + plug_w / 2, y0 + 2), outline=color, width=2)
        for dx in (-4, 4):
            d.line(
                (cx + dx * scale, y0 - 8 * scale, cx + dx * scale, y0 - 3 * scale),
                fill=color,
                width=max(1, int(2 * scale)),
            )

    # ------------------------------------------------------------------ #
    # top bar
    # ------------------------------------------------------------------ #
    def _draw_topbar(self, d, m: UiModel, regions: list[Region]):
        d.rectangle((0, 0, self.W, TOP_H), fill=CARD)
        d.line((0, TOP_H - 1, self.W, TOP_H - 1), fill=LINE)

        x = 14.0
        for key, label in (("library", "曲目"), ("now", "播放中")):
            active = m.tab == key
            color = ACCENT if active else MUTED
            width = self._text(d, (x, TOP_H / 2), label, 15, bold=True, color=color, anchor="lm")
            regions.append(Region(f"tab_{key}", int(x) - 8, 0, int(width) + 16, TOP_H))
            if active:
                self._rrect(d, (x - 4, TOP_H - 4, x + width + 4, TOP_H - 2), 1, fill=ACCENT)
            x += width + 26

        if m.clock:
            self._text(d, (190, TOP_H / 2), m.clock, 12, color=DIM, anchor="lm")

        # volume + menu on the right
        self._icon_speaker(d, self.W - 96, TOP_H / 2, 15, MUTED)
        self._text(d, (self.W - 84, TOP_H / 2), f"{m.volume}%", 12, color=MUTED, anchor="lm")
        regions.append(Region("settings", self.W - 112, 0, 70, TOP_H))

        self._icon_menu(d, self.W - 22, TOP_H / 2, MUTED)
        regions.append(Region("settings", self.W - 42, 0, 38, TOP_H))

    # ------------------------------------------------------------------ #
    # library
    # ------------------------------------------------------------------ #
    def _draw_library(self, img: Image.Image, d, m: UiModel, regions: list[Region]):
        hy = LIST_TOP
        d.rectangle((0, hy, self.W, hy + HEADER_H), fill=(13, 17, 24))
        d.line((0, hy + HEADER_H - 1, self.W, hy + HEADER_H - 1), fill=LINE)

        if m.nav:
            current = m.nav[-1]
            self._icon_chevron(d, 18, hy + HEADER_H / 2, 5, MUTED, left=True)
            regions.append(Region("up", 0, hy, 40, HEADER_H))
            self._text(
                d,
                (38, hy + HEADER_H / 2),
                str(getattr(current, "label", current)),
                13,
                bold=True,
                color=TEXT,
                max_w=self.W - 130,
            )
        else:
            self._text(d, (14, hy + HEADER_H / 2), "存储设备", 13, bold=True, color=TEXT)

        if m.item_count:
            self._text(d, (self.W - 14, hy + HEADER_H / 2), m.item_count, 10, color=DIM, anchor="rm")

        if m.busy:
            self._text(d, (self.W / 2, (LIST_BODY_TOP + LIST_BOTTOM) / 2), m.busy, 14, color=MUTED, anchor="mm")
            return

        if not m.volumes and not m.nav:
            self._draw_empty_usb(d)
            return
        if not m.entries:
            self._draw_empty_folder(d)
            return

        body_h = LIST_BODY_H
        content_h = len(m.entries) * ROW_H
        max_scroll = max(0, content_h - body_h)
        scroll = min(max(0.0, m.scroll), float(max_scroll))

        layer = Image.new("RGB", (self.W, body_h), BG)
        ld = ImageDraw.Draw(layer)

        first = max(0, int(scroll // ROW_H))
        for i in range(first, len(m.entries)):
            y = i * ROW_H - scroll
            if y >= body_h:
                break
            if y + ROW_H <= 0:
                continue
            self._draw_row(ld, m, m.entries[i], i, y, regions, body_h)

        img.paste(layer, (0, LIST_BODY_TOP))

        if max_scroll > 0:
            track_x = self.W - 3
            d.rectangle((track_x, LIST_BODY_TOP + 2, track_x + 1, LIST_BOTTOM - 2), fill=(24, 31, 42))
            thumb_h = max(26, int(body_h * body_h / content_h))
            thumb_y = LIST_BODY_TOP + 2 + int((body_h - 4 - thumb_h) * (scroll / max_scroll))
            self._rrect(d, (track_x - 1, thumb_y, track_x + 2, thumb_y + thumb_h), 1.5, fill=(58, 73, 91))
        return

    def _draw_row(self, ld, m: UiModel, entry, index: int, y: float, regions: list[Region], body_h: int):
        is_dir = bool(getattr(entry, "is_dir", False))
        path = getattr(entry, "path", "")
        playing = (not is_dir) and path and path == m.playing_path
        cy = y + ROW_H / 2

        if playing:
            ld.rectangle((0, y, self.W, y + ROW_H), fill=ROW_PLAYING)
            ld.rectangle((0, y, 3, y + ROW_H), fill=ACCENT)
        else:
            ld.rectangle((0, y, self.W, y + ROW_H), fill=ROW_ALT if index % 2 else BG)

        icon_color = ACCENT if playing else (MUTED if is_dir else DIM)
        if is_dir:
            self._icon_folder(ld, 26, cy, 20, 15, icon_color)
        else:
            self._icon_note(ld, 26, cy, 14, icon_color)

        title = str(getattr(entry, "title", "") or getattr(entry, "name", ""))
        subtitle = ""
        if is_dir:
            subtitle = str(getattr(entry, "subtitle", "") or "文件夹")
        else:
            artist = str(getattr(entry, "artist", "") or "")
            subtitle = artist or "未知艺术家"

        title_color = ACCENT if playing else TEXT
        self._text(ld, (46, y + 16), title, 16, bold=playing, color=title_color, max_w=self.W - 110)
        self._text(ld, (46, y + 34), subtitle, 11.5, color=MUTED, max_w=self.W - 150)

        if is_dir:
            self._icon_chevron(ld, self.W - 22, cy, 5, DIM)
        else:
            duration = float(getattr(entry, "duration", 0.0) or 0.0)
            if duration > 0:
                self._text(ld, (self.W - 16, y + 34), fmt_time(duration), 11, color=DIM, anchor="rm")

        ld.line((46, y + ROW_H - 1, self.W - 14, y + ROW_H - 1), fill=(24, 30, 40))

        top = LIST_BODY_TOP + y
        bottom = min(top + ROW_H, LIST_BOTTOM)
        top = max(top, LIST_BODY_TOP)
        if bottom - top > 4:
            regions.append(Region("row", 0, int(top), self.W, int(bottom - top), index))

    def _draw_empty_usb(self, d):
        cy = (LIST_BODY_TOP + LIST_BOTTOM) / 2
        self._icon_usb(d, self.W / 2, cy - 34, 1.0, (58, 72, 88))
        self._text(d, (self.W / 2, cy + 22), "请插入 U 盘", 17, bold=True, color=TEXT, anchor="mm")
        self._text(
            d,
            (self.W / 2, cy + 50),
            "插入后自动挂载并读取曲目",
            12,
            color=MUTED,
            anchor="mm",
        )
        self._text(d, (self.W / 2, cy + 70), "支持 FAT32 / exFAT / NTFS", 11, color=DIM, anchor="mm")

    def _draw_empty_folder(self, d):
        cy = (LIST_BODY_TOP + LIST_BOTTOM) / 2
        self._icon_note(d, self.W / 2, cy - 24, 34, (52, 66, 80))
        self._text(d, (self.W / 2, cy + 26), "这个文件夹里没有音乐", 14, color=MUTED, anchor="mm")

    # ------------------------------------------------------------------ #
    # now playing
    # ------------------------------------------------------------------ #
    def _draw_now_playing(self, img, d, m: UiModel, regions: list[Region]):
        if not m.has_track:
            cy = (LIST_BODY_TOP + LIST_BOTTOM) / 2
            self._icon_note(d, self.W / 2, cy - 30, 44, (52, 66, 80))
            self._text(d, (self.W / 2, cy + 30), "还没有在播放", 16, bold=True, color=TEXT, anchor="mm")
            self._text(d, (self.W / 2, cy + 56), "在「曲目」里点一首歌开始播放", 12, color=MUTED, anchor="mm")
            return

        size = 128
        ax, ay = 20, 44
        self._rrect(d, (ax, ay, ax + size, ay + size), 12, fill=CARD2, outline=LINE, width=1)
        cx, cy = ax + size / 2, ay + size / 2
        for r in (52, 44, 36):
            d.ellipse((cx - r, cy - r, cx + r, cy + r), outline=(30, 40, 52), width=1)
        self._icon_note(d, cx, cy, 40, ACCENT if not m.paused else (70, 96, 104))

        tx = ax + size + 20
        max_w = self.W - tx - 16
        font = self._font(18, True)
        lines = self._wrap(m.now_title, font, max_w, max_lines=2)
        ty = 52.0
        for line in lines:
            d.text((tx, ty), line, font=font, fill=TEXT, anchor="lm")
            ty += 23
        ty += 4
        self._text(d, (tx, ty), m.now_artist or "未知艺术家", 13, color=MUTED, max_w=max_w)
        ty += 20
        if m.now_album:
            self._text(d, (tx, ty), m.now_album, 11, color=DIM, max_w=max_w)
            ty += 20
        if m.queue_len:
            self._text(d, (tx, ty), f"第 {max(1, m.index + 1)} / {m.queue_len} 首", 10, color=DIM)

        d.line((20, LIST_BOTTOM - 42, self.W - 20, LIST_BOTTOM - 42), fill=(25, 33, 43))
        label = "下一首" if m.next_title else "播放列表结束"
        self._text(d, (20, LIST_BOTTOM - 28), label, 10, color=DIM)
        if m.next_title:
            self._text(d, (68, LIST_BOTTOM - 28), m.next_title, 11, color=MUTED, max_w=self.W - 92)

    # ------------------------------------------------------------------ #
    # bottom transport bar
    # ------------------------------------------------------------------ #
    def _draw_bottom(self, d, m: UiModel, regions: list[Region]):
        top = LIST_BOTTOM
        d.rectangle((0, top, self.W, self.H), fill=CARD)
        d.line((0, top, self.W, top), fill=LINE)

        sx0, sx1 = 16.0, self.W - 16.0
        sy = top + 10
        self._rrect(d, (sx0, sy, sx1, sy + 5), 2.5, fill=(33, 43, 57))
        frac = 0.0
        if m.duration > 0:
            frac = max(0.0, min(1.0, m.pos / m.duration))
        if frac > 0:
            self._rrect(d, (sx0, sy, sx0 + max(8.0, (sx1 - sx0) * frac), sy + 5), 2.5, fill=ACCENT)
        if m.duration > 0:
            kx = sx0 + (sx1 - sx0) * frac
            d.ellipse((kx - 5, sy + 2.5 - 5, kx + 5, sy + 2.5 + 5), fill=TEXT, outline=ACCENT, width=2)
        regions.append(Region("seek", 6, top + 1, self.W - 12, 24))

        self._text(d, (16, top + 27), fmt_time(m.pos), 11, color=MUTED)
        self._text(d, (self.W - 16, top + 27), fmt_time(m.duration), 11, color=MUTED, anchor="rm")

        cy = top + 56
        # previous / next
        d.ellipse((146 - 19, cy - 19, 146 + 19, cy + 19), fill=CARD2)
        d.rectangle((131, cy - 8, 134, cy + 8), fill=TEXT)
        d.polygon([(143, cy - 8), (143, cy + 8), (134, cy)], fill=TEXT)
        regions.append(Region("prev", 146 - 25, cy - 25, 50, 50))

        d.ellipse((334 - 19, cy - 19, 334 + 19, cy + 19), fill=CARD2)
        d.rectangle((334, cy - 8, 337, cy + 8), fill=TEXT)
        d.polygon([(325, cy - 8), (325, cy + 8), (334, cy)], fill=TEXT)
        regions.append(Region("next", 334 - 25, cy - 25, 50, 50))

        # play / pause
        active = m.queue_len > 0
        d.ellipse((240 - 25, cy - 25, 240 + 25, cy + 25), fill=ACCENT if active else (38, 50, 60))
        icon_color = (7, 12, 14) if active else (120, 135, 150)
        if m.paused:
            d.polygon([(233, cy - 11), (233, cy + 11), (253, cy)], fill=icon_color)
        else:
            d.rounded_rectangle((231, cy - 10, 237, cy + 10), radius=1.5, fill=icon_color)
            d.rounded_rectangle((243, cy - 10, 249, cy + 10), radius=1.5, fill=icon_color)
        regions.append(Region("play", 240 - 30, cy - 30, 60, 60))

        # shuffle / repeat pills
        shuffle_active = bool(m.shuffle)
        self._pill(d, 12, cy - 13, 56, 26, "随机", shuffle_active)
        regions.append(Region("shuffle", 6, cy - 18, 68, 36))

        repeat_label = {"off": "循环关", "all": "列表循环", "one": "单曲循环"}.get(m.repeat, "循环关")
        repeat_active = m.repeat in ("all", "one")
        self._pill(d, self.W - 68, cy - 13, 56, 26, repeat_label, repeat_active)
        regions.append(Region("repeat", self.W - 74, cy - 18, 68, 36))

    def _pill(self, d, x, y, w, h, label, active):
        if active:
            self._rrect(d, (x, y, x + w, y + h), h / 2, fill=ACCENT_DEEP, outline=ACCENT, width=1)
            color = ACCENT
        else:
            self._rrect(d, (x, y, x + w, y + h), h / 2, fill=CARD2)
            color = DIM
        self._text(d, (x + w / 2, y + h / 2), label, 11, color=color, anchor="mm", max_w=w - 8)

    # ------------------------------------------------------------------ #
    # settings
    # ------------------------------------------------------------------ #
    def _draw_settings(self, d, m: UiModel, regions: list[Region]):
        d.rectangle((0, 0, self.W, self.H), fill=BG)
        d.rectangle((0, 0, self.W, 38), fill=CARD)
        d.line((0, 37, self.W, 37), fill=LINE)
        self._text(d, (16, 19), "设置", 17, bold=True, color=TEXT)
        self._x_icon(d, self.W - 22, 19, 8, MUTED)
        regions.append(Region("settings_close", self.W - 44, 0, 44, 38))

        y = 41
        row_h = 34
        vol = max(0, min(100, m.volume))
        rows = [
            ("vol", "音量", None),
            ("repeat", "循环模式", {"off": "关闭", "all": "列表循环", "one": "单曲循环"}.get(m.repeat, "关闭")),
            ("shuffle", "随机播放", None),
            ("rescan", "重新扫描 U 盘", ""),
            ("calibrate", "校准触摸", ""),
            ("shutdown", "关机", ""),
            ("reboot", "重启", ""),
            ("close", "关闭", ""),
        ]
        for key, label, value in rows:
            cy = y + row_h / 2
            self._text(d, (16, cy), label, 13, color=TEXT)
            if key == "vol":
                track_x0, track_x1 = 118.0, 366.0
                self._rrect(d, (track_x0, cy - 3, track_x1, cy + 3), 3, fill=(33, 43, 57))
                kx = track_x0 + (track_x1 - track_x0) * vol / 100.0
                self._rrect(d, (track_x0, cy - 3, max(track_x0 + 8, kx), cy + 3), 3, fill=ACCENT)
                d.ellipse((kx - 7, cy - 7, kx + 7, cy + 7), fill=TEXT, outline=ACCENT, width=2)
                self._text(d, (self.W - 16, cy), f"{vol}%", 12, color=MUTED, anchor="rm")
                regions.append(Region("vol_slider", int(track_x0) - 12, y, int(track_x1 - track_x0) + 24, row_h, (track_x0, track_x1)))
            elif key == "shuffle":
                self._toggle(d, self.W - 52, cy, bool(m.shuffle))
                regions.append(Region("shuffle_row", self.W - 60, y, 52, row_h))
            elif key in ("repeat",):
                self._text(d, (self.W - 16, cy), value or "", 12, color=ACCENT if m.repeat != "off" else MUTED, anchor="rm")
                regions.append(Region("repeat_row", 0, y, self.W, row_h))
            elif key == "close":
                self._text(d, (self.W - 16, cy), "返回播放", 12, color=MUTED, anchor="rm")
                regions.append(Region("close_settings", 0, y, self.W, row_h))
            else:
                if value:
                    self._text(d, (self.W - 16, cy), value, 12, color=MUTED, anchor="rm")
                else:
                    self._icon_chevron(d, self.W - 20, cy, 4, DIM)
                regions.append(Region(key, 0, y, self.W, row_h))
            d.line((16, y + row_h - 1, self.W - 16, y + row_h - 1), fill=(26, 33, 43))
            y += row_h

    def _toggle(self, d, x, cy, on: bool):
        w, h = 38, 22
        x0, y0 = x, cy - h / 2
        if on:
            self._rrect(d, (x0, y0, x0 + w, y0 + h), h / 2, fill=ACCENT_DEEP, outline=ACCENT, width=1)
            d.ellipse((x0 + w - h + 3, y0 + 3, x0 + w - 3, y0 + h - 3), fill=ACCENT)
        else:
            self._rrect(d, (x0, y0, x0 + w, y0 + h), h / 2, fill=(36, 46, 58))
            d.ellipse((x0 + 3, y0 + 3, x0 + h - 3, y0 + h - 3), fill=(120, 134, 149))

    def _x_icon(self, d, cx, cy, size, color):
        d.line((cx - size, cy - size, cx + size, cy + size), fill=color, width=2)
        d.line((cx - size, cy + size, cx + size, cy - size), fill=color, width=2)

    # ------------------------------------------------------------------ #
    # calibration
    # ------------------------------------------------------------------ #
    def _draw_calibration(self, d, m: UiModel, regions: list[Region]):
        cal = m.calibration
        assert cal is not None
        d.rectangle((0, 0, self.W, self.H), fill=(6, 9, 13))
        self._text(d, (self.W / 2, 26), "触摸校准", 17, bold=True, color=TEXT, anchor="mm")
        self._text(
            d,
            (self.W / 2, 52),
            f"请点击十字中心（{max(1, cal.step + 1)}/{cal.total}）",
            13,
            color=MUTED,
            anchor="mm",
        )

        tx, ty = cal.targets[min(cal.step, len(cal.targets) - 1)]

        d.ellipse((tx - 24, ty - 24, tx + 24, ty + 24), outline=(44, 58, 72), width=2)
        d.ellipse((tx - 11, ty - 11, tx + 11, ty + 11), outline=ACCENT, width=2)
        d.line((tx - 34, ty, tx + 34, ty), fill=ACCENT, width=1)
        d.line((tx, ty - 34, tx, ty + 34), fill=ACCENT, width=1)
        regions.append(Region("cal_point", 0, 0, self.W, self.H))

        # Escape hatch: works even when the current mapping is badly wrong.
        self._rrect(d, (12, self.H - 44, 112, self.H - 12), 16, fill=CARD2, outline=LINE, width=1)
        self._text(d, (62, self.H - 28), "跳过校准", 11, color=MUTED, anchor="mm")
        regions.append(Region("cal_skip", 12, self.H - 44, 100, 32))

        # The cancel button must be the topmost region.
        self._x_icon(d, self.W - 24, 22, 8, MUTED)
        regions.append(Region("cal_cancel", self.W - 50, 0, 50, 44))

        dot_y = self.H - 24
        total_w = cal.total * 18
        for i in range(cal.total):
            cx = self.W / 2 - total_w / 2 + 9 + i * 18
            if i < cal.step:
                d.ellipse((cx - 4, dot_y - 4, cx + 4, dot_y + 4), fill=ACCENT)
            else:
                d.ellipse((cx - 4, dot_y - 4, cx + 4, dot_y + 4), outline=MUTED, width=1)

        self._text(d, (self.W / 2, self.H - 48), "按顺序点击三个十字，即可完成校准", 10, color=DIM, anchor="mm")

    # ------------------------------------------------------------------ #
    # overlays
    # ------------------------------------------------------------------ #
    def _draw_toast(self, img: Image.Image, text: str, y: float):
        font = self._font(13)
        width = min(self.W - 20, int(font.getlength(text)) + 30)
        height = 32
        x = (self.W - width) / 2
        box = Image.new("RGBA", (width, height), (0, 0, 0, 0))
        bd = ImageDraw.Draw(box)
        bd.rounded_rectangle((0, 0, width - 1, height - 1), radius=9, fill=(30, 41, 54, 240), outline=(62, 82, 100, 255), width=1)
        img.paste(box, (int(x), int(y)), box)
        d = ImageDraw.Draw(img)
        self._text(d, (self.W / 2, y + height / 2), text, 13, color=TEXT, anchor="mm", max_w=width - 20)

    def _draw_error(self, img, d, message: str):
        d.rectangle((0, LIST_TOP, self.W, LIST_TOP + 26), fill=(78, 30, 34))
        self._text(d, (12, LIST_TOP + 13), message, 11, color=(255, 214, 214), max_w=self.W - 24)
