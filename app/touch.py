"""Touch input: kernel evdev (ads7846) or raw XPT2046 over spidev.

The recommended path is the kernel ``ads7846`` driver (loaded by the display
overlay).  It exposes a normal ``/dev/input/eventN`` device, handles the
pen-down interrupt and debouncing, and is far more reliable than bit-banging
the controller from user space.

Raw spidev access is kept as a fallback for boards whose PENIRQ line is not
wired to GPIO 17.
"""

from __future__ import annotations

import json
import logging
import math
import os
import select
import struct
import threading
import time
from dataclasses import dataclass
from pathlib import Path

LOG = logging.getLogger(__name__)

EV_SYN = 0x00
EV_KEY = 0x01
EV_ABS = 0x03
SYN_REPORT = 0x00
BTN_TOUCH = 0x14A
ABS_X = 0x00
ABS_Y = 0x01
ABS_PRESSURE = 0x18
ABS_MT_POSITION_X = 0x35
ABS_MT_POSITION_Y = 0x36


@dataclass
class TouchEvent:
    kind: str  # down | move | up
    x: int
    y: int
    t: float


@dataclass
class TouchMap:
    """Affine raw -> screen mapping (handles swap, rotation and scaling)."""

    a: float = 1.0
    b: float = 0.0
    c: float = 0.0
    d: float = 0.0
    e: float = 1.0
    f: float = 0.0

    def apply(self, x: float, y: float) -> tuple[float, float]:
        return (self.a * x + self.b * y + self.c, self.d * x + self.e * y + self.f)

    def to_dict(self) -> dict:
        return {"a": self.a, "b": self.b, "c": self.c, "d": self.d, "e": self.e, "f": self.f}

    @classmethod
    def from_dict(cls, data: dict) -> "TouchMap":
        values = {k: float(data[k]) for k in ("a", "b", "c", "d", "e", "f")}
        if not all(math.isfinite(v) for v in values.values()):
            raise ValueError("校准数据包含非法数值")
        return cls(**values)

    @classmethod
    def load(cls, path: str | os.PathLike[str]) -> "TouchMap":
        try:
            with open(path, "r", encoding="utf-8") as fh:
                return cls.from_dict(json.load(fh))
        except FileNotFoundError:
            return cls()
        except (OSError, ValueError, KeyError, TypeError) as exc:
            LOG.warning("触摸校准数据无效 (%s)，使用默认映射", exc)
            return cls()

    def save(self, path: str | os.PathLike[str]) -> None:
        target = Path(path)
        target.parent.mkdir(parents=True, exist_ok=True)
        tmp = target.with_suffix(".tmp")
        with open(tmp, "w", encoding="utf-8") as fh:
            json.dump(self.to_dict(), fh, indent=2)
        os.replace(tmp, target)

    @classmethod
    def from_points(cls, points: list[tuple[float, float, float, float]]) -> "TouchMap":
        """Build the mapping from three ``(raw_x, raw_y, screen_x, screen_y)`` points."""
        if len(points) < 3:
            raise ValueError("需要三个校准点")
        (x1, y1, s1x, s1y), (x2, y2, s2x, s2y), (x3, y3, s3x, s3y) = points[:3]

        det = x1 * (y2 - y3) - y1 * (x2 - x3) + (x2 * y3 - x3 * y2)
        if abs(det) < 1.0:
            raise ValueError("校准点过于接近")

        def solve(s1: float, s2: float, s3: float) -> tuple[float, float, float]:
            a = (s1 * (y2 - y3) - y1 * (s2 - s3) + (s2 * y3 - y2 * s3)) / det
            b = (x1 * (s2 - s3) - s1 * (x2 - x3) + (x2 * s3 - s2 * x3)) / det
            c = (x1 * (y2 * s3 - s2 * y3) - y1 * (x2 * s3 - s2 * x3) + s1 * (x2 * y3 - y2 * x3)) / det
            return a, b, c

        a, b, c = solve(s1x, s2x, s3x)
        d, e, f = solve(s1y, s2y, s3y)
        mapping = cls(a, b, c, d, e, f)

        # Sanity checks: the mapping must be invertible and roughly in range.
        for rx, ry, sx, sy in points[:3]:
            px, py = mapping.apply(rx, ry)
            if abs(px - sx) > 40 or abs(py - sy) > 40:
                raise ValueError("校准结果偏差过大")
        scale_x = math.hypot(a, b)
        scale_y = math.hypot(d, e)
        if not (1e-5 < scale_x < 60 and 1e-5 < scale_y < 60):
            raise ValueError("校准结果超出合理范围")
        return mapping


class TouchSource(threading.Thread):
    def __init__(self, cfg, out_queue):
        super().__init__(name="touch", daemon=True)
        self.cfg = cfg
        self.out = out_queue
        self._stop = threading.Event()

    def stop(self) -> None:
        self._stop.set()

    def _emit(self, kind: str, x: int, y: int) -> None:
        self.out.put(("touch", TouchEvent(kind, int(x), int(y), time.monotonic())))


# --------------------------------------------------------------------------- #
# evdev
# --------------------------------------------------------------------------- #
class EvdevTouch(TouchSource):
    EVENT_FMT = "llHHi" if struct.calcsize("l") == 8 else "iiHHi"
    EVENT_SIZE = struct.calcsize(EVENT_FMT)

    def __init__(self, cfg, out_queue, device: str):
        super().__init__(cfg, out_queue)
        self.device = device
        self.fd = -1
        self.name = ""

    @staticmethod
    def find_device() -> str | None:
        base = Path("/sys/class/input")
        try:
            events = sorted(base.glob("event*"), key=lambda p: int(p.name[5:] or 0))
        except OSError:
            return None
        for event in events:
            try:
                name = (event / "device" / "name").read_text(encoding="utf-8", errors="replace").strip()
            except OSError:
                continue
            low = name.lower()
            if any(key in low for key in ("xpt2046", "ads7846", "touchscreen", "touch", "pen")):
                return f"/dev/input/{event.name}"
        return None

    def run(self) -> None:
        try:
            self.fd = os.open(self.device, os.O_RDONLY | os.O_NONBLOCK)
        except OSError as exc:
            LOG.error("无法打开触摸设备 %s: %s", self.device, exc)
            return
        try:
            self.name = (Path("/sys/class/input") / Path(self.device).name / "device" / "name").read_text(
                encoding="utf-8", errors="replace"
            ).strip()
        except OSError:
            self.name = self.device
        LOG.info("触摸设备: %s (%s)", self.device, self.name)

        touching = False
        emitted_down = False
        x = y = 0
        have_pos = False
        dirty = False

        while not self._stop.is_set():
            try:
                ready, _, _ = select.select([self.fd], [], [], 0.2)
            except (OSError, ValueError):
                break
            if not ready:
                continue
            try:
                data = os.read(self.fd, self.EVENT_SIZE * 64)
            except BlockingIOError:
                continue
            except OSError:
                break
            for offset in range(0, len(data) - self.EVENT_SIZE + 1, self.EVENT_SIZE):
                _, _, etype, code, value = struct.unpack_from(self.EVENT_FMT, data, offset)
                if etype == EV_KEY and code == BTN_TOUCH:
                    if value and not touching:
                        touching = True
                        emitted_down = False
                        dirty = True
                    elif not value and touching:
                        touching = False
                        if emitted_down:
                            self._emit("up", x, y)
                        emitted_down = False
                        dirty = False
                elif etype == EV_ABS:
                    if code == ABS_X:
                        x = value
                        have_pos = True
                        dirty = True
                    elif code == ABS_Y:
                        y = value
                        have_pos = True
                        dirty = True
                    elif code in (ABS_MT_POSITION_X, ABS_MT_POSITION_Y, ABS_PRESSURE):
                        dirty = True
                elif etype == EV_SYN and code == SYN_REPORT:
                    if touching and have_pos and dirty:
                        self._emit("move" if emitted_down else "down", x, y)
                        emitted_down = True
                        dirty = False
        try:
            os.close(self.fd)
        except OSError:
            pass

    @property
    def alive(self) -> bool:
        return self.is_alive()


# --------------------------------------------------------------------------- #
# raw XPT2046 over spidev
# --------------------------------------------------------------------------- #
class SpidevTouch(TouchSource):
    CMD_X = 0xD0
    CMD_Y = 0x90
    CMD_Z1 = 0xB0

    def __init__(self, cfg, out_queue):
        super().__init__(cfg, out_queue)
        self.spi = None

    def _read(self, command: int) -> int:
        assert self.spi is not None
        resp = self.spi.xfer2([command, 0x00, 0x00])
        return ((resp[1] << 8) | resp[2]) >> 3

    def run(self) -> None:
        try:
            import spidev  # type: ignore
        except ImportError:
            LOG.error("spidev 未安装，无法使用 spidev 触摸后端 (apt install python3-spidev)")
            return
        try:
            self.spi = spidev.SpiDev()
            self.spi.open(self.cfg.touch_spi_bus, self.cfg.touch_spi_cs)
            self.spi.mode = 0
            self.spi.max_speed_hz = self.cfg.touch_spi_speed
        except (OSError, ValueError) as exc:
            LOG.error("打开 spidev%d.%d 失败: %s", self.cfg.touch_spi_bus, self.cfg.touch_spi_cs, exc)
            return

        threshold = max(1, self.cfg.touch_spi_threshold)
        pressed = False
        hit_count = 0
        last = (0, 0)
        LOG.info("触摸设备: spidev%d.%d (XPT2046 轮询)", self.cfg.touch_spi_bus, self.cfg.touch_spi_cs)
        try:
            while not self._stop.is_set():
                z = self._read(self.CMD_Z1)
                if threshold <= z <= 4000:
                    hit_count = min(hit_count + 1, 3)
                else:
                    hit_count = 0
                if hit_count >= 2:
                    x = self._read(self.CMD_X)
                    y = self._read(self.CMD_Y)
                    last = (x, y)
                    if not pressed:
                        self._emit("down", x, y)
                        pressed = True
                    else:
                        self._emit("move", x, y)
                elif pressed:
                    pressed = False
                    self._emit("up", *last)
                time.sleep(0.02)
        finally:
            try:
                self.spi.close()
            except Exception:  # noqa: BLE001
                pass


def create_touch(cfg, out_queue) -> TouchSource | None:
    """Instantiate the configured touch backend (not started yet)."""
    backend = cfg.touch_backend
    if backend == "none":
        return None

    if backend in ("auto", "evdev"):
        device = cfg.touch_device or EvdevTouch.find_device()
        if device:
            return EvdevTouch(cfg, out_queue, device)
        if backend == "evdev":
            LOG.error("没有找到触摸输入设备，请检查 overlay 是否加载了 ads7846")
            return None
        LOG.warning("没有找到 evdev 触摸设备，尝试 spidev 后端")

    if backend in ("auto", "spidev"):
        return SpidevTouch(cfg, out_queue)
    return None
