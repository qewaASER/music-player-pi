"""Thin, dependency free controller for an ``mpv`` subprocess.

mpv is used as the audio engine because it decodes basically every format a
USB stick may contain (mp3/flac/ogg/opus/wav/m4a/ape/wv/...), does gapless
playback and is available in Raspberry Pi OS.  It is driven over its JSON IPC
socket; no python-mpv bindings are required.
"""

from __future__ import annotations

import json
import logging
import os
import socket
import subprocess
import threading
import time
from pathlib import Path

LOG = logging.getLogger(__name__)


class MpvError(RuntimeError):
    pass


class MpvPlayer:
    def __init__(self, cfg):
        self.cfg = cfg
        self.proc: subprocess.Popen | None = None
        self.sock: socket.socket | None = None
        self.alive = False
        self.last_error = ""

        self._send_lock = threading.Lock()
        self._reply_lock = threading.Condition()
        self._replies: dict[int, dict] = {}
        self._next_id = 1
        self._reader: threading.Thread | None = None
        self._log_handle = None
        self._playlist_file = Path(cfg.cache_dir) / "queue.m3u8"

    # ------------------------------------------------------------------ #
    # lifecycle
    # ------------------------------------------------------------------ #
    def start(self, timeout: float = 8.0) -> None:
        sock_path = self.cfg.mpv_socket_path
        sock_path.parent.mkdir(parents=True, exist_ok=True)
        for stale in (sock_path,):
            try:
                stale.unlink()
            except FileNotFoundError:
                pass
            except OSError:
                pass

        args = [
            self.cfg.mpv_path,
            "--idle=yes",
            "--no-video",
            "--no-terminal",
            "--really-quiet",
            "--no-config",
            "--gapless-audio=yes",
            "--cache=no",
            "--volume-max=100",
            "--msg-level=all=warn",
            f"--input-ipc-server={sock_path}",
            f"--volume={int(self.cfg.initial_volume)}",
        ]
        if self.cfg.ao and self.cfg.ao != "auto":
            args.append(f"--ao={self.cfg.ao}")
        if self.cfg.audio_device and self.cfg.audio_device != "auto":
            args.append(f"--audio-device={self.cfg.audio_device}")

        log_path = Path(self.cfg.cache_dir) / "mpv.log"
        try:
            log_path.parent.mkdir(parents=True, exist_ok=True)
            self._log_handle = open(log_path, "ab", buffering=0)
        except OSError:
            self._log_handle = subprocess.DEVNULL

        LOG.info("启动 mpv: %s", " ".join(args))
        try:
            self.proc = subprocess.Popen(
                args,
                stdin=subprocess.DEVNULL,
                stdout=subprocess.DEVNULL,
                stderr=self._log_handle,
                start_new_session=True,
            )
        except (OSError, ValueError) as exc:
            raise MpvError(f"无法启动 {self.cfg.mpv_path}: {exc}") from exc

        deadline = time.monotonic() + timeout
        self.sock = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
        while time.monotonic() < deadline:
            if self.proc.poll() is not None:
                raise MpvError(f"mpv 启动后立即退出（返回码 {self.proc.returncode}），详见 {log_path}")
            if sock_path.exists():
                try:
                    self.sock.connect(str(sock_path))
                    break
                except (ConnectionRefusedError, FileNotFoundError, OSError):
                    pass
            time.sleep(0.05)
        else:
            self.close()
            raise MpvError("连接 mpv IPC 超时")

        self.alive = True
        self._reader = threading.Thread(target=self._read_loop, name="mpv-ipc", daemon=True)
        self._reader.start()
        version = self.get_property("mpv-version", "")
        LOG.info("mpv 已连接 (%s)", version or "unknown")

    def close(self) -> None:
        if self.alive:
            try:
                self.command("quit", timeout=1.0)
            except MpvError:
                pass
        self.alive = False
        if self.sock is not None:
            try:
                self.sock.shutdown(socket.SHUT_RDWR)
            except OSError:
                pass
            try:
                self.sock.close()
            except OSError:
                pass
            self.sock = None
        if self.proc is not None:
            try:
                self.proc.wait(timeout=2)
            except subprocess.TimeoutExpired:
                self.proc.terminate()
                try:
                    self.proc.wait(timeout=2)
                except subprocess.TimeoutExpired:
                    self.proc.kill()
            self.proc = None
        if self._log_handle not in (None, subprocess.DEVNULL):
            try:
                self._log_handle.close()
            except OSError:
                pass
        self._log_handle = None
        try:
            self.cfg.mpv_socket_path.unlink()
        except OSError:
            pass

    def restart(self) -> None:
        LOG.warning("重启 mpv")
        self.close()
        time.sleep(0.2)
        self.start()

    # ------------------------------------------------------------------ #
    # IPC
    # ------------------------------------------------------------------ #
    def _read_loop(self) -> None:
        sock = self.sock
        assert sock is not None
        buffer = b""
        try:
            while True:
                chunk = sock.recv(65536)
                if not chunk:
                    break
                buffer += chunk
                while b"\n" in buffer:
                    line, buffer = buffer.split(b"\n", 1)
                    line = line.strip()
                    if not line:
                        continue
                    try:
                        message = json.loads(line)
                    except ValueError:
                        continue
                    request_id = message.get("request_id")
                    if request_id is not None:
                        with self._reply_lock:
                            self._replies[int(request_id)] = message
                            self._reply_lock.notify_all()
                    elif "event" in message:
                        event = message["event"]
                        if event in ("end-file", "file-loaded"):
                            LOG.debug("mpv 事件 %s: %s", event, message)
                        elif event in ("audio-reconfig", "audio-device", "idle"):
                            LOG.debug("mpv 事件 %s", event)
        except OSError:
            pass
        finally:
            if self.sock is sock:
                self.alive = False
            with self._reply_lock:
                self._reply_lock.notify_all()

    def command(self, *args, timeout: float = 6.0):
        if not self.alive or self.sock is None:
            raise MpvError("mpv 未运行")
        with self._send_lock:
            request_id = self._next_id
            self._next_id += 1
            payload = json.dumps({"command": list(args), "request_id": request_id}) + "\n"
            try:
                self.sock.sendall(payload.encode("utf-8"))
            except OSError as exc:
                self.alive = False
                raise MpvError(f"发送命令失败: {exc}") from exc

            deadline = time.monotonic() + timeout
            with self._reply_lock:
                while request_id not in self._replies:
                    remaining = deadline - time.monotonic()
                    if remaining <= 0:
                        self._replies.pop(request_id, None)
                        raise MpvError(f"mpv 命令超时: {args[0] if args else '?'}")
                    self._reply_lock.wait(remaining)
                reply = self._replies.pop(request_id)
        if reply.get("error") != "success":
            raise MpvError(f"mpv 命令失败 ({args[0] if args else '?'}): {reply.get('error')}")
        return reply.get("data")

    def get_property(self, name: str, default=None, timeout: float = 1.5):
        try:
            return self.command("get_property", name, timeout=timeout)
        except MpvError:
            return default

    def set_property(self, name: str, value) -> None:
        self.command("set_property", name, value)

    # ------------------------------------------------------------------ #
    # playback
    # ------------------------------------------------------------------ #
    def play(self, paths: list[str], index: int = 0, start: float = 0.0, paused: bool = False) -> None:
        """Replace the playlist with *paths* and start at *index*."""
        if not paths:
            self.stop()
            return
        index = max(0, min(index, len(paths) - 1))
        self._write_playlist(paths)
        self.set_property("pause", True)
        self.command("loadlist", str(self._playlist_file), "replace")
        self.set_property("playlist-pos", index)
        if start > 0.5:
            self.command("seek", float(start), "absolute")
        self.set_property("pause", bool(paused))

    def _write_playlist(self, paths: list[str]) -> None:
        self._playlist_file.parent.mkdir(parents=True, exist_ok=True)
        tmp = self._playlist_file.with_suffix(".tmp")
        with open(tmp, "w", encoding="utf-8", newline="\n") as fh:
            fh.write("#EXTM3U\n")
            for path in paths:
                # Newlines are illegal in m3u entries; skip such exotic names.
                fh.write(str(path).replace("\n", " ") + "\n")
        os.replace(tmp, self._playlist_file)

    def stop(self) -> None:
        try:
            self.command("stop")
        except MpvError:
            pass

    def toggle_pause(self) -> None:
        current = bool(self.get_property("pause", True))
        self.set_property("pause", not current)

    def set_pause(self, paused: bool) -> None:
        self.set_property("pause", bool(paused))

    def next(self) -> None:
        try:
            self.command("playlist-next")
            self.set_property("pause", False)
        except MpvError as exc:
            LOG.debug("下一首失败: %s", exc)

    def previous(self) -> None:
        position = float(self.get_property("time-pos", 0.0) or 0.0)
        try:
            if position > 4.0:
                self.command("seek", 0, "absolute")
            else:
                self.command("playlist-prev")
                self.set_property("pause", False)
        except MpvError as exc:
            LOG.debug("上一首失败: %s", exc)

    def seek(self, seconds: float) -> None:
        try:
            self.command("seek", max(0.0, float(seconds)), "absolute")
        except MpvError as exc:
            LOG.debug("跳转失败: %s", exc)

    def set_volume(self, volume: int) -> None:
        try:
            self.set_property("volume", max(0, min(100, int(volume))))
        except MpvError as exc:
            LOG.debug("设置音量失败: %s", exc)

    def set_repeat(self, mode: str) -> None:
        try:
            if mode == "one":
                self.set_property("loop-file", "inf")
                self.set_property("loop-playlist", "no")
            elif mode == "all":
                self.set_property("loop-file", "no")
                self.set_property("loop-playlist", "inf")
            else:
                self.set_property("loop-file", "no")
                self.set_property("loop-playlist", "no")
        except MpvError as exc:
            LOG.debug("设置循环模式失败: %s", exc)

    def snapshot(self) -> dict | None:
        """Poll the handful of properties the UI needs."""
        if not self.alive:
            return None
        if self.proc is not None and self.proc.poll() is not None:
            self.alive = False
            return None
        try:
            playlist_pos = int(self.get_property("playlist-pos", -1) or -1)
            position = float(self.get_property("time-pos", 0.0) or 0.0)
            duration = float(self.get_property("duration", 0.0) or 0.0)
            paused = bool(self.get_property("pause", True))
            volume = int(round(float(self.get_property("volume", 0) or 0)))
            idle = bool(self.get_property("idle-active", True))
        except (TypeError, ValueError):
            return None
        return {
            "playlist_pos": playlist_pos,
            "pos": max(0.0, position),
            "duration": max(0.0, duration),
            "paused": paused,
            "volume": max(0, min(100, volume)),
            "idle": idle,
        }
