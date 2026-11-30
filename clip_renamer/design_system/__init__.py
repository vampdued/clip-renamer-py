"""design_system — Modular, accessible, LCD-calibrated PySide6 Design System."""

from __future__ import annotations

from typing import Literal

from PySide6.QtGui import QColor, QPalette
from PySide6.QtWidgets import QApplication

from clip_renamer.design_system.brand import get_brand_lockup_pixmap, get_brand_mark_pixmap, resolve_brand_asset_path
from clip_renamer.design_system.components import (
    DSButton,
    DSCard,
    DSComboBox,
    DSDialog,
    DSFlowLayout,
    DSFrame,
    DSLineEdit,
    DSMasterDetailView,
    DSMenu,
    DSPillLabel,
    DSSearchInput,
    DSSegmentedTabs,
    DSTableWidget,
    DSToolButton,
    clamp_dialog_to_screen,
)
from clip_renamer.design_system.font_config import (
    apply_application_font,
    configure_font_engine,
    create_application_font,
    get_monospace_font,
    get_ui_font,
)
from clip_renamer.design_system.icons import (
    badge_icon,
    get_icon,
    get_qss_icon_path,
    refresh_registered_icons,
    set_global_icon_color,
)
from clip_renamer.design_system.styles import build_stylesheet
from clip_renamer.design_system.tokens import (
    ColorTokens,
    SpatialTokens,
    TypographyTokens,
    active_tokens,
    get_tokens,
    set_active_theme,
)


class ThemeManager:
    """Manages theme application, palette synchronization, and dynamic QSS compilation."""

    def __init__(self):
        self.current_theme: Literal["dark", "light"] = "light"

    def apply(self, app: QApplication, theme_name: Literal["dark", "light"] = "light"):
        configure_font_engine()
        apply_application_font(app)
        self.current_theme = theme_name
        tokens = get_tokens(theme_name)
        set_active_theme(theme_name)

        # 1. Update native QPalette for fallback and native controls
        palette = QPalette()
        palette.setColor(QPalette.ColorRole.Window, QColor(tokens.BG_CANVAS))
        palette.setColor(QPalette.ColorRole.WindowText, QColor(tokens.TEXT_PRIMARY))
        palette.setColor(QPalette.ColorRole.Base, QColor(tokens.BG_SURFACE))
        palette.setColor(QPalette.ColorRole.AlternateBase, QColor(tokens.BG_SUBTLE))
        palette.setColor(QPalette.ColorRole.ToolTipBase, QColor(tokens.BG_ELEVATED))
        palette.setColor(QPalette.ColorRole.ToolTipText, QColor(tokens.TEXT_PRIMARY))
        palette.setColor(QPalette.ColorRole.Text, QColor(tokens.TEXT_PRIMARY))
        palette.setColor(QPalette.ColorRole.PlaceholderText, QColor(tokens.TEXT_MUTED))
        palette.setColor(QPalette.ColorRole.Button, QColor(tokens.BG_SURFACE))
        palette.setColor(QPalette.ColorRole.ButtonText, QColor(tokens.TEXT_PRIMARY))
        palette.setColor(QPalette.ColorRole.Link, QColor(tokens.ACCENT_PRIMARY))
        palette.setColor(QPalette.ColorRole.Highlight, QColor(tokens.SELECTION_BG))
        palette.setColor(QPalette.ColorRole.HighlightedText, QColor(tokens.SELECTION_FG))
        palette.setColor(QPalette.ColorRole.Mid, QColor(tokens.TEXT_MUTED))
        palette.setColor(QPalette.ColorRole.Midlight, QColor(tokens.BORDER_DEFAULT))

        app.setPalette(palette)

        # 2. Update global SVG icon color
        set_global_icon_color(tokens.ICON_COLOR)

        # 3. Apply compiled QSS stylesheet
        stylesheet = build_stylesheet(tokens)
        app.setStyleSheet(stylesheet)

        # 4. Re-tint every live icon bearer so no widget keeps a stale tint
        refresh_registered_icons()


__all__ = [
    "ColorTokens",
    "DSButton",
    "DSCard",
    "DSComboBox",
    "DSDialog",
    "DSFlowLayout",
    "DSFrame",
    "DSLineEdit",
    "DSMasterDetailView",
    "DSMenu",
    "DSPillLabel",
    "DSSearchInput",
    "DSSegmentedTabs",
    "DSTableWidget",
    "DSToolButton",
    "SpatialTokens",
    "ThemeManager",
    "TypographyTokens",
    "active_tokens",
    "apply_application_font",
    "badge_icon",
    "clamp_dialog_to_screen",
    "configure_font_engine",
    "create_application_font",
    "get_brand_lockup_pixmap",
    "get_brand_mark_pixmap",
    "get_icon",
    "get_monospace_font",
    "get_qss_icon_path",
    "get_tokens",
    "get_ui_font",
    "refresh_registered_icons",
    "resolve_brand_asset_path",
    "set_active_theme",
    "set_global_icon_color",
]
