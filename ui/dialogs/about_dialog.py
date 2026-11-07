"""ui.dialogs.about_dialog — Branded About Clip Renamer Dialog."""

from __future__ import annotations

import os
from typing import Optional
from PySide6.QtCore import Qt, qVersion
from PySide6.QtWidgets import (
    QFrame,
    QGridLayout,
    QHBoxLayout,
    QLabel,
    QVBoxLayout,
    QWidget,
)

from design_system import (
    DSDialog,
    active_tokens,
    get_brand_lockup_pixmap,
)
from version import __version__


class AboutDialog(DSDialog):
    """Polished branded About dialog featuring vector brand lockup, diagnostics, and environment stats."""

    def __init__(
        self,
        parent: Optional[QWidget] = None,
        *,
        ffmpeg_available: bool = False,
        ffprobe_available: bool = False,
        log_path: str = "",
        settings_path: str = "",
        data_dir_path: str = "",
        storage_mode: str = "Default",
        batch_count: int = 0,
        thread_count: int = 1,
    ):
        super().__init__(title="About Clip Renamer", parent=parent)
        self.set_preferred_size(460, 510)

        # 1. Hero Brand Lockup
        lockup_box = QHBoxLayout()
        lockup_box.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.lockup_lbl = QLabel()
        self.lockup_lbl.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self._refresh_lockup()
        lockup_box.addWidget(self.lockup_lbl)
        self.content_layout.addLayout(lockup_box)

        # Version & Tagline
        sub_box = QVBoxLayout()
        sub_box.setSpacing(4)
        sub_box.setAlignment(Qt.AlignmentFlag.AlignCenter)

        ver_lbl = QLabel(f"Version {__version__}")
        ver_lbl.setAlignment(Qt.AlignmentFlag.AlignCenter)
        ver_lbl.setStyleSheet(f"font-weight: 700; font-size: 14px; color: {active_tokens().ACCENT_TEXT};")
        sub_box.addWidget(ver_lbl)

        desc_lbl = QLabel("Modern, high-performance media organization and batch clapper toolkit.")
        desc_lbl.setAlignment(Qt.AlignmentFlag.AlignCenter)
        desc_lbl.setProperty("class", "hint-label")
        desc_lbl.setWordWrap(True)
        sub_box.addWidget(desc_lbl)
        self.content_layout.addLayout(sub_box)

        self.content_layout.addSpacing(6)

        # 2. System & Diagnostics Card
        stats_card = QFrame()
        stats_card.setObjectName("DSCard")
        stats_grid = QGridLayout(stats_card)
        stats_grid.setContentsMargins(14, 12, 14, 12)
        stats_grid.setSpacing(8)

        def add_row(row: int, key: str, val: str, status: Optional[str] = None):
            k_lbl = QLabel(key)
            k_lbl.setProperty("class", "field-label")
            v_lbl = QLabel(val)
            v_lbl.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
            if status:
                v_lbl.setProperty("status", status)
            stats_grid.addWidget(k_lbl, row, 0)
            stats_grid.addWidget(v_lbl, row, 1)

        try:
            qt_ver = qVersion()
        except Exception:
            qt_ver = "6.x"

        add_row(0, "Qt Version:", qt_ver)
        add_row(1, "Worker Threads:", str(thread_count))
        add_row(
            2,
            "FFmpeg:",
            "Available" if ffmpeg_available else "Not detected",
            status="success" if ffmpeg_available else "warn",
        )
        add_row(
            3,
            "FFprobe:",
            "Available" if ffprobe_available else "Not detected",
            status="success" if ffprobe_available else "warn",
        )
        add_row(4, "History Batches:", f"{batch_count} recorded")
        add_row(5, "Storage Mode:", storage_mode.capitalize())

        self.content_layout.addWidget(stats_card)

        # 3. Path Info Card
        paths_card = QFrame()
        paths_card.setObjectName("DSCard")
        paths_grid = QGridLayout(paths_card)
        paths_grid.setContentsMargins(14, 10, 14, 10)
        paths_grid.setSpacing(6)

        def add_path_row(row: int, key: str, path: str):
            k_lbl = QLabel(key)
            k_lbl.setProperty("class", "field-label")
            display_path = os.path.basename(path) if path else "N/A"
            v_lbl = QLabel(display_path)
            v_lbl.setToolTip(path)
            v_lbl.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
            paths_grid.addWidget(k_lbl, row, 0)
            paths_grid.addWidget(v_lbl, row, 1)

        add_path_row(0, "Data Directory:", os.path.abspath(data_dir_path) if data_dir_path else "")
        add_path_row(1, "Settings:", os.path.abspath(settings_path) if settings_path else "")
        add_path_row(2, "Log File:", os.path.abspath(log_path) if log_path else "")

        self.content_layout.addWidget(paths_card)

        # Close action
        self.add_action_button("Close", variant="primary", callback=self.accept)

    def _refresh_lockup(self):
        pixmap = get_brand_lockup_pixmap(width=240, height=75)
        if pixmap and not pixmap.isNull():
            self.lockup_lbl.setPixmap(pixmap)
        else:
            self.lockup_lbl.setText("<b>Clip Renamer</b>")
