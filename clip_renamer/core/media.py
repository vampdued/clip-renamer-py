"""Media probing and thumbnail generation behind a clean MediaProber port (0 Qt)."""

from __future__ import annotations

import hashlib
import json
import os
import shutil
import subprocess
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Protocol, cast


@dataclass(frozen=True, slots=True)
class ToolAvailability:
    ffprobe: bool
    ffmpeg: bool


@dataclass(frozen=True, slots=True)
class MediaProbeResult:
    filepath: str
    width: int = 0
    height: int = 0
    resolution: str = ""
    duration_sec: float | None = None
    media_format: str = ""
    size_bytes: int | None = None
    mtime: float | None = None
    thumbnail_path: str = ""
    error: str = ""


class MediaProber(Protocol):
    """External seam for ffprobe/ffmpeg (2 adapters: FfprobeInspector in prod, FakeMediaProber in tests)."""

    def check_tools(self) -> ToolAvailability: ...

    def probe_media(self, filepath: str, *, generate_thumbnail: bool = False) -> MediaProbeResult: ...


def standard_resolution(width: int, height: int) -> str:
    if width >= 7600 or height >= 4200:
        return "4320p"
    if width >= 3800 or height >= 2100:
        return "2160p"
    if width >= 2500 or height >= 1400:
        return "1440p"
    if width >= 1900 or height >= 1000:
        return "1080p"
    if width >= 1200 or height >= 700:
        return "720p"
    if height >= 480:
        return "480p"
    return f"{height}p" if height > 0 else ""


def classify_hdr_format(stream: dict[str, object]) -> str:
    side_data = stream.get("side_data_list")
    if isinstance(side_data, list):
        for raw_entry in cast(list[Any], side_data):
            if not isinstance(raw_entry, dict):
                continue
            entry = cast(dict[str, Any], raw_entry)
            sd_type = str(entry.get("side_data_type") or "").lower()
            if "dovi" in sd_type or "dolby vision" in sd_type:
                return "DOVI"
            if "hdr10+" in sd_type or "2094-40" in sd_type:
                return "HDR10+"
    transfer = str(stream.get("color_transfer") or "").lower()
    if transfer == "smpte2084":
        return "HDR10"
    if transfer == "arib-std-b67":
        return "HLG"
    return "SDR"


class FfprobeInspector:
    """Production MediaProber using ffprobe/ffmpeg with (path, size, mtime) thumbnail cache keys."""

    def __init__(self, thumbnails_dir: Path | None = None) -> None:
        self.thumbnails_dir = thumbnails_dir
        self._tools_cache: ToolAvailability | None = None

    def check_tools(self) -> ToolAvailability:
        if self._tools_cache is None:
            self._tools_cache = ToolAvailability(
                ffprobe=shutil.which("ffprobe") is not None,
                ffmpeg=shutil.which("ffmpeg") is not None,
            )
        return self._tools_cache

    def _thumbnail_key(self, filepath: str, size_bytes: int | None, mtime: float | None) -> str:
        raw = f"{os.path.normcase(os.path.normpath(filepath))}|{size_bytes}|{mtime}"
        return hashlib.sha256(raw.encode("utf-8")).hexdigest()[:24]

    def generate_thumbnail(
        self,
        filepath: str,
        *,
        duration_sec: float | None = None,
        size_bytes: int | None = None,
        mtime: float | None = None,
    ) -> str:
        if not self.thumbnails_dir or not self.check_tools().ffmpeg:
            return ""
        self.thumbnails_dir.mkdir(parents=True, exist_ok=True)
        out_path = self.thumbnails_dir / f"{self._thumbnail_key(filepath, size_bytes, mtime)}.jpg"
        if out_path.is_file():
            return str(out_path)
        seek_sec = min(5.0, max(0.0, duration_sec * 0.25)) if duration_sec and duration_sec > 0 else 1.0
        cmd = [
            "ffmpeg",
            "-y",
            "-ss",
            f"{seek_sec:.2f}",
            "-i",
            filepath,
            "-frames:v",
            "1",
            "-vf",
            "scale=320:-2",
            "-q:v",
            "4",
            str(out_path),
        ]
        try:
            subprocess.run(cmd, check=False, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, timeout=15)
        except Exception:
            return ""
        return str(out_path) if out_path.is_file() else ""

    def probe_media(self, filepath: str, *, generate_thumbnail: bool = False) -> MediaProbeResult:
        try:
            st = os.stat(filepath)
            size_bytes = st.st_size
            mtime = st.st_mtime
        except OSError as exc:
            return MediaProbeResult(filepath=filepath, error=str(exc))

        if not self.check_tools().ffprobe:
            return MediaProbeResult(
                filepath=filepath, size_bytes=size_bytes, mtime=mtime, error="ffprobe not installed"
            )

        cmd = [
            "ffprobe",
            "-v",
            "quiet",
            "-print_format",
            "json",
            "-show_streams",
            "-show_format",
            filepath,
        ]
        try:
            proc = subprocess.run(cmd, capture_output=True, text=True, check=False, timeout=20)
            if proc.returncode != 0 or not proc.stdout.strip():
                return MediaProbeResult(filepath=filepath, size_bytes=size_bytes, mtime=mtime, error="ffprobe failed")
            raw_data: Any = json.loads(proc.stdout)
        except Exception as exc:
            return MediaProbeResult(filepath=filepath, size_bytes=size_bytes, mtime=mtime, error=str(exc))

        data = cast(dict[str, Any], raw_data) if isinstance(raw_data, dict) else {}
        streams_raw: Any = data.get("streams")
        streams = cast(list[Any], streams_raw) if isinstance(streams_raw, list) else []
        vstream: dict[str, object] | None = None
        for raw_s in streams:
            if isinstance(raw_s, dict):
                s_dict = cast(dict[str, object], raw_s)
                if s_dict.get("codec_type") == "video":
                    vstream = s_dict
                    break
        width = int(cast(Any, vstream.get("width") or 0)) if vstream is not None else 0
        height = int(cast(Any, vstream.get("height") or 0)) if vstream is not None else 0
        media_format = classify_hdr_format(vstream) if vstream is not None else ""

        fmt_raw: Any = data.get("format")
        fmt = cast(dict[str, Any], fmt_raw) if isinstance(fmt_raw, dict) else {}
        dur_raw: Any = fmt.get("duration")
        try:
            duration_sec = round(float(dur_raw), 3) if isinstance(dur_raw, (int, float, str)) else None
        except (TypeError, ValueError):
            duration_sec = None

        thumb = ""
        if generate_thumbnail:
            thumb = self.generate_thumbnail(filepath, duration_sec=duration_sec, size_bytes=size_bytes, mtime=mtime)

        return MediaProbeResult(
            filepath=filepath,
            width=width,
            height=height,
            resolution=standard_resolution(width, height),
            duration_sec=duration_sec,
            media_format=media_format,
            size_bytes=size_bytes,
            mtime=mtime,
            thumbnail_path=thumb,
        )
