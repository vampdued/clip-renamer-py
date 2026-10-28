"""design_system.font_config — Font Engine and Complex Script Fallback Configuration.

Configures Qt's font database and HarfBuzz text shaping:
1. Registers native Indic font substitution ('Nirmala UI', 'Segoe UI') for
   'Segoe UI Variable', which Windows 11 ships without complex Indic OpenType tables.
2. Filters benign Qt internal font database warnings ('qt.text.font.db.warning=false')
   which spam stderr when inspecting Latin fonts for South Asian scripts.
"""

from __future__ import annotations

import logging
from PySide6.QtCore import QLoggingCategory
from PySide6.QtGui import QFont

logger = logging.getLogger(__name__)

_font_engine_configured: bool = False


def configure_font_engine() -> None:
    """Configures font substitutions and silences benign font db diagnostics.

    Idempotent: safe to invoke repeatedly across app launch, theme switches, and test fixtures.
    """
    global _font_engine_configured
    if _font_engine_configured:
        return

    try:
        # 1. Suppress Qt's internal font database diagnostics about missing OpenType script tables.
        # Qt emits these before successfully executing font fallback (e.g. to Nirmala UI).
        QLoggingCategory.setFilterRules("qt.text.font.db.warning=false")

        # 2. Wire explicit font substitutions for "Segoe UI Variable".
        # On Windows 10/11, "Nirmala UI" provides OpenType shaping tables for all 10 major
        # Indian scripts (Tamil, Telugu, Malayalam, Devanagari, Kannada, etc.).
        QFont.insertSubstitutions("Segoe UI Variable", ["Segoe UI", "Nirmala UI"])

        _font_engine_configured = True
    except Exception as exc:
        logger.debug("Failed to configure font engine: %s", exc)
