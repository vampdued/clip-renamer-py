"""design_system — Modular, accessible, LCD-calibrated PySide6 Design System."""

from __future__ import annotations
from typing import Literal
from PySide6.QtGui import QPalette, QColor
from PySide6.QtWidgets import QApplication

from design_system.tokens import (
    ColorTokens,
    TypographyTokens,
    SpatialTokens,
    get_tokens,
    set_active_theme,
    active_tokens,
)
from design_system.styles import build_stylesheet
from design_system.components.focus import DSFocusMixin
from design_system.icons import get_icon, set_global_icon_color, get_qss_icon_path, refresh_registered_icons
from design_system.brand import get_brand_mark_pixmap, get_brand_lockup_pixmap, resolve_brand_asset_path
from design_system.components import (
    DSButton,
    DSComboBox,
    DSLineEdit,
    DSSearchInput,
    DSCard,
    DSSegmentedTabs,
    DSTableWidget,
    DSMenu,
    DSDialog,
    clamp_dialog_to_screen,
    DSFlowLayout,
    DSMasterDetailView,
    DSActivityStrip,
)
from design_system.font_config import (
    configure_font_engine,
    apply_application_font,
    create_application_font,
    get_ui_font,
    get_monospace_font,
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

        # 3b. Focus-ring geometry/colour for the mixin (design-system-polish
        # item 3): set from the applied theme's tokens on every apply, so
        # the ring tracks the theme for plain surfaces. Per-variant
        # colours live on the widgets themselves (DSButton.set_variant);
        # a theme switch leaves those stale until the variant is re-set —
        # the accepted Stage 1 gap, closed by the callback registry in
        # Slice 2 (item 19).
        DSFocusMixin.ds_ring_width = SpatialTokens.FOCUS_RING_WIDTH
        DSFocusMixin.ds_ring_offset = SpatialTokens.FOCUS_RING_OFFSET
        DSFocusMixin.ds_ring_color = tokens.BORDER_FOCUS

        # 4. Re-tint every live icon bearer so no widget keeps a stale tint
        refresh_registered_icons()


__all__ = [
    "ThemeManager",
    "ColorTokens",
    "TypographyTokens",
    "SpatialTokens",
    "get_tokens",
    "set_active_theme",
    "active_tokens",
    "get_icon",
    "set_global_icon_color",
    "get_qss_icon_path",
    "refresh_registered_icons",
    "get_brand_mark_pixmap",
    "get_brand_lockup_pixmap",
    "resolve_brand_asset_path",
    "DSButton",
    "DSComboBox",
    "DSLineEdit",
    "DSSearchInput",
    "DSCard",
    "DSSegmentedTabs",
    "DSTableWidget",
    "DSMenu",
    "DSDialog",
    "clamp_dialog_to_screen",
    "DSFlowLayout",
    "DSMasterDetailView",
    "DSActivityStrip",
    "configure_font_engine",
    "apply_application_font",
    "create_application_font",
    "get_ui_font",
    "get_monospace_font",
]
