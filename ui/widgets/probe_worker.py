"""ui.widgets.probe_worker — Asynchronous QRunnable worker for media probing and thumbnail generation."""
from __future__ import annotations

from typing import Any, Dict, Optional

from PySide6.QtCore import QObject, QRunnable, Signal

from media_utils import ToolAvailability, probe_media


class MediaProbeSignals(QObject):
    """Signals emitted by MediaProbeJob upon completion."""
    result = Signal(dict)  # { filepath, media_info, thumbnail_path, errors, warnings, ffmpeg_missing, ffprobe_missing }


class MediaProbeJob(QRunnable):
    """Background worker job to probe video media streams and generate responsive thumbnails."""

    def __init__(
        self,
        app_ref: Any,
        filepath: str,
        use_standard_res: bool,
        include_media_format: bool,
        probe_enabled: bool = True,
        thumb_enabled: bool = True,
    ) -> None:
        super().__init__()
        self.app_ref = app_ref
        self.filepath = filepath
        self.use_standard_res = use_standard_res
        self.include_media_format = include_media_format
        self.probe_enabled = probe_enabled
        self.thumb_enabled = thumb_enabled
        self.signals = MediaProbeSignals()

    def run(self) -> None:
        cache_dir = getattr(self.app_ref, "thumbnail_cache_dir", None)
        tools = ToolAvailability(
            ffmpeg=getattr(self.app_ref, "ffmpeg_available", True),
            ffprobe=getattr(self.app_ref, "ffprobe_available", True),
        )
        result = probe_media(
            filepath=self.filepath,
            cache_dir=cache_dir,
            probe_enabled=self.probe_enabled,
            extract_thumbnail=self.thumb_enabled,
            use_standard_res=self.use_standard_res,
            tools=tools,
        )
        payload: Dict[str, Any] = {
            "filepath": result.filepath,
            "media_info": result.media_info,
            "thumbnail_path": result.thumbnail_path,
            "errors": result.errors,
            "warnings": result.warnings,
            "ffmpeg_missing": result.ffmpeg_missing,
            "ffprobe_missing": result.ffprobe_missing,
        }
        self.signals.result.emit(payload)


# Backward compatibility aliases
_MediaProbeSignals = MediaProbeSignals
_MediaProbeJob = MediaProbeJob
