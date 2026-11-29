"""Application glue: state machine, input handling and the main loop."""

from __future__ import annotations

import logging
import os
import queue
import random
import subprocess
import time
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path

from app.config import Config
from app.display import DisplayError, FramebufferDisplay
from app.fonts import FontBook, find_fonts
from app.library import Entry, MetadataCache, list_entries
from app.player import MpvError, MpvPlayer
from app.touch import EvdevTouch, TouchEvent, TouchMap, create_touch
from app.ui import (
    LIST_BODY_H,
    ROW_H,
    SCREEN_H,
    SCREEN_W,
    CalibrationView,
    Renderer,
    UiModel,
)
from app.usb import UsbManager, Volume

LOG = logging.getLogger(__name__)

CALIBRATION_TARGETS = ((40, 84), (440, 84), (40, 236))
POLL_INTERVAL = 0.4


@dataclass
class NavItem:
    label: str
    path: str


def _within(path: str, root: str) -> bool:
    """True when *path* is inside *root* (both absolute, any OS separator)."""
    if not path or not root:
        return False
    try:
        base = os.path.abspath(root)
        target = os.path.abspath(path)
        return os.path.commonpath([base, target]) == base
    except ValueError:  # different drives / invalid paths
        return False


class PlayerApp:
    def __init__(
        self,
        cfg: Config,
        *,
        no_touch: bool = False,
        no_display: bool = False,
        force_calibrate: bool = False,
    ):
        self.cfg = cfg
        self.no_touch = no_touch
        self.no_display = no_display
        self.force_calibrate = force_calibrate

        cfg.ensure_dirs()
        self.fonts = FontBook(*find_fonts(cfg.font_regular, cfg.font_bold))
        self.renderer = Renderer(self.fonts)
        self.model = UiModel(volume=cfg.initial_volume)
        self.model.clock = datetime.now().strftime("%H:%M")

        self.inbox: queue.Queue = queue.Queue()
        self.display: FramebufferDisplay | None = None
        self.player: MpvPlayer | None = None
        self.usb: UsbManager | None = None
        self.touch = None
        self.meta = MetadataCache(cfg.metadata_cache_path)

        self.nav: list[NavItem] = []
        self.all_entries: list[Entry] = []
        self.queue_base: list[str] = []
        self.queue_paths: list[str] = []
        self.queue_index = -1
        self._idle = True

        self.touch_map = TouchMap.load(cfg.touch_calibration_path)
        self.calib_points: list[tuple[float, float, float, float]] = []
        self._calib_return_settings = False

        self.running = False
        self.dirty = True
        self._regions = []
        self._press: tuple[float, float, float] | None = None
        self._down_region = None
        self._drag_mode: str | None = None
        self._scroll_origin = 0.0
        self._seek_target: float | None = None

        self._last_poll = 0.0
        self._last_tick = 0.0
        self._last_render = 0.0
        self._last_player_try = 0.0
        self._toast_until = 0.0
        self._pending_confirm: tuple[str, float] | None = None
        self._render_failures = 0
        self._play_started_at = 0.0

    # ------------------------------------------------------------------ #
    # setup / teardown
    # ------------------------------------------------------------------ #
    def setup(self) -> None:
        LOG.info("字体: %s", self.fonts.describe())
        if not self.no_display:
            self.display = FramebufferDisplay(self.cfg)
        self.model.volume = max(0, min(100, self.model.volume))
        self.refresh()
        self._ensure_player(force=True)

        self.usb = UsbManager(self.cfg, self._on_usb_event)
        self.usb.start()
        self.usb.rescan()
        self.refresh()

        if not self.no_touch:
            self.touch = create_touch(self.cfg, self.inbox)
            if self.touch is not None:
                self.touch.start()
            else:
                LOG.warning("没有可用的触摸设备，仅显示界面")

        if self.force_calibrate:
            self.start_calibration()
        elif (
            self.cfg.auto_calibrate
            and self.touch is not None
            and isinstance(self.touch, EvdevTouch)
            and not self.cfg.touch_calibration_path.exists()
        ):
            # The very first boot: run the wizard automatically.  It works with
            # raw coordinates, so it is reachable even if the default mapping is
            # completely wrong.
            LOG.info("尚未校准触摸，进入校准向导")
            self.start_calibration()
        elif self.touch is not None and not self.cfg.touch_calibration_path.exists():
            self.show_toast("提示：触摸位置不准时，请在设置里校准", 4.0)

        self.running = True
        LOG.info("启动完成")

    def shutdown(self) -> None:
        self.running = False
        LOG.info("正在退出…")
        if self.player is not None:
            self.player.close()
            self.player = None
        if self.touch is not None:
            self.touch.stop()
        if self.usb is not None:
            self.usb.stop()
        self.meta.close()
        if self.display is not None:
            self.display.close()
            self.display = None
        LOG.info("已退出")

    # ------------------------------------------------------------------ #
    # main loop
    # ------------------------------------------------------------------ #
    def run(self) -> None:
        try:
            self.setup()
            while self.running:
                try:
                    item = self.inbox.get(timeout=0.05)
                except queue.Empty:
                    item = None
                while item is not None:
                    self._dispatch(item)
                    try:
                        item = self.inbox.get_nowait()
                    except queue.Empty:
                        item = None

                now = time.monotonic()
                if now - self._last_poll >= POLL_INTERVAL:
                    self._poll_player()
                    self._last_poll = now
                if now - self._last_tick >= 1.0:
                    self._tick()
                    self._last_tick = now

                if self.model.toast and now >= self._toast_until:
                    self.model.toast = ""
                    self.dirty = True

                if self.dirty:
                    interval = 1.0 / max(1, self.cfg.max_fps)
                    if now - self._last_render >= interval:
                        self._render_frame()
                        self._last_render = time.monotonic()
                    else:
                        time.sleep(0.01)
        finally:
            self.shutdown()

    def _dispatch(self, item) -> None:
        kind, payload = item
        try:
            if kind == "touch":
                self._on_touch(payload)
            elif kind == "usb":
                event, data = payload
                self._on_usb(event, data)
        except Exception:  # noqa: BLE001 - never let input handling kill the app
            LOG.exception("处理事件失败: %r", item)

    def _render_frame(self) -> None:
        try:
            image, regions = self.renderer.render(self.model)
        except Exception:  # noqa: BLE001 - a rendering bug must not kill the player
            LOG.exception("界面渲染失败")
            self._render_failures += 1
            if self._render_failures > 10:
                self.running = False
            return
        self._regions = regions
        self.dirty = False
        if self.display is None:
            return
        try:
            self.display.show(image)
            self._render_failures = 0
        except (DisplayError, OSError) as exc:
            LOG.error("写入屏幕失败: %s", exc)
            self._render_failures += 1
            if self._render_failures > 5:
                self.model.error = f"屏幕写入失败: {exc}"
                self.running = False

    def _tick(self) -> None:
        clock = datetime.now().strftime("%H:%M")
        if clock != self.model.clock:
            self.model.clock = clock
            self.dirty = True
        if self._pending_confirm is not None and time.monotonic() > self._pending_confirm[1]:
            self._pending_confirm = None
        self.meta.save()

    # ------------------------------------------------------------------ #
    # library / navigation
    # ------------------------------------------------------------------ #
    def refresh(self) -> None:
        m = self.model
        m.volumes = self.usb.volumes if self.usb is not None else []
        m.nav = list(self.nav)
        if self.nav:
            try:
                entries = list_entries(self.nav[-1].path, self.cfg.audio_extensions)
            except OSError as exc:
                LOG.warning("读取目录失败 %s: %s", self.nav[-1].path, exc)
                entries = []
                self.show_toast(f"读取失败: {exc.strerror or exc}")
            self.all_entries = entries
            m.entries = entries
            m.item_count = f"{sum(1 for e in entries if not e.is_dir)} 首"
        else:
            self.all_entries = []
            m.entries = [self._volume_entry(v) for v in m.volumes]
            m.item_count = f"{len(m.volumes)} 个设备" if m.volumes else ""
        self._clamp_scroll()
        self._hydrate_visible()
        self.dirty = True

    def _volume_entry(self, volume: Volume) -> Entry:
        return Entry(
            path=volume.mountpoint,
            name=volume.display,
            is_dir=True,
            title=volume.display,
            subtitle=f"U 盘 · {volume.fs_display}",
            meta_loaded=True,
        )

    def _hydrate_visible(self) -> None:
        if not self.nav:
            return
        start = max(0, int(self.model.scroll // ROW_H))
        end = start + 6
        changed = False
        for entry in self.model.entries[start:end]:
            if not entry.is_dir and not entry.meta_loaded:
                self.meta.hydrate(entry)
                changed = True
        if changed:
            self.dirty = True

    def _max_scroll(self) -> float:
        return max(0.0, len(self.model.entries) * ROW_H - LIST_BODY_H)

    def _clamp_scroll(self) -> None:
        self.model.scroll = min(max(0.0, float(self.model.scroll)), self._max_scroll())

    def _scroll_to(self, value: float) -> None:
        self.model.scroll = min(max(0.0, value), self._max_scroll())
        self.dirty = True

    def enter_dir(self, entry: Entry) -> None:
        self.nav.append(NavItem(label=entry.title or entry.name, path=entry.path))
        self.model.scroll = 0.0
        self.refresh()

    def go_up(self) -> None:
        if not self.nav:
            return
        self.nav.pop()
        self.model.scroll = 0.0
        self.refresh()

    # ------------------------------------------------------------------ #
    # playback control
    # ------------------------------------------------------------------ #
    def _ensure_player(self, force: bool = False) -> bool:
        if self.player is not None and self.player.alive:
            return True
        now = time.monotonic()
        if not force and now - self._last_player_try < 10.0:
            return False
        self._last_player_try = now

        if self.player is not None:
            try:
                self.player.close()
            except Exception:  # noqa: BLE001
                pass
            self.player = None
        player = MpvPlayer(self.cfg)
        try:
            player.start()
            player.set_volume(self.model.volume)
            player.set_repeat(self.model.repeat)
        except (MpvError, OSError) as exc:
            LOG.error("mpv 启动失败: %s", exc)
            self.model.error = f"音频引擎启动失败: {exc}"
            self.dirty = True
            try:
                player.close()
            except Exception:  # noqa: BLE001
                pass
            return False

        self.player = player
        self.model.error = ""
        self.model.paused = True
        self._idle = True
        self.dirty = True
        return True

    def _start_queue(self, index: int, start: float = 0.0, paused: bool = False) -> None:
        if not self.queue_paths:
            return
        if not self._ensure_player():
            return
        assert self.player is not None
        self.queue_index = max(0, min(index, len(self.queue_paths) - 1))
        self._idle = False
        self._play_started_at = time.monotonic()
        try:
            self.player.play(self.queue_paths, self.queue_index, start=start, paused=paused)
        except MpvError as exc:
            LOG.error("播放失败: %s", exc)
            self.show_toast(f"播放失败: {exc}")
            return
        self.model.queue_len = len(self.queue_paths)
        self.model.paused = paused
        self.model.pos = max(0.0, start)
        self._update_now_playing()
        self.dirty = True

    def _update_now_playing(self) -> None:
        m = self.model
        m.queue_len = len(self.queue_paths)
        m.index = self.queue_index
        if not (0 <= self.queue_index < len(self.queue_paths)):
            m.now_title = ""
            m.now_artist = ""
            m.now_album = ""
            m.playing_path = ""
            m.next_title = ""
            return
        path = self.queue_paths[self.queue_index]
        info = self.meta.lookup(path)
        m.playing_path = path
        m.now_title = info.get("title") or Path(path).stem
        m.now_artist = info.get("artist") or ""
        m.now_album = info.get("album") or ""
        next_index = self.queue_index + 1
        if next_index >= len(self.queue_paths) and m.repeat in ("all", "one") and len(self.queue_paths) > 1:
            next_index = 0
        if 0 <= next_index < len(self.queue_paths) and next_index != self.queue_index:
            nxt = self.queue_paths[next_index]
            nxt_info = self.meta.lookup(nxt)
            m.next_title = nxt_info.get("title") or Path(nxt).stem
        else:
            m.next_title = ""

    def play_entry(self, entry: Entry) -> None:
        if entry.is_dir:
            self.enter_dir(entry)
            return
        paths = [e.path for e in self.all_entries if not e.is_dir][: max(1, self.cfg.playlist_limit)]
        if not paths:
            self.show_toast("没有可播放的歌曲")
            return
        try:
            index = paths.index(entry.path)
        except ValueError:
            index = 0
        self.queue_base = list(paths)
        self.queue_paths = list(paths)
        if self.model.shuffle:
            current = paths[index]
            rest = [p for i, p in enumerate(paths) if i != index]
            random.shuffle(rest)
            self.queue_paths = [current] + rest
            index = 0
        self._start_queue(index)

    def toggle_play(self) -> None:
        if not self.queue_paths:
            paths = [e.path for e in self.all_entries if not e.is_dir][: max(1, self.cfg.playlist_limit)]
            if not paths:
                self.show_toast("没有可播放的歌曲")
                return
            self.queue_base = list(paths)
            self.queue_paths = list(paths)
            self.queue_index = 0
            self._start_queue(0)
            return
        if self._idle or self.player is None or not self.player.alive:
            self._start_queue(max(0, self.queue_index), start=0.0)
            return
        try:
            self.player.set_pause(not self.model.paused)
        except MpvError as exc:
            self.show_toast(f"播放控制失败: {exc}")
            return
        self.model.paused = not self.model.paused
        self.dirty = True

    def next_track(self) -> None:
        if not self.queue_paths:
            return
        if self._idle or self.player is None or not self.player.alive:
            self._start_queue(min(self.queue_index + 1, len(self.queue_paths) - 1))
            return
        self.player.next()
        self.model.paused = False
        self.dirty = True

    def prev_track(self) -> None:
        if not self.queue_paths:
            return
        if self._idle or self.player is None or not self.player.alive:
            self._start_queue(max(0, self.queue_index - 1))
            return
        self.player.previous()
        self.model.paused = False
        self.dirty = True

    def set_volume(self, volume: int) -> None:
        volume = max(0, min(100, int(volume)))
        if volume == self.model.volume:
            return
        self.model.volume = volume
        if self.player is not None and self.player.alive:
            self.player.set_volume(volume)
        self.dirty = True

    def cycle_repeat(self) -> None:
        order = {"off": "all", "all": "one", "one": "off"}
        self.model.repeat = order.get(self.model.repeat, "off")
        if self.player is not None and self.player.alive:
            self.player.set_repeat(self.model.repeat)
        label = {"off": "循环关闭", "all": "列表循环", "one": "单曲循环"}[self.model.repeat]
        self.show_toast(label)
        self._update_now_playing()
        self.dirty = True

    def toggle_shuffle(self) -> None:
        self.model.shuffle = not self.model.shuffle
        on = self.model.shuffle
        self.show_toast("随机播放已开启" if on else "随机播放已关闭")
        if not self.queue_paths:
            self.dirty = True
            return
        current = self.queue_paths[self.queue_index] if 0 <= self.queue_index < len(self.queue_paths) else ""
        position = self.model.pos
        paused = self.model.paused or self._idle
        if on:
            rest = [p for p in self.queue_paths if p != current]
            random.shuffle(rest)
            self.queue_paths = ([current] if current else []) + rest
            index = 0
        else:
            self.queue_paths = list(self.queue_base) or list(self.queue_paths)
            index = self.queue_paths.index(current) if current in self.queue_paths else 0
        self.queue_index = index
        self._start_queue(index, start=position, paused=paused)
        self.dirty = True

    def _poll_player(self) -> None:
        if self.player is None:
            if not self._ensure_player():
                return
        if self.player is None:
            return
        if not self.player.alive:
            LOG.warning("mpv 进程已退出")
            self._idle = True
            self.model.paused = True
            self._ensure_player()
            return
        snapshot = self.player.snapshot()
        if snapshot is None:
            return
        m = self.model
        if snapshot["idle"]:
            # Ignore the short "idle" window while mpv is still loading the
            # first file of a new queue, otherwise the play button flickers.
            if time.monotonic() - self._play_started_at < 1.2:
                return
            self._idle = True
            m.paused = True
        else:
            self._idle = False
            m.paused = snapshot["paused"]
            m.duration = snapshot["duration"]
            if abs(snapshot["pos"] - m.pos) >= 0.2:
                m.pos = snapshot["pos"]
                self.dirty = True
            position = int(snapshot["playlist_pos"])
            if position >= 0 and position != self.queue_index:
                self.queue_index = position
                self._update_now_playing()
                self.dirty = True

    # ------------------------------------------------------------------ #
    # touch input
    # ------------------------------------------------------------------ #
    def _on_touch(self, event: TouchEvent) -> None:
        sx, sy = self.touch_map.apply(event.x, event.y)
        x = max(0.0, min(SCREEN_W - 1.0, sx))
        y = max(0.0, min(SCREEN_H - 1.0, sy))

        if self.model.calibration is not None:
            if event.kind == "up":
                region = self._hit(x, y)
                if region is not None and region.name in ("cal_cancel", "cal_skip"):
                    self.cancel_calibration()
                else:
                    self._calibration_tap(event.x, event.y)
            return

        if event.kind == "down":
            self._press = (x, y, event.t)
            self._down_region = self._hit(x, y)
            region = self._down_region
            if region is not None and region.name == "seek":
                self._drag_mode = "seek"
                self._seek_preview(x)
            elif region is not None and region.name == "vol_slider":
                self._drag_mode = "volume"
                self._volume_from_x(x, region)
            else:
                self._drag_mode = "tap"
            self._scroll_origin = self.model.scroll
        elif event.kind == "move" and self._press is not None:
            dx = x - self._press[0]
            dy = y - self._press[1]
            if self._drag_mode == "seek":
                self._seek_preview(x)
            elif self._drag_mode == "volume" and self._down_region is not None:
                self._volume_from_x(x, self._down_region)
            elif self._drag_mode == "tap":
                if abs(dy) > 10 or abs(dx) > 18:
                    self._drag_mode = "scroll"
                    self._scroll_to(self._scroll_origin - dy)
            elif self._drag_mode == "scroll":
                self._scroll_to(self._scroll_origin - dy)
        elif event.kind == "up" and self._press is not None:
            mode = self._drag_mode
            if mode == "seek":
                self._commit_seek()
            elif mode == "scroll":
                self._hydrate_visible()
            elif mode == "tap" and self._down_region is not None:
                if self._down_region.hit(x, y) and event.t - self._press[2] < 3.0:
                    self._activate_region(self._down_region)
            self._drag_mode = None
            self._down_region = None
            self._press = None

    def _hit(self, x: float, y: float):
        for region in reversed(self._regions):
            if region.hit(x, y):
                return region
        return None

    def _activate_region(self, region) -> None:
        name = region.name
        if name == "tab_library":
            self.model.tab = "library"
            self.dirty = True
        elif name == "tab_now":
            self.model.tab = "now"
            self.dirty = True
        elif name == "settings":
            self.model.settings_open = True
            self.dirty = True
        elif name in ("settings_close", "close_settings"):
            self.model.settings_open = False
            self.dirty = True
        elif name == "up":
            self.go_up()
        elif name == "row":
            try:
                entry = self.model.entries[int(region.data)]
            except (IndexError, TypeError, ValueError):
                return
            self.play_entry(entry)
        elif name == "play":
            self.toggle_play()
        elif name == "prev":
            self.prev_track()
        elif name == "next":
            self.next_track()
        elif name == "shuffle" or name == "shuffle_row":
            self.toggle_shuffle()
        elif name == "repeat" or name == "repeat_row":
            self.cycle_repeat()
        elif name == "rescan":
            if self.usb is not None:
                self.usb.rescan()
            self.show_toast("正在重新扫描 U 盘…")
        elif name == "calibrate":
            self.start_calibration(from_settings=True)
        elif name == "shutdown":
            self._system_action("shutdown")
        elif name == "reboot":
            self._system_action("reboot")
        elif name == "cal_cancel":
            self.cancel_calibration()
        elif name == "vol_slider" and region.data:
            self._volume_from_x(region.x + region.w / 2, region)

    def _volume_from_x(self, x: float, region) -> None:
        try:
            x0, x1 = region.data
        except (TypeError, ValueError):
            return
        if x1 <= x0:
            return
        fraction = (x - x0) / (x1 - x0)
        self.set_volume(round(max(0.0, min(1.0, fraction)) * 100))

    def _seek_preview(self, x: float) -> None:
        if self.model.duration <= 0:
            return
        fraction = (x - 16.0) / (SCREEN_W - 32.0)
        self._seek_target = max(0.0, min(1.0, fraction)) * self.model.duration
        self.model.pos = self._seek_target
        self.dirty = True

    def _commit_seek(self) -> None:
        if self._seek_target is None:
            return
        if self.player is not None and self.player.alive:
            self.player.seek(self._seek_target)
        self._seek_target = None

    # ------------------------------------------------------------------ #
    # calibration
    # ------------------------------------------------------------------ #
    def start_calibration(self, from_settings: bool = False) -> None:
        if self.touch is None:
            self.show_toast("没有检测到触摸设备")
            return
        self._calib_return_settings = from_settings
        self.model.settings_open = False
        self.model.calibration = CalibrationView(step=0, total=len(CALIBRATION_TARGETS), targets=CALIBRATION_TARGETS)
        self.calib_points = []
        self._drag_mode = None
        self._press = None
        self.dirty = True
        # Draw immediately so the crosshair's hit regions are live before the
        # user can touch the screen.
        self._render_frame()

    def cancel_calibration(self) -> None:
        self.model.calibration = None
        self.model.settings_open = self._calib_return_settings
        self.calib_points = []
        self.show_toast("已取消校准，可在设置中重新校准", 3.0)
        self.dirty = True

    def _calibration_tap(self, raw_x: float, raw_y: float) -> None:
        view = self.model.calibration
        if view is None:
            return
        target = view.targets[view.step]
        self.calib_points.append((float(raw_x), float(raw_y), float(target[0]), float(target[1])))
        view.step += 1
        if view.step < len(view.targets):
            self.dirty = True
            return

        try:
            mapping = TouchMap.from_points(self.calib_points)
        except ValueError as exc:
            LOG.warning("触摸校准失败: %s", exc)
            self.model.calibration = None
            self.model.settings_open = self._calib_return_settings
            self.calib_points = []
            self.show_toast(f"校准失败：{exc}，请重试", 3.5)
            return

        self.touch_map = mapping
        try:
            mapping.save(self.cfg.touch_calibration_path)
            self.show_toast("触摸校准完成")
        except OSError as exc:
            LOG.error("保存校准数据失败: %s", exc)
            self.show_toast("校准完成，但保存失败")
        self.model.calibration = None
        self.model.settings_open = self._calib_return_settings
        self.calib_points = []
        self.dirty = True

    # ------------------------------------------------------------------ #
    # USB
    # ------------------------------------------------------------------ #
    def _on_usb_event(self, kind: str, payload) -> None:
        self.inbox.put(("usb", (kind, payload)))

    def _on_usb(self, kind: str, payload) -> None:
        if kind == "added":
            volume, has_audio = payload
            self.refresh()
            label = volume.display
            if has_audio:
                self.show_toast(f"已挂载 {label}")
            else:
                self.show_toast(f"{label} 里没有找到音乐", 3.5)
            if not self.nav and not self.queue_paths and self.model.tab == "library" and len(self.model.volumes) == 1:
                if self.model.entries:
                    self.enter_dir(self.model.entries[0])
        elif kind == "removed":
            volume = payload
            if _within(self.model.playing_path, volume.mountpoint):
                self._stop_playback()
            self.nav = [item for item in self.nav if not _within(item.path, volume.mountpoint)]
            self.refresh()
            self.show_toast(f"{volume.display} 已拔出")
        elif kind == "error":
            LOG.warning("USB: %s", payload)
            self.show_toast(str(payload), 4.0)

    def _stop_playback(self) -> None:
        if self.player is not None and self.player.alive:
            self.player.stop()
        self.queue_paths = []
        self.queue_base = []
        self.queue_index = -1
        self._idle = True
        m = self.model
        m.now_title = ""
        m.now_artist = ""
        m.now_album = ""
        m.playing_path = ""
        m.next_title = ""
        m.queue_len = 0
        m.index = -1
        m.pos = 0.0
        m.duration = 0.0
        m.paused = True
        self.dirty = True

    # ------------------------------------------------------------------ #
    # misc actions
    # ------------------------------------------------------------------ #
    def show_toast(self, message: str, duration: float = 2.5) -> None:
        self.model.toast = message
        self._toast_until = time.monotonic() + duration
        self.dirty = True

    def _system_action(self, action: str) -> None:
        now = time.monotonic()
        if self._pending_confirm is not None and self._pending_confirm[0] == action and now < self._pending_confirm[1]:
            command = self.cfg.shutdown_command if action == "shutdown" else self.cfg.reboot_command
            self.show_toast("正在关机…" if action == "shutdown" else "正在重启…", 10.0)
            try:
                subprocess.Popen(command.split(), stdin=subprocess.DEVNULL)
            except OSError as exc:
                LOG.error("执行 %s 失败: %s", command, exc)
                self.show_toast(f"执行失败: {exc}", 4.0)
                return
            self.running = False
            return
        self._pending_confirm = (action, now + 4.0)
        self.show_toast("再点一次确认" + ("关机" if action == "shutdown" else "重启"))
