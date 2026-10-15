"""modern_widgets.py
Reusable widgets that provide a modern, compact, productivity-focused UI layer.

Provided components:
 - CollapsibleSection: A group of widgets that can collapse/expand with animation.
 - CommandToolBar: Horizontal bar for primary actions with consistent styling.
 - SearchLineEdit: Line edit with embedded clear + search icon.
"""

from __future__ import annotations

import os
import sys
from typing import Optional, Callable, Tuple
from PySide6.QtCore import Qt, QPropertyAnimation, QEasingCurve, Signal, QModelIndex, QRectF, QPointF
from PySide6.QtGui import (
    QIcon,
    QPixmap,
    QPainter,
    QFontMetrics,
    QColor,
    QDragEnterEvent,
    QDropEvent,
    QCursor,
    QPen,
    QBrush,
    QPolygonF,
)
from PySide6.QtWidgets import (
    QWidget,
    QVBoxLayout,
    QHBoxLayout,
    QLabel,
    QPushButton,
    QToolButton,
    QSizePolicy,
    QFrame,
    QStyle,
    QSpacerItem,
    QStyledItemDelegate,
    QStyleOptionViewItem,
    QApplication,
)
from ui.theme.modern_icons import get_icon


class CollapsibleSection(QWidget):
    toggled = Signal(bool)

    def __init__(self, title: str, content: QWidget, start_collapsed: bool = False, parent: Optional[QWidget] = None):
        super().__init__(parent)
        self._content = content
        self._is_collapsed = start_collapsed
        self._animation = QPropertyAnimation(content, b"maximumHeight", self)
        self._animation.setEasingCurve(QEasingCurve.Type.InOutCubic)
        self._animation.setDuration(160)

        root = QVBoxLayout(self)
        root.setContentsMargins(0, 0, 0, 0)
        root.setSpacing(2)

        header_btn = QToolButton()
        header_btn.setToolButtonStyle(Qt.ToolButtonStyle.ToolButtonTextBesideIcon)
        header_btn.setArrowType(Qt.ArrowType.RightArrow if start_collapsed else Qt.ArrowType.DownArrow)
        header_btn.setText(title)
        header_btn.setCheckable(True)
        header_btn.setChecked(not start_collapsed)
        header_btn.clicked.connect(self.toggle)
        header_btn.setProperty("class", "section-header")

        header_frame = QFrame()
        header_layout = QHBoxLayout(header_frame)
        header_layout.setContentsMargins(4, 2, 4, 2)
        header_layout.addWidget(header_btn)
        header_layout.addStretch(1)
        root.addWidget(header_frame)

        self._container = QFrame()
        self._container.setFrameShape(QFrame.Shape.NoFrame)
        cont_layout = QVBoxLayout(self._container)
        cont_layout.setContentsMargins(8, 4, 4, 4)
        cont_layout.addWidget(content)
        root.addWidget(self._container)

        if start_collapsed:
            self._container.setMaximumHeight(0)
        else:
            self._container.setMaximumHeight(content.sizeHint().height() + 20)

        self._header_btn = header_btn

    def toggle(self):
        self.set_collapsed(self._header_btn.isChecked() is False)

    def set_collapsed(self, collapse: bool):
        if collapse == self._is_collapsed:
            return
        self._is_collapsed = collapse
        self._header_btn.setArrowType(Qt.ArrowType.RightArrow if collapse else Qt.ArrowType.DownArrow)
        start_h = self._container.maximumHeight()
        end_h = 0 if collapse else self._content.sizeHint().height() + 20
        self._animation.stop()
        self._animation.setStartValue(start_h)
        self._animation.setEndValue(end_h)
        self._animation.start()
        self.toggled.emit(not collapse)


class CommandToolBar(QWidget):
    """Minimal horizontal container for main actions (buttons or actions)."""

    def __init__(self, parent: Optional[QWidget] = None):
        super().__init__(parent)
        layout = QHBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(4)
        self._layout = layout

    def add_spacer(self):
        self._layout.addItem(QSpacerItem(10, 10, QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Minimum))

    def add_button(
        self, text: str, icon: Optional[QIcon] = None, clicked: Optional[Callable] = None, primary: bool = False
    ) -> QPushButton:
        btn = QPushButton(text)
        if icon:
            btn.setIcon(icon)
        if clicked:
            btn.clicked.connect(clicked)
        if primary:
            btn.setProperty("class", "primary-action")
        self._layout.addWidget(btn)
        return btn


from design_system.components.input import DSSearchInput


class SearchLineEdit(DSSearchInput):
    """Line edit with built-in clear button and search icon padding (subclass of DSSearchInput)."""

    def __init__(self, parent: Optional[QWidget] = None):
        super().__init__(placeholder="Search…", parent=parent)


class ResponsiveThumbnailLabel(QLabel):
    """Thumbnail label that scales pixmaps to fill available width at 16:9 ratio with graceful empty states and hover play overlay."""

    clicked = Signal()

    def __init__(self, parent: Optional[QWidget] = None):
        super().__init__(parent)
        self.setObjectName("ThumbnailLabel")
        self.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Preferred)
        self.setMinimumSize(220, 124)  # 16:9 ratio
        self.setMaximumHeight(220)
        self._pixmap: Optional[QPixmap] = None
        self._placeholder_text = "Select a video to preview"
        self._is_hovered: bool = False
        self.setMouseTracking(True)
        self._update_display()

    def set_pixmap(self, pixmap: Optional[QPixmap]):
        if pixmap and not pixmap.isNull():
            self._pixmap = pixmap
            self.setText("")
            self._rescale()
        else:
            self._pixmap = None
            self._placeholder_text = "No preview available" if pixmap is not None else "Select a video to preview"
            self._is_hovered = False
            self.setCursor(QCursor(Qt.CursorShape.ArrowCursor))
            self._update_display()

    def setPixmap(self, pixmap: QPixmap):
        """Drop-in override for QLabel.setPixmap."""
        self.set_pixmap(pixmap)

    def set_empty_message(self, message: str = "Select a video to preview"):
        self._pixmap = None
        self._placeholder_text = message
        self._is_hovered = False
        self.setCursor(QCursor(Qt.CursorShape.ArrowCursor))
        self._update_display()

    def _update_display(self):
        super().setPixmap(QPixmap())
        self.setText(self._placeholder_text)

    def _rescale(self):
        if self._pixmap and not self._pixmap.isNull():
            target_size = self.size()
            if target_size.width() > 10 and target_size.height() > 10:
                scaled = self._pixmap.scaled(
                    target_size, Qt.AspectRatioMode.KeepAspectRatio, Qt.TransformationMode.SmoothTransformation
                )
                super().setPixmap(scaled)

    def resizeEvent(self, event):
        super().resizeEvent(event)
        if self._pixmap:
            self._rescale()

    def enterEvent(self, event):
        super().enterEvent(event)
        if self._pixmap and not self._pixmap.isNull():
            self._is_hovered = True
            self.setCursor(QCursor(Qt.CursorShape.PointingHandCursor))
            self.update()

    def leaveEvent(self, event):
        super().leaveEvent(event)
        self._is_hovered = False
        self.setCursor(QCursor(Qt.CursorShape.ArrowCursor))
        self.update()

    def mousePressEvent(self, event):
        if event.button() == Qt.MouseButton.LeftButton and self._pixmap and not self._pixmap.isNull():
            self.clicked.emit()
        super().mousePressEvent(event)

    def paintEvent(self, event):
        super().paintEvent(event)
        if self._pixmap and not self._pixmap.isNull() and self._is_hovered:
            painter = QPainter(self)
            painter.setRenderHint(QPainter.RenderHint.Antialiasing)
            cx, cy = self.rect().center().x(), self.rect().center().y()

            # Semi-transparent dark circular backdrop with soft border
            painter.setBrush(QColor(15, 23, 42, 200))
            painter.setPen(QPen(QColor(255, 255, 255, 220), 1.5))
            painter.drawEllipse(QPointF(cx, cy), 24, 24)

            # Crisp white play triangle
            painter.setBrush(QColor(255, 255, 255))
            painter.setPen(Qt.PenStyle.NoPen)
            tri = QPolygonF([QPointF(cx - 5, cy - 8), QPointF(cx - 5, cy + 8), QPointF(cx + 8, cy)])
            painter.drawPolygon(tri)
            painter.end()


class BadgeItemDelegate(QStyledItemDelegate):
    """Paints modern 4px rounded tag badges with crisp 1px borders and ClearType text for Resolution and Format."""

    def __init__(
        self, parent: Optional[QWidget] = None, theme_manager: Optional[object] = None, col_type: str = "resolution"
    ):
        super().__init__(parent)
        self.theme_manager = theme_manager
        self.col_type = col_type

    def _get_badge_colors(self, text: str, colors: dict) -> Tuple[str, str, str]:
        val = text.upper().strip()
        if self.col_type == "resolution":
            if any(k in val for k in ("4K", "2160", "UHD")):
                return (
                    colors.get("BADGE_4K_BG", "#fef3c7"),
                    colors.get("BADGE_4K_FG", "#92400e"),
                    colors.get("BADGE_4K_BORDER", "#fcd34d"),
                )
            elif any(k in val for k in ("1080", "FHD")):
                return (
                    colors.get("BADGE_1080_BG", "#e0f2fe"),
                    colors.get("BADGE_1080_FG", "#0369a1"),
                    colors.get("BADGE_1080_BORDER", "#7dd3fc"),
                )
            elif any(k in val for k in ("720", "HD")):
                return (
                    colors.get("BADGE_720_BG", "#f0fdf4"),
                    colors.get("BADGE_720_FG", "#15803d"),
                    colors.get("BADGE_720_BORDER", "#86efac"),
                )
            else:
                return (
                    colors.get("PILL_BG", "#f1f5f9"),
                    colors.get("PILL_FG", "#475569"),
                    colors.get("PILL_BORDER", "#cbd5e1"),
                )
        else:  # format
            if any(k in val for k in ("HDR", "DOVI", "DV", "VISION")):
                return (
                    colors.get("BADGE_HDR_BG", "#f3e8ff"),
                    colors.get("BADGE_HDR_FG", "#7e22ce"),
                    colors.get("BADGE_HDR_BORDER", "#d8b4fe"),
                )
            elif "SDR" in val:
                return (
                    colors.get("BADGE_SDR_BG", "#f8fafc"),
                    colors.get("BADGE_SDR_FG", "#475569"),
                    colors.get("BADGE_SDR_BORDER", "#cbd5e1"),
                )
            else:
                return (
                    colors.get("PILL_BG", "#f1f5f9"),
                    colors.get("PILL_FG", "#475569"),
                    colors.get("PILL_BORDER", "#cbd5e1"),
                )

    def paint(self, painter: QPainter, option: QStyleOptionViewItem, index: QModelIndex):
        text = index.data(Qt.ItemDataRole.DisplayRole)
        if not text or str(text).strip() in ("…", "Loading", "Unknown", "UNK", "N/A", ""):
            super().paint(painter, option, index)
            return

        # 1. Paint underlying cell background (handles alternating rows, selection highlight, bottom border)
        opt = QStyleOptionViewItem(option)
        self.initStyleOption(opt, index)
        opt.text = ""  # Prevent default delegate from drawing plain text
        widget = option.widget
        style = widget.style() if widget else QApplication.style()
        style.drawControl(QStyle.ControlElement.CE_ItemViewItem, opt, painter, widget)

        colors = self.theme_manager.colors() if self.theme_manager and hasattr(self.theme_manager, 'colors') else {}
        bg_col, fg_col, border_col = self._get_badge_colors(str(text), colors)

        # 2. Adaptive selection: on highlighted rows, use crisp card background so badge pops
        is_selected = bool(option.state & QStyle.StateFlag.State_Selected)
        if is_selected:
            badge_bg = colors.get("WIDGET_BG", "#ffffff")
            badge_border = border_col
            badge_fg = fg_col
        else:
            badge_bg = bg_col
            badge_border = border_col
            badge_fg = fg_col

        # 3. Typography & Sizing
        font = painter.font()
        font.setPointSize(8)
        font.setBold(True)
        fm = QFontMetrics(font)
        text_w = fm.horizontalAdvance(str(text))
        text_h = fm.height()

        pill_w = min(option.rect.width() - 8, max(46, text_w + 14))
        pill_h = min(option.rect.height() - 6, max(20, text_h + 4))
        x = option.rect.x() + (option.rect.width() - pill_w) / 2.0
        y = option.rect.y() + (option.rect.height() - pill_h) / 2.0
        pill_rect = QRectF(x, y, pill_w, pill_h)

        painter.save()
        # 4. Anti-aliased 1px border & badge container
        painter.setRenderHint(QPainter.RenderHint.Antialiasing, True)
        painter.setPen(QPen(QColor(badge_border), 1.0))
        painter.setBrush(QBrush(QColor(badge_bg)))
        painter.drawRoundedRect(pill_rect, 4.0, 4.0)

        # 5. Crisp ClearType text rendering (disable shape antialiasing to preserve subpixel hinting)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing, False)
        painter.setRenderHint(QPainter.RenderHint.TextAntialiasing, True)
        painter.setFont(font)
        painter.setPen(QColor(badge_fg))
        painter.drawText(pill_rect, Qt.AlignmentFlag.AlignCenter, str(text))
        painter.restore()


class MonospaceItemDelegate(QStyledItemDelegate):
    """Paints duration/code cells with clean monospaced tabular font and centered alignment."""

    def paint(self, painter: QPainter, option: QStyleOptionViewItem, index: QModelIndex):
        opt = QStyleOptionViewItem(option)
        opt.font.setFamily("Consolas")
        opt.displayAlignment = Qt.AlignmentFlag.AlignCenter
        super().paint(painter, opt, index)


class EmptyDropZoneOverlay(QWidget):
    """Modern overlay displayed when no files are loaded into the table.
    Provides a dashed drop card, vector film icon, + Add Files action, and shortcut hints.
    """

    filesDropped = Signal(list)

    def __init__(self, parent: Optional[QWidget] = None, on_add_clicked: Optional[Callable] = None):
        super().__init__(parent)
        self.setAcceptDrops(True)
        self._on_add_clicked = on_add_clicked

        root_layout = QVBoxLayout(self)
        root_layout.setContentsMargins(24, 24, 24, 24)
        root_layout.setAlignment(Qt.AlignmentFlag.AlignCenter)

        # Centered Card
        self.card = QFrame()
        self.card.setObjectName("DropZoneCard")
        card_layout = QVBoxLayout(self.card)
        card_layout.setContentsMargins(32, 28, 32, 28)
        card_layout.setSpacing(12)
        card_layout.setAlignment(Qt.AlignmentFlag.AlignCenter)

        # Hero Logo Icon (Neon Video Editing Tag)
        self.icon_label = QLabel()
        self.icon_label.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self._update_icon()
        card_layout.addWidget(self.icon_label)

        # Title & Subtitle
        self.title_label = QLabel("Drop Video Clips Here")
        self.title_label.setObjectName("DropZoneTitle")
        self.title_label.setAlignment(Qt.AlignmentFlag.AlignCenter)
        card_layout.addWidget(self.title_label)

        self.sub_label = QLabel("Drag & drop files or folders, or browse from disk")
        self.sub_label.setObjectName("DropZoneSub")
        self.sub_label.setAlignment(Qt.AlignmentFlag.AlignCenter)
        card_layout.addWidget(self.sub_label)

        # Add Files Button
        self.add_btn = QPushButton("Add Files…")
        self.add_btn.setObjectName("DropZoneAddBtn")
        self.add_btn.setIcon(get_icon("plus", color_override="#ffffff"))
        self.add_btn.setProperty("class", "primary-action")
        self.add_btn.setMinimumHeight(34)
        self.add_btn.setFixedWidth(160)
        if on_add_clicked:
            self.add_btn.clicked.connect(on_add_clicked)
        card_layout.addWidget(self.add_btn, alignment=Qt.AlignmentFlag.AlignCenter)

        # Shortcut hints
        hints_layout = QHBoxLayout()
        hints_layout.setSpacing(10)
        hints_layout.setAlignment(Qt.AlignmentFlag.AlignCenter)

        def make_hint(key: str, desc: str) -> QWidget:
            box = QWidget()
            h_lay = QHBoxLayout(box)
            h_lay.setContentsMargins(0, 0, 0, 0)
            h_lay.setSpacing(4)
            pill = QLabel(key)
            pill.setProperty("class", "shortcut-pill")
            lbl = QLabel(desc)
            lbl.setStyleSheet("color: palette(mid); font-size: 8pt;")
            h_lay.addWidget(pill)
            h_lay.addWidget(lbl)
            return box

        hints_layout.addWidget(make_hint("Ctrl+O", "Add"))
        hints_layout.addWidget(make_hint("Ctrl+F", "Search"))
        hints_layout.addWidget(make_hint("Ctrl+B", "Inspector"))

        card_layout.addSpacing(6)
        card_layout.addLayout(hints_layout)

        root_layout.addWidget(self.card)

    def _update_icon(self, colors: Optional[dict] = None):
        """Set hero icon: prefers custom app logo, falls back to vector film icon."""
        candidates = [
            "app_icon.png",
            os.path.join(getattr(sys, "_MEIPASS", ""), "app_icon.png") if getattr(sys, "_MEIPASS", None) else None,
        ]
        logo_path = next((p for p in candidates if p and os.path.exists(p)), None)
        if logo_path:
            pixmap = QPixmap(logo_path)
            if not pixmap.isNull():
                scaled = pixmap.scaled(
                    64, 64, Qt.AspectRatioMode.KeepAspectRatio, Qt.TransformationMode.SmoothTransformation
                )
                self.icon_label.setPixmap(scaled)
                return

        muted = (colors or {}).get("TEXT_MUTED", "#888888")
        film_icon = get_icon("film", color_override=muted, size=48)
        self.icon_label.setPixmap(film_icon.pixmap(48, 48))

    def update_theme_colors(self, colors: dict):
        self._update_icon(colors)

    def dragEnterEvent(self, event: QDragEnterEvent):

        if event.mimeData().hasUrls():
            self.card.setProperty("dragActive", True)
            self.card.style().unpolish(self.card)
            self.card.style().polish(self.card)
            event.acceptProposedAction()
        else:
            event.ignore()

    def dragLeaveEvent(self, event):
        self.card.setProperty("dragActive", False)
        self.card.style().unpolish(self.card)
        self.card.style().polish(self.card)
        event.accept()

    def dropEvent(self, event: QDropEvent):
        self.card.setProperty("dragActive", False)
        self.card.style().unpolish(self.card)
        self.card.style().polish(self.card)

        import os

        video_extensions = ('.mp4', '.mkv', '.avi', '.mov', '.webm')
        files = []
        if event.mimeData().hasUrls():
            for url in event.mimeData().urls():
                if url.isLocalFile():
                    path = url.toLocalFile()
                    if os.path.isfile(path) and path.lower().endswith(video_extensions):
                        files.append(path)
                    elif os.path.isdir(path):
                        for root, _, filenames in os.walk(path):
                            for fn in filenames:
                                if fn.lower().endswith(video_extensions):
                                    files.append(os.path.join(root, fn))
        if files:
            self.filesDropped.emit(files)
            event.acceptProposedAction()
        else:
            event.ignore()
