"""completer_edit.py — Custom autocompleting QLineEdit for comma-separated talent inputs."""

from __future__ import annotations

from typing import Dict, List, Optional

from PySide6.QtCore import Qt, Signal, Slot
from PySide6.QtGui import QStandardItem, QStandardItemModel
from PySide6.QtWidgets import QCompleter, QLineEdit, QWidget


class CommaSeparatedCompleterLineEdit(QLineEdit):
    """Autocompleting line edit allowing comma-delimited multi-value token insertion."""

    completion_selected = Signal(str)

    def __init__(
        self,
        autocomplete_list: Optional[List[str]] = None,
        heroine_data: Optional[Dict] = None,
        parent: Optional[QWidget] = None,
    ) -> None:
        super().__init__(parent)
        self.autocomplete_list = autocomplete_list or []
        self.heroine_data = heroine_data or {}
        self.completer = QCompleter(self)
        self.completer.setWidget(self)
        self.completer.setCompletionMode(QCompleter.CompletionMode.PopupCompletion)
        self.completer.setCaseSensitivity(Qt.CaseSensitivity.CaseInsensitive)
        self.completer.activated.connect(self.insert_completion)
        self.model = QStandardItemModel(self)
        self.completer.setModel(self.model)
        self.textChanged.connect(self.update_completion_model)

    def _get_text_to_complete(self) -> str:
        full_text = self.text()
        cursor_pos = self.cursorPosition()
        start_segment_idx = full_text.rfind(',', 0, cursor_pos)
        if start_segment_idx == -1:
            self.completion_prefix = ""
            current_segment_start_in_full = 0
        else:
            self.completion_prefix = full_text[: start_segment_idx + 1]
            current_segment_start_in_full = start_segment_idx + 1
        text_for_comp = full_text[current_segment_start_in_full:cursor_pos].lstrip()
        self.completion_suffix = full_text[cursor_pos:]
        self.text_being_completed = text_for_comp
        return self.text_being_completed

    @Slot(str)
    def update_completion_model(self, text: str) -> None:
        current_word_for_comp = self._get_text_to_complete()
        if not current_word_for_comp.strip():
            self.completer.popup().hide()
            return
        matches = self.get_matches(current_word_for_comp)
        self.model.clear()
        for match_text in matches:
            item = QStandardItem(match_text)
            self.model.appendRow(item)
        if self.model.rowCount() > 0:
            self.completer.setCompletionPrefix(current_word_for_comp)
            popup = self.completer.popup()
            if not popup.isVisible() and len(current_word_for_comp) > 0:
                point = self.mapToGlobal(self.rect().bottomLeft())
                popup.move(point)
                if self.model.rowCount() > 0:
                    popup.setCurrentIndex(self.model.index(0, 0))
            self.completer.complete()
        else:
            self.completer.popup().hide()

    def get_matches(self, current_word_to_match: str) -> List[str]:
        current_text_lower = current_word_to_match.lower().strip()
        if not current_text_lower:
            return []
        matches = set()
        if self.heroine_data:
            for full_name, data in self.heroine_data.items():
                if full_name.lower().startswith(current_text_lower):
                    matches.add(full_name)
                else:
                    for alias in data.get('aliases', []):
                        if alias.lower().startswith(current_text_lower):
                            matches.add(full_name)
                            break
            # Sort favorites to top, then alphabetical
            return sorted(
                list(matches),
                key=lambda name: (not bool(self.heroine_data.get(name, {}).get("is_favorite", False)), name.casefold()),
            )
        else:
            for item in self.autocomplete_list:
                if item.lower().startswith(current_text_lower):
                    matches.add(item)
        return sorted(list(matches))

    @Slot(str)
    def insert_completion(self, completion: str) -> None:
        text_to_insert = completion + ", "
        final_text = self.completion_prefix + text_to_insert + self.completion_suffix
        self.setText(final_text)
        self.setCursorPosition(len(self.completion_prefix) + len(text_to_insert))
        self.completer.popup().hide()
        self.completion_selected.emit(completion)

    def keyPressEvent(self, event) -> None:
        if self.completer.popup().isVisible():
            if event.key() in [Qt.Key.Key_Enter, Qt.Key.Key_Return, Qt.Key.Key_Tab]:
                if self.completer.popup().currentIndex().isValid():
                    self.completer.activated.emit(
                        self.completer.popup().currentIndex().data(Qt.ItemDataRole.DisplayRole)
                    )
                    self.completer.popup().hide()
                    return
            elif event.key() == Qt.Key.Key_Escape:
                self.completer.popup().hide()
                return
        super().keyPressEvent(event)
