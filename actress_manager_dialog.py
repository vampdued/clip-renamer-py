"""actress_manager_dialog.py — Redesigned Manage Actresses Dialog.

Provides a clean, centralized library management experience:
  - Fast table view of all actresses with portrait icons, names, codes, and aliases.
  - Live filtering by name, code, or alias.
  - Dedicated 'Add from TMDB...' modal workflow with rich multi-format search.
  - Clean 'Add Manually...' dialog for custom/offline entries.
  - Quick 'Edit Aliases...' dialog for updating existing entries.
  - Multi-row deletion with confirmation.
  - Two-tier staging: changes are highlighted in the UI and committed atomically only on 'Save Changes'.
"""
from __future__ import annotations

import copy
import json
import os
import tempfile
from typing import Any, Dict, List, Optional, Set

from PySide6.QtCore import QSize, Qt, Signal, Slot
from PySide6.QtGui import QColor, QFont, QIcon, QPainter, QPainterPath, QPixmap
from PySide6.QtWidgets import (
    QDialog,
    QDialogButtonBox,
    QFormLayout,
    QFrame,
    QHBoxLayout,
    QHeaderView,
    QLabel,
    QLineEdit,
    QMessageBox,
    QPushButton,
    QTableWidget,
    QTableWidgetItem,
    QVBoxLayout,
    QWidget,
)

import tmdb
from tmdb_import_dialog import TmdbImportDialog
from modern_icons import get_icon
from modern_widgets import SearchLineEdit


def _create_avatar_icon(name: str, width: int = 32, height: int = 42) -> QIcon:
    """Create a crisp initials placeholder icon."""
    pix = QPixmap(width, height)
    pix.fill(QColor("#34383c"))
    painter = QPainter(pix)
    painter.setRenderHint(QPainter.RenderHint.Antialiasing)

    initials = "".join([part[0].upper() for part in name.split() if part])[:2] or "?"
    painter.setPen(QColor("#c5cbd0"))
    font = QFont()
    font.setPointSize(9)
    font.setBold(True)
    painter.setFont(font)
    painter.drawText(pix.rect(), Qt.AlignmentFlag.AlignCenter, initials)
    painter.end()
    return QIcon(pix)


def _load_portrait_icon(
    data: Dict[str, Any], tmdb_cache=None, width: int = 32, height: int = 42
) -> QIcon:
    """Attempt to load a local portrait or thumbnail for the actress table."""
    tid = data.get("tmdb_id")
    local_photo = data.get("local_photo")

    candidates = []
    if local_photo and os.path.exists(local_photo):
        candidates.append(local_photo)
    if tid:
        candidates.append(os.path.join(tmdb.PHOTO_DIR, f"tmdb_{tid}.jpg"))
        candidates.append(os.path.join(tmdb.PHOTO_DIR, ".thumbs", f"tmdb_{tid}.jpg"))

    # Also check tmdb_cache if available
    if not candidates and tmdb_cache and tid:
        try:
            cached_rec = tmdb_cache.find_by_id(int(tid))
            if cached_rec and cached_rec.get("local_photo"):
                if os.path.exists(cached_rec["local_photo"]):
                    candidates.append(cached_rec["local_photo"])
        except Exception:
            pass

    for path in candidates:
        if os.path.exists(path) and os.path.getsize(path) > 0:
            pix = QPixmap(path)
            if not pix.isNull():
                scaled = pix.scaled(
                    width,
                    height,
                    Qt.AspectRatioMode.KeepAspectRatioByExpanding,
                    Qt.TransformationMode.SmoothTransformation,
                )
                rect_x = max(0, (scaled.width() - width) // 2)
                rect_y = max(0, (scaled.height() - height) // 2)
                cropped = scaled.copy(rect_x, rect_y, width, height)

                # Rounded corners
                target = QPixmap(width, height)
                target.fill(Qt.GlobalColor.transparent)
                p = QPainter(target)
                p.setRenderHint(QPainter.RenderHint.Antialiasing)
                path_obj = QPainterPath()
                path_obj.addRoundedRect(0, 0, width, height, 3, 3)
                p.setClipPath(path_obj)
                p.drawPixmap(0, 0, cropped)
                p.end()
                return QIcon(target)

    return _create_avatar_icon(data.get("name", ""), width, height)


# -------------------------------------------------- Sub-Dialogs ---

class ManualAddActressDialog(QDialog):
    """Clean dialog for adding an actress manually (offline / non-TMDB)."""

    def __init__(
        self,
        suggested_code: str,
        existing_names: List[str],
        parent: Optional[QWidget] = None,
    ):
        super().__init__(parent)
        self.setWindowTitle("Add Actress Manually")
        self.setFixedWidth(400)
        self.existing_names = [n.casefold() for n in existing_names]

        layout = QVBoxLayout(self)
        layout.setSpacing(12)

        form_layout = QFormLayout()
        form_layout.setSpacing(8)

        self.name_edit = QLineEdit()
        self.name_edit.setPlaceholderText("Full actress name (e.g. Scarlett Johansson)")
        form_layout.addRow("Name:", self.name_edit)

        self.code_edit = QLineEdit()
        self.code_edit.setText(suggested_code)
        self.code_edit.setPlaceholderText("Codebook identifier (e.g. HN45)")
        form_layout.addRow("Code:", self.code_edit)

        self.aliases_edit = QLineEdit()
        self.aliases_edit.setPlaceholderText("Optional: comma-separated aliases")
        form_layout.addRow("Aliases:", self.aliases_edit)

        layout.addLayout(form_layout)

        button_box = QDialogButtonBox(
            QDialogButtonBox.StandardButton.Ok | QDialogButtonBox.StandardButton.Cancel
        )
        button_box.accepted.connect(self._validate_and_accept)
        button_box.rejected.connect(self.reject)
        layout.addWidget(button_box)

    def _validate_and_accept(self) -> None:
        name = self.name_edit.text().strip()
        code = self.code_edit.text().strip().upper()
        if not name:
            QMessageBox.warning(self, "Validation Error", "Name is required.")
            self.name_edit.setFocus()
            return
        if not code:
            QMessageBox.warning(self, "Validation Error", "Code is required.")
            self.code_edit.setFocus()
            return
        if name.casefold() in self.existing_names:
            QMessageBox.warning(
                self, "Duplicate Name", f"An actress named '{name}' already exists."
            )
            self.name_edit.setFocus()
            return

        self.accept()

    def get_data(self) -> Dict[str, Any]:
        aliases = [
            a.strip()
            for a in self.aliases_edit.text().split(",")
            if a.strip()
        ]
        return {
            "name": self.name_edit.text().strip(),
            "code": self.code_edit.text().strip().upper(),
            "aliases": aliases,
        }


class EditAliasesDialog(QDialog):
    """Dialog for modifying aliases or code of an existing actress."""

    def __init__(
        self,
        name: str,
        current_code: str,
        current_aliases: List[str],
        parent: Optional[QWidget] = None,
    ):
        super().__init__(parent)
        self.setWindowTitle(f"Edit Actress — {name}")
        self.setFixedWidth(440)
        self.actress_name = name

        layout = QVBoxLayout(self)
        layout.setSpacing(12)

        form_layout = QFormLayout()
        form_layout.setSpacing(8)

        name_display = QLabel(name)
        name_font = name_display.font()
        name_font.setBold(True)
        name_display.setFont(name_font)
        form_layout.addRow("Actress:", name_display)

        self.code_edit = QLineEdit()
        self.code_edit.setText(current_code)
        form_layout.addRow("Code:", self.code_edit)

        self.aliases_edit = QLineEdit()
        self.aliases_edit.setText(", ".join(current_aliases))
        self.aliases_edit.setPlaceholderText("Comma-separated aliases")
        form_layout.addRow("Aliases:", self.aliases_edit)

        layout.addLayout(form_layout)

        button_box = QDialogButtonBox(
            QDialogButtonBox.StandardButton.Save | QDialogButtonBox.StandardButton.Cancel
        )
        button_box.accepted.connect(self._validate_and_accept)
        button_box.rejected.connect(self.reject)
        layout.addWidget(button_box)

    def _validate_and_accept(self) -> None:
        code = self.code_edit.text().strip().upper()
        if not code:
            QMessageBox.warning(self, "Validation Error", "Code cannot be empty.")
            self.code_edit.setFocus()
            return
        self.accept()

    def get_data(self) -> Dict[str, Any]:
        aliases = [
            a.strip()
            for a in self.aliases_edit.text().split(",")
            if a.strip()
        ]
        return {
            "code": self.code_edit.text().strip().upper(),
            "aliases": aliases,
        }


# -------------------------------------------------- Manage Actresses Dialog ---

class ManageActressesDialog(QDialog):
    """Central management window for viewing, adding, editing, and deleting actresses."""

    def __init__(
        self,
        heroine_data: Dict[str, Dict[str, Any]],
        parent: Optional[QWidget] = None,
        tmdb_cache: Any = None,
        filename: str = "heroine_codes.json",
    ):
        super().__init__(parent)
        self.setWindowTitle("Manage Actresses")
        self.setMinimumSize(800, 560)
        self.resize(860, 620)

        self.filename = filename
        self.tmdb_cache = tmdb_cache

        # Staging: Deep copy working data so Cancel discards everything safely
        self._original_data = copy.deepcopy(heroine_data or {})
        self.heroine_data: Dict[str, Dict[str, Any]] = copy.deepcopy(heroine_data or {})
        self._staged_new: Set[str] = set()

        self._build_ui()
        self.populate_table()

    def _build_ui(self) -> None:
        layout = QVBoxLayout(self)
        layout.setContentsMargins(16, 16, 16, 16)
        layout.setSpacing(12)

        # Top Bar: Filter & Summary
        top_bar = QHBoxLayout()
        top_bar.setSpacing(12)

        self.filter_edit = SearchLineEdit()
        self.filter_edit.setObjectName("PillSearch")
        self.filter_edit.setPlaceholderText("Filter by name, code, or alias…")
        self.filter_edit.textChanged.connect(self.filter_rows)
        top_bar.addWidget(self.filter_edit, 1)

        self.count_badge = QLabel("0 actresses")
        self.count_badge.setObjectName("SelectionCountPill")
        top_bar.addWidget(self.count_badge)

        layout.addLayout(top_bar)

        # Actresses Table
        self.table = QTableWidget()
        self.table.setColumnCount(6)
        self.table.setHorizontalHeaderLabels([
            "Photo", "Name", "Code", "Aliases", "Source", "Status"
        ])
        self.table.setIconSize(QSize(32, 42))
        self.table.setSelectionBehavior(QTableWidget.SelectionBehavior.SelectRows)
        self.table.setSelectionMode(QTableWidget.SelectionMode.ExtendedSelection)
        self.table.setAlternatingRowColors(True)
        self.table.verticalHeader().setDefaultSectionSize(48)
        self.table.verticalHeader().setVisible(False)

        header = self.table.horizontalHeader()
        header.setSectionResizeMode(0, QHeaderView.ResizeMode.Fixed)
        self.table.setColumnWidth(0, 52)
        header.setSectionResizeMode(1, QHeaderView.ResizeMode.ResizeToContents)
        header.setSectionResizeMode(2, QHeaderView.ResizeMode.ResizeToContents)
        header.setSectionResizeMode(3, QHeaderView.ResizeMode.Stretch)
        header.setSectionResizeMode(4, QHeaderView.ResizeMode.ResizeToContents)
        header.setSectionResizeMode(5, QHeaderView.ResizeMode.ResizeToContents)

        self.table.itemDoubleClicked.connect(self.edit_selected_actress)
        self.table.itemSelectionChanged.connect(self._on_table_selection_changed)
        layout.addWidget(self.table, 1)

        # Action Toolbar (Grouped with vector icons)
        action_bar = QHBoxLayout()
        action_bar.setSpacing(8)

        # Creation actions
        self.add_tmdb_btn = QPushButton("Add from TMDB…")
        self.add_tmdb_btn.setIcon(get_icon("sparkles", color_override="#ffffff"))
        self.add_tmdb_btn.setProperty("class", "accent-action")
        self.add_tmdb_btn.clicked.connect(self.open_tmdb_import_dialog)
        action_bar.addWidget(self.add_tmdb_btn)

        self.add_manual_btn = QPushButton("Add Manually…")
        self.add_manual_btn.setIcon(get_icon("plus"))
        self.add_manual_btn.clicked.connect(self.add_manually)
        action_bar.addWidget(self.add_manual_btn)

        # Separator between creation and contextual row actions
        sep = QFrame()
        sep.setFrameShape(QFrame.Shape.VLine)
        sep.setFrameShadow(QFrame.Shadow.Sunken)
        sep.setStyleSheet("color: palette(mid); margin: 2px 4px;")
        action_bar.addWidget(sep)

        # Contextual row actions (disabled until selection exists)
        self.edit_btn = QPushButton("Edit Aliases…")
        self.edit_btn.setIcon(get_icon("pencil"))
        self.edit_btn.setEnabled(False)
        self.edit_btn.clicked.connect(self.edit_selected_actress)
        action_bar.addWidget(self.edit_btn)

        self.delete_btn = QPushButton("Delete Selected")
        self.delete_btn.setIcon(get_icon("trash", color_override="#ef4444"))
        self.delete_btn.setProperty("class", "danger-action")
        self.delete_btn.setEnabled(False)
        self.delete_btn.clicked.connect(self.delete_selected_actresses)
        action_bar.addWidget(self.delete_btn)

        action_bar.addStretch(1)
        layout.addLayout(action_bar)

        # Footer Dialog Buttons
        footer = QHBoxLayout()
        footer.setSpacing(8)

        self.status_msg_label = QLabel("")
        self.status_msg_label.setStyleSheet("color: #5edb8e; font-weight: bold;")
        footer.addWidget(self.status_msg_label)

        footer.addStretch(1)

        self.cancel_btn = QPushButton("Cancel")
        self.cancel_btn.clicked.connect(self.reject)
        footer.addWidget(self.cancel_btn)

        self.save_btn = QPushButton("Save Changes")
        self.save_btn.setIcon(get_icon("check", color_override="#ffffff"))
        self.save_btn.setProperty("class", "primary-action")
        self.save_btn.clicked.connect(self.accept)
        footer.addWidget(self.save_btn)

        layout.addLayout(footer)

    def _on_table_selection_changed(self) -> None:
        """Dynamically enable/disable row actions and update selection count."""
        selected_rows = sorted(list(set(index.row() for index in self.table.selectionModel().selectedRows()))) if self.table.selectionModel() else []
        sel_count = len(selected_rows)
        total_count = self.table.rowCount()

        self.edit_btn.setEnabled(sel_count == 1)
        self.delete_btn.setEnabled(sel_count > 0)

        if sel_count > 0:
            self.count_badge.setText(f"{sel_count} of {total_count} selected")
        else:
            self.count_badge.setText(f"{total_count} actresses")

    def get_next_hn_code(self) -> str:
        """Find the next sequential HN<num> code."""
        max_num = 0
        for data in self.heroine_data.values():
            code = data.get("code", "")
            if code.startswith("HN"):
                try:
                    num = int(code[2:])
                    max_num = max(max_num, num)
                except ValueError:
                    continue
        return f"HN{max_num + 1}"

    def populate_table(self) -> None:
        """Populate the table with all heroine entries."""
        self.table.setRowCount(0)
        filter_text = self.filter_edit.text().strip().lower()

        sorted_names = sorted(self.heroine_data.keys(), key=lambda s: s.casefold())

        for name in sorted_names:
            data = self.heroine_data[name]
            code = data.get("code", "")
            raw_aliases = data.get("aliases", [])
            if isinstance(raw_aliases, str):
                raw_aliases = [raw_aliases]
            aliases_str = ", ".join(str(a) for a in raw_aliases if a)

            # Check search filter
            if filter_text:
                haystack = f"{name} {code} {aliases_str}".lower()
                if filter_text not in haystack:
                    continue

            row = self.table.rowCount()
            self.table.insertRow(row)

            # Col 0: Photo Icon
            photo_item = QTableWidgetItem()
            photo_item.setTextAlignment(Qt.AlignmentFlag.AlignCenter)
            photo_item.setFlags(photo_item.flags() & ~Qt.ItemFlag.ItemIsEditable)
            icon = _load_portrait_icon(data, tmdb_cache=self.tmdb_cache)
            photo_item.setIcon(icon)
            self.table.setItem(row, 0, photo_item)

            # Col 1: Name
            name_item = QTableWidgetItem(name)
            name_font = name_item.font()
            name_font.setBold(True)
            name_item.setFont(name_font)
            name_item.setFlags(name_item.flags() & ~Qt.ItemFlag.ItemIsEditable)
            self.table.setItem(row, 1, name_item)

            # Col 2: Code
            code_item = QTableWidgetItem(code)
            code_item.setTextAlignment(Qt.AlignmentFlag.AlignCenter)
            code_item.setFlags(code_item.flags() & ~Qt.ItemFlag.ItemIsEditable)
            self.table.setItem(row, 2, code_item)

            # Col 3: Aliases
            aliases_item = QTableWidgetItem(aliases_str)
            aliases_item.setToolTip(aliases_str)
            aliases_item.setFlags(aliases_item.flags() & ~Qt.ItemFlag.ItemIsEditable)
            self.table.setItem(row, 3, aliases_item)

            # Col 4: Source
            tid = data.get("tmdb_id")
            source_str = f"TMDB #{tid}" if tid else "Manual"
            source_item = QTableWidgetItem(source_str)
            source_item.setTextAlignment(Qt.AlignmentFlag.AlignCenter)
            source_item.setFlags(source_item.flags() & ~Qt.ItemFlag.ItemIsEditable)
            self.table.setItem(row, 4, source_item)

            # Col 5: Status
            is_staged = name in self._staged_new
            status_str = "Staged (New)" if is_staged else "Active"
            status_item = QTableWidgetItem(status_str)
            status_item.setTextAlignment(Qt.AlignmentFlag.AlignCenter)
            status_item.setFlags(status_item.flags() & ~Qt.ItemFlag.ItemIsEditable)
            if is_staged:
                status_item.setForeground(QColor("#5edb8e"))
            else:
                status_item.setForeground(QColor("#9aa2a8"))
            self.table.setItem(row, 5, status_item)

        total = len(self.heroine_data)
        staged_count = len(self._staged_new)
        showing = self.table.rowCount()
        if staged_count > 0:
            self.count_badge.setText(
                f"Showing {showing} of {total} ({staged_count} newly added)"
            )
        else:
            self.count_badge.setText(f"{showing} actresses" if showing == total else f"Showing {showing} of {total} actresses")
        self._on_table_selection_changed()

    def filter_rows(self) -> None:
        self.populate_table()

    def open_tmdb_import_dialog(self) -> None:
        """Open the TMDB Search & Import modal dialog."""
        dlg = TmdbImportDialog(
            parent=self,
            tmdb_cache=self.tmdb_cache,
            existing_heroines=self.heroine_data,
        )
        if dlg.exec() != QDialog.DialogCode.Accepted:
            return

        imported = dlg.imported_actresses
        if not imported:
            return

        added_count = 0
        updated_count = 0

        for item in imported:
            name = item["name"]
            tid = item.get("tmdb_id")

            # Check matching existing entry by name or tmdb_id
            existing_key = None
            for key, data in self.heroine_data.items():
                if key.casefold() == name.casefold():
                    existing_key = key
                    break
                try:
                    if tid is not None and int(data.get("tmdb_id", 0)) == int(tid):
                        existing_key = key
                        break
                except (ValueError, TypeError):
                    pass

            target_key = existing_key or name
            old_entry = self.heroine_data.get(target_key, {})

            # Merge aliases
            merged_aliases = list(old_entry.get("aliases") or [])
            for alias in item.get("aliases") or []:
                if alias and alias.casefold() != target_key.casefold():
                    if not any(alias.casefold() == a.casefold() for a in merged_aliases):
                        merged_aliases.append(alias)

            entry = copy.deepcopy(old_entry)
            entry.update({
                "code": item.get("code") or f"TMDB{tid}",
                "tmdb_id": tid,
                "aliases": merged_aliases,
            })
            for opt_field in ("profile_path", "local_photo", "known_for"):
                if item.get(opt_field):
                    entry[opt_field] = item[opt_field]

            self.heroine_data[target_key] = entry

            if existing_key:
                updated_count += 1
            else:
                self._staged_new.add(target_key)
                added_count += 1

        self.populate_table()
        msg_parts = []
        if added_count:
            msg_parts.append(f"{added_count} added")
        if updated_count:
            msg_parts.append(f"{updated_count} updated")
        summary_str = f"Imported from TMDB: {', '.join(msg_parts)}."
        self.status_msg_label.setText(summary_str)

    def add_manually(self) -> None:
        suggested_code = self.get_next_hn_code()
        dlg = ManualAddActressDialog(
            suggested_code=suggested_code,
            existing_names=list(self.heroine_data.keys()),
            parent=self,
        )
        if dlg.exec() != QDialog.DialogCode.Accepted:
            return

        data = dlg.get_data()
        name = data["name"]
        entry = {
            "code": data["code"],
            "aliases": data["aliases"],
        }
        self.heroine_data[name] = entry
        self._staged_new.add(name)
        self.populate_table()
        self.status_msg_label.setText(f"Manually added '{name}'.")

    def edit_selected_actress(self) -> None:
        selected_rows = self.table.selectionModel().selectedRows()
        if not selected_rows:
            QMessageBox.information(
                self, "Edit Actress", "Please select an actress row to edit."
            )
            return

        row = selected_rows[0].row()
        name_item = self.table.item(row, 1)
        if not name_item:
            return
        name = name_item.text()
        current_data = self.heroine_data.get(name, {})
        current_code = current_data.get("code", "")
        current_aliases = current_data.get("aliases", [])
        if isinstance(current_aliases, str):
            current_aliases = [current_aliases]

        dlg = EditAliasesDialog(
            name=name,
            current_code=current_code,
            current_aliases=current_aliases,
            parent=self,
        )
        if dlg.exec() != QDialog.DialogCode.Accepted:
            return

        updated_data = dlg.get_data()
        self.heroine_data[name]["code"] = updated_data["code"]
        self.heroine_data[name]["aliases"] = updated_data["aliases"]
        self.populate_table()
        self.status_msg_label.setText(f"Updated '{name}'.")

    def delete_selected_actresses(self) -> None:
        selected_rows = self.table.selectionModel().selectedRows()
        if not selected_rows:
            QMessageBox.information(
                self, "Delete Actresses", "Please select one or more actresses to delete."
            )
            return

        names_to_delete = []
        for index in selected_rows:
            item = self.table.item(index.row(), 1)
            if item:
                names_to_delete.append(item.text())

        if not names_to_delete:
            return

        count = len(names_to_delete)
        reply = QMessageBox.question(
            self,
            "Confirm Deletion",
            f"Are you sure you want to delete {count} selected actress(es) from the codebook?\n\n"
            + ", ".join(names_to_delete[:8])
            + ("…" if count > 8 else ""),
            QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
            QMessageBox.StandardButton.No,
        )
        if reply != QMessageBox.StandardButton.Yes:
            return

        for name in names_to_delete:
            self.heroine_data.pop(name, None)
            self._staged_new.discard(name)

        self.populate_table()
        self.status_msg_label.setText(f"Deleted {count} actress(es).")

    def reject(self) -> None:
        """Prompt if uncommitted changes exist before closing."""
        if self.heroine_data != self._original_data:
            reply = QMessageBox.question(
                self,
                "Discard Changes?",
                "You have uncommitted actress changes. Are you sure you want to discard them?",
                QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
                QMessageBox.StandardButton.No,
            )
            if reply != QMessageBox.StandardButton.Yes:
                return
        super().reject()

    def accept(self) -> None:
        """Commit staged changes atomically to heroine_codes.json and accept."""
        if self.heroine_data == self._original_data:
            super().accept()
            return

        answer = QMessageBox.question(
            self,
            "Save Changes?",
            "Save all added, updated, and deleted actresses to the codebook?",
            QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
            QMessageBox.StandardButton.Yes,
        )
        if answer != QMessageBox.StandardButton.Yes:
            return

        directory = os.path.dirname(os.path.abspath(self.filename)) or os.getcwd()
        temp_name = None
        try:
            with tempfile.NamedTemporaryFile(
                mode="w",
                encoding="utf-8",
                dir=directory,
                prefix=".heroine_codes.",
                suffix=".tmp",
                delete=False,
            ) as stream:
                temp_name = stream.name
                json.dump(self.heroine_data, stream, indent=2, ensure_ascii=False)
                stream.flush()
                os.fsync(stream.fileno())
            os.replace(temp_name, self.filename)
        except (OSError, TypeError, ValueError) as exc:
            if temp_name:
                try:
                    os.unlink(temp_name)
                except OSError:
                    pass
            QMessageBox.critical(
                self, "Save Error", f"Could not save '{self.filename}': {exc}"
            )
            return

        super().accept()
