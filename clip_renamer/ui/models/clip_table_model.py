"""Qt Model/View data models bound directly to WorkspaceStore (virtualized for 10,000+ clips, zero blockSignals)."""

from __future__ import annotations

import re
from typing import Any

from PySide6.QtCore import (
    QAbstractTableModel,
    QModelIndex,
    QObject,
    QPersistentModelIndex,
    QRectF,
    QSortFilterProxyModel,
    Qt,
)
from PySide6.QtGui import QColor, QPainter, QPen
from PySide6.QtWidgets import QStyle, QStyledItemDelegate, QStyleOptionViewItem

from clip_renamer.core.workspace import StoreChangeEvent, WorkspaceStore
from clip_renamer.design_system import active_tokens, get_monospace_font
from clip_renamer.domain.clip import Clip, ClipEdit

COLUMNS: tuple[tuple[str, str], ...] = (
    ("original", "Current Filename"),
    ("movie", "Movie / Series"),
    ("year", "Year"),
    ("resolution", "Resolution"),
    ("format", "Format"),
    ("platform", "Platform"),
    ("standard", "Standard"),
    ("cast", "Cast"),
    ("scene", "Scene Tag"),
    ("preview", "New Filename"),
)

EDITABLE_COLUMNS: frozenset[int] = frozenset({1, 2, 5, 6, 7, 8})
SORT_ROLE = int(Qt.ItemDataRole.UserRole) + 1
CLIP_ID_ROLE = int(Qt.ItemDataRole.UserRole) + 2

_NAT_RE = re.compile(r"(\d+)")


def natural_sort_key(text: str) -> tuple[Any, ...]:
    parts = _NAT_RE.split(text.lower())
    return tuple(int(p) if p.isdigit() else p for p in parts)


class ClipTableModel(QAbstractTableModel):
    """Virtualized QAbstractTableModel reading directly from WorkspaceStore (no QTableWidgetItem duplication)."""

    def __init__(self, store: WorkspaceStore, parent: QObject | None = None) -> None:
        super().__init__(parent)
        self.store = store
        self._ids: list[str] = list(store.clip_ids)
        self._row_by_id: dict[str, int] = {cid: idx for idx, cid in enumerate(self._ids)}
        self._unsub = store.subscribe(self._on_store_changed)

    def detach(self) -> None:
        self._unsub()

    def _on_store_changed(self, event: StoreChangeEvent) -> None:
        if event.kind in ("reset", "external_sync"):
            self.beginResetModel()
            self._ids = list(self.store.clip_ids)
            self._row_by_id = {cid: idx for idx, cid in enumerate(self._ids)}
            self.endResetModel()
            return
        if event.kind == "recipe_changed":
            if self._ids:
                self.dataChanged.emit(self.index(0, 9), self.index(len(self._ids) - 1, 9))
            return
        if event.kind == "clips_updated":
            rows = [self._row_by_id[cid] for cid in event.clip_ids if cid in self._row_by_id]
            if not rows:
                return
            self.dataChanged.emit(self.index(min(rows), 0), self.index(max(rows), len(COLUMNS) - 1))

    def clip_id_at(self, row: int) -> str | None:
        return self._ids[row] if 0 <= row < len(self._ids) else None

    def clip_at(self, row: int) -> Clip | None:
        cid = self.clip_id_at(row)
        return self.store.get_clip(cid) if cid else None

    def rowCount(self, parent: QModelIndex | QPersistentModelIndex | None = None) -> int:
        if parent is not None and parent.isValid():
            return 0
        return len(self._ids)

    def columnCount(self, parent: QModelIndex | QPersistentModelIndex | None = None) -> int:
        if parent is not None and parent.isValid():
            return 0
        return len(COLUMNS)

    def headerData(
        self, section: int, orientation: Qt.Orientation, role: int = int(Qt.ItemDataRole.DisplayRole)
    ) -> Any:
        if (
            orientation == Qt.Orientation.Horizontal
            and role == int(Qt.ItemDataRole.DisplayRole)
            and 0 <= section < len(COLUMNS)
        ):
            return COLUMNS[section][1]
        return None

    def flags(self, index: QModelIndex | QPersistentModelIndex) -> Qt.ItemFlag:
        if not index.isValid():
            return Qt.ItemFlag.NoItemFlags
        base = Qt.ItemFlag.ItemIsEnabled | Qt.ItemFlag.ItemIsSelectable
        if index.column() in EDITABLE_COLUMNS:
            return base | Qt.ItemFlag.ItemIsEditable
        return base

    def data(self, index: QModelIndex | QPersistentModelIndex, role: int = int(Qt.ItemDataRole.DisplayRole)) -> Any:
        if not index.isValid():
            return None
        row = index.row()
        col = index.column()
        cid = self._ids[row]
        clip = self.store.get_clip(cid)
        if clip is None:
            return None

        if role == CLIP_ID_ROLE:
            return cid

        if role in (int(Qt.ItemDataRole.DisplayRole), int(Qt.ItemDataRole.EditRole)):
            if col == 0:
                return clip.filename
            if col == 1:
                return clip.movie_title
            if col == 2:
                return str(clip.year) if clip.year is not None else ""
            if col == 3:
                return clip.resolution
            if col == 4:
                return clip.media_format
            if col == 5:
                return clip.platform
            if col == 6:
                return clip.standard
            if col == 7:
                return ", ".join(clip.cast)
            if col == 8:
                return clip.scene_tag
            if col == 9:
                prev = self.store.get_preview(cid)
                return prev.proposed_name if prev else ""

        if role == SORT_ROLE:
            if col == 0:
                return natural_sort_key(clip.filename)
            if col == 1:
                return clip.movie_title.lower()
            if col == 2:
                return clip.year or 0
            if col == 3:
                return clip.resolution_px
            if col == 4:
                return clip.media_format
            if col == 5:
                return clip.platform.lower()
            if col == 6:
                return clip.standard.lower()
            if col == 7:
                return ", ".join(clip.cast).lower()
            if col == 8:
                return clip.scene_tag.lower()
            if col == 9:
                prev = self.store.get_preview(cid)
                return natural_sort_key(prev.proposed_name) if prev else ()

        if role == int(Qt.ItemDataRole.ToolTipRole):
            if clip.missing:
                return f"Missing on disk: {clip.current_path}"
            prev = self.store.get_preview(cid)
            if prev and prev.status == "duplicate-name":
                return f"Duplicate destination filename: {prev.dst_path}"
            if prev and prev.status == "path-too-long":
                return f"Path exceeds Windows 255-character limit: {prev.dst_path}"
            return clip.current_path

        return None

    def setData(
        self, index: QModelIndex | QPersistentModelIndex, value: Any, role: int = int(Qt.ItemDataRole.EditRole)
    ) -> bool:
        if not index.isValid() or role != int(Qt.ItemDataRole.EditRole):
            return False
        cid = self._ids[index.row()]
        col = index.column()
        text = str(value).strip()
        try:
            if col == 1:
                edit = ClipEdit(movie_title=text)
            elif col == 2:
                edit = ClipEdit(year=int(text) if text else None)
            elif col == 5:
                edit = ClipEdit(platform=text)
            elif col == 6:
                edit = ClipEdit(standard=text)
            elif col == 7:
                members = tuple(m.strip() for m in text.split(",") if m.strip())
                edit = ClipEdit(cast=members)
            elif col == 8:
                edit = ClipEdit(scene_tag=text)
            else:
                return False
            self.store.edit_clips({cid: edit}, actor="gui")
            return True
        except Exception:
            return False


class ClipFilterSortProxyModel(QSortFilterProxyModel):
    """Semantic typed sorting (SORT_ROLE) + fast multi-column substring filtering."""

    def __init__(self, parent: QObject | None = None) -> None:
        super().__init__(parent)
        self._query = ""
        self.setSortRole(SORT_ROLE)
        self.setDynamicSortFilter(True)

    def set_search_query(self, query: str) -> None:
        norm = query.strip().lower()
        if norm != self._query:
            if hasattr(self, "beginFilterChange") and hasattr(self, "endFilterChange"):
                self.beginFilterChange()
                self._query = norm
                self.endFilterChange()
            else:
                self._query = norm
                self.invalidateFilter()

    def filterAcceptsRow(self, source_row: int, source_parent: QModelIndex | QPersistentModelIndex) -> bool:
        if not self._query:
            return True
        model = self.sourceModel()
        if not isinstance(model, ClipTableModel):
            return True
        clip = model.clip_at(source_row)
        if clip is None:
            return False
        haystack = " ".join(
            [
                clip.filename,
                clip.movie_title,
                str(clip.year or ""),
                clip.platform,
                clip.standard,
                clip.scene_tag,
                " ".join(clip.cast),
                clip.clip_id,
            ]
        ).lower()
        return all(tok in haystack for tok in self._query.split())

    def lessThan(
        self, source_left: QModelIndex | QPersistentModelIndex, source_right: QModelIndex | QPersistentModelIndex
    ) -> bool:
        left = self.sourceModel().data(source_left, SORT_ROLE)
        right = self.sourceModel().data(source_right, SORT_ROLE)
        if type(left) is type(right):
            return bool(left < right)
        return str(left) < str(right)


class MediaBadgeDelegate(QStyledItemDelegate):
    """Paints Studio row selection cues and color-coded Resolution/Format pill badges."""

    def _badge_colors(self, label: str, col: int) -> tuple[QColor, QColor, QColor]:
        tokens = active_tokens()
        up = label.strip().upper()
        if col == 3:
            if up in ("4320P", "8K", "2160P", "4K", "1440P"):
                bg = QColor(tokens.ACCENT_PRIMARY)
                bg.setAlpha(34)
                bd = QColor(tokens.ACCENT_PRIMARY)
                bd.setAlpha(120)
                return bg, bd, QColor(tokens.ACCENT_TEXT)
            if up == "1080P":
                return QColor(tokens.BADGE_1080_BG), QColor(tokens.BADGE_1080_BORDER), QColor(tokens.BADGE_1080_FG)
            return QColor(tokens.BADGE_720_BG), QColor(tokens.BADGE_720_BORDER), QColor(tokens.BADGE_720_FG)

        if "DOVI" in up:
            bg = QColor(tokens.ACCENT_WARNING)
            bg.setAlpha(32)
            bd = QColor(tokens.ACCENT_WARNING)
            bd.setAlpha(115)
            return bg, bd, QColor(tokens.ACCENT_WARNING)
        if up.startswith("HDR") or up == "HLG":
            bg = QColor(tokens.ACCENT_SUCCESS)
            bg.setAlpha(32)
            bd = QColor(tokens.ACCENT_SUCCESS)
            bd.setAlpha(115)
            return bg, bd, QColor(tokens.ACCENT_SUCCESS)
        return QColor(tokens.BADGE_SDR_BG), QColor(tokens.BADGE_SDR_BORDER), QColor(tokens.BADGE_SDR_FG)

    def paint(
        self,
        painter: QPainter,
        option: QStyleOptionViewItem,
        index: QModelIndex | QPersistentModelIndex,
    ) -> None:
        tokens = active_tokens()
        selected = bool(option.state & QStyle.StateFlag.State_Selected)
        col = index.column()

        if col not in (3, 4):
            clean_opt = QStyleOptionViewItem(option)
            clean_opt.state &= ~QStyle.StateFlag.State_HasFocus
            super().paint(painter, clean_opt, index)
            if selected and col == 0:
                painter.save()
                painter.fillRect(
                    QRectF(option.rect.left(), option.rect.top() + 2, 3.0, max(1.0, option.rect.height() - 4)),
                    QColor(tokens.ACCENT_PRIMARY),
                )
                painter.restore()
            return

        painter.save()
        painter.setRenderHint(QPainter.RenderHint.Antialiasing, True)
        if selected:
            painter.fillRect(option.rect, QColor(tokens.SELECTION_BG))
        elif option.state & QStyle.StateFlag.State_MouseOver:
            painter.fillRect(option.rect, QColor(tokens.BG_HOVER))
        painter.setPen(QPen(QColor(tokens.BORDER_SUBTLE), 1.0))
        painter.drawLine(option.rect.bottomLeft(), option.rect.bottomRight())

        text = str(index.data(int(Qt.ItemDataRole.DisplayRole)) or "").strip()
        if text:
            font = get_monospace_font(pixel_size=11, bold=True)
            painter.setFont(font)
            fm = painter.fontMetrics()
            text_w = fm.horizontalAdvance(text)
            pill_w = min(option.rect.width() - 10, text_w + 14)
            pill_h = min(option.rect.height() - 8, 22)
            px = option.rect.left() + (option.rect.width() - pill_w) / 2.0
            py = option.rect.top() + (option.rect.height() - pill_h) / 2.0
            pill_rect = QRectF(px, py, pill_w, pill_h)
            bg, bd, fg = self._badge_colors(text, col)
            painter.setBrush(bg)
            painter.setPen(QPen(bd, 1.0))
            painter.drawRoundedRect(pill_rect, 6.0, 6.0)
            painter.setPen(fg)
            painter.drawText(pill_rect, int(Qt.AlignmentFlag.AlignCenter), text)
        painter.restore()
