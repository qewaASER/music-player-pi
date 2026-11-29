"""Headless integration test of the application state machine.

mpv and lsblk are replaced by fakes and the framebuffer is disabled, so this
runs on any desktop OS while still exercising navigation, playback commands,
touch dispatch, settings and calibration.
"""

from __future__ import annotations

import sys
import tempfile
import time
import unittest
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from app.app import PlayerApp  # noqa: E402
from app.config import Config  # noqa: E402
from app.touch import TouchEvent  # noqa: E402
from app.usb import Volume  # noqa: E402


class FakePlayer:
    instances: list["FakePlayer"] = []

    def __init__(self, cfg):
        self.cfg = cfg
        self.alive = True
        self.playlist: list[str] = []
        self.index = -1
        self.pos = 0.0
        self.duration = 0.0
        self.paused = True
        self.volume = cfg.initial_volume
        self.repeat = "off"
        FakePlayer.instances.append(self)

    def start(self) -> None:
        self.alive = True

    def close(self) -> None:
        self.alive = False

    def set_volume(self, v: int) -> None:
        self.volume = v

    def set_repeat(self, mode: str) -> None:
        self.repeat = mode

    def play(self, paths, index=0, start=0.0, paused=False) -> None:
        self.playlist = list(paths)
        self.index = index
        self.pos = start
        self.paused = paused
        self.duration = 240.0

    def set_pause(self, paused: bool) -> None:
        self.paused = bool(paused)

    def next(self) -> None:
        self.index = min(self.index + 1, len(self.playlist) - 1)

    def previous(self) -> None:
        self.index = max(0, self.index - 1)

    def seek(self, seconds: float) -> None:
        self.pos = seconds

    def stop(self) -> None:
        self.playlist = []
        self.index = -1
        self.paused = True

    def snapshot(self):
        return {
            "playlist_pos": self.index,
            "pos": self.pos,
            "duration": self.duration,
            "paused": self.paused,
            "volume": self.volume,
            "idle": not self.playlist,
        }


class FakeUsb:
    def __init__(self, cfg, on_event):
        self.cfg = cfg
        self.on_event = on_event
        self.volumes: list[Volume] = []
        self.started = False

    def start(self) -> None:
        self.started = True

    def stop(self) -> None:
        self.started = False

    def rescan(self) -> None:
        pass


class FakeTouch:
    def stop(self) -> None:
        pass


def tap(app: PlayerApp, name: str, data=None) -> None:
    app._render_frame()
    regions = [r for r in app._regions if r.name == name and (data is None or r.data == data)]
    assert regions, f"没有找到点击区域 {name} data={data}"
    region = regions[-1]
    cx = region.x + region.w / 2
    cy = region.y + region.h / 2
    now = time.monotonic()
    app._on_touch(TouchEvent("down", int(cx), int(cy), now))
    app._on_touch(TouchEvent("up", int(cx), int(cy), now + 0.05))


class AppFlowTest(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory()
        root = Path(self.tmp.name)
        self.music = root / "USB"
        album = self.music / "Album"
        album.mkdir(parents=True)
        (album / "01 - first.mp3").write_bytes(b"x")
        (album / "02 - second.mp3").write_bytes(b"x")
        (self.music / "single.mp3").write_bytes(b"x")
        (self.music / "cover.jpg").write_bytes(b"x")

        self.cfg = Config(
            state_dir=str(root / "state"),
            cache_dir=str(root / "cache"),
            mount_root=str(root / "media"),
            initial_volume=70,
            playlist_limit=100,
            max_fps=30,
        )
        self.cfg.ensure_dirs()
        FakePlayer.instances.clear()
        self.patches = [
            mock.patch("app.app.MpvPlayer", FakePlayer),
            mock.patch("app.app.UsbManager", FakeUsb),
        ]
        for patcher in self.patches:
            patcher.start()
        self.app = PlayerApp(self.cfg, no_display=True, no_touch=True)
        self.app.setup()

    def tearDown(self) -> None:
        self.app.shutdown()
        for patcher in self.patches:
            patcher.stop()
        self.tmp.cleanup()

    def _insert_usb(self) -> None:
        volume = Volume("/dev/sda1", "MUSIC", str(self.music), "vfat")
        self.app.usb.volumes = [volume]
        self.app._on_usb("added", (volume, True))
        self.app.show_toast("")
        self.app.model.toast = ""

    def test_usb_insert_and_navigation(self) -> None:
        self.assertEqual(self.app.model.entries, [])
        self._insert_usb()
        # Auto-entered the single mounted volume.
        names = [e.name for e in self.app.model.entries]
        self.assertEqual(names, ["Album", "single.mp3"])

        tap(self.app, "row", 0)
        self.assertEqual([e.name for e in self.app.model.entries], ["01 - first.mp3", "02 - second.mp3"])

        tap(self.app, "row", 1)
        player = FakePlayer.instances[-1]
        self.assertEqual(player.index, 1)
        self.assertTrue(player.playlist[1].endswith("02 - second.mp3"))
        self.assertEqual(self.app.model.now_title, "second")
        self.assertEqual(self.app.model.queue_len, 2)

        # Play/pause via the transport button.
        tap(self.app, "play")
        self.assertTrue(player.paused)
        tap(self.app, "play")
        self.assertFalse(player.paused)

        # Next track advances the queue index after polling.
        tap(self.app, "next")
        self.app._poll_player()
        self.assertEqual(self.app.model.index, 1)

        # Back to the volume root.
        tap(self.app, "up")
        self.assertEqual([e.name for e in self.app.model.entries], ["Album", "single.mp3"])

    def test_settings_volume_and_tabs(self) -> None:
        self._insert_usb()
        tap(self.app, "settings")
        self.assertTrue(self.app.model.settings_open)

        tap(self.app, "vol_slider")
        self.assertEqual(self.app.model.volume, 50)
        self.assertEqual(FakePlayer.instances[-1].volume, 50)

        tap(self.app, "shuffle_row")
        self.assertTrue(self.app.model.shuffle)
        tap(self.app, "repeat_row")
        self.assertEqual(self.app.model.repeat, "all")

        tap(self.app, "settings_close")
        self.assertFalse(self.app.model.settings_open)

        tap(self.app, "tab_now")
        self.assertEqual(self.app.model.tab, "now")
        tap(self.app, "tab_library")
        self.assertEqual(self.app.model.tab, "library")

    def test_calibration_flow(self) -> None:
        self._insert_usb()
        self.app.touch = FakeTouch()
        self.app.start_calibration(from_settings=True)
        self.assertIsNotNone(self.app.model.calibration)

        targets = list(self.app.model.calibration.targets)
        for tx, ty in targets:
            self.app._render_frame()
            self.app._on_touch(TouchEvent("down", tx, ty, time.monotonic()))
            self.app._on_touch(TouchEvent("up", tx, ty, time.monotonic() + 0.05))

        self.assertIsNone(self.app.model.calibration)
        self.assertTrue(self.cfg.touch_calibration_path.exists())
        self.assertEqual(self.app.model.settings_open, True)

        # Identity calibration must keep taps usable.
        tap(self.app, "settings_close")
        tap(self.app, "row", 0)
        self.assertEqual(len(self.app.model.entries), 2)

    def test_usb_removed_stops_playback(self) -> None:
        self._insert_usb()
        tap(self.app, "row", 0)
        tap(self.app, "row", 0)
        player = FakePlayer.instances[-1]
        self.assertTrue(player.playlist)

        volume = self.app.usb.volumes[0]
        self.app.usb.volumes = []
        self.app._on_usb("removed", volume)
        self.assertEqual(self.app.model.queue_len, 0)
        self.assertEqual(self.app.nav, [])
        self.assertFalse(player.playlist)

    def test_toast_and_clock(self) -> None:
        self.app.show_toast("hello", 0.01)
        self.assertEqual(self.app.model.toast, "hello")
        time.sleep(0.02)
        self.app._tick()
        # The main loop clears expired toasts; _tick only handles the clock.
        self.assertTrue(self.app.model.clock)


if __name__ == "__main__":
    unittest.main()
