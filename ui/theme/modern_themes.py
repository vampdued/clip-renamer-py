"""modern_themes.py
Centralized theme + design tokens + styling system for Clip Renamer.

Provides a polished Modern Media Studio aesthetic (Studio Dark & Studio Light):
 - Single source of truth for colors, spacing, radii, typography.
 - Soft tinted row selections (no blinding electric blue).
 - Rich media badge chips for Resolution (4K, 1080p) and Format (HDR10, DoVi, SDR).
 - Polished segmented tab bar, rounded pill search, and studio inspector styling.
"""
from __future__ import annotations

from dataclasses import dataclass
from typing import Dict, Optional
from PySide6.QtGui import QPalette, QColor
from ui.theme.modern_icons import get_qss_icon_path


@dataclass(frozen=True)
class Theme:
    name: str
    colors: Dict[str, str]


LIGHT_COLORS: Dict[str, str] = {
    "WINDOW_BG": "#f4f6f8",
    "WIDGET_BG": "#ffffff",
    "TEXT_COLOR": "#1f2328",
    "TEXT_MUTED": "#656d76",
    "BORDER_COLOR": "#d0d7de",
    "BORDER_SUBTLE": "#e2e8f0",
    "PRIMARY_ACCENT": "#0284c7",
    "PRIMARY_HOVER": "#0369a1",
    "ICON_COLOR": "#24292f",
    "SUCCESS_BG": "#16a34a",
    "SUCCESS_HOVER": "#15803d",
    "SUCCESS_FG": "#ffffff",
    "TABLE_ALT_ROW": "#f8fafc",
    "TABLE_SEL_BG": "#e0f2fe",
    "TABLE_SEL_FG": "#0369a1",
    "THUMBNAIL_BG": "#e2e8f0",
    "COMMAND_BAR_BG": "#ffffff",
    "PILL_BG": "#f1f5f9",
    "PILL_FG": "#334155",
    "PILL_BORDER": "#cbd5e1",
    "BADGE_4K_BG": "#fef3c7",
    "BADGE_4K_FG": "#92400e",
    "BADGE_4K_BORDER": "#fcd34d",
    "BADGE_1080_BG": "#e0f2fe",
    "BADGE_1080_FG": "#0369a1",
    "BADGE_1080_BORDER": "#7dd3fc",
    "BADGE_720_BG": "#f0fdf4",
    "BADGE_720_FG": "#15803d",
    "BADGE_720_BORDER": "#86efac",
    "BADGE_HDR_BG": "#f3e8ff",
    "BADGE_HDR_FG": "#7e22ce",
    "BADGE_HDR_BORDER": "#d8b4fe",
    "BADGE_SDR_BG": "#f8fafc",
    "BADGE_SDR_FG": "#475569",
    "BADGE_SDR_BORDER": "#cbd5e1",
    "DANGER_BG": "#dc2626",
    "WARNING_BG": "#d97706",
    "INFO_BG": "#0284c7",
}

DARK_COLORS: Dict[str, str] = {
    "WINDOW_BG": "#141618",
    "WIDGET_BG": "#1c1e22",
    "TEXT_COLOR": "#e6edf3",
    "TEXT_MUTED": "#8b949e",
    "BORDER_COLOR": "#30363d",
    "BORDER_SUBTLE": "#25292e",
    "PRIMARY_ACCENT": "#38bdf8",
    "PRIMARY_HOVER": "#7dd3fc",
    "ICON_COLOR": "#d0d5d9",
    "SUCCESS_BG": "#22c55e",
    "SUCCESS_HOVER": "#16a34a",
    "SUCCESS_FG": "#ffffff",
    "TABLE_ALT_ROW": "#181a1d",
    "TABLE_SEL_BG": "#172a3a",
    "TABLE_SEL_FG": "#38bdf8",
    "THUMBNAIL_BG": "#22252a",
    "COMMAND_BAR_BG": "#1c1e22",
    "PILL_BG": "#262a30",
    "PILL_FG": "#cbd5e1",
    "PILL_BORDER": "#334155",
    "BADGE_4K_BG": "#3b2606",
    "BADGE_4K_FG": "#fcd34d",
    "BADGE_4K_BORDER": "#784b0f",
    "BADGE_1080_BG": "#0c2738",
    "BADGE_1080_FG": "#38bdf8",
    "BADGE_1080_BORDER": "#075985",
    "BADGE_720_BG": "#052e16",
    "BADGE_720_FG": "#4ade80",
    "BADGE_720_BORDER": "#166534",
    "BADGE_HDR_BG": "#2b143f",
    "BADGE_HDR_FG": "#c084fc",
    "BADGE_HDR_BORDER": "#581c87",
    "BADGE_SDR_BG": "#21262d",
    "BADGE_SDR_FG": "#94a3b8",
    "BADGE_SDR_BORDER": "#334155",
    "DANGER_BG": "#ef4444",
    "WARNING_BG": "#f59e0b",
    "INFO_BG": "#38bdf8",
}

LIGHT_PALETTE: Dict[str, str] = LIGHT_COLORS
DARK_PALETTE: Dict[str, str] = DARK_COLORS

THEMES: Dict[str, Theme] = {
    "light": Theme("light", LIGHT_COLORS),
    "dark": Theme("dark", DARK_COLORS),
}

DESIGN_TOKENS = {
    "radius": {"sm": 4, "md": 6, "lg": 8, "pill": 14},
    "spacing": {"xs": 3, "sm": 6, "md": 8, "lg": 12, "xl": 16},
    "row_height": 30,
}


class ThemeManager:
    """Manages application-wide palette, tokens, and stylesheets."""

    def __init__(self):
        self.current_theme: str = "light"
        self.current_density: str = "comfortable"

    def get_theme(self, name: str) -> Theme:
        return THEMES.get(name, THEMES["light"])

    def build_palette(self, theme: Theme) -> QPalette:
        p = QPalette()
        c = theme.colors
        p.setColor(QPalette.ColorRole.Window, QColor(c["WINDOW_BG"]))
        p.setColor(QPalette.ColorRole.WindowText, QColor(c["TEXT_COLOR"]))
        p.setColor(QPalette.ColorRole.Base, QColor(c["WIDGET_BG"]))
        p.setColor(QPalette.ColorRole.AlternateBase, QColor(c["TABLE_ALT_ROW"]))
        p.setColor(QPalette.ColorRole.Text, QColor(c["TEXT_COLOR"]))
        p.setColor(QPalette.ColorRole.ToolTipBase, QColor(c["WIDGET_BG"]))
        p.setColor(QPalette.ColorRole.ToolTipText, QColor(c["TEXT_COLOR"]))
        p.setColor(QPalette.ColorRole.Button, QColor(c["WIDGET_BG"]))
        p.setColor(QPalette.ColorRole.ButtonText, QColor(c["TEXT_COLOR"]))
        p.setColor(QPalette.ColorRole.BrightText, QColor(c["SUCCESS_FG"]))
        p.setColor(QPalette.ColorRole.Highlight, QColor(c["TABLE_SEL_BG"]))
        p.setColor(QPalette.ColorRole.HighlightedText, QColor(c["TABLE_SEL_FG"]))
        return p

    def build_qss(self, theme: Theme) -> str:
        c = theme.colors
        r_sm = DESIGN_TOKENS["radius"]["sm"]
        r_md = DESIGN_TOKENS["radius"]["md"]
        r_pill = DESIGN_TOKENS["radius"]["pill"]
        pad_sm = DESIGN_TOKENS["spacing"]["sm"]
        pad_md = DESIGN_TOKENS["spacing"]["md"]
        pad_lg = DESIGN_TOKENS["spacing"]["lg"]
        row_h = DESIGN_TOKENS["row_height"]

        chevron_down_muted = get_qss_icon_path("chevron_down", c["TEXT_MUTED"])
        chevron_down_text = get_qss_icon_path("chevron_down", c["TEXT_COLOR"])
        chevron_down_accent = get_qss_icon_path("chevron_down", c["PRIMARY_ACCENT"])
        chevron_right_muted = get_qss_icon_path("chevron_right", c["TEXT_MUTED"])
        chevron_right_sel = get_qss_icon_path("chevron_right", c["TABLE_SEL_FG"])
        check_accent = get_qss_icon_path("check", c["PRIMARY_ACCENT"])

        return f"""
        /* === Global Reset & Base Typography === */
        QWidget {{
            color: {c['TEXT_COLOR']};
            font-family: 'Segoe UI Variable', 'Segoe UI', -apple-system, BlinkMacSystemFont, 'Inter', sans-serif;
            font-size: 9.5pt;
        }}
        QMainWindow, QDialog {{
            background-color: {c['WINDOW_BG']};
        }}

        /* === Top Command Bar === */
        QFrame#CommandBar {{
            background-color: {c['COMMAND_BAR_BG']};
            border-bottom: 1px solid {c['BORDER_COLOR']};
        }}
        QLineEdit#PillSearch, QLineEdit#CommandBarSearch, QLineEdit#SearchFilterEdit {{
            background-color: {c['WINDOW_BG']};
            color: {c['TEXT_COLOR']};
            border: 1px solid {c['BORDER_COLOR']};
            border-radius: {r_md}px;
            padding: 4px 8px;
            font-size: 9pt;
            min-width: 240px;
            max-width: 420px;
            min-height: 22px;
        }}
        QLineEdit#PillSearch:hover, QLineEdit#CommandBarSearch:hover, QLineEdit#SearchFilterEdit:hover {{
            border-color: {c['PRIMARY_ACCENT']};
        }}
        QLineEdit#PillSearch:focus, QLineEdit#CommandBarSearch:focus, QLineEdit#SearchFilterEdit:focus {{
            border: 2px solid {c['PRIMARY_ACCENT']};
            padding: 3px 7px;
            background-color: {c['WIDGET_BG']};
        }}
        QLabel#SelectionCountPill {{
            background-color: {c['PILL_BG']};
            color: {c['PILL_FG']};
            border: 1px solid {c['BORDER_COLOR']};
            border-radius: 11px;
            padding: 2px 10px;
            font-weight: 600;
            font-size: 8.5pt;
        }}
        QPushButton#InspectorToggleBtn {{
            border: 1px solid {c['BORDER_COLOR']};
            border-radius: {r_sm}px;
            padding: 4px 10px;
            font-weight: 600;
        }}
        QPushButton#InspectorToggleBtn:checked, QPushButton[variant="default"]:checked {{
            background-color: {c['TABLE_SEL_BG']};
            color: {c['TABLE_SEL_FG']};
            border: 1px solid {c['PRIMARY_ACCENT']};
        }}

        /* === Inputs & Controls === */
        QLineEdit, QTextEdit, QPlainTextEdit, QComboBox, QProgressBar {{
            background-color: {c['WIDGET_BG']};
            border: 1px solid {c['BORDER_COLOR']};
            border-radius: {r_sm}px;
            padding: {pad_sm}px {pad_md}px;
        }}
        QLineEdit:focus, QTextEdit:focus, QPlainTextEdit:focus, QComboBox:focus {{
            border: 1px solid {c['PRIMARY_ACCENT']};
        }}
        QPushButton {{
            background-color: {c['WIDGET_BG']};
            border: 1px solid {c['BORDER_COLOR']};
            border-radius: {r_sm}px;
            padding: {pad_sm}px {pad_lg}px;
            font-weight: 500;
        }}
        QPushButton:hover {{
            background-color: {c['WINDOW_BG']};
            border-color: {c['PRIMARY_ACCENT']};
        }}
        QPushButton:pressed {{
            background-color: {c['BORDER_SUBTLE']};
        }}
        QPushButton:disabled {{
            color: {c['TEXT_MUTED']};
            border-color: {c['BORDER_SUBTLE']};
            background-color: {c['WINDOW_BG']};
        }}
        QPushButton::menu-indicator {{
            image: url("{chevron_down_muted}");
            subcontrol-origin: padding;
            subcontrol-position: center right;
            right: 8px;
            width: 10px;
            height: 10px;
        }}
        QPushButton::menu-indicator:hover {{
            image: url("{chevron_down_text}");
        }}
        QComboBox::drop-down {{
            subcontrol-origin: padding;
            subcontrol-position: center right;
            width: 20px;
            border: none;
        }}
        QComboBox::down-arrow {{
            image: url("{chevron_down_muted}");
            width: 10px;
            height: 10px;
        }}
        QComboBox::down-arrow:hover {{
            image: url("{chevron_down_accent}");
        }}

        /* === Action Buttons & DSButton Variants === */
        QPushButton[variant="primary"], QPushButton.accent-action, QPushButton[class~="accent-action"] {{
            background-color: {c['PRIMARY_ACCENT']};
            color: #ffffff;
            border: 1px solid {c['PRIMARY_ACCENT']};
            font-weight: 600;
        }}
        QPushButton[variant="primary"]:hover, QPushButton.accent-action:hover, QPushButton[class~="accent-action"]:hover {{
            background-color: {c['PRIMARY_HOVER']};
            border-color: {c['PRIMARY_HOVER']};
        }}
        QPushButton[variant="primary"]:pressed {{
            background-color: {c['PRIMARY_ACCENT']};
        }}

        QPushButton[variant="commit"], QPushButton.primary-action, QPushButton[class~="primary-action"] {{
            background-color: {c['SUCCESS_BG']};
            color: {c['SUCCESS_FG']};
            border: 1px solid {c['SUCCESS_BG']};
            font-weight: bold;
        }}
        QPushButton[variant="commit"]:hover, QPushButton.primary-action:hover, QPushButton[class~="primary-action"]:hover {{
            background-color: {c['SUCCESS_HOVER']};
            border-color: {c['SUCCESS_HOVER']};
        }}

        QPushButton[variant="danger"], QPushButton.danger-action, QPushButton[class~="danger-action"] {{
            color: {c['DANGER_BG']};
            background-color: {c['WIDGET_BG']};
            border: 1px solid {c['BORDER_COLOR']};
            font-weight: 500;
        }}
        QPushButton[variant="danger"]:hover, QPushButton.danger-action:hover, QPushButton[class~="danger-action"]:hover {{
            background-color: {c['DANGER_BG']};
            color: #ffffff;
            border-color: {c['DANGER_BG']};
        }}
        QPushButton[variant="danger"]:disabled, QPushButton.danger-action:disabled, QPushButton[class~="danger-action"]:disabled {{
            color: {c['TEXT_MUTED']};
            background-color: transparent;
            border-color: {c['BORDER_SUBTLE']};
        }}

        QPushButton[variant="ghost"] {{
            background-color: transparent;
            border: 1px solid transparent;
            color: {c['TEXT_MUTED']};
        }}
        QPushButton[variant="ghost"]:hover {{
            background-color: {c['WIDGET_BG']};
            border-color: {c['BORDER_COLOR']};
            color: {c['TEXT_COLOR']};
        }}

        /* DSButton Sizes */
        QPushButton[buttonSize="sm"] {{
            padding: 3px 10px;
            font-size: 8.5pt;
            min-height: 24px;
        }}
        QPushButton[buttonSize="md"] {{
            padding: {pad_sm}px {pad_lg}px;
            font-size: 9.5pt;
            min-height: 28px;
        }}
        QPushButton[buttonSize="lg"] {{
            padding: 8px 18px;
            font-size: 10.5pt;
            min-height: 34px;
        }}

        /* === Empty Drop Zone === */
        QFrame#DropZoneCard {{
            background-color: {c['WINDOW_BG']};
            border: 2px dashed {c['BORDER_COLOR']};
            border-radius: 12px;
            padding: 28px 36px;
            min-width: 380px;
            max-width: 480px;
        }}
        QFrame#DropZoneCard[dragActive="true"] {{
            border: 2px dashed {c['PRIMARY_ACCENT']};
            background-color: {c['TABLE_SEL_BG']};
        }}
        QLabel#DropZoneTitle {{
            font-size: 13pt;
            font-weight: 700;
            color: {c['TEXT_COLOR']};
        }}
        QLabel#DropZoneSub {{
            font-size: 8.5pt;
            color: {c['TEXT_MUTED']};
        }}
        QFrame.shortcut-pill {{
            background-color: {c['PILL_BG']};
            color: {c['PILL_FG']};
            border: 1px solid {c['BORDER_COLOR']};
            border-radius: 4px;
            padding: 2px 7px;
            font-size: 8pt;
            font-weight: 600;
        }}

        /* === File Table Grid === */
        QTableWidget {{
            background-color: {c['WIDGET_BG']};
            alternate-background-color: {c['TABLE_ALT_ROW']};
            border: 1px solid {c['BORDER_COLOR']};
            gridline-color: transparent;
            outline: none;
        }}
        QTableWidget::item {{
            padding: 2px 6px;
            height: {row_h}px;
            border-bottom: 1px solid {c['BORDER_SUBTLE']};
        }}
        QTableWidget::item:selected {{
            background-color: {c['TABLE_SEL_BG']};
            color: {c['TABLE_SEL_FG']};
        }}
        QHeaderView::section {{
            background-color: {c['WINDOW_BG']};
            color: {c['TEXT_MUTED']};
            border: none;
            border-bottom: 1px solid {c['BORDER_COLOR']};
            border-right: 1px solid {c['BORDER_SUBTLE']};
            padding: 6px 8px;
            font-weight: 600;
            font-size: 8.5pt;
        }}
        QHeaderView::section:hover {{
            background-color: {c['WIDGET_BG']};
            color: {c['TEXT_COLOR']};
        }}

        /* === Media Badges === */
        QLabel.badge-pill {{
            border-radius: 4px;
            padding: 2px 7px;
            font-weight: 700;
            font-size: 8pt;
        }}
        QLabel.badge-4k {{
            background-color: {c['BADGE_4K_BG']};
            color: {c['BADGE_4K_FG']};
        }}
        QLabel.badge-1080p {{
            background-color: {c['BADGE_1080_BG']};
            color: {c['BADGE_1080_FG']};
        }}
        QLabel.badge-720p {{
            background-color: {c['PILL_BG']};
            color: {c['PILL_FG']};
        }}
        QLabel.badge-hdr {{
            background-color: {c['BADGE_HDR_BG']};
            color: {c['BADGE_HDR_FG']};
        }}
        QLabel.badge-sdr {{
            background-color: {c['BADGE_SDR_BG']};
            color: {c['BADGE_SDR_FG']};
        }}

        /* === Menus & Popups === */
        QMenu {{
            background-color: {c['WIDGET_BG']};
            border: 1px solid {c['BORDER_COLOR']};
            border-radius: {r_sm}px;
            padding: 4px;
        }}
        QMenu::item {{
            padding: 5px 24px 5px 24px;
            border-radius: {r_sm - 1}px;
        }}
        QMenu::item:selected {{
            background-color: {c['TABLE_SEL_BG']};
            color: {c['TABLE_SEL_FG']};
        }}
        QMenu::separator {{
            height: 1px;
            background-color: {c['BORDER_COLOR']};
            margin: 4px 6px;
        }}
        QMenu::right-arrow {{
            image: url("{chevron_right_muted}");
            width: 9px;
            height: 9px;
            margin-right: 8px;
        }}
        QMenu::right-arrow:selected {{
            image: url("{chevron_right_sel}");
        }}
        QMenu::indicator {{
            width: 14px;
            height: 14px;
            margin-left: 5px;
        }}
        QMenu::indicator:checked {{
            image: url("{check_accent}");
            width: 14px;
            height: 14px;
        }}

        /* === Splitter === */
        QSplitter::handle {{
            background-color: {c['WINDOW_BG']};
        }}
        QSplitter::handle:hover {{
            background-color: {c['PRIMARY_ACCENT']};
        }}

        /* === Inspector Sidebar === */
        QFrame#SidebarWidget {{
            background-color: {c['WIDGET_BG']};
            border-left: 1px solid {c['BORDER_COLOR']};
        }}
        QFrame#InspectorHeader {{
            border-bottom: 1px solid {c['BORDER_COLOR']};
            padding: 4px 8px;
        }}
        QLabel#InspectorTitle {{
            font-weight: 700;
            font-size: 8.5pt;
            letter-spacing: 0.5px;
            color: {c['TEXT_MUTED']};
        }}
        QPushButton#InspectorCloseBtn {{
            background: transparent;
            border: 1px solid transparent;
            border-radius: 4px;
            padding: 2px;
        }}
        QPushButton#InspectorCloseBtn:hover {{
            background-color: {c['BORDER_SUBTLE']};
            border-color: {c['BORDER_COLOR']};
        }}
        QPushButton#CopyPreviewBtn {{
            background: transparent;
            border: 1px solid {c['BORDER_COLOR']};
            border-radius: 4px;
            color: {c['TEXT_MUTED']};
            font-size: 8pt;
            font-weight: 600;
            padding: 2px 8px;
        }}
        QPushButton#CopyPreviewBtn:hover {{
            background-color: {c['BORDER_SUBTLE']};
            color: {c['PRIMARY_ACCENT']};
            border-color: {c['PRIMARY_ACCENT']};
        }}
        QFrame#ThumbnailBox {{
            background-color: {c['THUMBNAIL_BG']};
            border: 1px solid {c['BORDER_COLOR']};
            border-radius: {r_md}px;
        }}
        QLabel#ThumbnailLabel {{
            background: transparent;
            color: {c['TEXT_MUTED']};
        }}
        QFrame.meta-pill {{
            background-color: {c['PILL_BG']};
            color: {c['PILL_FG']};
            border: 1px solid {c['BORDER_COLOR']};
            border-radius: 4px;
            padding: 2px 8px;
            font-size: 8pt;
            font-weight: 600;
        }}

        /* === Segmented Tabs === */
        QTabWidget#SidebarTabs::pane {{
            border: 1px solid {c['BORDER_COLOR']};
            border-radius: {r_md}px;
            background-color: {c['WIDGET_BG']};
        }}
        QTabBar::tab {{
            background-color: {c['WINDOW_BG']};
            color: {c['TEXT_MUTED']};
            border: 1px solid {c['BORDER_COLOR']};
            border-radius: {r_sm}px;
            padding: 5px 14px;
            margin: 2px;
            font-weight: 600;
            font-size: 8.5pt;
        }}
        QTabBar::tab:selected {{
            background-color: {c['PRIMARY_ACCENT']};
            color: {c['SUCCESS_FG']};
            border-color: {c['PRIMARY_ACCENT']};
        }}
        QTabBar::tab:hover:!selected {{
            background-color: {c['BORDER_SUBTLE']};
            color: {c['TEXT_COLOR']};
        }}

        /* === Output Preview Card === */
        QFrame#PreviewCard {{
            background-color: {c['WINDOW_BG']};
            border: 1px solid {c['BORDER_COLOR']};
            border-radius: {r_sm}px;
            padding: 6px 10px;
        }}
        QLabel#PreviewText {{
            font-family: 'Consolas', 'Courier New', monospace;
            font-size: 9pt;
            color: {c['PRIMARY_ACCENT']};
            font-weight: 600;
        }}

        /* === Unified Status Bar === */
        QStatusBar {{
            background-color: {c['COMMAND_BAR_BG']};
            border-top: 1px solid {c['BORDER_COLOR']};
            color: {c['TEXT_MUTED']};
            font-size: 8.5pt;
        }}
        QStatusBar QLabel {{
            color: {c['TEXT_MUTED']};
            padding: 0 4px;
        }}
        """

    def apply(self, app, theme_name: str, density: str = "comfortable") -> str:
        theme = self.get_theme(theme_name)
        self.current_theme = theme.name
        self.current_density = "comfortable"
        palette = self.build_palette(theme)
        app.setPalette(palette)
        qss = self.build_qss(theme)
        app.setStyleSheet(qss)
        return qss

    def icon_color(self, theme_name: str | None = None) -> str:
        t = self.get_theme(theme_name or self.current_theme)
        return t.colors["ICON_COLOR"]

    def colors(self, theme_name: str | None = None) -> Dict[str, str]:
        return self.get_theme(theme_name or self.current_theme).colors


def get_qss(theme_name: str = "light") -> str:
    """Return compiled QSS stylesheet string for the given theme name."""
    mgr = ThemeManager()
    return mgr.build_qss(mgr.get_theme(theme_name))
