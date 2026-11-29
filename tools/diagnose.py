#!/usr/bin/env python3
"""Print a diagnostic report for the touch player installation.

Run it on the Raspberry Pi::

    sudo python3 /opt/rpi-touch-player/tools/diagnose.py
"""

from __future__ import annotations

import argparse
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from app.config import load_config  # noqa: E402
from app.fonts import find_fonts  # noqa: E402


def run(cmd: list[str], timeout: float = 10) -> str:
    try:
        result = subprocess.run(cmd, capture_output=True, text=True, timeout=timeout)
    except (OSError, subprocess.SubprocessError) as exc:
        return f"<无法执行 {cmd[0]}: {exc}>"
    text = (result.stdout or "") + (result.stderr or "")
    return text.strip()


def head(text: str, lines: int = 40) -> str:
    parts = text.splitlines()
    if len(parts) > lines:
        parts = parts[:lines] + [f"… (共 {len(parts)} 行)"]
    return "\n".join(parts)


def section(title: str) -> None:
    print()
    print(f"── {title} " + "─" * max(0, 60 - len(title)))


def read_sysfs(path: Path) -> str:
    try:
        return path.read_text(encoding="utf-8", errors="replace").strip()
    except OSError:
        return ""


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="rpi-touch-player 环境诊断")
    parser.add_argument("-c", "--config", default=None)
    args = parser.parse_args(argv)

    print("rpi-touch-player 诊断报告")
    print("=" * 64)

    section("系统")
    print(read_sysfs(Path("/etc/os-release")).replace("\n", " "))
    print(f"内核: {run(['uname', '-a'])}")
    print(f"Python: {sys.version.split()[0]}")

    section("配置")
    try:
        cfg = load_config(args.config)
        print(f"fb_device={cfg.fb_device} 宽高={cfg.width}x{cfg.height} fps={cfg.max_fps}")
        print(f"touch_backend={cfg.touch_backend} audio_device={cfg.audio_device}")
        print(f"mount_root={cfg.mount_root} 校准文件={cfg.touch_calibration_path}")
        print(f"state_dir={cfg.state_dir} cache_dir={cfg.cache_dir}")
    except Exception as exc:  # noqa: BLE001
        print(f"读取配置失败: {exc}")

    section("framebuffer")
    graphics = Path("/sys/class/graphics")
    if not graphics.is_dir():
        print("没有 /sys/class/graphics")
    for fb in sorted(graphics.glob("fb*")):
        size = read_sysfs(fb / "virtual_size")
        bpp = read_sysfs(fb / "bits_per_pixel")
        stride = read_sysfs(fb / "stride")
        name = read_sysfs(fb / "name")
        dev = f"/dev/{fb.name}"
        exists = "存在" if Path(dev).exists() else "缺失"
        print(f"{dev}: {size} {bpp}bpp stride={stride} name={name!r} [{exists}]")
    if not Path("/dev/fb1").exists():
        print("提示: 没有 /dev/fb1，说明 fbtft/overlay 没有加载")

    section("触摸输入设备")
    found = False
    for event in sorted(Path("/sys/class/input").glob("event*")):
        name = read_sysfs(event / "device" / "name")
        if not name:
            continue
        low = name.lower()
        if any(k in low for k in ("touch", "ads7846", "xpt2046", "pen")):
            print(f"/dev/input/{event.name}: {name}")
            found = True
    if not found:
        print("没有找到触摸设备（检查 overlay 中的 ads7846 节点）")

    section("显示/触摸内核模块")
    print(
        head(
            run(
                [
                    "sh",
                    "-c",
                    "lsmod | grep -E 'fbtft|fb_ili9486|ads7846|spi_bcm2835' || echo '(没有相关模块)'",
                ]
            )
        )
    )

    section("USB 块设备")
    print(head(run(["lsblk", "-o", "NAME,PATH,TYPE,FSTYPE,LABEL,MOUNTPOINT,TRAN,RM,SIZE"]), lines=25))

    section("音频")
    print("aplay -l:")
    print(head(run(["aplay", "-l"]), lines=20))
    print("\naplay -L (default 相关):")
    print(head(run(["sh", "-c", "aplay -L 2>/dev/null | grep -E '^(default|sysdefault|hw:CARD=Headphones)' || true"]), lines=10))
    print("\nPCM 音量:")
    print(head(run(["sh", "-c", "amixer -c Headphones sget PCM 2>/dev/null || true"]), lines=8))

    section("mpv")
    print(head(run(["mpv", "--version"]), lines=4))

    section("字体")
    try:
        regular, bold = find_fonts()
        print(f"regular: {regular}")
        print(f"bold   : {bold}")
    except Exception as exc:  # noqa: BLE001
        print(f"字体查找失败: {exc}")

    section("校准数据")
    try:
        calib = cfg.touch_calibration_path
        print(f"{calib}: {'存在' if calib.exists() else '不存在（首次使用请校准）'}")
        if calib.exists():
            print(calib.read_text(encoding="utf-8"))
    except Exception as exc:  # noqa: BLE001
        print(f"读取失败: {exc}")

    section("服务状态")
    print(run(["systemctl", "is-enabled", "rpi-touch-player"]) or "未安装")
    print(run(["systemctl", "is-active", "rpi-touch-player"]) or "未运行")

    section("启动配置")
    for cfg_path in ("/boot/firmware/config.txt", "/boot/config.txt"):
        if Path(cfg_path).exists():
            relevant = [
                line
                for line in Path(cfg_path).read_text(encoding="utf-8", errors="replace").splitlines()
                if any(k in line for k in ("dtoverlay", "dtparam=audio", "dtparam=spi", "rpi-touch-player"))
            ]
            print(cfg_path + ":")
            print("\n".join(relevant) or "  (没有相关配置)")
            break
    print("\ncmdline:", read_sysfs(Path("/proc/cmdline")))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
