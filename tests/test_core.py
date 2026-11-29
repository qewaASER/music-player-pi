"""Unit tests that run on any desktop OS (no Raspberry Pi required).

    python3 -m unittest discover -s tests -v
"""

from __future__ import annotations

import json
import os
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from app.config import Config, load_config  # noqa: E402
from app.library import (  # noqa: E402
    MetadataCache,
    list_entries,
    natural_key,
    parse_filename,
    read_tags,
)
from app.touch import TouchMap  # noqa: E402

EXTS = frozenset({"mp3", "flac", "wav"})


class NaturalSortTest(unittest.TestCase):
    def test_track_numbers(self) -> None:
        names = ["10 - ten.mp3", "02 - two.mp3", "1 - one.mp3"]
        self.assertEqual(sorted(names, key=natural_key), ["1 - one.mp3", "02 - two.mp3", "10 - ten.mp3"])


class ParseFilenameTest(unittest.TestCase):
    def test_artist_title(self) -> None:
        self.assertEqual(parse_filename("01 - 周杰伦 - 晴天"), ("晴天", "周杰伦"))

    def test_plain_title(self) -> None:
        self.assertEqual(parse_filename("晴天"), ("晴天", ""))

    def test_number_prefix_only(self) -> None:
        self.assertEqual(parse_filename("07 intro"), ("intro", ""))


class ListEntriesTest(unittest.TestCase):
    def test_sorting_and_filtering(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root / "b.mp3").write_bytes(b"x")
            (root / "a.flac").write_bytes(b"x")
            (root / "notes.txt").write_text("ignore me")
            (root / ".hidden.mp3").write_bytes(b"x")
            (root / "Album").mkdir()
            (root / "Album" / "track.mp3").write_bytes(b"x")

            entries = list_entries(root, EXTS)
            self.assertEqual([e.name for e in entries], ["Album", "a.flac", "b.mp3"])
            self.assertTrue(entries[0].is_dir)
            self.assertFalse(entries[1].is_dir)
            self.assertEqual(entries[1].title, "a")


class TagsTest(unittest.TestCase):
    def test_garbage_file_falls_back_to_filename(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "03 - Someone - Song.mp3"
            path.write_bytes(b"not really an mp3")
            info = read_tags(str(path))
            self.assertEqual(info["title"], "Song")
            self.assertEqual(info["artist"], "Someone")
            self.assertGreaterEqual(info["duration"], 0.0)

    def test_metadata_cache_roundtrip(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            media = Path(tmp) / "x.mp3"
            media.write_bytes(b"garbage")
            cache_path = Path(tmp) / "cache" / "metadata.json"
            cache = MetadataCache(cache_path)
            info = cache.lookup(str(media))
            self.assertEqual(info["title"], "x")
            cache.close()
            self.assertTrue(cache_path.exists())
            data = json.loads(cache_path.read_text(encoding="utf-8"))
            self.assertIn(str(media), data["tracks"])

            cache2 = MetadataCache(cache_path)
            with mock.patch("app.library.read_tags", side_effect=AssertionError("should not re-read")):
                again = cache2.lookup(str(media))
            self.assertEqual(again["title"], "x")


class TouchMapTest(unittest.TestCase):
    def test_three_point_calibration(self) -> None:
        points = [
            (100.0, 120.0, 0.0, 0.0),
            (3900.0, 120.0, 479.0, 0.0),
            (100.0, 3800.0, 0.0, 319.0),
        ]
        mapping = TouchMap.from_points(points)
        for rx, ry, sx, sy in points:
            px, py = mapping.apply(rx, ry)
            self.assertAlmostEqual(px, sx, delta=1.5)
            self.assertAlmostEqual(py, sy, delta=1.5)
        cx, cy = mapping.apply(2000.0, 1960.0)
        self.assertAlmostEqual(cx, 239.5, delta=3)
        self.assertAlmostEqual(cy, 159.5, delta=3)

    def test_save_and_load(self) -> None:
        mapping = TouchMap(a=0.12, b=0.0, c=-3.0, d=0.0, e=0.09, f=1.5)
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "touch.json"
            mapping.save(path)
            loaded = TouchMap.load(path)
            self.assertEqual(mapping.to_dict(), loaded.to_dict())

    def test_degenerate_points_raise(self) -> None:
        with self.assertRaises(ValueError):
            TouchMap.from_points([(5.0, 5.0, 0.0, 0.0), (5.0, 5.0, 10.0, 10.0), (5.0, 6.0, 20.0, 20.0)])

    def test_invalid_file_falls_back_to_identity(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "touch.json"
            path.write_text("{broken", encoding="utf-8")
            self.assertEqual(TouchMap.load(path).to_dict(), TouchMap().to_dict())


class ConfigTest(unittest.TestCase):
    def test_ini_and_env_override(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "player.ini"
            path.write_text(
                "[display]\nwidth = 800\nmax_fps = 99\n[touch]\ntouch_backend = evdev\n"
                "[audio]\ninitial_volume = 42\n[unknown]\nfoo = bar\n",
                encoding="utf-8",
            )
            cfg = load_config(path)
            self.assertEqual(cfg.width, 800)
            self.assertEqual(cfg.max_fps, 30)          # clamped
            self.assertEqual(cfg.touch_backend, "evdev")
            self.assertEqual(cfg.initial_volume, 42)

            with mock.patch.dict(os.environ, {"RPI_PLAYER_WIDTH": "640"}):
                cfg2 = load_config(path)
            self.assertEqual(cfg2.width, 640)

    def test_invalid_values_keep_defaults(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "player.ini"
            path.write_text("[display]\nmax_fps = not-a-number\n", encoding="utf-8")
            cfg = load_config(path)
            self.assertEqual(cfg.max_fps, 8)

    def test_extensions(self) -> None:
        self.assertIn("flac", Config().audio_extensions)
        self.assertNotIn(".", next(iter(Config().audio_extensions)))

    def test_bad_backend_raises(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "player.ini"
            path.write_text("[touch]\ntouch_backend = magic\n", encoding="utf-8")
            with self.assertRaises(ValueError):
                load_config(path)


if __name__ == "__main__":
    unittest.main()
