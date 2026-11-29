#!/usr/bin/env python3
"""Rewrite a Raspberry Pi ``config.txt`` for the touch music player.

It:
  * comments out ``dtparam=spi=on`` (it would fight the display for CE0),
  * removes old ``dtoverlay=waveshare35a`` / ``dtparam=audio=on|off`` lines,
  * appends a managed block guarded by marker comments, starting with ``[all]``
    so that a preceding ``[pi4]``/``[cm4]`` filter cannot swallow it.

Usage:
    configure-boot.py /boot/firmware/config.txt waveshare35a
"""

from __future__ import annotations

import re
import sys
from pathlib import Path

START = "# --- rpi-touch-player ---"
END = "# --- end rpi-touch-player ---"


def configure(path: str | Path, overlay: str = "waveshare35a") -> Path:
    target = Path(path)
    if target.exists():
        text = target.read_text(encoding="utf-8", errors="replace")
    else:
        target.parent.mkdir(parents=True, exist_ok=True)
        text = ""

    cleaned: list[str] = []
    for line in text.splitlines():
        stripped = line.strip()
        if re.fullmatch(r"dtparam=spi(=on)?", stripped):
            cleaned.append("# " + line + "  # disabled by rpi-touch-player")
            continue
        if re.fullmatch(rf"dtoverlay={re.escape(overlay)}(,.*)?", stripped):
            continue
        if re.fullmatch(r"dtparam=audio=on", stripped):
            continue
        if re.fullmatch(r"dtparam=audio=off", stripped):
            cleaned.append("# " + line + "  # disabled by rpi-touch-player")
            continue
        cleaned.append(line)

    out: list[str] = []
    inside = False
    for line in cleaned:
        if line.strip() == START:
            inside = True
            # Drop the "[all]" + blank line that belongs to our own block.
            if out and out[-1].strip() == "[all]":
                out.pop()
                if out and not out[-1].strip():
                    out.pop()
            continue
        if inside and line.strip() == END:
            inside = False
            continue
        if not inside:
            out.append(line)

    while out and not out[-1].strip():
        out.pop()
    out += [
        "",
        "[all]",
        START,
        "dtparam=audio=on",
        f"dtoverlay={overlay}",
        END,
        "",
    ]

    target.write_text("\n".join(out), encoding="utf-8")
    return target


def main(argv: list[str]) -> int:
    if len(argv) < 2:
        print(__doc__.strip(), file=sys.stderr)
        return 2
    overlay = argv[2] if len(argv) > 2 else "waveshare35a"
    configure(argv[1], overlay)
    print(f"已更新 {argv[1]}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv))
