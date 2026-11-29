"""Linux framebuffer output (RGB565 / RGBX).

Cheap 3.5" panels are driven by the kernel ``fbtft`` driver which exposes a
``/dev/fbN`` device.  We write complete frames with ``write(2)``; the driver's
deferred IO then pushes them to the panel over SPI.  A 480x320 RGB565 frame is
300 KiB, which is fine at the 6-10 fps this UI needs.
"""

from __future__ import annotations

import logging
import os
from pathlib import Path

from PIL import Image

LOG = logging.getLogger(__name__)


class DisplayError(RuntimeError):
    pass


def _read_sysfs(fb: str, name: str) -> str | None:
    path = Path("/sys/class/graphics") / Path(fb).name / name
    try:
        return path.read_text(encoding="ascii").strip()
    except OSError:
        return None


def _rgb565_numpy(img: Image.Image) -> bytes:
    import numpy as np  # type: ignore

    arr = np.asarray(img, dtype=np.uint16)
    packed = ((arr[:, :, 0] & 0xF8) << 8) | ((arr[:, :, 1] & 0xFC) << 3) | ((arr[:, :, 2] & 0xF8) >> 3)
    return packed.astype("<u2", copy=False).tobytes()


def _rgb565_python(img: Image.Image) -> bytes:
    src = img.tobytes()
    out = bytearray(len(src) // 3 * 2)
    j = 0
    for i in range(0, len(src), 3):
        value = ((src[i] & 0xF8) << 8) | ((src[i + 1] & 0xFC) << 3) | (src[i + 2] >> 3)
        out[j] = value & 0xFF
        out[j + 1] = value >> 8
        j += 2
    return bytes(out)


def _bgrx_numpy(img: Image.Image) -> bytes:
    import numpy as np  # type: ignore

    rgb = np.asarray(img, dtype=np.uint8)
    height, width, _ = rgb.shape
    out = np.empty((height, width, 4), dtype=np.uint8)
    out[:, :, 0] = rgb[:, :, 2]
    out[:, :, 1] = rgb[:, :, 1]
    out[:, :, 2] = rgb[:, :, 0]
    out[:, :, 3] = 0xFF
    return out.tobytes()


def _bgrx_python(img: Image.Image) -> bytes:
    src = img.tobytes()
    out = bytearray(len(src) // 3 * 4)
    j = 0
    for i in range(0, len(src), 3):
        out[j] = src[i + 2]
        out[j + 1] = src[i + 1]
        out[j + 2] = src[i]
        out[j + 3] = 0xFF
        j += 4
    return bytes(out)


def _iter_fb_devices(preferred: str):
    """Yield *preferred* first, then every other /dev/fbN (numbering can vary)."""
    yield preferred
    base = Path("/dev")
    if not base.is_dir():
        return
    for entry in sorted(base.glob("fb[0-9]*"), key=lambda p: p.name):
        if str(entry) != preferred:
            yield str(entry)


class FramebufferDisplay:
    def __init__(self, cfg):
        self.cfg = cfg
        self.fd = -1
        self.path = ""
        self.width = cfg.width
        self.height = cfg.height
        self.bpp = 16
        self.stride = cfg.width * 2
        self.row_bytes = cfg.width * 2

        tried: list[str] = []
        for device in _iter_fb_devices(cfg.fb_device):
            try:
                fd = os.open(device, os.O_RDWR)
            except OSError as exc:
                tried.append(f"{device}: {exc.strerror}")
                continue

            size = _read_sysfs(device, "virtual_size")
            if not size:
                os.close(fd)
                tried.append(f"{device}: 读取分辨率失败")
                continue
            try:
                width, height = (int(v) for v in size.lower().split(",")[:2])
            except ValueError:
                os.close(fd)
                tried.append(f"{device}: 无法解析 {size!r}")
                continue
            if (width, height) != (cfg.width, cfg.height):
                os.close(fd)
                tried.append(f"{device}: {width}x{height}")
                continue
            bpp = int(_read_sysfs(device, "bits_per_pixel") or "16")
            if bpp not in (16, 32):
                os.close(fd)
                tried.append(f"{device}: {bpp}bpp")
                continue

            self.fd = fd
            self.path = device
            self.width, self.height, self.bpp = width, height, bpp
            self.stride = int(_read_sysfs(device, "stride") or (width * bpp // 8))
            self.row_bytes = width * bpp // 8
            break

        if self.fd < 0:
            raise DisplayError(
                "没有找到可用的 framebuffer（期望 "
                f"{cfg.width}x{cfg.height}）：" + "；".join(tried or ["无 /dev/fb*"])
                + "。请确认显示 overlay 已加载，或用 --no-display 调试。"
            )
        if self.path != cfg.fb_device:
            LOG.warning("配置的 %s 不可用，改用 %s", cfg.fb_device, self.path)

        self._numpy = True
        try:
            import numpy  # noqa: F401
        except ImportError:
            self._numpy = False
            LOG.warning("未安装 numpy，RGB565 转换将使用较慢的纯 Python 实现")
        LOG.info(
            "framebuffer %s: %dx%d %dbpp stride=%d",
            self.path,
            self.width,
            self.height,
            self.bpp,
            self.stride,
        )

    # ------------------------------------------------------------------ #
    def show(self, img: Image.Image) -> None:
        if img.size != (self.width, self.height):
            img = img.resize((self.width, self.height), Image.BILINEAR)
        if self.bpp == 16:
            data = _rgb565_numpy(img) if self._numpy else _rgb565_python(img)
        else:
            data = _bgrx_numpy(img) if self._numpy else _bgrx_python(img)
        if self.stride != self.row_bytes:
            data = self._pad_rows(data)
        self._write_all(data)

    def _pad_rows(self, data: bytes) -> bytes:
        pad = b"\x00" * (self.stride - self.row_bytes)
        return b"".join(
            data[offset : offset + self.row_bytes] + pad
            for offset in range(0, len(data), self.row_bytes)
        )

    def _write_all(self, data: bytes) -> None:
        view = memoryview(data)
        os.lseek(self.fd, 0, os.SEEK_SET)
        while view:
            written = os.write(self.fd, view)
            if written <= 0:
                raise DisplayError("写入 framebuffer 失败")
            view = view[written:]

    def close(self) -> None:
        try:
            os.close(self.fd)
        except OSError:
            pass
