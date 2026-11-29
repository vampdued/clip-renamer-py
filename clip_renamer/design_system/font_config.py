"""design_system.font_config — Font Engine and Complex Script Fallback Configuration.

Configures Qt's font database and HarfBuzz text shaping:
1. Loads bundled Inter typeface (Inter-Variable.ttf) into QFontDatabase when QGuiApplication is active.
2. Registers native Indic font substitutions ('Segoe UI', 'Nirmala UI') for
   both 'Inter' and 'Segoe UI Variable' so complex South Asian scripts shape correctly.
3. Filters benign Qt internal font database warnings ('qt.text.font.db.warning=false')
   which spam stderr when inspecting Latin fonts for South Asian scripts.
"""

from __future__ import annotations

import logging
import os
import sys

from PySide6.QtCore import QLoggingCategory
from PySide6.QtGui import QFont, QFontDatabase, QGuiApplication

logger = logging.getLogger(__name__)

_font_engine_configured: bool = False
_font_registered: bool = False


def _resolve_bundled_font_path(filename: str = "Inter-Variable.ttf") -> str | None:
    """Find bundled font file in PyInstaller _MEIPASS or local design_system/fonts/."""
    candidates = [
        os.path.join(getattr(sys, "_MEIPASS", ""), "design_system", "fonts", filename)
        if getattr(sys, "_MEIPASS", None)
        else None,
        os.path.join(getattr(sys, "_MEIPASS", ""), "fonts", filename) if getattr(sys, "_MEIPASS", None) else None,
        os.path.join(os.path.dirname(__file__), "fonts", filename),
    ]
    for c in candidates:
        if c and os.path.exists(c):
            return os.path.abspath(c)
    return None


def create_application_font(pixel_size: int = 13) -> QFont:
    """Creates a hint-aligned, high-DPI smoothed QFont for the application."""
    font = QFont("Inter")
    font.setFamilies(["Inter", "Segoe UI Variable", "Segoe UI", "Nirmala UI", "sans-serif"])
    font.setPixelSize(pixel_size)
    font.setStyleStrategy(QFont.StyleStrategy.PreferQuality | QFont.StyleStrategy.PreferAntialias)
    font.setHintingPreference(QFont.HintingPreference.PreferVerticalHinting)
    return font


def apply_application_font(app: QGuiApplication | None = None) -> QFont:
    """Configures and applies the crisp, hint-aligned application font to QGuiApplication."""
    if app is None:
        inst = QGuiApplication.instance()
        if isinstance(inst, QGuiApplication):
            app = inst
    font = create_application_font(pixel_size=13)
    if app is not None and hasattr(app, "setFont"):
        app.setFont(font)
    return font


def get_ui_font(pixel_size: int = 13, bold: bool = False) -> QFont:
    """Returns a hint-aligned Inter/Segoe UI font configured with integer pixel size."""
    font = create_application_font(pixel_size=pixel_size)
    if bold:
        font.setWeight(QFont.Weight.Bold)
    return font


def get_monospace_font(pixel_size: int = 13, bold: bool = False) -> QFont:
    """Returns a hint-aligned monospaced font configured with integer pixel size."""
    font = QFont("Consolas")
    font.setFamilies(["JetBrains Mono", "Cascadia Code", "Consolas", "Courier New", "monospace"])
    font.setPixelSize(pixel_size)
    font.setStyleStrategy(QFont.StyleStrategy.PreferQuality | QFont.StyleStrategy.PreferAntialias)
    font.setHintingPreference(QFont.HintingPreference.PreferVerticalHinting)
    if bold:
        font.setWeight(QFont.Weight.Bold)
    return font


def configure_font_engine() -> None:
    """Configures font substitutions, loads bundled fonts, and silences benign font db diagnostics.

    Idempotent: safe to invoke repeatedly across app launch, theme switches, and test fixtures.
    """
    global _font_engine_configured, _font_registered
    if _font_engine_configured and _font_registered:
        apply_application_font()
        return

    try:
        # 1. Suppress Qt's internal font database diagnostics about missing OpenType script tables.
        # Qt emits these before successfully executing font fallback (e.g. to Nirmala UI).
        QLoggingCategory.setFilterRules("qt.text.font.db.warning=false")

        # 2. Wire explicit font substitutions for "Inter" and "Segoe UI Variable".
        # On Windows 10/11, "Nirmala UI" provides OpenType shaping tables for all 10 major
        # Indian scripts (Tamil, Telugu, Malayalam, Devanagari, Kannada, etc.).
        QFont.insertSubstitutions("Inter", ["Segoe UI Variable", "Segoe UI", "Nirmala UI"])
        QFont.insertSubstitutions("Segoe UI Variable", ["Segoe UI", "Nirmala UI"])

        # 3. Register bundled Inter font into application font database
        # QFontDatabase requires an active QGuiApplication / QApplication instance.
        if QGuiApplication.instance() is not None and not _font_registered:
            font_path = _resolve_bundled_font_path("Inter-Variable.ttf")
            if font_path:
                font_id = QFontDatabase.addApplicationFont(font_path)
                if font_id == -1:
                    logger.warning("Failed to register bundled font: %s", font_path)
                else:
                    logger.debug("Registered bundled font ID %d: %s", font_id, font_path)
                    _font_registered = True

        if _font_registered:
            _font_engine_configured = True

        # 4. Set application default font with clean vertical hinting and quality antialiasing
        if QGuiApplication.instance() is not None:
            apply_application_font()
    except Exception as exc:
        logger.debug("Failed to configure font engine: %s", exc)
