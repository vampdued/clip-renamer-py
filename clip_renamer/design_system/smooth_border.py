"""design_system.smooth_border — Antialiased 0.5px-centered QPainter border/fill rendering.

Qt's stylesheet (QSS) engine draws 1px rounded borders on integer bounds without
subpixel antialiasing, producing stepped corners at 1.0x DPI. Widgets marked with
``smoothBorder="true"`` keep QSS spacing/colors/typography while delegating
background fill and 1px border strokes to ``QPainter(Antialiasing)``.
"""

from __future__ import annotations

from typing import Literal

from PySide6.QtCore import QRectF, Qt
from PySide6.QtGui import QColor, QPainter, QPaintEvent, QPen
from PySide6.QtWidgets import QAbstractButton, QFrame, QLabel, QWidget

from clip_renamer.design_system.tokens import SpatialTokens, active_tokens

_SEARCH_OBJECT_NAMES = frozenset({"PillSearch", "CommandBarSearch", "SearchFilterEdit", "LibrarySearch"})


def paint_smooth_box(
    widget: QWidget,
    fill: str | None,
    border: str | None,
    *,
    radius: float = float(SpatialTokens.RADIUS_MD),
    border_width: float = 1.0,
    dashed: bool = False,
) -> None:
    """Paint a crisp antialiased rounded rectangle aligned to physical pixel centers.

    On fractional Windows DPI scaling (e.g. 125% / dpr=1.25), a 1.0 logical px
    stroke maps to 1.25 physical pixels and blurs across pixel rows. Snapping
    1px strokes to exact physical device pixel centers keeps hairlines and
    rounded corners sharp at 100%, 125%, 150%, and 200% scaling.
    """
    if not fill and not border:
        return
    dpr = max(1.0, float(widget.devicePixelRatioF()))
    phys_pen = (
        float(max(1, round(border_width * dpr)))
        if (dpr >= 1.5 or border_width >= 1.5)
        else float(max(1, round(border_width)))
    )
    pen_w = phys_pen / dpr
    inset = (pen_w * 0.5) if border else 0.0
    phys_w = round(widget.width() * dpr)
    phys_h = round(widget.height() * dpr)
    rect = QRectF(inset, inset, max(0.0, phys_w / dpr - 2.0 * inset), max(0.0, phys_h / dpr - 2.0 * inset))

    painter = QPainter(widget)
    painter.setRenderHint(QPainter.RenderHint.Antialiasing, True)
    painter.setBrush(QColor(fill) if fill else Qt.BrushStyle.NoBrush)
    if border:
        pen = QPen(QColor(border), pen_w)
        pen.setCapStyle(Qt.PenCapStyle.RoundCap)
        pen.setJoinStyle(Qt.PenJoinStyle.RoundJoin)
        if dashed:
            pen.setStyle(Qt.PenStyle.DashLine)
        painter.setPen(pen)
    else:
        painter.setPen(Qt.PenStyle.NoPen)
    painter.drawRoundedRect(rect, radius, radius)
    painter.end()


def resolve_input_colors(widget: QWidget) -> tuple[str | None, str | None]:
    """Return ``(fill, border)`` hex tokens for text/combo inputs matching active theme state."""
    tokens = active_tokens()
    is_search = widget.objectName() in _SEARCH_OBJECT_NAMES
    idle_fill = tokens.BG_CANVAS if is_search else tokens.BG_SURFACE
    if not widget.isEnabled():
        return (tokens.BG_CANVAS, tokens.BORDER_SUBTLE)
    if widget.hasFocus():
        return (tokens.BG_SURFACE, tokens.BORDER_FOCUS)
    if widget.underMouse():
        return (idle_fill, tokens.TEXT_MUTED)
    return (idle_fill, tokens.BORDER_STRONG)


def resolve_button_colors(
    btn: QAbstractButton,
    *,
    variant: str = "default",
    hovered: bool = False,
    pressed: bool = False,
) -> tuple[str | None, str | None]:
    """Return ``(fill, border)`` hex tokens for buttons matching active theme & interaction state."""
    tokens = active_tokens()
    cls = str(btn.property("class") or "")
    if cls == "token-chip":
        return (tokens.BG_HOVER, tokens.TEXT_MUTED if hovered else tokens.BORDER_STRONG)
    if cls == "filter-pill":
        if btn.isChecked():
            return (tokens.BG_ELEVATED, tokens.BORDER_STRONG)
        if hovered:
            return (tokens.BG_HOVER, tokens.TEXT_MUTED)
        return (tokens.BG_SURFACE, tokens.BORDER_STRONG)

    if not btn.isEnabled():
        if variant == "ghost":
            return (None, None)
        if variant == "danger":
            return (None, tokens.BORDER_SUBTLE)
        return (tokens.BG_CANVAS, tokens.BORDER_SUBTLE)

    is_pressed = pressed or btn.isDown()
    if variant == "primary":
        if is_pressed:
            return (tokens.ACCENT_PRESS, tokens.ACCENT_PRESS)
        if hovered:
            return (tokens.ACCENT_PRIMARY_HOVER, tokens.ACCENT_PRIMARY_HOVER)
        if btn.hasFocus():
            return (tokens.ACCENT_PRIMARY, tokens.TEXT_ON_ACCENT)
        return (tokens.ACCENT_PRIMARY, tokens.ACCENT_PRIMARY)

    if variant == "commit":
        if is_pressed:
            return (tokens.ACCENT_PRESS, tokens.ACCENT_PRESS)
        if hovered:
            return (tokens.ACCENT_COMMIT_HOVER, tokens.ACCENT_COMMIT_HOVER)
        if btn.hasFocus():
            return (tokens.ACCENT_COMMIT, tokens.TEXT_ON_COMMIT)
        return (tokens.ACCENT_COMMIT, tokens.ACCENT_COMMIT)

    if variant == "danger":
        if hovered:
            return (tokens.ACCENT_DANGER_HOVER, tokens.ACCENT_DANGER_HOVER)
        if btn.hasFocus():
            return (tokens.BG_SURFACE, tokens.BORDER_FOCUS)
        return (tokens.BG_SURFACE, tokens.BORDER_STRONG)

    if variant == "danger-solid":
        color = tokens.ACCENT_DANGER_HOVER if hovered else tokens.ACCENT_DANGER_FILL
        return (color, color)

    if variant == "ghost":
        if btn.isChecked():
            return (tokens.BG_ELEVATED, tokens.BORDER_FOCUS if btn.hasFocus() else tokens.BORDER_DEFAULT)
        if hovered:
            return (tokens.BG_HOVER, None)
        if btn.hasFocus():
            return (None, tokens.BORDER_FOCUS)
        return (None, None)

    if btn.property("menuOpen") == "true":
        return (tokens.BG_HOVER, tokens.ACCENT_PRIMARY)
    if is_pressed:
        return (tokens.BG_SUBTLE, tokens.BORDER_DEFAULT)
    if btn.isChecked():
        return (tokens.SELECTION_BG, tokens.ACCENT_PRIMARY)
    if hovered:
        return (tokens.BG_HOVER, tokens.TEXT_MUTED)
    if btn.hasFocus():
        return (tokens.BG_SURFACE, tokens.BORDER_FOCUS)
    return (tokens.BG_SURFACE, tokens.BORDER_STRONG)


class DSFrame(QFrame):
    """QFrame with smooth antialiased rounded borders for cards and preview wells."""

    def __init__(
        self,
        *,
        radius: float = float(SpatialTokens.RADIUS_LG),
        border_width: float = 1.0,
        dashed: bool = False,
        fill_role: Literal["canvas", "surface", "elevated"] = "canvas",
        border_role: Literal["default", "strong"] = "default",
        parent: QWidget | None = None,
    ) -> None:
        super().__init__(parent)
        self._radius = radius
        self._border_width = border_width
        self._dashed = dashed
        self._fill_role = fill_role
        self._border_role = border_role
        self.setProperty("smoothBorder", "true")

    def paintEvent(self, event: QPaintEvent) -> None:
        tokens = active_tokens()
        if self.property("dragActive") == "true":
            fill = tokens.SELECTION_BG
            border = tokens.ACCENT_PRIMARY
        else:
            fill = (
                tokens.BG_ELEVATED
                if self._fill_role == "elevated"
                else (tokens.BG_SURFACE if self._fill_role == "surface" else tokens.BG_CANVAS)
            )
            border = tokens.BORDER_STRONG if self._border_role == "strong" else tokens.BORDER_DEFAULT
        paint_smooth_box(
            self,
            fill,
            border,
            radius=self._radius,
            border_width=self._border_width,
            dashed=self._dashed,
        )
        super().paintEvent(event)


class DSPillLabel(QLabel):
    """Status/count pill QLabel with smooth antialiased rounded borders."""

    def __init__(
        self,
        text: str = "",
        *,
        fill_role: Literal["hover", "elevated", "surface"] = "hover",
        parent: QWidget | None = None,
    ) -> None:
        super().__init__(text, parent)
        self._fill_role = fill_role
        self.setProperty("smoothBorder", "true")

    def paintEvent(self, event: QPaintEvent) -> None:
        tokens = active_tokens()
        fill = (
            tokens.BG_ELEVATED
            if self._fill_role == "elevated"
            else (tokens.BG_SURFACE if self._fill_role == "surface" else tokens.BG_HOVER)
        )
        paint_smooth_box(
            self,
            fill,
            tokens.BORDER_DEFAULT,
            radius=float(SpatialTokens.RADIUS_MD),
        )
        super().paintEvent(event)
