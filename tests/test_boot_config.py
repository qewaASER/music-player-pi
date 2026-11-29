"""Tests for the config.txt rewriter used by install.sh and image builds."""

from __future__ import annotations

import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
SCRIPT = ROOT / "image" / "configure-boot.py"


class BootConfigTest(unittest.TestCase):
    def _run(self, path: Path, overlay: str = "waveshare35a") -> None:
        result = subprocess.run(
            [sys.executable, str(SCRIPT), str(path), overlay],
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=20,
        )
        self.assertEqual(result.returncode, 0, result.stderr)

    def test_managed_block(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "config.txt"
            path.write_text(
                "# keep me\n"
                "dtparam=audio=off\n"
                "dtparam=spi=on\n"
                "dtoverlay=waveshare35a,rotate=90\n"
                "[pi4]\n"
                "dtoverlay=vc4-kms-v3d\n",
                encoding="utf-8",
            )
            self._run(path)
            text = path.read_text(encoding="utf-8")

            self.assertIn("# keep me", text)
            self.assertIn("# dtparam=spi=on  # disabled by rpi-touch-player", text)
            self.assertIn("# dtparam=audio=off  # disabled by rpi-touch-player", text)
            self.assertIn("dtoverlay=vc4-kms-v3d", text)
            self.assertEqual(text.count("dtoverlay=waveshare35a\n"), 1)
            self.assertLess(text.index("[all]"), text.index("# --- rpi-touch-player ---"))
            self.assertTrue(text.rstrip().endswith("# --- end rpi-touch-player ---"))
            self.assertIn("dtparam=audio=on", text)

    def test_idempotent(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "config.txt"
            path.write_text("dtparam=spi=on\n", encoding="utf-8")
            self._run(path)
            first = path.read_text(encoding="utf-8")
            self._run(path)
            second = path.read_text(encoding="utf-8")
            self.assertEqual(first, second)
            self.assertEqual(second.count("# --- rpi-touch-player ---"), 1)
            self.assertEqual(second.count("dtoverlay=waveshare35a"), 1)

    def test_missing_file_is_created(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "boot" / "config.txt"
            self._run(path, "piscreen")
            text = path.read_text(encoding="utf-8")
            self.assertIn("dtoverlay=piscreen", text)
            self.assertIn("dtparam=audio=on", text)

    def test_other_overlay_is_kept(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "config.txt"
            path.write_text("dtoverlay=piscreen\n", encoding="utf-8")
            self._run(path, "waveshare35a")
            text = path.read_text(encoding="utf-8")
            self.assertIn("dtoverlay=piscreen", text)
            self.assertIn("dtoverlay=waveshare35a", text)


if __name__ == "__main__":
    unittest.main()
