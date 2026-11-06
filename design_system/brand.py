"""design_system.brand — Resolution and rendering of brand logos and marks."""

from __future__ import annotations
import os
import sys
from typing import Literal, Optional
from PySide6.QtCore import QRectF, Qt
from PySide6.QtGui import QGuiApplication, QPainter, QPixmap
from PySide6.QtSvg import QSvgRenderer

from design_system.tokens import get_active_theme


def resolve_brand_asset_path(filename: str) -> Optional[str]:
    """Resolves path to a brand asset, checking PyInstaller bundle and local tree."""
    candidates = [
        os.path.join(getattr(sys, "_MEIPASS", ""), "design_system", "brand", filename)
        if getattr(sys, "_MEIPASS", None)
        else None,
        os.path.join(getattr(sys, "_MEIPASS", ""), "brand", filename) if getattr(sys, "_MEIPASS", None) else None,
        os.path.join(os.path.dirname(__file__), "brand", filename),
    ]
    for c in candidates:
        if c and os.path.exists(c):
            return os.path.abspath(c)
    return None


def get_brand_mark_pixmap(
    theme: Optional[Literal["dark", "light"]] = None,
    size: int = 72,
) -> Optional[QPixmap]:
    """Returns crisp rendered QPixmap of the brand mark clapperboard tag.

    Kit rule (section 10): below 32 px use the compact mark; the full mark
    has a 32 px minimum.
    """
    mode = theme or get_active_theme()
    compact = size < 32
    if compact:
        filename = (
            "clip-renamer-mark-compact-reversed.svg" if mode == "dark" else "clip-renamer-mark-compact-primary.svg"
        )
    else:
        filename = "clip-renamer-mark-reversed.svg" if mode == "dark" else "clip-renamer-mark-primary.svg"
    path = resolve_brand_asset_path(filename)
    if not path:
        return None

    screen = QGuiApplication.primaryScreen()
    dpr = float(screen.devicePixelRatio()) if screen is not None else 1.0

    renderer = QSvgRenderer(path)
    if not renderer.isValid():
        return None

    pixmap = QPixmap(int(size * dpr), int(size * dpr))
    pixmap.fill(Qt.GlobalColor.transparent)
    pixmap.setDevicePixelRatio(dpr)

    painter = QPainter(pixmap)
    renderer.render(painter, QRectF(0, 0, size, size))
    painter.end()

    return pixmap


def get_brand_lockup_pixmap(
    theme: Optional[Literal["dark", "light"]] = None,
    width: int = 240,
    height: int = 75,
) -> Optional[QPixmap]:
    """Returns crisp rendered QPixmap of the horizontal brand lockup (mark + wordmark)."""
    mode = theme or get_active_theme()
    filename = (
        "clip-renamer-lockup-horizontal-reversed.svg"
        if mode == "dark"
        else "clip-renamer-lockup-horizontal-primary.svg"
    )
    path = resolve_brand_asset_path(filename)
    if not path:
        return None

    screen = QGuiApplication.primaryScreen()
    dpr = float(screen.devicePixelRatio()) if screen is not None else 1.0

    renderer = QSvgRenderer(path)
    if not renderer.isValid():
        return None

    pixmap = QPixmap(int(width * dpr), int(height * dpr))
    pixmap.fill(Qt.GlobalColor.transparent)
    pixmap.setDevicePixelRatio(dpr)

    painter = QPainter(pixmap)
    renderer.render(painter, QRectF(0, 0, width, height))
    painter.end()

    return pixmap
