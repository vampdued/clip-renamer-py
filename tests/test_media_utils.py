"""Unit tests for media_utils.py."""

import os
import sys

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))

from media_utils import (
    MediaInspector,
    ToolAvailability,
)


def _inspector() -> MediaInspector:
    return MediaInspector()


def test_standard_resolution_exact():
    inspector = _inspector()
    assert inspector.get_standard_resolution(3840, 2160) == "2160p"
    assert inspector.get_standard_resolution(1920, 1080) == "1080p"
    assert inspector.get_standard_resolution(1280, 720) == "720p"
    assert inspector.get_standard_resolution(854, 480) == "480p"
    assert inspector.get_standard_resolution(640, 360) == "360p"
    assert inspector.get_standard_resolution(0, 0) == "Unknown"


def test_standard_resolution_aspect_ratio_tolerance():
    inspector = _inspector()
    # 2.39:1 scope aspect ratios (e.g., 1920x800, 3840x1600)
    assert inspector.get_standard_resolution(1920, 804) == "1080p"
    assert inspector.get_standard_resolution(3840, 1608) == "2160p"


def test_determine_media_format():
    inspector = MediaInspector()

    # Dolby Vision via side data
    side_data = [{"side_data_type": "DOVI configuration record"}]
    assert inspector.determine_media_format("bt2020nc", "smpte2084", "bt2020", side_data, "clip.mkv") == "DoVi"

    # Dolby Vision via filename
    assert inspector.determine_media_format("bt2020nc", "smpte2084", "bt2020", [], "Movie.2024.DoVi.mkv") == "DoVi"
    assert inspector.determine_media_format("bt2020nc", "smpte2084", "bt2020", [], "Movie.2024.DV.mkv") == "DoVi"

    # HDR10+ via filename and color transfer
    assert inspector.determine_media_format("bt2020nc", "smpte2084", "bt2020", [], "Movie.HDR10+.mkv") == "HDR10+"

    # HDR10 via smpte2084
    assert inspector.determine_media_format("bt2020nc", "smpte2084", "bt2020", [], "Movie.mkv") == "HDR10"

    # HLG via arib-std-b67
    assert inspector.determine_media_format("bt2020nc", "arib-std-b67", "bt2020", [], "Movie.mkv") == "HLG"

    # SDR default
    assert inspector.determine_media_format("bt709", "bt709", "bt709", [], "Movie.mkv") == "SDR"


def test_probe_media_nonexistent_file(tmp_path):
    result = _inspector().probe_media(str(tmp_path / "does_not_exist.mkv"), cache_dir=str(tmp_path))
    assert result.media_info.get("width") == 0
    assert result.media_info.get("video_codec") == "N/A"
    assert result.thumbnail_path is None
    assert len(result.warnings) > 0


def test_check_tools_returns_status():
    tools = _inspector().check_tools()
    assert isinstance(tools, ToolAvailability)
    assert isinstance(tools.ffmpeg, bool)
    assert isinstance(tools.ffprobe, bool)


def test_check_tools_memoization_and_mocking():
    MediaInspector.reset_tool_cache()
    inspector = _inspector()
    tools1 = inspector.check_tools()
    assert MediaInspector._cached_tools is not None
    assert inspector.check_tools() is tools1

    with MediaInspector.mock_tool_availability(ffmpeg=False, ffprobe=False) as mocked:
        assert mocked.ffmpeg is False
        assert mocked.ffprobe is False
        assert inspector.check_tools().ffmpeg is False
        assert inspector.check_tools().ffprobe is False

    assert inspector.check_tools() is tools1
