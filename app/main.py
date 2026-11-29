#!/usr/bin/env python3
"""Entry point for the Raspberry Pi touch music player.

Typical invocations::

    sudo python3 -m app.main                 # normal run (systemd does this)
    python3 -m app.main --no-touch           # UI only, for debugging over SSH
    python3 -m app.main --calibrate          # start directly in the touch wizard
"""

from __future__ import annotations

import argparse
import logging
import signal
import sys
from pathlib import Path

if __package__ in (None, ""):  # allow `python3 app/main.py`
    sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from app import __version__
from app.app import PlayerApp
from app.config import load_config
from app.display import DisplayError

LOG = logging.getLogger("main")


def _build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="rpi-touch-player",
        description="Raspberry Pi 3B + 3.5\" 480x320 touch screen USB music player",
    )
    parser.add_argument("-c", "--config", help="配置文件路径（默认 /etc/rpi-touch-player.conf）")
    parser.add_argument("--log-level", help="日志级别，如 DEBUG / INFO / WARNING")
    parser.add_argument("--no-touch", action="store_true", help="不启动触摸输入（调试用）")
    parser.add_argument("--no-display", action="store_true", help="不写入 framebuffer（调试用）")
    parser.add_argument("--calibrate", action="store_true", help="启动后立即进入触摸校准")
    parser.add_argument("--version", action="version", version=f"%(prog)s {__version__}")
    return parser


def _setup_logging(level: str, log_file: str = "") -> None:
    handlers: list[logging.Handler] = [logging.StreamHandler(sys.stdout)]
    if log_file:
        try:
            Path(log_file).parent.mkdir(parents=True, exist_ok=True)
            handlers.append(logging.FileHandler(log_file, encoding="utf-8"))
        except OSError as exc:
            print(f"无法写入日志文件 {log_file}: {exc}", file=sys.stderr)
    logging.basicConfig(
        level=getattr(logging, level.upper(), logging.INFO),
        format="%(asctime)s %(levelname)-7s %(name)-12s %(message)s",
        handlers=handlers,
    )


def main(argv: list[str] | None = None) -> int:
    args = _build_parser().parse_args(argv)

    try:
        cfg = load_config(args.config)
    except (OSError, ValueError) as exc:
        print(f"配置错误: {exc}", file=sys.stderr)
        return 2
    if args.log_level:
        cfg.log_level = args.log_level
    _setup_logging(cfg.log_level, cfg.log_file)
    LOG.info("rpi-touch-player %s", __version__)

    try:
        app = PlayerApp(
            cfg,
            no_touch=args.no_touch,
            no_display=args.no_display,
            force_calibrate=args.calibrate,
        )
    except (DisplayError, RuntimeError) as exc:
        LOG.error("%s", exc)
        return 1

    def _stop(signum, _frame) -> None:
        LOG.info("收到信号 %s，准备退出", signum)
        app.running = False

    signal.signal(signal.SIGTERM, _stop)
    signal.signal(signal.SIGINT, _stop)

    try:
        app.run()
    except DisplayError as exc:
        LOG.error("%s", exc)
        return 1
    except KeyboardInterrupt:
        return 0
    except Exception:  # noqa: BLE001 - log a readable error instead of a traceback dump
        LOG.exception("运行失败")
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
