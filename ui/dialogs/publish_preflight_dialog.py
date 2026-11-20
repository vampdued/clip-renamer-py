"""publish_preflight_dialog.py — Preflight conflict and adoption review modal before writing to V.FaP."""

from __future__ import annotations

from typing import Optional

from PySide6.QtCore import Qt
from PySide6.QtGui import QColor, QFont
from PySide6.QtWidgets import (
    QHBoxLayout,
    QHeaderView,
    QLabel,
    QTableWidget,
    QTableWidgetItem,
    QWidget,
)

from design_system import DSCard, DSDialog, DSTableWidget
from design_system.tokens import active_tokens
from library_publisher import PublishPreflightReport


class PublishPreflightDialog(DSDialog):
    """Modal dialog displaying pre-publish conflict breakdown and simulation report."""

    def __init__(
        self,
        report: PublishPreflightReport,
        parent: Optional[QWidget] = None,
    ) -> None:
        subtitle = (
            f"{report.total_ready} ready to publish • "
            f"{report.total_adoptions} legacy adoption(s) • "
            f"{report.total_conflicts} conflict(s)"
        )
        super().__init__(
            title="Publish Preflight Review",
            subtitle=subtitle,
            icon_name="database",
            parent=parent,
        )
        self.set_preferred_size(950, 580)
        self.setMinimumSize(820, 480)
        self.report = report

        tokens = active_tokens()

        # Summary Metric Cards Header
        metrics_layout = QHBoxLayout()
        metrics_layout.setSpacing(12)

        duplicate_count = sum(1 for c in report.candidates if c.duplicate_pending)

        metrics_layout.addWidget(
            self._create_metric_card("Ready to Publish", str(report.total_ready), tokens.ACCENT_COMMIT)
        )
        metrics_layout.addWidget(
            self._create_metric_card("Legacy Adoptions", str(report.total_adoptions), tokens.ACCENT_WARNING)
        )
        metrics_layout.addWidget(
            self._create_metric_card("Hard Conflicts", str(report.total_conflicts), tokens.ACCENT_DANGER)
        )
        if duplicate_count > 0:
            metrics_layout.addWidget(
                self._create_metric_card("Duplicate Signatures", str(duplicate_count), tokens.ACCENT_PRIMARY)
            )

        self.content_layout.addLayout(metrics_layout)

        # Candidates Table
        self.table = DSTableWidget()
        self.table.setColumnCount(5)
        self.table.setHorizontalHeaderLabels(["Clip ID", "Movie / Title", "Action", "Duplicate", "Details / Path"])
        self.table.verticalHeader().setVisible(False)
        self.table.setSelectionBehavior(QTableWidget.SelectionBehavior.SelectRows)
        self.table.setEditTriggers(QTableWidget.EditTrigger.NoEditTriggers)

        # Center-align headers for Clip ID, Action, Duplicate
        for col_idx in [0, 2, 3]:
            item = self.table.horizontalHeaderItem(col_idx)
            if item:
                item.setTextAlignment(Qt.AlignmentFlag.AlignCenter)

        header = self.table.horizontalHeader()
        header.setSectionResizeMode(0, QHeaderView.ResizeMode.Fixed)
        self.table.setColumnWidth(0, 120)
        header.setSectionResizeMode(1, QHeaderView.ResizeMode.Interactive)
        self.table.setColumnWidth(1, 180)
        header.setSectionResizeMode(2, QHeaderView.ResizeMode.Fixed)
        self.table.setColumnWidth(2, 120)
        header.setSectionResizeMode(3, QHeaderView.ResizeMode.Fixed)
        self.table.setColumnWidth(3, 85)
        header.setSectionResizeMode(4, QHeaderView.ResizeMode.Stretch)

        self.content_layout.addWidget(self.table, 1)
        self._populate_table()

        # Action Buttons in Footer
        self.add_action_button("Cancel", callback=self.reject)
        self.confirm_btn = self.add_action_button(
            "Publish to library",
            variant="commit",
            callback=self.accept,
        )
        if report.total_ready == 0:
            self.confirm_btn.setEnabled(False)

    def _create_metric_card(self, label_text: str, value_text: str, color_hex: str) -> QWidget:
        card = DSCard()
        card.root_layout.setContentsMargins(12, 10, 12, 10)
        card.body_layout.setSpacing(2)

        val_label = QLabel(value_text)
        val_label.setObjectName("PreflightMetricValue")
        tokens = active_tokens()
        tone_map = {
            tokens.ACCENT_SUCCESS: "success",
            tokens.ACCENT_WARNING: "warning",
            tokens.ACCENT_DANGER: "danger",
            tokens.ACCENT_TEXT: "accent",
            tokens.ACCENT_PRIMARY: "accent",
        }
        val_label.setProperty("tone", tone_map.get(color_hex, "neutral"))
        title_label = QLabel(label_text)
        title_label.setObjectName("PreflightMetricTitle")

        card.body_layout.addWidget(val_label)
        card.body_layout.addWidget(title_label)
        return card

    def _populate_table(self) -> None:
        tokens = active_tokens()
        self.table.setRowCount(len(self.report.candidates))
        mono_font = QFont("Consolas", 10)

        for row, candidate in enumerate(self.report.candidates):
            rec = candidate.record

            # Col 0: Clip ID
            item_id = QTableWidgetItem(rec.clip_id or "—")
            item_id.setFont(mono_font)
            item_id.setTextAlignment(Qt.AlignmentFlag.AlignCenter)
            self.table.setItem(row, 0, item_id)

            # Col 1: Movie / Title
            display_title = rec.movie_title or rec.filename or "—"
            if rec.year:
                display_title += f" ({rec.year})"
            item_title = QTableWidgetItem(display_title)
            self.table.setItem(row, 1, item_title)

            # Col 2: Action
            action_label = {
                "create_title_and_scene": "Create New",
                "link_existing_title": "Link Title",
                "adopt_legacy": "Adopt Legacy",
                "conflict_skip": "Conflict (Skip)",
            }.get(candidate.action, candidate.action)
            item_action = QTableWidgetItem(action_label)
            item_action.setTextAlignment(Qt.AlignmentFlag.AlignCenter)
            font = item_action.font()
            font.setBold(True)
            item_action.setFont(font)

            if candidate.action == "create_title_and_scene":
                item_action.setForeground(QColor(tokens.ACCENT_COMMIT))
            elif candidate.action == "link_existing_title":
                item_action.setForeground(QColor(tokens.ACCENT_PRIMARY))
            elif candidate.action == "adopt_legacy":
                item_action.setForeground(QColor(tokens.ACCENT_WARNING))
            else:
                item_action.setForeground(QColor(tokens.ACCENT_DANGER))
            self.table.setItem(row, 2, item_action)

            # Col 3: Duplicate
            dup_text = "Pending" if candidate.duplicate_pending else "No"
            item_dup = QTableWidgetItem(dup_text)
            item_dup.setTextAlignment(Qt.AlignmentFlag.AlignCenter)
            if candidate.duplicate_pending:
                item_dup.setForeground(QColor(tokens.ACCENT_PRIMARY))
            else:
                item_dup.setForeground(QColor(tokens.TEXT_MUTED))
            self.table.setItem(row, 3, item_dup)

            # Col 4: Details / Path
            if candidate.conflict_reason:
                details = f"{candidate.conflict_reason} • {rec.path}"
            elif candidate.action == "adopt_legacy":
                details = f"Adopting scene id {candidate.existing_scene_id} • {rec.path}"
            else:
                details = rec.path
            item_details = QTableWidgetItem(details)
            self.table.setItem(row, 4, item_details)
