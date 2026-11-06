"""template_dialog.py — Interactive visual template builder and preset manager."""

from __future__ import annotations

from typing import Dict, Optional

from PySide6.QtWidgets import (
    QFrame,
    QHBoxLayout,
    QInputDialog,
    QLabel,
    QMessageBox,
    QVBoxLayout,
    QWidget,
)

from design_system import DSButton, DSComboBox, DSDialog, DSLineEdit
from template_engine import FACTORY_PRESETS, TemplateEngine


class TemplateBuilderDialog(DSDialog):
    """Visual dialog for crafting custom naming patterns with token chips and live preview."""

    def __init__(
        self,
        current_preset: str = "Canonical (Default)",
        current_pattern: str = "",
        custom_presets: Optional[Dict[str, str]] = None,
        parent: Optional[QWidget] = None,
    ) -> None:
        super().__init__(
            title="Custom Naming Templates & Presets",
            subtitle="Compose the filename pattern applied when renaming clips.",
            icon_name="template",
            parent=parent,
        )
        self.set_preferred_size(760, 540)
        self.setMinimumSize(680, 460)

        self.custom_presets = dict(custom_presets or {})
        self.all_presets: Dict[str, str] = {**FACTORY_PRESETS, **self.custom_presets}

        self.active_preset_name = current_preset if current_preset in self.all_presets else "Canonical (Default)"
        self.active_pattern = current_pattern or self.all_presets.get(
            self.active_preset_name, FACTORY_PRESETS["Canonical (Default)"]
        )

        self._build_ui()
        self._update_preview()
        # Factory presets cannot be deleted until a custom preset is selected
        self.delete_btn.setEnabled(self.active_preset_name not in FACTORY_PRESETS)

    def _build_ui(self) -> None:
        # 1. Preset Selector & Actions Bar
        preset_bar = QHBoxLayout()
        preset_bar.setSpacing(8)

        preset_label = QLabel("Preset Profile")
        preset_label.setProperty("class", "field-label")
        preset_bar.addWidget(preset_label)

        self.preset_combo = DSComboBox()
        self.preset_combo.addItems(list(self.all_presets.keys()))
        self.preset_combo.setCurrentText(self.active_preset_name)
        self.preset_combo.currentTextChanged.connect(self._on_preset_selected)
        preset_bar.addWidget(self.preset_combo, 1)

        self.save_as_btn = DSButton("Save As…", icon_name="plus", callback=self._save_preset_as)
        preset_bar.addWidget(self.save_as_btn)

        self.delete_btn = DSButton("Delete", variant="danger", icon_name="trash", callback=self._delete_current_preset)
        preset_bar.addWidget(self.delete_btn)

        self.content_layout.addLayout(preset_bar)

        # 2. Template Pattern Input
        pattern_layout = QVBoxLayout()
        pattern_layout.setSpacing(6)

        pattern_header = QHBoxLayout()
        pattern_label = QLabel("Template Pattern")
        pattern_label.setProperty("class", "field-label")
        pattern_header.addWidget(pattern_label)
        pattern_header.addStretch(1)

        self.folder_helper_btn = DSButton(
            "Insert Subfolder Directory",
            variant="ghost",
            size="sm",
            icon_name="folder",
            callback=self._prepend_subfolder,
        )
        self.folder_helper_btn.setToolTip("Prepends '{movie:space} ({year})/' folder hierarchy")
        pattern_header.addWidget(self.folder_helper_btn)
        pattern_layout.addLayout(pattern_header)

        self.pattern_edit = DSLineEdit()
        self.pattern_edit.setText(self.active_pattern)
        self.pattern_edit.setObjectName("TemplatePatternEdit")
        self.pattern_edit.textChanged.connect(self._on_pattern_text_changed)
        pattern_layout.addWidget(self.pattern_edit)

        self.content_layout.addLayout(pattern_layout)

        # 3. Clickable Token Chips Bar
        chips_frame = QFrame()
        chips_frame.setProperty("class", "panel-inset")
        chips_layout = QVBoxLayout(chips_frame)
        chips_layout.setContentsMargins(10, 8, 10, 8)
        chips_layout.setSpacing(6)

        chips_title = QLabel("Click tokens to insert into the pattern")
        chips_title.setProperty("class", "hint-label")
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
            btn = DSButton(f"+ {token}", size="sm", callback=lambda _, t=token: self._insert_token(t))
            btn.setProperty("class", "token-chip")
            btn.setToolTip(label)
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
            btn = DSButton(f"+ {token}", size="sm", callback=lambda _, t=token: self._insert_token(t))
            btn.setProperty("class", "token-chip")
            btn.setToolTip(label)
            tokens_row2.addWidget(btn)
        chips_layout.addLayout(tokens_row2)

        self.content_layout.addWidget(chips_frame)

        # 4. Live Preview Box
        preview_frame = QFrame()
        preview_frame.setObjectName("TemplatePreviewCard")
        preview_layout = QVBoxLayout(preview_frame)
        preview_layout.setContentsMargins(12, 10, 12, 10)
        preview_layout.setSpacing(6)

        preview_title = QLabel("LIVE BEFORE → AFTER PREVIEW")
        preview_title.setObjectName("TemplatePreviewTitle")
        preview_layout.addWidget(preview_title)

        self.sample_input_label = QLabel("Original: Kiara vs Hrithik fight scene.mkv")
        self.sample_input_label.setObjectName("TemplatePreviewSample")
        preview_layout.addWidget(self.sample_input_label)

        self.preview_output_label = QLabel("")
        self.preview_output_label.setObjectName("TemplatePreviewResult")
        self.preview_output_label.setWordWrap(True)
        preview_layout.addWidget(self.preview_output_label)

        self.content_layout.addWidget(preview_frame)
        self.content_layout.addStretch(1)

        # 5. Dialog Footer Actions
        self.add_action_button("Cancel", callback=self.reject)
        self.add_action_button("Use This Pattern", variant="primary", callback=self.accept)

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
            clip_id="cr_7k3m2q9xrt",
        )
        self.preview_output_label.setText(f"Result: {sample_rendered}")

    def get_pattern(self) -> str:
        return self.pattern_edit.text().strip()

    def get_preset_name(self) -> str:
        return self.preset_combo.currentText()

    get_selected_preset = get_preset_name

    def get_custom_presets(self) -> Dict[str, str]:
        return dict(self.custom_presets)
