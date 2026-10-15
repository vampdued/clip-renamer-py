"""template_dialog.py — Interactive visual template builder and preset manager."""

from __future__ import annotations

import os
from typing import Dict, Optional

from PySide6.QtGui import QFont
from PySide6.QtWidgets import (
    QComboBox,
    QDialog,
    QDialogButtonBox,
    QFrame,
    QHBoxLayout,
    QInputDialog,
    QLabel,
    QLineEdit,
    QMessageBox,
    QPushButton,
    QVBoxLayout,
    QWidget,
)

from template_engine import FACTORY_PRESETS, TemplateEngine


class TemplateBuilderDialog(QDialog):
    """Visual dialog for crafting custom naming patterns with token chips and live preview."""

    def __init__(
        self,
        current_preset: str = "Canonical (Default)",
        current_pattern: str = "",
        custom_presets: Optional[Dict[str, str]] = None,
        parent: Optional[QWidget] = None,
    ) -> None:
        super().__init__(parent)
        self.setWindowTitle("Custom Naming Templates & Presets")
        self.setMinimumSize(720, 520)
        self.resize(760, 540)

        self.custom_presets = dict(custom_presets or {})
        self.all_presets: Dict[str, str] = {**FACTORY_PRESETS, **self.custom_presets}

        self.active_preset_name = current_preset if current_preset in self.all_presets else "Canonical (Default)"
        self.active_pattern = current_pattern or self.all_presets.get(
            self.active_preset_name, FACTORY_PRESETS["Canonical (Default)"]
        )

        self._build_ui()
        self._update_preview()

    def _build_ui(self) -> None:
        layout = QVBoxLayout(self)
        layout.setContentsMargins(16, 16, 16, 16)
        layout.setSpacing(12)

        # 1. Preset Selector & Actions Bar
        preset_bar = QHBoxLayout()
        preset_bar.setSpacing(8)

        preset_bar.addWidget(QLabel("<b>Preset Profile:</b>"))

        self.preset_combo = QComboBox()
        self.preset_combo.addItems(list(self.all_presets.keys()))
        self.preset_combo.setCurrentText(self.active_preset_name)
        self.preset_combo.currentTextChanged.connect(self._on_preset_selected)
        preset_bar.addWidget(self.preset_combo, 1)

        self.save_as_btn = QPushButton("Save As…")
        self.save_as_btn.clicked.connect(self._save_preset_as)
        preset_bar.addWidget(self.save_as_btn)

        self.delete_btn = QPushButton("Delete")
        self.delete_btn.setStyleSheet("color: #ef4444;")
        self.delete_btn.clicked.connect(self._delete_current_preset)
        preset_bar.addWidget(self.delete_btn)

        layout.addLayout(preset_bar)

        # 2. Template Pattern Input
        pattern_layout = QVBoxLayout()
        pattern_layout.setSpacing(6)

        pattern_header = QHBoxLayout()
        pattern_header.addWidget(QLabel("<b>Template Pattern:</b>"))
        pattern_header.addStretch(1)

        self.folder_helper_btn = QPushButton("📁 + Subfolder Directory")
        self.folder_helper_btn.setToolTip("Prepends '{movie:space} ({year})/' folder hierarchy")
        self.folder_helper_btn.clicked.connect(self._prepend_subfolder)
        pattern_header.addWidget(self.folder_helper_btn)
        pattern_layout.addLayout(pattern_header)

        self.pattern_edit = QLineEdit(self.active_pattern)
        font = QFont("Consolas" if os.name == "nt" else "Monospace", 10)
        self.pattern_edit.setFont(font)
        self.pattern_edit.textChanged.connect(self._on_pattern_text_changed)
        pattern_layout.addWidget(self.pattern_edit)

        layout.addLayout(pattern_layout)

        # 3. Clickable Token Chips Bar
        chips_frame = QFrame()
        chips_frame.setStyleSheet("""
            QFrame {
                background: palette(window);
                border: 1px solid palette(mid);
                border-radius: 6px;
                padding: 6px;
            }
        """)
        chips_layout = QVBoxLayout(chips_frame)
        chips_layout.setSpacing(6)

        chips_title = QLabel("<b>Click tokens to insert into pattern:</b>")
        chips_title.setStyleSheet("font-size: 11px; color: palette(text);")
        chips_layout.addWidget(chips_title)

        tokens_row1 = QHBoxLayout()
        tokens_row1.setSpacing(6)
        for token, label in [
            ("{movie:dot}", "Movie (Dot)"),
            ("{movie:space}", "Movie (Space)"),
            ("{year}", "Year"),
            ("{resolution}", "Resolution"),
            ("{source}", "Source"),
        ]:
            btn = QPushButton(f"+ {token}")
            btn.setToolTip(label)
            btn.clicked.connect(lambda _, t=token: self._insert_token(t))
            tokens_row1.addWidget(btn)
        chips_layout.addLayout(tokens_row1)

        tokens_row2 = QHBoxLayout()
        tokens_row2.setSpacing(6)
        for token, label in [
            ("{heroines}", "Heroines (Codes)"),
            ("{scene:dot}", "Scene (Dot)"),
            ("{scene:space}", "Scene (Space)"),
            ("{media_format}", "Format (HDR)"),
            ("{ext}", "Extension"),
        ]:
            btn = QPushButton(f"+ {token}")
            btn.setToolTip(label)
            btn.clicked.connect(lambda _, t=token: self._insert_token(t))
            tokens_row2.addWidget(btn)
        chips_layout.addLayout(tokens_row2)

        layout.addWidget(chips_frame)

        # 4. Live Preview Box
        preview_frame = QFrame()
        preview_frame.setStyleSheet("""
            QFrame {
                background: #181b1f;
                border: 1px solid #2d333b;
                border-radius: 6px;
                padding: 10px;
            }
        """)
        preview_layout = QVBoxLayout(preview_frame)
        preview_layout.setSpacing(6)

        preview_title = QLabel("<b>Live Before & After Preview:</b>")
        preview_title.setStyleSheet("color: #60a5fa; font-size: 12px;")
        preview_layout.addWidget(preview_title)

        self.sample_input_label = QLabel("Original: <i>Kiara vs Hrithik fight scene.mkv</i>")
        self.sample_input_label.setStyleSheet("color: #94a3b8; font-size: 11px;")
        preview_layout.addWidget(self.sample_input_label)

        self.preview_output_label = QLabel("")
        self.preview_output_label.setFont(font)
        self.preview_output_label.setWordWrap(True)
        self.preview_output_label.setStyleSheet("color: #4ade80; font-weight: bold; font-size: 12px;")
        preview_layout.addWidget(self.preview_output_label)

        layout.addWidget(preview_frame)

        # 5. Dialog Buttons
        button_box = QDialogButtonBox(QDialogButtonBox.StandardButton.Ok | QDialogButtonBox.StandardButton.Cancel)
        button_box.accepted.connect(self.accept)
        button_box.rejected.connect(self.reject)
        layout.addWidget(button_box)

    def _insert_token(self, token: str) -> None:
        """Inserts token string at the current cursor position."""
        pos = self.pattern_edit.cursorPosition()
        current = self.pattern_edit.text()
        new_text = current[:pos] + token + current[pos:]
        self.pattern_edit.setText(new_text)
        self.pattern_edit.setCursorPosition(pos + len(token))
        self.pattern_edit.setFocus()

    def _prepend_subfolder(self) -> None:
        """Prepends movie directory hierarchy if not already present."""
        current = self.pattern_edit.text()
        prefix = "{movie:space} ({year})/"
        if not current.startswith(prefix):
            self.pattern_edit.setText(prefix + current.lstrip("/"))

    def _on_pattern_text_changed(self, text: str) -> None:
        self.active_pattern = text
        self._update_preview()

    def _on_preset_selected(self, preset_name: str) -> None:
        if preset_name in self.all_presets:
            self.active_preset_name = preset_name
            pattern = self.all_presets[preset_name]
            self.pattern_edit.setText(pattern)
            # Disable delete for factory presets
            self.delete_btn.setEnabled(preset_name not in FACTORY_PRESETS)

    def _save_preset_as(self) -> None:
        name, ok = QInputDialog.getText(
            self, "Save Naming Preset", "Preset Name:", text=f"Custom {len(self.custom_presets) + 1}"
        )
        if ok and name.strip():
            clean_name = name.strip()
            if clean_name in FACTORY_PRESETS:
                QMessageBox.warning(self, "Invalid Name", "Cannot overwrite built-in factory preset.")
                return
            self.custom_presets[clean_name] = self.pattern_edit.text()
            self.all_presets[clean_name] = self.pattern_edit.text()
            self.preset_combo.addItem(clean_name)
            self.preset_combo.setCurrentText(clean_name)

    def _delete_current_preset(self) -> None:
        current = self.preset_combo.currentText()
        if current in FACTORY_PRESETS:
            QMessageBox.information(self, "Notice", "Factory presets cannot be deleted.")
            return

        reply = QMessageBox.question(
            self,
            "Delete Preset",
            f"Delete custom preset '{current}'?",
            QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
            QMessageBox.StandardButton.No,
        )
        if reply == QMessageBox.StandardButton.Yes:
            self.custom_presets.pop(current, None)
            self.all_presets.pop(current, None)
            idx = self.preset_combo.findText(current)
            if idx >= 0:
                self.preset_combo.removeItem(idx)
            self.preset_combo.setCurrentText("Canonical (Default)")

    def _update_preview(self) -> None:
        """Renders the sample video file against the active pattern."""
        sample_rendered = TemplateEngine.render(
            pattern=self.active_pattern,
            movie="War 2",
            year=2025,
            resolution="2160p",
            source="NF",
            heroine_codes=["HN7"],
            scene_tag="Kiara vs Hrithik fight scene",
            ext=".mkv",
            media_format="DOVI",
        )
        self.preview_output_label.setText(f"Result: {sample_rendered}")

    def get_pattern(self) -> str:
        return self.pattern_edit.text().strip()

    def get_preset_name(self) -> str:
        return self.preset_combo.currentText()

    get_selected_preset = get_preset_name

    def get_custom_presets(self) -> Dict[str, str]:
        return dict(self.custom_presets)
