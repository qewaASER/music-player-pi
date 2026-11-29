"""Filesystem browsing and audio tag reading.

Only the directory that is currently on screen is read, so opening a USB stick
with thousands of files is instant.  Tags are read lazily for the visible rows
and cached in a small JSON database keyed by ``(path, mtime, size)``.
"""

from __future__ import annotations

import json
import logging
import os
import re
import tempfile
import threading
import time
from dataclasses import dataclass
from pathlib import Path

LOG = logging.getLogger(__name__)


@dataclass
class Entry:
    path: str
    name: str
    is_dir: bool
    title: str = ""
    artist: str = ""
    album: str = ""
    duration: float = 0.0
    subtitle: str = ""
    size: int = 0
    meta_loaded: bool = False

    def __post_init__(self) -> None:
        if not self.title:
            self.title = self.name


def natural_key(name: str) -> tuple:
    """Sort key so that ``track2`` comes before ``track10``."""
    parts = re.split(r"(\d+)", name.lower())
    return tuple((0, int(p)) if p.isdigit() else (1, p) for p in parts if p != "")


def list_entries(directory: str | os.PathLike[str], extensions: frozenset[str]) -> list[Entry]:
    """List sub directories and audio files, folders first."""
    base = Path(directory)
    dirs: list[Entry] = []
    files: list[Entry] = []
    with os.scandir(base) as it:
        for de in it:
            name = de.name
            if name.startswith("."):
                continue
            try:
                if de.is_dir(follow_symlinks=False):
                    dirs.append(Entry(path=str(de.path), name=name, is_dir=True, title=name, subtitle="文件夹"))
                    continue
                if not de.is_file(follow_symlinks=False):
                    continue
            except OSError:
                continue
            suffix = Path(name).suffix.lower().lstrip(".")
            if suffix not in extensions:
                continue
            stem = Path(name).stem
            files.append(
                Entry(
                    path=str(de.path),
                    name=name,
                    is_dir=False,
                    title=stem,
                    size=de.stat().st_size,
                )
            )
    dirs.sort(key=lambda e: natural_key(e.name))
    files.sort(key=lambda e: natural_key(e.name))
    return dirs + files


def count_audio(path: str | os.PathLike[str], extensions: frozenset[str], max_depth: int = 2, max_dirs: int = 200) -> int:
    """Quick probe used to choose the best partition of a USB device."""
    found = 0
    seen = 0
    stack: list[tuple[Path, int]] = [(Path(path), 0)]
    while stack and seen < max_dirs:
        current, depth = stack.pop()
        seen += 1
        try:
            with os.scandir(current) as it:
                for de in it:
                    try:
                        if de.is_dir(follow_symlinks=False):
                            if depth < max_depth and not de.name.startswith("."):
                                stack.append((Path(de.path), depth + 1))
                        elif de.is_file(follow_symlinks=False):
                            if Path(de.name).suffix.lower().lstrip(".") in extensions:
                                found += 1
                                if found >= 5:
                                    return found
                    except OSError:
                        continue
        except OSError:
            continue
    return found


# --------------------------------------------------------------------------- #
# tag reading
# --------------------------------------------------------------------------- #
def _first(value) -> str:
    if value is None:
        return ""
    if isinstance(value, (list, tuple)):
        return str(value[0]).strip() if value else ""
    return str(value).strip()


def parse_filename(stem: str) -> tuple[str, str]:
    """Best effort ``artist - title`` extraction from a file name."""
    cleaned = re.sub(r"^\s*\d{1,3}[\s._\-]+", "", stem).strip()
    if " - " in cleaned:
        artist, title = cleaned.split(" - ", 1)
        artist, title = artist.strip(), title.strip()
        if 0 < len(artist) <= 48 and title:
            return title, artist
    return cleaned or stem, ""


def read_tags(path: str) -> dict:
    """Return ``title/artist/album/duration`` using mutagen when available."""
    stem = Path(path).stem
    fallback_title, fallback_artist = parse_filename(stem)
    info = {"title": fallback_title, "artist": fallback_artist, "album": "", "duration": 0.0}

    try:
        from mutagen import File as MutagenFile  # type: ignore
    except Exception:  # pragma: no cover - mutagen is optional
        return info

    try:
        audio = MutagenFile(path, easy=True)
    except Exception as exc:  # noqa: BLE001 - broken tags are common
        LOG.debug("读取标签失败 %s: %s", path, exc)
        return info
    if audio is None:
        return info

    tags = getattr(audio, "tags", None)
    if tags:
        try:
            title = _first(tags.get("title"))
            artist = _first(tags.get("artist")) or _first(tags.get("albumartist"))
            album = _first(tags.get("album"))
            if title:
                info["title"] = title
            if artist:
                info["artist"] = artist
            if album:
                info["album"] = album
        except Exception as exc:  # noqa: BLE001
            LOG.debug("解析标签失败 %s: %s", path, exc)

    length = getattr(getattr(audio, "info", None), "length", 0.0)
    try:
        info["duration"] = max(0.0, float(length))
    except (TypeError, ValueError):
        pass
    return info


class MetadataCache:
    """Persistent, thread safe tag cache."""

    VERSION = 1

    def __init__(self, cache_path: str | os.PathLike[str]):
        self.path = Path(cache_path)
        self._lock = threading.Lock()
        self._tracks: dict[str, dict] = {}
        self._dirty = False
        self._last_save = 0.0
        self._load()

    def _load(self) -> None:
        try:
            with open(self.path, "r", encoding="utf-8") as fh:
                data = json.load(fh)
            if data.get("version") == self.VERSION and isinstance(data.get("tracks"), dict):
                self._tracks = data["tracks"]
                LOG.info("标签缓存: %d 条", len(self._tracks))
        except FileNotFoundError:
            return
        except (OSError, ValueError) as exc:
            LOG.warning("标签缓存损坏，忽略: %s", exc)

    def _stat_key(self, path: str) -> tuple[int, int] | None:
        try:
            st = os.stat(path)
        except OSError:
            return None
        return (st.st_mtime_ns, st.st_size)

    def lookup(self, path: str) -> dict:
        """Return tags for *path*, reading them on a cache miss."""
        stat = self._stat_key(path)
        if stat is None:
            return {"title": Path(path).stem, "artist": "", "album": "", "duration": 0.0}
        with self._lock:
            cached = self._tracks.get(path)
        if cached and cached.get("mtime") == stat[0] and cached.get("size") == stat[1]:
            return cached

        info = read_tags(path)
        record = {
            "mtime": stat[0],
            "size": stat[1],
            "title": info["title"],
            "artist": info["artist"],
            "album": info["album"],
            "duration": info["duration"],
        }
        with self._lock:
            self._tracks[path] = record
            self._dirty = True
        return record

    def hydrate(self, entry: Entry) -> Entry:
        if entry.is_dir or entry.meta_loaded:
            return entry
        info = self.lookup(entry.path)
        entry.title = info.get("title") or entry.title
        entry.artist = info.get("artist") or ""
        entry.album = info.get("album") or ""
        entry.duration = float(info.get("duration") or 0.0)
        entry.meta_loaded = True
        return entry

    def save(self, force: bool = False) -> None:
        with self._lock:
            if not self._dirty:
                return
            if not force and time.monotonic() - self._last_save < 10:
                return
            data = {"version": self.VERSION, "tracks": self._tracks}
            self._dirty = False
            self._last_save = time.monotonic()
        try:
            self.path.parent.mkdir(parents=True, exist_ok=True)
            fd, tmp = tempfile.mkstemp(prefix=".metadata-", dir=str(self.path.parent))
            try:
                with os.fdopen(fd, "w", encoding="utf-8") as fh:
                    json.dump(data, fh, ensure_ascii=False, separators=(",", ":"))
                os.replace(tmp, self.path)
            finally:
                if os.path.exists(tmp):
                    os.unlink(tmp)
        except (OSError, UnicodeError) as exc:
            LOG.warning("保存标签缓存失败: %s", exc)

    def close(self) -> None:
        self.save(force=True)
