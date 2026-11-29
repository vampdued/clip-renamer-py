"""media_utils.py — Deep module for media probing and thumbnail generation.

Consolidates:
  1. ffprobe stream and side-data parsing (Dolby Vision, HDR10+, HDR10, HLG, SDR).
  2. Resolution standardization and duration formatting.
  3. ffmpeg frame capture and SHA-256 thumbnail disk caching.
  4. Non-fatal ToolAvailability probing for ffmpeg/ffprobe binaries.
"""

from __future__ import annotations

import contextlib
import hashlib
import json
import logging
import os
import re
import subprocess
import threading
from dataclasses import dataclass, field
from typing import Any, Dict, List, Optional, Tuple

logger = logging.getLogger("media_utils")

FFMPEG_PATH = 'ffmpeg'
FFPROBE_PATH = 'ffprobe'


@dataclass
class ToolAvailability:
    """Status of external CLI tools."""

    ffmpeg: bool = False
    ffprobe: bool = False


@dataclass
class MediaProbeResult:
    """Consolidated media probing and thumbnail output.

    Tool state has one representation (F-039): ``tools``. The ``*_missing``
    flags are derived properties so call sites read whichever form fits
    without a second source of truth.
    """

    filepath: str
    media_info: Dict[str, Any] = field(default_factory=dict)
    thumbnail_path: Optional[str] = None
    warnings: List[str] = field(default_factory=list)
    tools: ToolAvailability = field(default_factory=ToolAvailability)

    @property
    def ffmpeg_missing(self) -> bool:
        return not self.tools.ffmpeg

    @property
    def ffprobe_missing(self) -> bool:
        return not self.tools.ffprobe


class MediaInspector:
    """Deep module coordinating media analysis and thumbnail creation."""

    _cached_tools: Optional[ToolAvailability] = None
    _cache_lock: threading.Lock = threading.Lock()

    def __init__(
        self,
        ffmpeg_path: str = FFMPEG_PATH,
        ffprobe_path: str = FFPROBE_PATH,
        probe_timeout: float = 15.0,
        thumb_timeout: float = 20.0,
    ):
        self.ffmpeg_path = ffmpeg_path
        self.ffprobe_path = ffprobe_path
        self.probe_timeout = probe_timeout
        self.thumb_timeout = thumb_timeout

    def check_tools(self, force_refresh: bool = False) -> ToolAvailability:
        """Checks if ffmpeg and ffprobe are available and executable (cached per-process)."""
        is_default_paths = self.ffmpeg_path == FFMPEG_PATH and self.ffprobe_path == FFPROBE_PATH
        if is_default_paths and not force_refresh and MediaInspector._cached_tools is not None:
            return MediaInspector._cached_tools

        with MediaInspector._cache_lock:
            if is_default_paths and not force_refresh and MediaInspector._cached_tools is not None:
                return MediaInspector._cached_tools

            def tool_exists(cmd: str) -> bool:
                try:
                    proc = subprocess.run(
                        [cmd, '-version'],
                        capture_output=True,
                        text=True,
                        encoding='utf-8',
                        errors='replace',
                        timeout=5,
                        startupinfo=self._get_startupinfo(),
                    )
                    return proc.returncode == 0
                except Exception:
                    return False

            availability = ToolAvailability(
                ffmpeg=tool_exists(self.ffmpeg_path),
                ffprobe=tool_exists(self.ffprobe_path),
            )
            if is_default_paths:
                MediaInspector._cached_tools = availability
            return availability

    @classmethod
    def reset_tool_cache(cls) -> None:
        """Reset the cached tool availability."""
        with cls._cache_lock:
            cls._cached_tools = None

    @classmethod
    @contextlib.contextmanager
    def mock_tool_availability(cls, ffmpeg: bool = True, ffprobe: bool = True):
        """Scoped context manager for negative tool availability tests."""
        with cls._cache_lock:
            previous = cls._cached_tools
            cls._cached_tools = ToolAvailability(ffmpeg=ffmpeg, ffprobe=ffprobe)
        try:
            yield cls._cached_tools
        finally:
            with cls._cache_lock:
                cls._cached_tools = previous

    def determine_media_format(
        self,
        color_space: Optional[str],
        color_transfer: Optional[str],
        color_primaries: Optional[str],
        side_data_list: Optional[List[Dict[str, Any]]],
        filepath: str,
    ) -> str:
        """Determines HDR/Dolby Vision format from ffprobe metadata and filename heuristics."""
        # 1. Dolby Vision metadata from stream side_data_list (most reliable)
        if side_data_list:
            for side_data in side_data_list:
                side_type = side_data.get('side_data_type', '')
                # Case-insensitive: 'DOVI'/'Dolby' are subsumed by the .lower() checks (F-041).
                if (
                    'dovi' in side_type.lower()
                    or 'dolby' in side_type.lower()
                    or side_data.get('dv_profile') is not None
                ):
                    return "DoVi"

        # 2. Filename heuristic for Dolby Vision
        if re.search(r'\b(DoVi|DV|Dolby\.?Vision)\b', os.path.basename(filepath), re.IGNORECASE):
            return "DoVi"

        # 3. HDR10 / HDR10+ / HLG color transfer curves
        # 'smpt2084' is kept as tolerance for a misspelled transfer value (F-041:
        # likely a typo of 'smpte2084', but dropping it would change behavior).
        if color_transfer and color_transfer.lower() in ['smpte2084', 'smpte-st-2084', 'pq', 'smpt2084']:
            if re.search(r'(?i)\bHDR10\+(?=[._\s-]|$)', os.path.basename(filepath)):
                return "HDR10+"
            return "HDR10"
        elif color_transfer and color_transfer.lower() in ['arib-std-b67', 'hlg']:
            return "HLG"

        # 4. Fallback: generic HDR in filename
        if re.search(r'\bHDR\b', os.path.basename(filepath), re.IGNORECASE):
            return "HDR"

        return "SDR"

    def get_standard_resolution(self, width: int, height: int) -> str:
        """Converts pixel dimensions to standard labels ('1080p', '2160p', etc.)."""
        standard_resolutions: List[Tuple[int, int, str]] = [
            (7680, 4320, "4320p"),
            (3840, 2160, "2160p"),
            (2560, 1440, "1440p"),
            (1920, 1080, "1080p"),
            (1280, 720, "720p"),
            (854, 480, "480p"),
            (640, 360, "360p"),
        ]
        if width == 0 or height == 0:
            return "Unknown"

        # The exact-match loop is subsumed by the fuzzy loop below (F-042):
        # an exact (w, h) pair always satisfies abs(w-std_w)<=40 with the
        # height window, at the same table entry (nearest other width is
        # >200px away), so the first loop could never return differently.
        for std_w, std_h, lbl in standard_resolutions:
            if abs(width - std_w) <= 40:
                if (height <= std_h + 20 and height >= std_h * 0.70) or (
                    height >= std_h - 20 and height <= std_h * 1.30
                ):
                    return lbl

        if height >= 3800:
            return "4320p"
        if height >= 1800:
            return "2160p"
        if height >= 1200:
            return "1440p"
        if height >= 1000:
            return "1080p"
        if height >= 680:
            return "720p"
        if height >= 440:
            return "480p"
        if height >= 320:
            return "360p"
        return f"{height}p"

    def get_media_info(self, filepath: str, use_standard_res: bool = True) -> Dict[str, Any]:
        """Runs ffprobe to extract stream dimensions, duration, codec, and HDR format."""
        default_error_info = {
            'width': 0,
            'height': 0,
            'video_codec': 'N/A',
            'duration': 'N/A',
            'media_format': 'UNK',
            'resolution': 'Unknown',
        }

        if not os.path.exists(filepath):
            return default_error_info

        cmd = [
            self.ffprobe_path,
            '-v',
            'error',
            '-select_streams',
            'v:0',
            '-show_entries',
            'stream',
            '-show_entries',
            'format=duration',
            '-of',
            'json',
            filepath,
        ]

        try:
            result = subprocess.run(
                cmd,
                capture_output=True,
                text=True,
                encoding='utf-8',
                errors='replace',
                check=True,
                startupinfo=self._get_startupinfo(),
                timeout=self.probe_timeout,
            )
            if not result or not result.stdout:
                return default_error_info

            data = json.loads(result.stdout)
            if 'streams' in data and data['streams']:
                stream = data['streams'][0]
                width = int(stream.get('width', 0))
                height = int(stream.get('height', 0))
                codec = stream.get('codec_name', 'N/A')
                media_format = self.determine_media_format(
                    stream.get('color_space'),
                    stream.get('color_transfer'),
                    stream.get('color_primaries'),
                    stream.get('side_data_list', []),
                    filepath,
                )
                resolution = (
                    self.get_standard_resolution(width, height)
                    if use_standard_res
                    else (f"{height}p" if height else "Unknown")
                )

                info = {
                    'width': width,
                    'height': height,
                    'video_codec': codec,
                    'media_format': media_format,
                    'resolution': resolution,
                }

                duration_str = data.get('format', {}).get('duration')
                if duration_str:
                    try:
                        secs = float(duration_str)
                        if secs < 3600:
                            m, s = divmod(secs, 60)
                            info['duration'] = f"{int(m):02d}:{int(s):02d}"
                        else:
                            h, r = divmod(secs, 3600)
                            m, s = divmod(r, 60)
                            info['duration'] = f"{int(h):01d}:{int(m):02d}:{int(s):02d}"
                    except (ValueError, TypeError):
                        info['duration'] = "Unknown"
                else:
                    info['duration'] = "Unknown"

                return info

            return default_error_info

        except (subprocess.CalledProcessError, subprocess.TimeoutExpired, json.JSONDecodeError, FileNotFoundError) as e:
            logger.warning(f"ffprobe failed for {os.path.basename(filepath)}: {e}")
            return default_error_info

    def generate_thumbnail(self, filepath: str, cache_dir: str, scale_width: int = 320) -> Optional[str]:
        """Generates a high-quality video thumbnail using ffmpeg."""
        if not os.path.exists(filepath):
            return None

        try:
            os.makedirs(cache_dir, exist_ok=True)
            path_hash = hashlib.sha256(filepath.encode('utf-8')).hexdigest()
            thumbnail_filename = f"{path_hash}.jpg"
            thumbnail_filepath = os.path.join(cache_dir, thumbnail_filename)

            if os.path.exists(thumbnail_filepath):
                return thumbnail_filepath

            cmd = [
                self.ffmpeg_path,
                '-v',
                'error',
                '-ss',
                '00:00:05',
                '-i',
                filepath,
                '-vframes',
                '1',
                '-q:v',
                '3',
                '-vf',
                f'scale={scale_width}:-1',
                thumbnail_filepath,
            ]

            subprocess.run(
                cmd, check=True, capture_output=True, startupinfo=self._get_startupinfo(), timeout=self.thumb_timeout
            )

            return thumbnail_filepath if os.path.exists(thumbnail_filepath) else None

        except (subprocess.CalledProcessError, subprocess.TimeoutExpired, FileNotFoundError) as e:
            logger.warning(f"Thumbnail generation failed for {os.path.basename(filepath)}: {e}")
            return None
        except Exception as e:
            logger.exception(f"Unexpected thumbnail error for {os.path.basename(filepath)}: {e}")
            return None

    def probe_media(
        self,
        filepath: str,
        cache_dir: Optional[str] = None,
        probe_enabled: bool = True,
        extract_thumbnail: bool = True,
        use_standard_res: bool = True,
        tools: Optional[ToolAvailability] = None,
    ) -> MediaProbeResult:
        """Unified entry point for complete media inspection and thumbnailing."""
        tool_status = tools if tools is not None else self.check_tools()
        warnings: List[str] = []

        # 1. Probe stream info
        media_info = {
            'width': 0,
            'height': 0,
            'video_codec': 'N/A',
            'duration': 'N/A',
            'media_format': 'UNK',
            'resolution': 'Unknown',
        }
        if probe_enabled:
            if tool_status.ffprobe:
                media_info = self.get_media_info(filepath, use_standard_res=use_standard_res)
                if media_info.get('width', 0) == 0 and media_info.get('video_codec') == 'N/A':
                    warnings.append(f"Probe failed for {os.path.basename(filepath)}")
            else:
                warnings.append(f"ffprobe not available for {os.path.basename(filepath)}")

        # 2. Thumbnail extraction
        thumb_path: Optional[str] = None
        if extract_thumbnail and cache_dir:
            if tool_status.ffmpeg:
                thumb_path = self.generate_thumbnail(filepath, cache_dir)
                if not thumb_path:
                    warnings.append(f"Thumbnail generation failed for {os.path.basename(filepath)}")
            else:
                warnings.append(f"ffmpeg not available for {os.path.basename(filepath)}")

        return MediaProbeResult(
            filepath=filepath,
            media_info=media_info,
            thumbnail_path=thumb_path,
            warnings=warnings,
            tools=tool_status,
        )

    def _get_startupinfo(self) -> Optional[Any]:
        if os.name == 'nt':
            startupinfo = subprocess.STARTUPINFO()
            startupinfo.dwFlags |= subprocess.STARTF_USESHOWWINDOW
            startupinfo.wShowWindow = subprocess.SW_HIDE
            return startupinfo
        return None
