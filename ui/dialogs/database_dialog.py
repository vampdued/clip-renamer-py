"""database_dialog.py — Consolidated Database Manager Dialog.

Unifies Clip Records, Performer Registry (Actresses & Aliases), and V.FaP
Library Store Connection into a cohesive, tabbed administration center.
"""

from __future__ import annotations

import logging
import os
import sqlite3
from typing import Any, Callable, Dict, List, Optional

from PySide6.QtCore import QThreadPool, Signal, Slot
from PySide6.QtWidgets import (
    QFileDialog,
    QHBoxLayout,
    QLabel,
    QMessageBox,
    QStackedWidget,
    QVBoxLayout,
    QWidget,
)

from database.activity_repo import ActivityRepository
from database.clip_repo import ClipRecordModel, ClipRepository
from database.history_repo import HistoryRepository
from design_system import (
    DSButton,
    DSCard,
    DSDialog,
    DSLineEdit,
    DSSegmentedTabs,
)
from design_system.icons import get_icon
from design_system.tokens import active_tokens
import library_publisher
from ui.dialogs.actress_manager_dialog import ManageActressesDialog
from ui.dialogs.clip_database_dialog import ClipDatabaseDialog

logger = logging.getLogger(__name__)


class LibraryConnectionView(QWidget):
    """Deep presenter widget for configuring and inspecting the V.FaP Library Store SQLite connection."""

    libraryPathChanged = Signal(str)

    def __init__(self, library_path: Optional[str] = None, parent: Optional[QWidget] = None) -> None:
        super().__init__(parent)
        self.library_path = (library_path or "").strip()
        self._build_ui()
        self.refresh_state()

    def _build_ui(self) -> None:
        layout = QVBoxLayout(self)
        layout.setContentsMargins(12, 12, 12, 12)
        layout.setSpacing(14)

        # 1. Overview Card
        intro_card = DSCard(
            title="V.FaP Library Store Integration",
            subtitle=(
                "Clip Renamer publishes renamed clips, performer cast assignments, and TMDB links "
                "directly into your V.FaP SQLite catalogue. Publishing operates in best-effort mode "
                "without requiring a running PHP or web server."
            ),
        )
        layout.addWidget(intro_card)

        # 2. Connection Configuration Card
        self.status_pill = QLabel("Not Configured")
        self.status_pill.setProperty("class", "meta-pill")
        config_card = DSCard(
            title="Catalogue Database Location",
            header_action=self.status_pill,
        )

        path_row = QHBoxLayout()
        path_row.setSpacing(8)

        self.path_edit = DSLineEdit(placeholder="Choose catalogue.sqlite from your V.FaP directory…")
        self.path_edit.setReadOnly(True)
        path_row.addWidget(self.path_edit, 1)

        self.browse_btn = DSButton("Browse…", icon_name="folder", callback=self._on_browse_clicked)
        path_row.addWidget(self.browse_btn)

        self.clear_btn = DSButton("Clear", variant="ghost", icon_name="trash", callback=self._on_clear_clicked)
        path_row.addWidget(self.clear_btn)

        self.test_btn = DSButton(
            "Test Connection", variant="ghost", icon_name="refresh", callback=self._on_test_clicked
        )
        path_row.addWidget(self.test_btn)

        config_card.body_layout.addLayout(path_row)
        layout.addWidget(config_card)

        # 3. Database Metrics / Diagnostics Card
        self.metrics_card = DSCard(title="Database Diagnostics & Metrics")
        self.metrics_info_label = QLabel("No database connected.")
        self.metrics_info_label.setWordWrap(True)
        self.metrics_info_label.setProperty("class", "text-muted")
        self.metrics_card.add_widget(self.metrics_info_label)

        layout.addWidget(self.metrics_card)
        layout.addStretch(1)

    def set_library_path(self, path: Optional[str]) -> None:
        self.library_path = (path or "").strip()
        self.refresh_state()

    def refresh_state(self) -> None:
        c = active_tokens()
        if self.library_path and os.path.isfile(self.library_path):
            self.path_edit.setText(self.library_path)
            self.clear_btn.setEnabled(True)
            self.test_btn.setEnabled(True)

            # Query database statistics
            try:
                conn = sqlite3.connect(self.library_path)
                library_publisher.check_library_schema(conn)
                cur = conn.cursor()

                cur.execute("SELECT COUNT(*) FROM scenes")
                scenes_count = cur.fetchone()[0]

                actors_count = 0
                try:
                    cur.execute("SELECT COUNT(*) FROM actresses")
                    actors_count = cur.fetchone()[0]
                except Exception:
                    pass

                conn.close()

                self.status_pill.setText("Connected")
                self.status_pill.setStyleSheet(
                    f"background-color: {c.BG_HOVER}; color: {c.ACCENT_COMMIT}; "
                    f"border: 1px solid {c.BORDER_DEFAULT}; font-weight: 600; "
                    "padding: 2px 8px; border-radius: 4px;"
                )

                file_size_mb = os.path.getsize(self.library_path) / (1024 * 1024)
                self.metrics_info_label.setText(
                    f"• Database File: {os.path.basename(self.library_path)} ({file_size_mb:.2f} MB)\n"
                    f"• Total Scenes in Library: {scenes_count:,}\n"
                    f"• Total Performers in Library: {actors_count:,}\n"
                    f"• Auto-Publishing: Enabled (synchronous verification, async worker projection)"
                )
            except Exception as e:
                self.status_pill.setText("Schema Error")
                self.status_pill.setStyleSheet(
                    f"background-color: {c.BADGE_DANGER_BG}; color: {c.BADGE_DANGER_FG}; "
                    f"border: 1px solid {c.BADGE_DANGER_BORDER}; font-weight: 600; "
                    "padding: 2px 8px; border-radius: 4px;"
                )
                self.metrics_info_label.setText(f"Unable to read library schema: {e}")
        else:
            self.path_edit.setText("")
            self.clear_btn.setEnabled(False)
            self.test_btn.setEnabled(False)
            self.status_pill.setText("Not Configured")
            self.status_pill.setStyleSheet(
                f"background-color: {c.BADGE_MUTED_BG}; color: {c.BADGE_MUTED_FG}; "
                f"border: 1px solid {c.BADGE_MUTED_BORDER}; font-weight: 500; "
                "padding: 2px 8px; border-radius: 4px;"
            )
            self.metrics_info_label.setText(
                "Catalogue is not configured. Renamed files will carry their Clip ID and metadata NFOs, "
                "but will not be projected to the V.FaP SQLite library until catalogue.sqlite is selected."
            )

    @Slot()
    def _on_browse_clicked(self) -> None:
        start_dir = os.path.dirname(self.library_path) if self.library_path else os.path.expanduser("~")
        path, _ = QFileDialog.getOpenFileName(
            self,
            "Choose V.FaP Library Catalogue",
            start_dir,
            "SQLite databases (*.sqlite *.sqlite3 *.db);;All files (*)",
        )
        if not path:
            return

        # Validate schema before setting
        try:
            conn = sqlite3.connect(path)
            library_publisher.check_library_schema(conn)
            conn.close()
        except Exception as e:
            QMessageBox.warning(
                self,
                "Invalid Library Catalogue",
                f"The selected database file does not match the expected V.FaP schema:\n\n{e}",
            )
            return

        self.library_path = path
        self.refresh_state()
        self.libraryPathChanged.emit(self.library_path)

    @Slot()
    def _on_clear_clicked(self) -> None:
        self.library_path = ""
        self.refresh_state()
        self.libraryPathChanged.emit("")

    @Slot()
    def _on_test_clicked(self) -> None:
        if not self.library_path or not os.path.isfile(self.library_path):
            QMessageBox.information(self, "Library Connection", "No library catalogue file configured.")
            return

        try:
            conn = sqlite3.connect(self.library_path)
            library_publisher.check_library_schema(conn)
            cur = conn.cursor()
            cur.execute("SELECT COUNT(*) FROM scenes")
            count = cur.fetchone()[0]
            conn.close()
            QMessageBox.information(
                self,
                "Connection Successful",
                f"Successfully connected to V.FaP catalogue:\n\nPath: {self.library_path}\nScenes Indexed: {count:,}",
            )
        except Exception as e:
            QMessageBox.critical(
                self,
                "Connection Failed",
                f"Failed to query library catalogue:\n\n{e}",
            )


class DatabaseManagerDialog(DSDialog):
    """Consolidated management dialog for Clip Records, Performer Codebook, and V.FaP Library Store."""

    libraryPathChanged = Signal(str)

    def __init__(
        self,
        clip_repo: ClipRepository,
        history_repo: HistoryRepository,
        activity_repo: ActivityRepository,
        heroine_data: Dict[str, Dict[str, Any]],
        library_path: Optional[str] = None,
        tmdb_cache: Any = None,
        actress_repo: Any = None,
        thread_pool: Optional[QThreadPool] = None,
        rescan_callback: Optional[Callable[[List[str]], None]] = None,
        instance_id: Optional[str] = None,
        initial_tab: int = 0,
        parent: Optional[QWidget] = None,
        plane: Any = None,
    ) -> None:
        super().__init__(
            title="Database Manager",
            subtitle="Clip Records Archive, Performer Codebook & V.FaP Library Store",
            icon_name="database",
            parent=parent,
        )
        self.set_preferred_size(1240, 760)
        self.setMinimumSize(960, 520)

        self.clip_repo = clip_repo
        self.history_repo = history_repo
        self.activity_repo = activity_repo
        self.library_path = (library_path or "").strip()
        self.thread_pool = thread_pool or QThreadPool.globalInstance()
        self.rescan_callback = rescan_callback
        self.instance_id = instance_id

        # 1. Segmented tab controller
        tabs_row = QHBoxLayout()
        self.tabs = DSSegmentedTabs(["Clip Records", "Performer Registry", "Library Store"], parent=self)
        if len(self.tabs._buttons) >= 3:
            self.tabs._buttons[0].setIcon(get_icon("database"))
            self.tabs._buttons[1].setIcon(get_icon("users"))
            self.tabs._buttons[2].setIcon(get_icon("book_open"))

        tabs_row.addWidget(self.tabs)
        tabs_row.addStretch(1)
        self.content_layout.addLayout(tabs_row)

        # 2. Stack of embedded views
        self.stack = QStackedWidget(self)

        # Tab 0: Clip Records (embedded ClipDatabaseDialog)
        self.clips_view = ClipDatabaseDialog(
            clip_repo=self.clip_repo,
            history_repo=self.history_repo,
            activity_repo=self.activity_repo,
            library_path=self.library_path,
            thread_pool=self.thread_pool,
            rescan_callback=self.rescan_callback,
            instance_id=self.instance_id,
            parent=self,
            embedded=True,
            plane=plane,
        )
        self.stack.addWidget(self.clips_view)

        # Tab 1: Performer Registry (embedded ManageActressesDialog)
        self.actresses_view = ManageActressesDialog(
            heroine_data=heroine_data,
            parent=self,
            tmdb_cache=tmdb_cache,
            actress_repo=actress_repo,
            embedded=True,
            plane=plane,
            instance_id=instance_id,
        )
        self.stack.addWidget(self.actresses_view)

        # Tab 2: Library Store (LibraryConnectionView)
        self.library_view = LibraryConnectionView(library_path=self.library_path, parent=self)
        self.library_view.libraryPathChanged.connect(self._on_library_path_changed)
        self.stack.addWidget(self.library_view)

        self.content_layout.addWidget(self.stack, 1)

        # Wire tab switching
        self.tabs.currentChanged.connect(self.stack.setCurrentIndex)
        valid_tab = max(0, min(initial_tab, 2))
        self.tabs.set_current_index(valid_tab)
        self.stack.setCurrentIndex(valid_tab)

    @Slot(str)
    def _on_library_path_changed(self, new_path: str) -> None:
        self.library_path = new_path
        self.clips_view.library_path = new_path
        self.libraryPathChanged.emit(new_path)

    def get_staged_records(self) -> List[ClipRecordModel]:
        """Returns any clips staged to the rename workspace from the Clip Records tab."""
        return self.clips_view.get_staged_records()

    def has_actress_changes(self) -> bool:
        """Returns True if actress codebook changes were saved or committed."""
        return self.actresses_view.heroine_data != self.actresses_view._original_data

    def get_heroine_data(self) -> Dict[str, Dict[str, Any]]:
        """Returns the working or committed heroine dictionary."""
        return self.actresses_view.heroine_data

    def closeEvent(self, event) -> None:
        """Safely drain background workers and signals on close."""
        try:
            self.clips_view.cancel_token.set()
        except Exception:
            pass
        super().closeEvent(event)
