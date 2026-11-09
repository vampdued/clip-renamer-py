"""heroine_chips_input.py — Interactive multi-line wrapping token-chips input with codebook autocompletion."""

from __future__ import annotations

import logging
from typing import Any, Dict, List, Optional

from PySide6.QtCore import QEvent, QPoint, QSize, Qt, Signal
from PySide6.QtGui import QCursor, QFont, QKeyEvent
from PySide6.QtWidgets import (
    QFrame,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QListWidget,
    QListWidgetItem,
    QPushButton,
    QSizePolicy,
    QWidget,
)

from design_system import (
    DSButton,
    active_tokens,
)
from design_system.components.flow_layout import DSFlowLayout
from design_system.icons import get_icon, register_icon_target

logger = logging.getLogger(__name__)

_MAX_AUTOCOMPLETE = 8


class _HeroineChip(QFrame):
    """An individual removable token chip representing an assigned actress."""

    removeClicked = Signal(str)

    def __init__(
        self,
        name: str,
        is_favorite: bool = False,
        code: Optional[str] = None,
        aliases: Optional[List[str]] = None,
        parent: Optional[QWidget] = None,
    ):
        super().__init__(parent)
        self.setObjectName("HeroineChip")
        self._name = name
        self.setSizePolicy(QSizePolicy.Policy.Fixed, QSizePolicy.Policy.Fixed)

        layout = QHBoxLayout(self)
        layout.setContentsMargins(6, 2, 4, 2)
        layout.setSpacing(4)

        tokens = active_tokens()

        # Optional favourite star
        self._star_label: Optional[QLabel] = None
        if is_favorite:
            self._star_label = QLabel()
            self._star_label.setFixedSize(14, 14)
            layout.addWidget(self._star_label)

        # Name label
        name_lbl = QLabel(name)
        font = QFont()
        font.setPixelSize(12)
        font.setWeight(QFont.Weight.DemiBold)
        font.setStyleStrategy(QFont.StyleStrategy.PreferQuality | QFont.StyleStrategy.PreferAntialias)
        font.setHintingPreference(QFont.HintingPreference.PreferVerticalHinting)
        name_lbl.setFont(font)
        name_lbl.setStyleSheet(f"color: {tokens.TEXT_PRIMARY};")
        layout.addWidget(name_lbl)

        # Tooltip with codebook details
        tip_parts = [name]
        if code:
            tip_parts.append(f"Code: [{code}]")
        if aliases:
            tip_parts.append(f"Aliases: {', '.join(aliases)}")
        self.setToolTip("\n".join(tip_parts))

        # Remove Button
        self._remove_btn = QPushButton()
        self._remove_btn.setObjectName("HeroineChipRemoveBtn")
        self._remove_btn.setFixedSize(14, 14)
        self._remove_btn.setIconSize(QSize(14, 14))
        self._remove_btn.setCursor(QCursor(Qt.CursorShape.PointingHandCursor))
        self._remove_btn.clicked.connect(lambda: self.removeClicked.emit(self._name))
        self._remove_btn.installEventFilter(self)
        layout.addWidget(self._remove_btn)

        self._refresh_icons()
        register_icon_target(self)

    @property
    def name(self) -> str:
        return self._name

    def _set_remove_tint(self, color: str) -> None:
        self._remove_btn.setIcon(get_icon("close", color_override=color, size=14))

    def _refresh_icons(self) -> None:
        tokens = active_tokens()
        if self._star_label is not None:
            self._star_label.setPixmap(
                get_icon("star_filled", color_override=tokens.ACCENT_WARNING, size=14).pixmap(14, 14)
            )
        self._set_remove_tint(tokens.TEXT_MUTED)

    def refresh_vector_icon(self) -> None:
        """Re-tints the star and remove glyph after a theme change."""
        self._refresh_icons()

    def eventFilter(self, watched, event) -> bool:
        if watched is self._remove_btn:
            if event.type() == QEvent.Type.Enter:
                self._set_remove_tint(active_tokens().ACCENT_DANGER)
            elif event.type() == QEvent.Type.Leave:
                self._set_remove_tint(active_tokens().TEXT_MUTED)
        return super().eventFilter(watched, event)


class _InlineHeroineEdit(QLineEdit):
    """Minimal borderless line edit positioned inside the flow layout for fast typing."""

    commitRequested = Signal(str)
    backspaceOnEmpty = Signal()
    itemChosen = Signal(dict)

    def __init__(self, parent: Optional[QWidget] = None):
        super().__init__(parent)
        self.setObjectName("InlineHeroineEdit")
        self.setFrame(False)
        self.setSizePolicy(QSizePolicy.Policy.MinimumExpanding, QSizePolicy.Policy.Fixed)
        self.setMinimumWidth(80)

        # Autocomplete popup (local only)
        self._popup = QListWidget()
        self._popup.setObjectName("HeroineCompleterPopup")
        self._popup.setWindowFlags(Qt.WindowType.Popup)
        self._popup.setUniformItemSizes(True)
        self._popup.itemClicked.connect(self._on_popup_item_clicked)
        self._popup.hide()

        self._heroine_data: Dict[str, Any] = {}
        self._heroine_names: List[str] = []
        self._tmdb_cache: Any = None

        self.textChanged.connect(self._on_text_changed)

    def set_data(
        self,
        heroine_data: Optional[Dict[str, Any]] = None,
        heroine_names: Optional[List[str]] = None,
        tmdb_cache: Any = None,
    ) -> None:
        self._heroine_data = heroine_data or {}
        self._heroine_names = heroine_names or []
        self._tmdb_cache = tmdb_cache

    def keyPressEvent(self, event: QKeyEvent) -> None:
        key = event.key()

        # Popup navigation
        if self._popup.isVisible():
            if key in (Qt.Key.Key_Down, Qt.Key.Key_Up):
                row = self._popup.currentRow()
                row += 1 if key == Qt.Key.Key_Down else -1
                self._popup.setCurrentRow(row % max(1, self._popup.count()))
                return
            elif key in (Qt.Key.Key_Return, Qt.Key.Key_Enter, Qt.Key.Key_Tab):
                cur = self._popup.currentItem()
                if cur is not None:
                    self._choose_popup_item(cur)
                    return
            elif key == Qt.Key.Key_Escape:
                self._popup.hide()
                return

        # Direct commit on Enter or comma
        if key in (Qt.Key.Key_Return, Qt.Key.Key_Enter) or event.text() == ",":
            trimmed = self.text().strip().rstrip(",")
            if trimmed:
                self.commitRequested.emit(trimmed)
                self.clear()
            return

        # Backspace on empty text deletes the last chip
        if key == Qt.Key.Key_Backspace and not self.text() and self.cursorPosition() == 0:
            self.backspaceOnEmpty.emit()
            return

        super().keyPressEvent(event)

    def _on_text_changed(self, text: str) -> None:
        trimmed = text.strip().rstrip(",")
        if len(trimmed) >= 2:
            self._search_local(trimmed)
        else:
            self._popup.hide()

    def _search_local(self, query: str) -> None:
        """Finds matching actresses from codebook and local cache in 0ms (zero network)."""
        p = query.lower()
        items: List[Dict[str, Any]] = []
        seen = set()

        # 1. Local TMDB Cache
        if self._tmdb_cache is not None:
            try:
                cached = self._tmdb_cache.search_prefix(query, _MAX_AUTOCOMPLETE)
            except Exception:
                cached = []
            for rec in cached:
                seen.add(rec["name"].lower())
                items.append(
                    {
                        "name": rec["name"],
                        "tmdb_id": rec.get("tmdb_id"),
                        "known_for": rec.get("known_for") or "",
                        "aliases": rec.get("aliases") or [],
                        "source": "cache",
                    }
                )

        # 2. Local Codebook actresses & aliases
        for name, data in self._heroine_data.items():
            if name.lower() in seen:
                continue
            aliases = data.get("aliases") or []
            hit = name.lower().startswith(p) or any(a.lower().startswith(p) for a in aliases)
            if hit:
                seen.add(name.lower())
                items.append(
                    {
                        "name": name,
                        "code": data.get("code") or "",
                        "aliases": aliases,
                        "is_favorite": bool(data.get("is_favorite", False)),
                        "source": "codebook",
                    }
                )
                if len(items) >= _MAX_AUTOCOMPLETE:
                    break

        # Favorites first, then alphabetical
        def _sort_key(it):
            name = it.get("name", "")
            h_data = self._heroine_data.get(name, {})
            is_fav = bool(h_data.get("is_favorite", False)) or bool(it.get("is_favorite", False))
            return (not is_fav, name.lower())

        items.sort(key=_sort_key)
        self._show_popup(items)

    def _show_popup(self, items: List[Dict[str, Any]]) -> None:
        self._popup.clear()
        if not items:
            self._popup.hide()
            return

        for it in items:
            name = it["name"]
            h_data = self._heroine_data.get(name, {})
            is_fav = bool(h_data.get("is_favorite", False)) or bool(it.get("is_favorite", False))

            code = it.get("code") or h_data.get("code")
            sub = f"[{code}]" if code else ""
            label = f"{name}  {sub}" if sub else name

            entry = QListWidgetItem(label)
            if is_fav:
                entry.setIcon(get_icon("star_filled", color_override=active_tokens().ACCENT_WARNING, size=16))
            entry.setData(Qt.ItemDataRole.UserRole, it)
            self._popup.addItem(entry)

        self._popup.setCurrentRow(0)
        # Anchor popup across the full width of the parent HeroineChipsInput container
        container: Optional[QWidget] = self.parentWidget()
        while container and not isinstance(container, HeroineChipsInput):
            container = container.parentWidget()

        if container is not None:
            pos = container.mapToGlobal(QPoint(0, container.height() + 2))
            target_w = max(container.width(), 260)
        else:
            pos = self.mapToGlobal(QPoint(0, self.height() + 2))
            target_w = max(self.width(), 260)

        self._popup.move(pos)
        self._popup.setMinimumWidth(target_w)
        self._popup.setMaximumWidth(target_w)
        self._popup.show()

    def _on_popup_item_clicked(self, item: QListWidgetItem) -> None:
        self._choose_popup_item(item)

    def _choose_popup_item(self, item: QListWidgetItem) -> None:
        data = item.data(Qt.ItemDataRole.UserRole) or {}
        name = data.get("name", "").strip()
        self._popup.hide()
        self.clear()
        if name:
            self.commitRequested.emit(name)
            self.itemChosen.emit(data)


class HeroineChipsInput(QFrame):
    """A responsive multi-line wrapping token-chips input with embedded typing and a browse action."""

    chipsChanged = Signal()
    textChanged = Signal(str)  # Comma-separated string for compatibility with legacy TmdbHeroineEdit
    browseRequested = Signal()
    person_chosen = Signal(dict)

    def __init__(
        self,
        heroine_names: Optional[List[str]] = None,
        heroine_data: Optional[Dict[str, Any]] = None,
        tmdb_cache: Any = None,
        parent: Optional[QWidget] = None,
        tmdb_client: Any = None,
    ):
        super().__init__(parent)
        self.setObjectName("HeroineChipsInput")
        self.setCursor(QCursor(Qt.CursorShape.IBeamCursor))
        self.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Minimum)
        self.setMinimumHeight(28)

        self._heroines: List[str] = []
        self._heroine_chips: List[_HeroineChip] = []
        self._heroine_data = heroine_data or {}
        self._heroine_names = heroine_names or []
        self._tmdb_cache = tmdb_cache
        self._tmdb_client = tmdb_client
        self._is_mixed = False
        self.browse_btn: Optional[DSButton] = None

        self._build_ui()
        self._apply_style(focused=False)

    def _build_ui(self) -> None:
        main_layout = QHBoxLayout(self)
        main_layout.setContentsMargins(6, 4, 6, 4)
        main_layout.setSpacing(4)

        # Flow container for wrapping chips + inline input
        self._flow_container = QWidget()
        self._flow_container.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Minimum)
        self._flow_layout = DSFlowLayout(self._flow_container, margin=0, h_spacing=4, v_spacing=4)

        # Mixed state indicator
        self._mixed_lbl = QLabel("(Mixed — click to edit or browse)")
        self._mixed_lbl.setStyleSheet("color: palette(mid); font-style: italic; font-size: 12px;")
        self._mixed_lbl.hide()
        self._flow_layout.addWidget(self._mixed_lbl)

        # Inline line edit
        self.inline_edit = _InlineHeroineEdit(self._flow_container)
        self.inline_edit.set_data(self._heroine_data, self._heroine_names, self._tmdb_cache)
        self.inline_edit.commitRequested.connect(self.add_heroine)
        self.inline_edit.backspaceOnEmpty.connect(self._remove_last_chip)
        self.inline_edit.itemChosen.connect(self.person_chosen.emit)
        self.inline_edit.installEventFilter(self)
        self._flow_layout.addWidget(self.inline_edit)

        main_layout.addWidget(self._flow_container, 1)

    def _apply_style(self, focused: bool = False) -> None:
        self.setProperty("focused", focused)
        self.style().unpolish(self)
        self.style().polish(self)

    def refresh_theme(self, theme_name: str = "") -> None:
        """Forces Qt to re-polish and update design system styles on theme change."""
        self.style().unpolish(self)
        self.style().polish(self)
        if hasattr(self, "inline_edit"):
            self.inline_edit.style().unpolish(self.inline_edit)
            self.inline_edit.style().polish(self.inline_edit)
        for chip in self._heroine_chips:
            chip.style().unpolish(chip)
            chip.style().polish(chip)

    def eventFilter(self, watched, event) -> bool:
        if watched == self.inline_edit:
            if event.type() == QEvent.Type.FocusIn:
                self._apply_style(focused=True)
            elif event.type() == QEvent.Type.FocusOut:
                self._apply_style(focused=False)
        return super().eventFilter(watched, event)

    def mousePressEvent(self, event) -> None:
        # Clicking anywhere in the chips box focuses the inline edit
        if self._is_mixed:
            self.set_mixed(False)
        self.inline_edit.setFocus()
        super().mousePressEvent(event)

    # --------------------------------------------------------------------------
    # Chip Management
    # --------------------------------------------------------------------------

    def heroines(self) -> List[str]:
        """Returns the list of currently assigned heroine names, committing any pending text."""
        pending = self.inline_edit.text().strip().rstrip(",")
        if pending:
            self.add_heroine(pending)
            self.inline_edit.clear()
        return list(self._heroines)

    def set_heroines(self, names: List[str]) -> None:
        """Replaces the active chips with the provided heroine names."""
        self._is_mixed = False
        self._mixed_lbl.hide()
        self._heroines = [n.strip() for n in names if n and n.strip()]
        self._rebuild_chips()
        self._notify_changed()

    def add_heroine(self, name: str) -> None:
        """Appends a new heroine chip if not already present."""
        clean = name.strip()
        if not clean:
            return
        if self._is_mixed:
            self._is_mixed = False
            self._mixed_lbl.hide()
            self._heroines = []

        # Deduplicate case-insensitively
        lower_names = {h.lower() for h in self._heroines}
        if clean.lower() not in lower_names:
            self._heroines.append(clean)
            self._rebuild_chips()
            self._notify_changed()

    def remove_heroine(self, name: str) -> None:
        """Removes a heroine chip by name."""
        clean = name.strip().lower()
        self._heroines = [h for h in self._heroines if h.strip().lower() != clean]
        self._rebuild_chips()
        self._notify_changed()

    def toggle_heroine(self, name: str) -> None:
        """Toggles a heroine: removes if present, appends if absent."""
        clean = name.strip()
        if not clean:
            return
        lower_names = {h.lower() for h in self._heroines}
        if clean.lower() in lower_names:
            self.remove_heroine(clean)
        else:
            self.add_heroine(clean)

    def set_mixed(self, mixed: bool) -> None:
        """Puts the input into a mixed multi-clip state."""
        self._is_mixed = mixed
        if mixed:
            self._clear_chip_widgets()
            self._mixed_lbl.show()
            self.inline_edit.setPlaceholderText("")
        else:
            self._mixed_lbl.hide()
            self._rebuild_chips()

    def is_mixed(self) -> bool:
        return self._is_mixed

    def clear(self) -> None:
        """Clears all heroine chips, text, and mixed state."""
        self._is_mixed = False
        self._mixed_lbl.hide()
        self.inline_edit.clear()
        self.set_heroines([])

    def setPlaceholderText(self, placeholder: str) -> None:
        """Sets placeholder text on the embedded inline edit."""
        self.inline_edit.setPlaceholderText(placeholder)

    def _remove_last_chip(self) -> None:
        if self._heroines:
            self._heroines.pop()
            self._rebuild_chips()
            self._notify_changed()

    def _clear_chip_widgets(self) -> None:
        for chip in self._heroine_chips:
            self._flow_layout.removeWidget(chip)
            chip.deleteLater()
        self._heroine_chips.clear()

    def _rebuild_chips(self) -> None:
        self._clear_chip_widgets()

        # Remove inline edit from flow sequence temporarily
        self._flow_layout.removeWidget(self.inline_edit)

        for name in self._heroines:
            data = self._heroine_data.get(name, {})
            is_fav = bool(data.get("is_favorite", False))
            code = data.get("code")
            aliases = data.get("aliases")
            chip = _HeroineChip(name, is_favorite=is_fav, code=code, aliases=aliases, parent=self._flow_container)
            chip.removeClicked.connect(self.remove_heroine)
            self._flow_layout.addWidget(chip)
            self._heroine_chips.append(chip)

        # Place inline edit at the end
        self._flow_layout.addWidget(self.inline_edit)

        # Update placeholder
        if not self._heroines:
            self.inline_edit.setPlaceholderText("Type a name — TMDB search with photos…")
        else:
            self.inline_edit.setPlaceholderText("Add heroine…")

        self._flow_container.updateGeometry()

    def _notify_changed(self) -> None:
        text_repr = ", ".join(self._heroines)
        self.chipsChanged.emit()
        self.textChanged.emit(text_repr)

    # --------------------------------------------------------------------------
    # Backward-Compatibility Seams for Legacy TmdbHeroineEdit
    # --------------------------------------------------------------------------

    def text(self) -> str:
        """Returns comma-separated heroine names representation."""
        return ", ".join(self._heroines)

    def setText(self, val: str) -> None:
        """Accepts a comma-separated string of heroines."""
        names = [n.strip() for n in (val or "").split(",") if n.strip()]
        self.set_heroines(names)

    def set_heroine_data(
        self,
        heroine_data: Optional[Dict[str, Any]] = None,
        heroine_names: Optional[List[str]] = None,
    ) -> None:
        """Refreshes the codebook data and names for autocompletion and chip formatting."""
        self._heroine_data = dict(heroine_data or {})
        self._heroine_names = list(heroine_names or sorted(self._heroine_data.keys()))
        self.inline_edit.set_data(self._heroine_data, self._heroine_names, self._tmdb_cache)
        if not self._is_mixed:
            self._rebuild_chips()

    @property
    def heroine_data(self) -> Dict[str, Any]:
        return self._heroine_data

    @heroine_data.setter
    def heroine_data(self, data: Dict[str, Any]) -> None:
        self._heroine_data = data or {}
        self.inline_edit.set_data(self._heroine_data, self._heroine_names, self._tmdb_cache)
        if not self._is_mixed:
            self._rebuild_chips()

    @property
    def heroine_names(self) -> List[str]:
        return self._heroine_names

    @heroine_names.setter
    def heroine_names(self, names: List[str]) -> None:
        self._heroine_names = names or []
        self.inline_edit.set_data(self._heroine_data, self._heroine_names, self._tmdb_cache)
