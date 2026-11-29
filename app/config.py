"""Configuration handling for the Raspberry Pi touch music player.

The configuration is a plain INI file (default: ``/etc/rpi-touch-player.conf``).
Every option can additionally be overridden with an environment variable named
``RPI_PLAYER_<OPTION>`` (upper case, dashes replaced by underscores), which is
handy while debugging::

    RPI_PLAYER_LOG_LEVEL=DEBUG python3 -m app.main
"""

from __future__ import annotations

import configparser
import logging
import os
from dataclasses import dataclass, fields, replace
from pathlib import Path

LOG = logging.getLogger(__name__)

DEFAULT_CONFIG_PATHS = (
    "/etc/rpi-touch-player.conf",
    "player.conf",
)

_TRUE = {"1", "yes", "true", "on", "y"}
_FALSE = {"0", "no", "false", "off", "n", ""}


@dataclass
class Config:
    """All tunable knobs of the player.

    The defaults match a stock Raspberry Pi 3B with a Waveshare style
    480x320 ILI9486 panel (XPT2046 touch) attached to the 40 pin header.
    """

    # --- display ---------------------------------------------------------
    fb_device: str = "/dev/fb1"
    width: int = 480
    height: int = 320
    max_fps: int = 8

    # --- fonts -----------------------------------------------------------
    font_regular: str = ""
    font_bold: str = ""

    # --- touch -----------------------------------------------------------
    # auto | evdev | spidev | none
    touch_backend: str = "auto"
    touch_device: str = ""            # e.g. /dev/input/event2
    touch_spi_bus: int = 0
    touch_spi_cs: int = 1
    touch_spi_speed: int = 1_000_000
    touch_spi_threshold: int = 200    # Z1 raw value above which a press is assumed
    touch_calibration: str = ""       # defaults to <state_dir>/touch.json
    auto_calibrate: bool = True       # run the wizard when no calibration exists

    # --- audio -----------------------------------------------------------
    ao: str = "alsa"                  # alsa | pulse | auto
    audio_device: str = "auto"        # e.g. alsa/plughw:CARD=Headphones,DEV=0
    mpv_path: str = "mpv"
    initial_volume: int = 70
    playlist_limit: int = 1000

    # --- USB storage -----------------------------------------------------
    mount_root: str = "/media"
    mount_options: str = "ro,nosuid,nodev,noexec"
    scan_extensions: str = "mp3,flac,ogg,oga,opus,wav,m4a,aac,mp4,ape,wv,dsf,dff"
    usb_poll_interval: float = 2.0

    # --- paths -----------------------------------------------------------
    state_dir: str = "/var/lib/rpi-touch-player"
    cache_dir: str = "/var/cache/rpi-touch-player"

    # --- misc ------------------------------------------------------------
    log_level: str = "INFO"
    log_file: str = ""
    shutdown_command: str = "/sbin/shutdown -h now"
    reboot_command: str = "/sbin/shutdown -r now"

    # ------------------------------------------------------------------ #
    @property
    def audio_extensions(self) -> frozenset[str]:
        return frozenset(
            e.strip().lower().lstrip(".")
            for e in self.scan_extensions.split(",")
            if e.strip()
        )

    @property
    def touch_calibration_path(self) -> Path:
        if self.touch_calibration:
            return Path(self.touch_calibration).expanduser()
        return Path(self.state_dir) / "touch.json"

    @property
    def metadata_cache_path(self) -> Path:
        return Path(self.cache_dir) / "metadata.json"

    @property
    def mpv_socket_path(self) -> Path:
        return Path(self.state_dir) / "run" / "mpv.sock"

    def ensure_dirs(self) -> None:
        for path in (self.state_dir, self.cache_dir, self.mpv_socket_path.parent):
            Path(path).mkdir(parents=True, exist_ok=True)

    def with_overrides(self, **kwargs: object) -> "Config":
        return replace(self, **{k: v for k, v in kwargs.items() if v is not None})


def _coerce(name: str, default: object, raw: str) -> object:
    """Convert the textual INI value to the type of the dataclass default."""
    text = raw.strip()
    if isinstance(default, bool):
        low = text.lower()
        if low in _TRUE:
            return True
        if low in _FALSE:
            return False
        raise ValueError(f"{name}: expected yes/no, got {raw!r}")
    if isinstance(default, int):
        return int(text, 0)
    if isinstance(default, float):
        return float(text)
    return text


def load_config(path: str | os.PathLike[str] | None = None) -> Config:
    """Load the configuration file, apply environment overrides."""
    cfg = Config()
    chosen: Path | None = None

    if path is not None:
        candidate = Path(path).expanduser()
        if not candidate.is_file():
            raise FileNotFoundError(f"配置文件不存在: {candidate}")
        chosen = candidate
    else:
        for candidate in DEFAULT_CONFIG_PATHS:
            p = Path(candidate).expanduser()
            if p.is_file():
                chosen = p
                break

    parser = configparser.ConfigParser(interpolation=None, inline_comment_prefixes=("#", ";"))
    if chosen is not None:
        with open(chosen, "r", encoding="utf-8-sig") as fh:
            parser.read_file(fh)
        LOG.info("读取配置: %s", chosen)
        for section in parser.sections():
            for option, raw in parser.items(section):
                name = option.replace("-", "_").strip()
                if not hasattr(cfg, name):
                    LOG.warning("忽略未知配置项 [%s] %s", section, option)
                    continue
                try:
                    setattr(cfg, name, _coerce(name, getattr(cfg, name), raw))
                except (TypeError, ValueError) as exc:
                    LOG.warning("配置项 %s 无效 (%s)，使用默认值", option, exc)

    # Environment overrides (useful for debugging without editing /etc).
    for f in fields(cfg):
        env = os.environ.get(f"RPI_PLAYER_{f.name.upper()}")
        if env is None:
            continue
        try:
            setattr(cfg, f.name, _coerce(f.name, getattr(cfg, f.name), env))
        except (TypeError, ValueError):
            LOG.warning("环境变量 RPI_PLAYER_%s 无效: %r", f.name.upper(), env)

    if cfg.width <= 0 or cfg.height <= 0:
        raise ValueError("width/height 必须为正数")
    cfg.max_fps = max(1, min(30, cfg.max_fps))
    cfg.initial_volume = max(0, min(100, cfg.initial_volume))
    if cfg.touch_backend not in {"auto", "evdev", "spidev", "none"}:
        raise ValueError(f"未知的 touch_backend: {cfg.touch_backend}")
    return cfg
