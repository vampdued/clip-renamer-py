"""relink_dialog.py — Resolve clips whose files were not found when a project opened."""

from __future__ import annotations

import os
from typing import Dict, List, Optional, Sequence, Tuple

from PySide6.QtWidgets import (
    QFileDialog,
    QHeaderView,
    QLabel,
    QTableWidget,
    QTableWidgetItem,
    QWidget,
)

from design_system import DSButton, DSDialog
from project_store import find_relink_candidates

#: Decision values tracked per missing clip.
KEEP = "keep"
REMOVE = "remove"
RELINK = "relink"

_DECISION_LABELS = {
    KEEP: "Keep as missing",
    REMOVE: "Remove from project",
    RELINK: "Relink",
}


class RelinkDialog(DSDialog):
    """Modal that lets the user locate, remove, or keep each missing clip."""

    def __init__(
        self,
        missing_clips: Sequence[Tuple[str, Optional[int]]],
        parent: Optional[QWidget] = None,
    ) -> None:
        super().__init__(
            title="Relink Missing Clips",
            subtitle=(
                f"{len(missing_clips)} clip(s) in this project were not found on disk. "
                "Locate them, remove them, or keep them marked as missing."
            ),
            icon_name="link",
            parent=parent,
        )
        self.set_preferred_size(880, 520)
        self.setMinimumSize(740, 440)
        self._missing: List[Tuple[str, Optional[int]]] = [(str(path), size) for path, size in missing_clips]
        self._decisions: Dict[str, Tuple[str, Optional[str]]] = {path: (KEEP, None) for path, _size in self._missing}

        self.hint_label = QLabel("Pick a row, then use the actions below.")
        self.content_layout.addWidget(self.hint_label)

        self.table = QTableWidget(len(self._missing), 4)
        self.table.setHorizontalHeaderLabels(["Missing File", "Size", "Decision", "Replacement"])
        self.table.setEditTriggers(QTableWidget.EditTrigger.NoEditTriggers)
        self.table.setSelectionBehavior(QTableWidget.SelectionBehavior.SelectRows)
        self.table.setSelectionMode(QTableWidget.SelectionMode.ExtendedSelection)
        self.table.verticalHeader().setVisible(False)
        header = self.table.horizontalHeader()
        header.setSectionResizeMode(0, QHeaderView.ResizeMode.Stretch)
        header.setSectionResizeMode(1, QHeaderView.ResizeMode.ResizeToContents)
        header.setSectionResizeMode(2, QHeaderView.ResizeMode.ResizeToContents)
        header.setSectionResizeMode(3, QHeaderView.ResizeMode.Stretch)
        self.content_layout.addWidget(self.table, 1)

        self.locate_button = DSButton("Locate Selected…", icon_name="folder", callback=self.locate_selected)
        self.search_button = DSButton("Search Folder…", icon_name="search", callback=self.search_folder)
        self.remove_button = DSButton(
            "Remove Selected", variant="danger", icon_name="trash", callback=self.remove_selected
        )
        self.keep_button = DSButton("Keep Missing", icon_name="check", callback=self.keep_selected)
        self.footer_layout.insertWidget(0, self.locate_button)
        self.footer_layout.insertWidget(1, self.search_button)
        self.footer_layout.insertWidget(2, self.remove_button)
        self.footer_layout.insertWidget(3, self.keep_button)
        self.add_action_button("Apply", variant="primary", callback=self.accept)
        self.add_action_button("Cancel", callback=self.reject)

        self.populate()
        if self.table.rowCount() > 0:
            self.table.selectRow(0)

    # -- result --------------------------------------------------------------

    def resolution(self) -> Tuple[Dict[str, str], List[str]]:
        """The user's decisions: ({old_path: new_path}, [removed paths])."""
        relinked: Dict[str, str] = {}
        removed: List[str] = []
        for path, (decision, replacement) in self._decisions.items():
            if decision == REMOVE:
                removed.append(path)
            elif decision == RELINK and replacement:
                relinked[path] = replacement
        return relinked, removed

    # -- actions -------------------------------------------------------------

    def locate_selected(self) -> None:
        rows = self._selected_rows()
        if not rows:
            self.hint_label.setText("Select one or more rows first.")
            return
        start_dir = os.path.dirname(self._missing[rows[0]][0])
        picked, _ = QFileDialog.getOpenFileName(self, "Locate Missing File", start_dir, "Media Files (*.*)")
        if not picked:
            return
        for row in rows:
            path = self._missing[row][0]
            self._decisions[path] = (RELINK, picked)
        self.hint_label.setText(f"Relinked {len(rows)} clip(s) to {os.path.basename(picked)}.")
        self.populate()

    def search_folder(self) -> None:
        folder = QFileDialog.getExistingDirectory(self, "Search Folder for Missing Files")
        if not folder:
            return
        pending = [(path, size) for path, size in self._missing if self._decisions[path][0] == KEEP]
        suggestions = find_relink_candidates(pending, folder)
        for path, found in suggestions.items():
            self._decisions[path] = (RELINK, found)
        self.hint_label.setText(f"Matched {len(suggestions)} of {len(pending)} missing file(s) in {folder}.")
        self.populate()

    def remove_selected(self) -> None:
        rows = self._selected_rows()
        if not rows:
            self.hint_label.setText("Select one or more rows first.")
            return
        for row in rows:
            self._decisions[self._missing[row][0]] = (REMOVE, None)
        self.hint_label.setText(f"{len(rows)} clip(s) will be removed from the project.")
        self.populate()

    def keep_selected(self) -> None:
        rows = self._selected_rows()
        for row in rows:
            self._decisions[self._missing[row][0]] = (KEEP, None)
        self.populate()

    # -- internals -----------------------------------------------------------

    def _selected_rows(self) -> List[int]:
        return sorted({index.row() for index in self.table.selectedIndexes()})

    def populate(self) -> None:
        for row, (path, size) in enumerate(self._missing):
            decision, replacement = self._decisions[path]
            name_item = QTableWidgetItem(os.path.basename(path))
            name_item.setToolTip(path)
            self.table.setItem(row, 0, name_item)
            size_text = "—" if size is None else f"{size / (1024 * 1024):.1f} MB"
            self.table.setItem(row, 1, QTableWidgetItem(size_text))
            self.table.setItem(row, 2, QTableWidgetItem(_DECISION_LABELS.get(decision, decision)))
            replacement_item = QTableWidgetItem(os.path.basename(replacement) if replacement else "—")
            if replacement:
                replacement_item.setToolTip(replacement)
            self.table.setItem(row, 3, replacement_item)
