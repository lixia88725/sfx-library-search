"""Production audition Interface: resolve a registered ID to media or waveform.

Callers do not choose file paths, cache keys, or whether an ID represents a
search window or a whole file. Authorization and HTTP delivery stay outside.
"""

import json
import os
import re
import subprocess
from dataclasses import dataclass
from pathlib import Path
from threading import BoundedSemaphore, Lock

import audibility

_ROUTE = re.compile(r"/api/(preview|wave|original)/([0-9a-f]{32})")
_FULL_PREVIEW_SECONDS = 300
_FULL_WAVE_SECONDS = 180
_DIRECT_MP3_BYTES = 25 * 1024 * 1024


@dataclass(frozen=True)
class MediaFile:
    path: Path
    content_type: str
    attachment_name: str | None = None


class MediaMissing(Exception):
    """No registered clip or a missing file on a route that reports 404."""


class MediaUnavailable(Exception):
    """Known clip whose media cannot be prepared; message is safe for clients."""


@dataclass(frozen=True)
class _Clip:
    rel: str
    pos: int
    n: int
    sr: int

    @property
    def full(self):
        return self.n <= 0 or self.sr <= 0


class Audition:
    def __init__(self, store, ffmpeg, lookup, cached_source, whole_source):
        self._store = Path(store)
        self._ffmpeg = str(ffmpeg)
        self._lookup = lookup
        self._cached_source = cached_source
        self._whole_source = whole_source
        # Bounded stripes never discard a held lock. Preview and wave of the
        # same ID share a stripe and cannot publish the same .part concurrently.
        self._locks = tuple(Lock() for _ in range(128))
        self._ffmpeg_gate = BoundedSemaphore(2)

    def get(self, path):
        """Return MediaFile or v2 JSON bytes; None means not a media route."""
        match = _ROUTE.fullmatch(path)
        if not match:
            return None
        op, key = match.groups()
        clip = None
        try:
            row = self._lookup(key)
            if row is None:
                raise MediaMissing
            clip = _Clip(*row)
            if op == "original":
                return MediaFile(
                    self._cached_source(clip.rel),
                    "application/octet-stream",
                    Path(clip.rel).name,
                )
            with self._locks[int(key[-8:], 16) % len(self._locks)]:
                if op == "wave":
                    return self._wave(key, clip)
                return MediaFile(self._preview(key, clip), "audio/mpeg")
        except MediaMissing:
            raise
        except Exception as exc:
            if isinstance(exc, FileNotFoundError) and (
                op == "wave" or (op == "preview" and clip and clip.full)
            ):
                raise MediaMissing from exc
            message = (
                "音频暂不可播放，请重试或下载原件。"
                if op == "preview" and (clip is None or clip.full)
                else "素材暂不可读，请检查素材目录和读取权限"
            )
            raise MediaUnavailable(message) from exc

    def _preview(self, key, clip):
        dest = self._store / f"{key}.mp3"
        if clip.full:
            src = self._whole_source(clip.rel)
            if src.suffix.lower() == ".mp3":
                try:
                    if 0 < src.stat().st_size <= _DIRECT_MP3_BYTES:
                        return src
                except OSError:
                    pass
            if dest.exists():
                return dest
            seek, duration, timeout = [], _FULL_PREVIEW_SECONDS, 60
        else:
            if dest.exists():
                return dest
            src = self._cached_source(clip.rel)
            # Preserve the production half-second pre-roll and search end point.
            seek = ["-ss", str(max(0, clip.pos / clip.sr - 0.5))]
            duration = (clip.n + min(clip.pos, clip.sr // 2)) / clip.sr
            timeout = 40
        tmp = dest.with_suffix(".part")
        try:
            with self._ffmpeg_gate:
                subprocess.run(
                    [
                        self._ffmpeg,
                        "-nostdin",
                        "-loglevel",
                        "error",
                        "-y",
                        *seek,
                        "-i",
                        str(src),
                        "-t",
                        str(duration),
                        "-vn",
                        "-ac",
                        "2",
                        "-ar",
                        "44100",
                        "-b:a",
                        "160k",
                        "-f",
                        "mp3",
                        str(tmp),
                    ],
                    check=True,
                    timeout=timeout,
                )
            os.replace(tmp, dest)
        finally:
            tmp.unlink(missing_ok=True)
        return dest

    def _wave(self, key, clip):
        dest = self._store / f"{key}.wave.v{audibility.WAVE_VERSION}.json"
        # Retain legacy ordering: a clip wave also ensures the preview exists.
        if not clip.full:
            src = self._preview(key, clip)
        try:
            raw = dest.read_bytes()
            obj = json.loads(raw)
            if (
                isinstance(obj, dict)
                and obj.get("v") == audibility.WAVE_VERSION
                and isinstance(obj.get("peaks"), list)
            ):
                return raw
        except (OSError, ValueError):
            pass
        if clip.full:
            src = self._whole_source(clip.rel)
        with self._ffmpeg_gate:
            payload = audibility.analyze_media_file(
                self._ffmpeg, src, max_seconds=_FULL_WAVE_SECONDS if clip.full else None
            )
        data = json.dumps(payload, separators=(",", ":")).encode("utf-8")
        tmp = dest.with_suffix(".part")
        try:
            tmp.write_bytes(data)
            os.replace(tmp, dest)
        finally:
            tmp.unlink(missing_ok=True)
        return data
