"""design_system.styles — Dynamic QSS Stylesheet Engine for PySide6.

Translates ColorTokens, TypographyTokens, and SpatialTokens into a complete,
accessible, and high-performance Qt stylesheet.
"""
from __future__ import annotations
from design_system.tokens import ColorTokens, TypographyTokens, SpatialTokens, get_tokens


def build_stylesheet(c: ColorTokens, typography: TypographyTokens = TypographyTokens(),
                     spatial: SpatialTokens = SpatialTokens()) -> str:
    """Generates the full CSS/QSS stylesheet string from the given tokens."""
    return f"""
        /* === Global Window & Font Defaults === */
        QWidget {{
            font-family: {typography.FONT_FAMILY_SANS};
            font-size: {typography.SIZE_BODY}pt;
            color: {c.TEXT_PRIMARY};
            background-color: transparent;
            selection-background-color: {c.SELECTION_BG};
            selection-color: {c.SELECTION_FG};
            outline: none;
        }}
        QMainWindow, QDialog {{
            background-color: {c.BG_CANVAS};
        }}
        QWidget#CentralWidget, QWidget#ShowcaseRoot {{
            background-color: {c.BG_CANVAS};
        }}

        /* === Buttons (DSButton & Standard QPushButton) === */
        QPushButton {{
            background-color: {c.BG_SURFACE};
            color: {c.TEXT_PRIMARY};
            border: 1px solid {c.BORDER_DEFAULT};
            border-radius: {spatial.RADIUS_MD}px;
            padding: 5px 14px;
            font-size: {typography.SIZE_BODY}pt;
            font-weight: {typography.WEIGHT_MEDIUM};
            min-height: {spatial.HEIGHT_MD - 12}px;
        }}
        QPushButton:hover {{
            background-color: {c.BG_HOVER};
            border-color: {c.BORDER_STRONG};
        }}
        QPushButton:pressed {{
            background-color: {c.BG_SUBTLE};
            border-color: {c.BORDER_DEFAULT};
        }}
        QPushButton:focus {{
            border: 2px solid {c.BORDER_FOCUS};
            padding: 4px 13px;
        }}
        QPushButton:disabled {{
            background-color: {c.BG_CANVAS};
            color: {c.TEXT_DISABLED};
            border-color: {c.BORDER_SUBTLE};
        }}

        /* Button Variants */
        QPushButton[variant="primary"], QPushButton.primary-action {{
            background-color: {c.ACCENT_PRIMARY};
            color: #ffffff;
            border: 1px solid {c.ACCENT_PRIMARY};
            font-weight: {typography.WEIGHT_SEMIBOLD};
        }}
        QPushButton[variant="primary"]:hover, QPushButton.primary-action:hover {{
            background-color: {c.ACCENT_PRIMARY_HOVER};
            border-color: {c.ACCENT_PRIMARY_HOVER};
        }}

        QPushButton[variant="commit"], QPushButton.commit-action {{
            background-color: {c.ACCENT_COMMIT};
            color: #ffffff;
            border: 1px solid {c.ACCENT_COMMIT};
            font-weight: {typography.WEIGHT_BOLD};
        }}
        QPushButton[variant="commit"]:hover, QPushButton.commit-action:hover {{
            background-color: {c.ACCENT_COMMIT_HOVER};
            border-color: {c.ACCENT_COMMIT_HOVER};
        }}

        QPushButton[variant="danger"], QPushButton.danger-action {{
            background-color: {c.BG_SURFACE};
            color: {c.ACCENT_DANGER};
            border: 1px solid {c.BORDER_DEFAULT};
            font-weight: {typography.WEIGHT_SEMIBOLD};
        }}
        QPushButton[variant="danger"]:hover, QPushButton.danger-action:hover {{
            background-color: {c.ACCENT_DANGER};
            color: #ffffff;
            border-color: {c.ACCENT_DANGER};
        }}

        QPushButton[variant="ghost"], QPushButton.ghost-action {{
            background-color: transparent;
            border: 1px solid transparent;
            color: {c.TEXT_SECONDARY};
        }}
        QPushButton[variant="ghost"]:hover, QPushButton.ghost-action:hover {{
            background-color: {c.BG_HOVER};
            color: {c.TEXT_PRIMARY};
        }}

        /* Button Sizes */
        QPushButton[buttonSize="sm"] {{
            padding: 2px 10px;
            font-size: {typography.SIZE_CAPTION}pt;
            min-height: {spatial.HEIGHT_SM - 8}px;
        }}
        QPushButton[buttonSize="lg"] {{
            padding: 8px 18px;
            font-size: {typography.SIZE_BODY + 1}pt;
            min-height: {spatial.HEIGHT_LG - 12}px;
        }}


        /* === Text Inputs (DSLineEdit & QLineEdit) === */
        QLineEdit, QTextEdit, QPlainTextEdit {{
            background-color: {c.BG_SURFACE};
            color: {c.TEXT_PRIMARY};
            border: 1px solid {c.BORDER_DEFAULT};
            border-radius: {spatial.RADIUS_MD}px;
            padding: 6px 10px;
            font-size: {typography.SIZE_BODY}pt;
        }}
        QLineEdit:hover, QTextEdit:hover, QPlainTextEdit:hover {{
            border-color: {c.BORDER_STRONG};
        }}
        QLineEdit:focus, QTextEdit:focus, QPlainTextEdit:focus {{
            border: 2px solid {c.BORDER_FOCUS};
            padding: 5px 9px;
            background-color: {c.BG_SURFACE};
        }}
        QLineEdit:disabled, QTextEdit:disabled, QPlainTextEdit:disabled {{
            background-color: {c.BG_CANVAS};
            color: {c.TEXT_DISABLED};
            border-color: {c.BORDER_SUBTLE};
        }}
        QLineEdit#PillSearch, QLineEdit#CommandBarSearch {{
            background-color: {c.BG_SURFACE};
            border: 1px solid {c.BORDER_DEFAULT};
            border-radius: {spatial.RADIUS_MD}px;
            padding: 5px 8px;
            font-size: {typography.SIZE_BODY}pt;
            min-width: 240px;
            max-width: 420px;
        }}
        QLineEdit#PillSearch:hover, QLineEdit#CommandBarSearch:hover {{
            border-color: {c.BORDER_STRONG};
        }}
        QLineEdit#PillSearch:focus, QLineEdit#CommandBarSearch:focus {{
            border: 2px solid {c.BORDER_FOCUS};
            padding: 4px 7px;
            background-color: {c.BG_SURFACE};
        }}

        /* === Tables (DSTableWidget & QTableWidget) === */
        QTableWidget, QTableView {{
            background-color: {c.BG_SURFACE};
            alternate-background-color: {c.BG_SUBTLE};
            color: {c.TEXT_PRIMARY};
            gridline-color: {c.BORDER_SUBTLE};
            border: 1px solid {c.BORDER_DEFAULT};
            border-radius: {spatial.RADIUS_MD}px;
            selection-background-color: {c.SELECTION_BG};
            selection-color: {c.SELECTION_FG};
            show-decoration-selected: 1;
        }}
        QTableWidget::item {{
            padding: 6px 8px;
            border-bottom: 1px solid {c.BORDER_SUBTLE};
        }}
        QTableWidget::item:hover {{
            background-color: {c.BG_HOVER};
        }}
        QTableWidget::item:selected {{
            background-color: {c.SELECTION_BG};
            color: {c.SELECTION_FG};
        }}

        /* Header Rows */
        QHeaderView::section {{
            background-color: {c.BG_CANVAS};
            color: {c.TEXT_SECONDARY};
            font-weight: {typography.WEIGHT_SEMIBOLD};
            font-size: {typography.SIZE_CAPTION}pt;
            text-transform: uppercase;
            letter-spacing: 0.5px;
            padding: 6px 8px;
            border: none;
            border-bottom: 1px solid {c.BORDER_DEFAULT};
            border-right: 1px solid {c.BORDER_SUBTLE};
        }}

        /* === Cards & Elevated Containers (DSCard & QFrame#Card) === */
        QFrame#DSCard, QFrame#PreviewCard {{
            background-color: {c.BG_SURFACE};
            border: 1px solid {c.BORDER_DEFAULT};
            border-radius: {spatial.RADIUS_LG}px;
        }}
        QFrame#DSCardElevated {{
            background-color: {c.BG_ELEVATED};
            border: 1px solid {c.BORDER_STRONG};
            border-radius: {spatial.RADIUS_LG}px;
        }}

        /* === Segmented Tabs (DSSegmentedTabs) === */
        QFrame#DSSegmentContainer {{
            background-color: {c.BG_CANVAS};
            border: 1px solid {c.BORDER_DEFAULT};
            border-radius: {spatial.RADIUS_MD + 2}px;
            padding: 2px;
        }}
        QPushButton#DSSegmentTab {{
            background-color: transparent;
            color: {c.TEXT_SECONDARY};
            border: none;
            border-radius: {spatial.RADIUS_MD}px;
            padding: 5px 12px;
            font-size: {typography.SIZE_CAPTION}pt;
            font-weight: {typography.WEIGHT_MEDIUM};
            min-height: 22px;
        }}
        QPushButton#DSSegmentTab:hover {{
            color: {c.TEXT_PRIMARY};
            background-color: {c.BG_HOVER};
        }}
        QPushButton#DSSegmentTab[active="true"] {{
            background-color: {c.BG_SURFACE};
            color: {c.TEXT_PRIMARY};
            font-weight: {typography.WEIGHT_SEMIBOLD};
            border: 1px solid {c.BORDER_SUBTLE};
        }}

        /* === Menus & Context Menus (DSMenu & QMenu) === */
        QMenu {{
            background-color: {c.BG_ELEVATED};
            color: {c.TEXT_PRIMARY};
            border: 1px solid {c.BORDER_DEFAULT};
            border-radius: {spatial.RADIUS_MD}px;
            padding: 4px;
        }}
        QMenu::item {{
            padding: 6px 24px 6px 12px;
            border-radius: {spatial.RADIUS_SM}px;
            font-size: {typography.SIZE_BODY}pt;
        }}
        QMenu::item:selected {{
            background-color: {c.ACCENT_PRIMARY};
            color: #ffffff;
        }}
        QMenu::separator {{
            height: 1px;
            background: {c.BORDER_DEFAULT};
            margin: 4px 6px;
        }}

        /* === Progress Bar (DSProgressBar) === */
        QProgressBar {{
            background-color: {c.BG_SUBTLE};
            border: 1px solid {c.BORDER_DEFAULT};
            border-radius: {spatial.RADIUS_SM}px;
            text-align: center;
            font-size: {typography.SIZE_CAPTION}pt;
            font-weight: {typography.WEIGHT_BOLD};
            color: {c.TEXT_PRIMARY};
            min-height: 10px;
        }}
        QProgressBar::chunk {{
            background-color: {c.ACCENT_PRIMARY};
            border-radius: {spatial.RADIUS_SM - 1}px;
        }}

        /* === Minimal Sleek Scrollbar === */
        QScrollBar:vertical {{
            background: transparent;
            width: 8px;
            margin: 0px;
        }}
        QScrollBar::handle:vertical {{
            background: {c.BORDER_DEFAULT};
            min-height: 24px;
            border-radius: 4px;
        }}
        QScrollBar::handle:vertical:hover {{
            background: {c.BORDER_STRONG};
        }}
        QScrollBar::add-line:vertical, QScrollBar::sub-line:vertical {{
            height: 0px;
        }}
        QScrollBar:horizontal {{
            background: transparent;
            height: 8px;
            margin: 0px;
        }}
        QScrollBar::handle:horizontal {{
            background: {c.BORDER_DEFAULT};
            min-width: 24px;
            border-radius: 4px;
        }}
        QScrollBar::handle:horizontal:hover {{
            background: {c.BORDER_STRONG};
        }}
        QScrollBar::add-line:horizontal, QScrollBar::sub-line:horizontal {{
            width: 0px;
        }}

        /* === Splitter === */
        QSplitter::handle {{
            background-color: {c.BORDER_DEFAULT};
        }}
        QSplitter::handle:horizontal {{
            width: 1px;
        }}
        QSplitter::handle:vertical {{
            height: 1px;
        }}
    """
