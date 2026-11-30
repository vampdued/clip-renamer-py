"""design_system.styles — Dynamic QSS Stylesheet Engine for PySide6.

Translates ColorTokens, TypographyTokens, and SpatialTokens into the complete
Studio stylesheet: command bar, dense clip table, inspector panel, dialogs,
menus, cards, badges, and form controls.
"""

from __future__ import annotations

from clip_renamer.design_system.icons import get_qss_icon_path
from clip_renamer.design_system.tokens import ColorTokens, SpatialTokens, TypographyTokens


def build_stylesheet(
    c: ColorTokens, typography: TypographyTokens | None = None, spatial: SpatialTokens | None = None
) -> str:
    """Generates the full CSS/QSS stylesheet string from the given tokens."""
    t = typography or TypographyTokens()
    s = spatial or SpatialTokens()

    # QSS-embeddable tinted SVG assets (menus, combos, checkboxes)
    chevron_down_muted = get_qss_icon_path("chevron_down", c.TEXT_MUTED, 14)
    chevron_down_text = get_qss_icon_path("chevron_down", c.TEXT_PRIMARY, 14)
    chevron_down_hdr = get_qss_icon_path("chevron_down", c.TEXT_MUTED, 12)
    chevron_up_hdr = get_qss_icon_path("chevron_up", c.TEXT_MUTED, 12)
    chevron_right_muted = get_qss_icon_path("chevron_right", c.TEXT_MUTED, 14)
    chevron_right_sel = get_qss_icon_path("chevron_right", c.SELECTION_FG, 14)
    check_text = get_qss_icon_path("check", c.TEXT_PRIMARY, 14)
    check_on_accent = get_qss_icon_path("check", c.TEXT_ON_ACCENT, 16)

    return f"""
        /* === Global Window & Font Defaults === */
        QWidget {{
            font-family: {t.FONT_FAMILY_SANS};
            font-size: {t.SIZE_BODY}px;
            color: {c.TEXT_PRIMARY};
            background-color: transparent;
            selection-background-color: {c.SELECTION_BG};
            selection-color: {c.SELECTION_FG};
            outline: none;
        }}
        QMainWindow, QDialog, QMessageBox {{
            background-color: {c.BG_CANVAS};
        }}
        /* === DSDialog Header === */
        QLabel#DSDialogTitle {{
            font-size: {t.SIZE_DISPLAY}px;
            font-weight: {t.WEIGHT_BOLD};
            color: {c.TEXT_PRIMARY};
        }}
        QLabel#DSDialogSubtitle {{
            font-size: {t.SIZE_CAPTION}px;
            color: {c.TEXT_MUTED};
        }}
        QFrame#DSDialogDivider {{
            background-color: {c.BORDER_DEFAULT};
            border: none;
            max-height: 1px;
        }}
        QWidget#CentralWidget, QWidget#GalleryRoot {{
            background-color: {c.BG_CANVAS};
        }}
        QScrollArea {{
            border: none;
            background: transparent;
        }}
        QScrollArea > QWidget > QWidget {{
            background: transparent;
        }}
        QLabel {{
            background: transparent;
        }}
        QLabel.field-label {{
            color: {c.TEXT_MUTED};
            font-size: {t.SIZE_CAPTION}px;
            font-weight: {t.WEIGHT_SEMIBOLD};
        }}
        QLabel.hint-label {{
            color: {c.TEXT_MUTED};
            font-size: {t.SIZE_CAPTION}px;
        }}
        QLabel.section-title {{
            color: {c.TEXT_PRIMARY};
            font-size: {t.SIZE_SECTION}px;
            font-weight: {t.WEIGHT_BOLD};
        }}
        QLabel.success-label {{
            color: {c.ACCENT_SUCCESS};
            font-weight: {t.WEIGHT_SEMIBOLD};
        }}
        QLabel[status="success"] {{
            color: {c.ACCENT_SUCCESS};
            font-weight: {t.WEIGHT_SEMIBOLD};
        }}
        QLabel[status="error"] {{
            color: {c.ACCENT_DANGER};
            font-weight: {t.WEIGHT_SEMIBOLD};
        }}
        QLabel[status="warn"] {{
            color: {c.ACCENT_WARNING};
            font-weight: {t.WEIGHT_SEMIBOLD};
        }}
        QLabel[status="muted"] {{
            color: {c.TEXT_MUTED};
        }}
        QToolTip {{
            background-color: {c.BG_ELEVATED};
            color: {c.TEXT_PRIMARY};
            border: 1px solid {c.BORDER_DEFAULT};
            border-radius: {s.RADIUS_LG}px;
            padding: 5px 9px;
            font-size: {t.SIZE_CAPTION}px;
        }}

        /* === Top Command Bar === */
        QFrame#CommandBar, QWidget#CommandBar {{
            background-color: {c.BG_SURFACE};
            border-bottom: 1px solid {c.BORDER_DEFAULT};
        }}
        QLineEdit#PillSearch, QLineEdit#CommandBarSearch, QLineEdit#SearchFilterEdit, QLineEdit#LibrarySearch {{
            background-color: {c.BG_CANVAS};
            color: {c.TEXT_PRIMARY};
            border: 1px solid {c.BORDER_STRONG};
            border-radius: {s.RADIUS_MD}px;
            padding: 4px 8px;
            font-size: {t.SIZE_BODY}px;
            min-width: 240px;
            max-width: 420px;
            min-height: 20px;
        }}
        QLineEdit#LibrarySearch {{
            min-width: 140px;
            max-width: 16777215px;
        }}
        QLineEdit#PillSearch:hover, QLineEdit#CommandBarSearch:hover, QLineEdit#SearchFilterEdit:hover, QLineEdit#LibrarySearch:hover {{
            border-color: {c.TEXT_MUTED};
        }}
        QLineEdit#PillSearch:focus, QLineEdit#CommandBarSearch:focus, QLineEdit#SearchFilterEdit:focus, QLineEdit#LibrarySearch:focus {{
            border: 1px solid {c.BORDER_FOCUS};
            background-color: {c.BG_SURFACE};
        }}
        QLabel#SelectionCountPill {{
            background-color: {c.BG_HOVER};
            color: {c.TEXT_SECONDARY};
            border: 1px solid {c.BORDER_DEFAULT};
            border-radius: {s.RADIUS_MD}px;
            padding: 0px 10px;
            min-width: 112px;
            min-height: 30px;
            max-height: 30px;
            qproperty-alignment: AlignCenter;
            font-weight: {t.WEIGHT_SEMIBOLD};
            font-size: {t.SIZE_CAPTION}px;
        }}
        QPushButton#InspectorToggleBtn {{
            border: 1px solid {c.BORDER_DEFAULT};
            border-radius: {s.RADIUS_MD}px;
            min-width: 28px;
            max-width: 28px;
            min-height: 28px;
            max-height: 28px;
            padding: 0px;
            font-weight: {t.WEIGHT_SEMIBOLD};
        }}
        QPushButton#InspectorToggleBtn:hover {{
            background-color: {c.BG_HOVER};
            border-color: {c.BORDER_STRONG};
        }}
        QPushButton#InspectorToggleBtn:checked {{
            background-color: {c.BG_ELEVATED};
            color: {c.TEXT_PRIMARY};
            border: 1px solid {c.BORDER_DEFAULT};
        }}

        /* === Buttons (DSButton & Standard QPushButton) === */
        QPushButton {{
            background-color: {c.BG_SURFACE};
            color: {c.TEXT_PRIMARY};
            border: 1px solid {c.BORDER_STRONG};
            border-radius: {s.RADIUS_MD}px;
            padding: 5px 14px;
            font-size: {t.SIZE_BODY}px;
            font-weight: {t.WEIGHT_MEDIUM};
            min-height: 20px;
        }}
        QPushButton:hover {{
            background-color: {c.BG_HOVER};
            border-color: {c.TEXT_MUTED};
        }}
        QPushButton:pressed {{
            background-color: {c.BG_SUBTLE};
            border-color: {c.BORDER_DEFAULT};
        }}
        QPushButton:focus {{
            border: 1px solid {c.BORDER_FOCUS};
            outline: none;
        }}
        QPushButton:disabled {{
            background-color: {c.BG_CANVAS};
            color: {c.TEXT_DISABLED};
            border-color: {c.BORDER_SUBTLE};
        }}
        QPushButton::menu-indicator {{
            image: url("{chevron_down_muted}");
            subcontrol-origin: padding;
            subcontrol-position: center right;
            right: 8px;
            width: 14px;
            height: 14px;
        }}
        QPushButton[hasMenu="true"] {{
            padding-right: 24px;
        }}
        QPushButton[hasMenu="true"][buttonSize="sm"] {{
            padding-right: 24px;
        }}
        QPushButton[hasMenu="true"][menuOpen="true"] {{
            border: 1px solid {c.ACCENT_PRIMARY};
            background-color: {c.BG_HOVER};
        }}
        QPushButton::menu-indicator:hover, QPushButton[hasMenu="true"][menuOpen="true"]::menu-indicator {{
            image: url("{chevron_down_text}");
        }}

        /* Primary variant: solid accent fill with AA-compliant on-fill text */
        QPushButton[variant="primary"], QPushButton.accent-action, QPushButton[class~="accent-action"] {{
            background-color: {c.ACCENT_PRIMARY};
            color: {c.TEXT_ON_ACCENT};
            border: 1px solid {c.ACCENT_PRIMARY};
            font-weight: {t.WEIGHT_SEMIBOLD};
        }}
        QPushButton[variant="primary"]:hover, QPushButton.accent-action:hover, QPushButton[class~="accent-action"]:hover {{
            background-color: {c.ACCENT_PRIMARY_HOVER};
            border-color: {c.ACCENT_PRIMARY_HOVER};
        }}
        QPushButton[variant="primary"]:pressed, QPushButton.accent-action:pressed {{
            background-color: {c.ACCENT_PRESS};
            border-color: {c.ACCENT_PRESS};
        }}

        /* Commit variant: blue, reserved for final rename/apply actions */
        QPushButton[variant="commit"], QPushButton.primary-action, QPushButton[class~="primary-action"] {{
            background-color: {c.ACCENT_COMMIT};
            color: {c.TEXT_ON_COMMIT};
            border: 1px solid {c.ACCENT_COMMIT};
            font-weight: {t.WEIGHT_BOLD};
        }}
        QPushButton[variant="commit"]:hover, QPushButton.primary-action:hover, QPushButton[class~="primary-action"]:hover {{
            background-color: {c.ACCENT_COMMIT_HOVER};
            border-color: {c.ACCENT_COMMIT_HOVER};
        }}
        QPushButton[variant="commit"]:pressed, QPushButton.primary-action:pressed, QPushButton[class~="primary-action"]:pressed {{
            background-color: {c.ACCENT_PRESS};
            border-color: {c.ACCENT_PRESS};
        }}

        /* Danger variant: outline by default, filled on hover */
        QPushButton[variant="danger"], QPushButton.danger-action, QPushButton[class~="danger-action"] {{
            background-color: {c.BG_SURFACE};
            color: {c.ACCENT_DANGER};
            border: 1px solid {c.BORDER_STRONG};
            font-weight: {t.WEIGHT_SEMIBOLD};
        }}
        QPushButton[variant="danger"]:hover, QPushButton.danger-action:hover, QPushButton[class~="danger-action"]:hover {{
            background-color: {c.ACCENT_DANGER_HOVER};
            color: {c.TEXT_ON_DANGER};
            border-color: {c.ACCENT_DANGER_HOVER};
        }}
        QPushButton[variant="danger"]:disabled, QPushButton.danger-action:disabled, QPushButton[class~="danger-action"]:disabled {{
            color: {c.TEXT_DISABLED};
            background-color: transparent;
            border-color: {c.BORDER_SUBTLE};
        }}
        QPushButton[variant="primary"]:disabled, QPushButton.accent-action:disabled, QPushButton[class~="accent-action"]:disabled,
        QPushButton[variant="commit"]:disabled, QPushButton.primary-action:disabled, QPushButton[class~="primary-action"]:disabled {{
            background-color: {c.BG_CANVAS};
            color: {c.TEXT_DISABLED};
            border: 1px solid {c.BORDER_SUBTLE};
        }}
        QPushButton[variant="ghost"]:disabled {{
            background-color: transparent;
            color: {c.TEXT_DISABLED};
            border: 1px solid transparent;
        }}

        /* Ghost variant: borderless until hover */
        QPushButton[variant="ghost"], QPushButton.ghost-action {{
            background-color: transparent;
            border: 1px solid transparent;
            color: {c.TEXT_SECONDARY};
        }}
        QPushButton[variant="ghost"]:hover, QPushButton.ghost-action:hover {{
            background-color: {c.BG_HOVER};
            border-color: transparent;
            color: {c.TEXT_PRIMARY};
        }}
        QPushButton[variant="ghost"]:checked, QPushButton.ghost-action:checked {{
            background-color: {c.BG_ELEVATED};
            color: {c.TEXT_PRIMARY};
            border: 1px solid {c.BORDER_DEFAULT};
        }}

        /* Focus rings: variant borders outrank the base :focus rule, so each
           variant restates its ring. Filled variants ring in on-fill colors. */
        QPushButton[variant="primary"]:focus, QPushButton.accent-action:focus {{
            border: 1px solid {c.TEXT_ON_ACCENT};
        }}
        QPushButton[variant="commit"]:focus, QPushButton.primary-action:focus {{
            border: 1px solid {c.TEXT_ON_COMMIT};
        }}
        QPushButton[variant="danger"]:focus, QPushButton.danger-action:focus {{
            border: 1px solid {c.BORDER_FOCUS};
        }}
        QPushButton[variant="ghost"]:focus, QPushButton[variant="ghost"]:checked:focus,
        QPushButton.ghost-action:focus, QPushButton.ghost-action:checked:focus {{
            border: 1px solid {c.BORDER_FOCUS};
        }}

        /* Button Sizes */
        QPushButton[buttonSize="sm"] {{
            padding: 3px 10px;
            font-size: {t.SIZE_CAPTION}px;
            min-height: 18px;
        }}
        QPushButton[buttonSize="md"] {{
            padding: 5px 14px;
            font-size: {t.SIZE_BODY}px;
            min-height: 20px;
        }}
        QPushButton[buttonSize="lg"] {{
            padding: 8px 18px;
            font-size: {t.SIZE_SECTION - 1}px;
            min-height: 26px;
        }}

        /* Filter chips (tag/favorite quick filters in the actress hub) */
        QPushButton.filter-pill {{
            background-color: {c.BG_SURFACE};
            color: {c.TEXT_SECONDARY};
            border: 1px solid {c.BORDER_STRONG};
            border-radius: {s.RADIUS_MD}px;
            padding: 2px 12px;
            font-size: {t.SIZE_CAPTION}px;
            font-weight: {t.WEIGHT_MEDIUM};
            min-height: 18px;
        }}
        QPushButton.filter-pill:hover {{
            background-color: {c.BG_HOVER};
            border-color: {c.TEXT_MUTED};
            color: {c.TEXT_PRIMARY};
        }}
        QPushButton.filter-pill:checked {{
            background-color: {c.BG_ELEVATED};
            color: {c.TEXT_PRIMARY};
            border-color: {c.BORDER_STRONG};
            font-weight: {t.WEIGHT_SEMIBOLD};
        }}
        QPushButton.filter-pill[goldText="true"]:!checked {{
            color: {c.ACCENT_WARNING};
        }}

        /* Template token chips (click-to-insert pattern tokens) */
        QPushButton.token-chip {{
            font-family: {t.FONT_FAMILY_MONO};
            font-size: {t.SIZE_MONO_BADGE}px;
            font-weight: {t.WEIGHT_SEMIBOLD};
            color: {c.TEXT_SECONDARY};
            background-color: {c.BG_HOVER};
            border: 1px solid {c.BORDER_STRONG};
            border-radius: {s.RADIUS_MD}px;
            padding: 2px 8px;
            min-height: 16px;
        }}
        QPushButton.token-chip:hover {{
            color: {c.TEXT_PRIMARY};
            border-color: {c.TEXT_MUTED};
        }}

        /* === Text Inputs, Combos & Spin Boxes === */
        QLineEdit, QTextEdit, QPlainTextEdit, QComboBox, QSpinBox, QDoubleSpinBox {{
            background-color: {c.BG_SURFACE};
            color: {c.TEXT_PRIMARY};
            border: 1px solid {c.BORDER_STRONG};
            border-radius: {s.RADIUS_MD}px;
            padding: 5px 9px;
            font-size: {t.SIZE_BODY}px;
        }}
        QLineEdit:hover, QTextEdit:hover, QPlainTextEdit:hover, QComboBox:hover, QSpinBox:hover {{
            border-color: {c.TEXT_MUTED};
        }}
        QLineEdit:focus, QTextEdit:focus, QPlainTextEdit:focus, QComboBox:focus, QSpinBox:focus {{
            border: 1px solid {c.BORDER_FOCUS};
            background-color: {c.BG_SURFACE};
        }}
        QLineEdit:disabled, QTextEdit:disabled, QPlainTextEdit:disabled, QComboBox:disabled, QSpinBox:disabled {{
            background-color: {c.BG_CANVAS};
            color: {c.TEXT_DISABLED};
            border-color: {c.BORDER_SUBTLE};
        }}
        QComboBox::drop-down {{
            subcontrol-origin: padding;
            subcontrol-position: center right;
            width: 22px;
            border: none;
        }}
        QComboBox::down-arrow {{
            image: url("{chevron_down_muted}");
            width: 14px;
            height: 14px;
        }}
        QComboBox::down-arrow:hover {{
            image: url("{chevron_down_text}");
        }}
        QComboBox QAbstractItemView {{
            background-color: {c.BG_ELEVATED};
            border: 1px solid {c.BORDER_DEFAULT};
            border-radius: {s.RADIUS_LG}px;
            padding: 4px;
            outline: none;
        }}
        QComboBox QAbstractItemView::item {{
            padding: 4px 8px;
            border-radius: {s.RADIUS_MD}px;
            min-height: 20px;
        }}
        QComboBox QAbstractItemView::item:hover {{
            background-color: {c.BG_HOVER};
            color: {c.TEXT_PRIMARY};
        }}
        QComboBox QAbstractItemView::item:selected {{
            background-color: {c.SELECTION_BG};
            color: {c.SELECTION_FG};
        }}

        /* === Checkboxes === */
        QCheckBox {{
            spacing: 8px;
            background: transparent;
        }}
        QCheckBox::indicator {{
            width: 16px;
            height: 16px;
            border: 1px solid {c.BORDER_STRONG};
            border-radius: {s.RADIUS_SM}px;
            background-color: {c.BG_SURFACE};
        }}
        QCheckBox::indicator:hover {{
            border-color: {c.BORDER_STRONG};
        }}
        QCheckBox::indicator:checked {{
            background-color: {c.ACCENT_PRIMARY};
            border-color: {c.ACCENT_PRIMARY};
            image: url("{check_on_accent}");
        }}
        QCheckBox::indicator:checked:hover {{
            background-color: {c.ACCENT_PRIMARY_HOVER};
            border-color: {c.ACCENT_PRIMARY_HOVER};
        }}
        QCheckBox::indicator:focus {{
            border: 1px solid {c.BORDER_FOCUS};
        }}
        /* Checked fills sit directly on the surface, so a ring in the fill color
           would vanish; keyboard focus also tints the label. */
        QCheckBox:focus {{
            color: {c.ACCENT_PRIMARY};
        }}
        QCheckBox::indicator:disabled {{
            background-color: {c.BG_CANVAS};
            border-color: {c.BORDER_SUBTLE};
        }}
        QCheckBox::indicator:checked:disabled {{
            background-color: {c.BORDER_DEFAULT};
            border-color: {c.BORDER_DEFAULT};
        }}

        /* === Tool Buttons === */
        QToolButton {{
            background: transparent;
            border: 1px solid transparent;
            border-radius: {s.RADIUS_MD}px;
            padding: 3px 6px;
            color: {c.TEXT_SECONDARY};
        }}
        QToolButton:hover {{
            background-color: {c.BG_HOVER};
            border-color: {c.BORDER_DEFAULT};
            color: {c.TEXT_PRIMARY};
        }}
        QToolButton:checked {{
            background-color: {c.BG_ELEVATED};
            color: {c.TEXT_PRIMARY};
            border-color: {c.BORDER_DEFAULT};
        }}
        QToolButton:focus {{
            border-color: {c.BORDER_FOCUS};
        }}

        /* === Clip Table Grid (dense studio rhythm) === */
        QTableWidget, QTableView {{
            background-color: {c.BG_SURFACE};
            alternate-background-color: {c.BG_SUBTLE};
            color: {c.TEXT_PRIMARY};
            gridline-color: transparent;
            border: 1px solid {c.BORDER_DEFAULT};
            outline: none;
            selection-background-color: {c.SELECTION_BG};
            selection-color: {c.SELECTION_FG};
        }}
        QTableWidget::item, QTableView::item {{
            padding: 0px {s.SPACE_2}px;
            height: 34px;
            border-bottom: 1px solid {c.BORDER_SUBTLE};
        }}
        QTableWidget::item:selected, QTableView::item:selected {{
            background-color: {c.SELECTION_BG};
            color: {c.SELECTION_FG};
        }}
        QTableWidget:focus, QTableView:focus {{
            border-color: {c.BORDER_FOCUS};
        }}
        /* Main clip grid: docked flush under the command bar (Junction Hairline) */
        QTableWidget#ClipTable, QTableView#ClipTable {{
            border: none;
            border-top: none;
            border-right: 1px solid {c.BORDER_DEFAULT};
        }}
        QWidget#EmptyStateCanvas, QWidget#FilterEmptyCanvas {{
            background-color: {c.BG_SURFACE};
            border: none;
            border-right: 1px solid {c.BORDER_DEFAULT};
        }}
        QHeaderView::section {{
            background-color: {c.BG_SURFACE};
            color: {c.TEXT_SECONDARY};
            font-weight: {t.WEIGHT_SEMIBOLD};
            font-size: {t.SIZE_CAPTION}px;
            padding: 0px 14px 0px {s.SPACE_2}px;
            border: none;
            border-bottom: 1px solid {c.BORDER_DEFAULT};
            border-right: 1px solid {c.BORDER_SUBTLE};
            min-height: 31px;
            max-height: 31px;
        }}
        QHeaderView::down-arrow {{
            image: url("{chevron_down_hdr}");
            subcontrol-origin: padding;
            subcontrol-position: center right;
            right: 6px;
            width: 12px;
            height: 12px;
        }}
        QHeaderView::up-arrow {{
            image: url("{chevron_up_hdr}");
            subcontrol-origin: padding;
            subcontrol-position: center right;
            right: 6px;
            width: 12px;
            height: 12px;
        }}
        QHeaderView::section:hover {{
            background-color: {c.BG_HOVER};
            color: {c.TEXT_PRIMARY};
        }}
        QTableCornerButton::section {{
            background-color: {c.BG_CANVAS};
            border: none;
            border-bottom: 1px solid {c.BORDER_DEFAULT};
        }}

        /* === Media & Status Badge Chips === */
        QLabel.badge-pill {{
            border-radius: {s.RADIUS_MD}px;
            padding: 1px 7px;
            font-family: {t.FONT_FAMILY_MONO};
            font-size: {t.SIZE_MONO_BADGE}px;
            font-weight: {t.WEIGHT_BOLD};
        }}
        QLabel.badge-4k {{
            background-color: {c.BADGE_4K_BG};
            color: {c.BADGE_4K_FG};
            border: 1px solid {c.BADGE_4K_BORDER};
        }}
        QLabel.badge-1080p {{
            background-color: {c.BADGE_1080_BG};
            color: {c.BADGE_1080_FG};
            border: 1px solid {c.BADGE_1080_BORDER};
        }}
        QLabel.badge-720p {{
            background-color: {c.BADGE_720_BG};
            color: {c.BADGE_720_FG};
            border: 1px solid {c.BADGE_720_BORDER};
        }}
        QLabel.badge-hdr {{
            background-color: {c.BADGE_HDR_BG};
            color: {c.BADGE_HDR_FG};
            border: 1px solid {c.BADGE_HDR_BORDER};
        }}
        QLabel.badge-dovi {{
            background-color: {c.BADGE_DOVI_BG};
            color: {c.BADGE_DOVI_FG};
            border: 1px solid {c.BADGE_DOVI_BORDER};
        }}
        QLabel.badge-sdr {{
            background-color: {c.BADGE_SDR_BG};
            color: {c.BADGE_SDR_FG};
            border: 1px solid {c.BADGE_SDR_BORDER};
        }}
        QLabel.badge-muted {{
            background-color: {c.BADGE_MUTED_BG};
            color: {c.BADGE_MUTED_FG};
            border: 1px solid {c.BADGE_MUTED_BORDER};
        }}
        QLabel.badge-danger {{
            background-color: {c.BADGE_DANGER_BG};
            color: {c.BADGE_DANGER_FG};
            border: 1px solid {c.BADGE_DANGER_BORDER};
        }}
        QLabel.badge-info {{
            background-color: {c.BADGE_1080_BG};
            color: {c.BADGE_1080_FG};
            border: 1px solid {c.BADGE_1080_BORDER};
        }}
        QLabel.badge-success {{
            background-color: {c.BADGE_720_BG};
            color: {c.BADGE_720_FG};
            border: 1px solid {c.BADGE_720_BORDER};
        }}
        QLabel.badge-warn {{
            background-color: {c.BADGE_4K_BG};
            color: {c.BADGE_4K_FG};
            border: 1px solid {c.BADGE_4K_BORDER};
        }}

        /* === Clip presence pill (Clip Database drawer) === */
        QFrame#PresenceBadge {{
            background-color: {c.BG_SUBTLE};
            border: 1px solid {c.BORDER_DEFAULT};
            border-radius: 10px;
        }}
        QFrame#PresenceBadge QLabel {{
            background: transparent;
            border: none;
            color: {c.TEXT_MUTED};
            font-size: 12px;
            font-weight: {t.WEIGHT_BOLD};
        }}
        QFrame#PresenceBadge[presence="online"] {{
            border-color: {c.ACCENT_SUCCESS};
        }}
        QFrame#PresenceBadge[presence="online"] QLabel {{
            color: {c.ACCENT_SUCCESS};
        }}
        QFrame#PresenceBadge[presence="offline"] {{
            background-color: {c.BADGE_DANGER_BG};
            border-color: {c.BADGE_DANGER_BORDER};
        }}
        QFrame#PresenceBadge[presence="offline"] QLabel {{
            color: {c.ACCENT_DANGER};
        }}

        /* === Menu Bar === */
        QMenuBar {{
            background-color: {c.BG_SURFACE};
            color: {c.TEXT_SECONDARY};
            border-bottom: 1px solid {c.BORDER_DEFAULT};
            padding: 2px 6px;
            font-size: {t.SIZE_BODY}px;
        }}
        QMenuBar::item {{
            background: transparent;
            border-radius: {s.RADIUS_MD}px;
            padding: 4px 10px;
            margin: 1px;
        }}
        QMenuBar::item:selected {{
            background-color: {c.BG_HOVER};
            color: {c.TEXT_PRIMARY};
        }}
        QMenuBar::item:pressed {{
            background-color: {c.SELECTION_BG};
            color: {c.SELECTION_FG};
        }}

        /* === Menus & Popups === */
        QMenu {{
            background-color: {c.BG_SURFACE};
            color: {c.TEXT_PRIMARY};
            border: 1px solid {c.BORDER_DEFAULT};
            border-radius: {s.RADIUS_LG}px;
            padding: 4px;
        }}
        QMenu::item {{
            padding: 5px 24px 5px 28px;
            border-radius: {s.RADIUS_MD}px;
            font-size: {t.SIZE_BODY}px;
        }}
        QMenu::item:selected {{
            background-color: {c.SELECTION_BG};
            color: {c.SELECTION_FG};
        }}
        QMenu::item:disabled {{
            color: {c.TEXT_DISABLED};
        }}
        QMenu::icon {{
            subcontrol-origin: padding;
            subcontrol-position: left center;
            left: 8px;
            width: 16px;
            height: 16px;
        }}
        QMenu::separator {{
            height: 1px;
            background: {c.BORDER_DEFAULT};
            margin: 4px 6px;
        }}
        QMenu::right-arrow {{
            image: url("{chevron_right_muted}");
            width: 14px;
            height: 14px;
            margin-right: 8px;
        }}
        QMenu::right-arrow:selected {{
            image: url("{chevron_right_sel}");
        }}
        QMenu::indicator {{
            width: 14px;
            height: 14px;
            margin-left: 6px;
        }}
        QMenu::indicator:checked {{
            image: url("{check_text}");
            width: 14px;
            height: 14px;
        }}

        /* === Item Lists (TMDB suggest popups, cast panes) === */
        QListWidget, QListView {{
            background-color: {c.BG_ELEVATED};
            color: {c.TEXT_PRIMARY};
            border: 1px solid {c.BORDER_DEFAULT};
            border-radius: {s.RADIUS_MD}px;
            outline: none;
            padding: 4px;
        }}
        QListWidget::item, QListView::item {{
            padding: 4px 8px;
            border-radius: {s.RADIUS_MD}px;
        }}
        QListWidget::item:hover, QListView::item:hover {{
            background-color: {c.BG_HOVER};
        }}
        QListWidget::item:selected, QListView::item:selected {{
            background-color: {c.SELECTION_BG};
            color: {c.SELECTION_FG};
        }}

        /* === Cards & Container Panels === */
        /* F-128: PreviewCard's background lives in its own rule below
           (BG_CANVAS); it is not part of this selector. */
        QFrame#DSCard {{
            background-color: {c.BG_SURFACE};
            border: 1px solid {c.BORDER_DEFAULT};
            border-radius: {s.RADIUS_LG}px;
        }}
        QFrame#DSCardElevated {{
            background-color: {c.BG_ELEVATED};
            border: 1px solid {c.BORDER_STRONG};
            border-radius: {s.RADIUS_LG}px;
        }}
        QFrame#PreviewCard {{
            background-color: {c.BG_CANVAS};
            border: 1px solid {c.BORDER_DEFAULT};
            border-radius: {s.RADIUS_LG}px;
        }}
        QLabel#PreviewCardTitle {{
            font-weight: {t.WEIGHT_BOLD};
            font-size: {t.SIZE_MONO_BADGE}px;
            letter-spacing: 0.5px;
            color: {c.TEXT_MUTED};
        }}
        QLabel#PreviewScopeHint {{
            color: {c.TEXT_MUTED};
            font-size: {t.SIZE_CAPTION}px;
            font-style: italic;
        }}
        QLabel#PreviewText {{
            font-family: {t.FONT_FAMILY_MONO};
            font-size: {t.SIZE_MONO}px;
            color: {c.TEXT_PRIMARY};
            font-weight: {t.WEIGHT_SEMIBOLD};
        }}
        QFrame.panel-inset {{
            background-color: {c.BG_CANVAS};
            border: 1px solid {c.BORDER_DEFAULT};
            border-radius: {s.RADIUS_LG}px;
        }}

        /* === Modal Dialog Surfaces === */
        QFrame#ActressResultCard {{
            background-color: {c.BG_SURFACE};
            border: 1px solid {c.BORDER_DEFAULT};
            border-radius: {s.RADIUS_LG}px;
        }}
        QFrame#ActressResultCard:hover {{
            background-color: {c.BG_HOVER};
            border-color: {c.BORDER_STRONG};
        }}
        QFrame#ActressResultCard[selected="true"] {{
            background-color: {c.SELECTION_BG};
            border-color: {c.ACCENT_PRIMARY};
        }}
        QLabel#ResultPhoto {{
            background-color: {c.BG_INSET};
            border: 1px solid {c.BORDER_DEFAULT};
            border-radius: {s.RADIUS_MD}px;
        }}
        QScrollArea#ResultsScroll {{
            background-color: {c.BG_CANVAS};
            border: 1px solid {c.BORDER_DEFAULT};
            border-radius: {s.RADIUS_LG}px;
        }}
        QFrame#TemplatePreviewCard {{
            background-color: {c.BG_CANVAS};
            border: 1px solid {c.BORDER_DEFAULT};
            border-radius: {s.RADIUS_LG}px;
        }}
        QLabel#TemplatePreviewTitle {{
            color: {c.TEXT_MUTED};
            font-size: {t.SIZE_MONO_BADGE}px;
            font-weight: {t.WEIGHT_BOLD};
            letter-spacing: 0.5px;
        }}
        QLabel#TemplatePreviewSample {{
            color: {c.TEXT_MUTED};
            font-family: {t.FONT_FAMILY_MONO};
            font-size: {t.SIZE_MONO}px;
        }}
        QLabel#TemplatePreviewResult {{
            color: {c.TEXT_PRIMARY};
            font-family: {t.FONT_FAMILY_MONO};
            font-size: {t.SIZE_MONO}px;
            font-weight: {t.WEIGHT_SEMIBOLD};
        }}
        QLineEdit#TemplatePatternEdit {{
            font-family: {t.FONT_FAMILY_MONO};
            font-size: {t.SIZE_MONO}px;
        }}
        QFrame#DetailDrawer {{
            background-color: {c.BG_SURFACE};
        }}
        QLabel#DrawerPhoto {{
            background-color: {c.BG_INSET};
            border: 1px solid {c.BORDER_DEFAULT};
            border-radius: {s.RADIUS_LG}px;
        }}
        QLabel#DrawerName {{
            font-size: {t.SIZE_DISPLAY}px;
            font-weight: {t.WEIGHT_BOLD};
            color: {c.TEXT_PRIMARY};
        }}
        QLabel#DrawerTags {{
            color: {c.TEXT_MUTED};
            font-size: {t.SIZE_CAPTION}px;
        }}
        QLabel#DrawerMeta {{
            color: {c.TEXT_SECONDARY};
            font-size: {t.SIZE_CAPTION}px;
        }}
        QTextEdit#DrawerBio {{
            font-size: {t.SIZE_CAPTION}px;
        }}

        /* === Segmented Tabs (DSSegmentedTabs) === */
        QFrame#DSSegmentContainer {{
            background-color: {c.BG_SUBTLE};
            border: 1px solid {c.BORDER_DEFAULT};
            border-radius: {s.RADIUS_LG}px;
            padding: 2px;
        }}
        QPushButton#DSSegmentTab {{
            background-color: transparent;
            color: {c.TEXT_SECONDARY};
            border: 1px solid transparent;
            border-radius: {s.RADIUS_MD}px;
            padding: 4px 12px;
            font-size: {t.SIZE_CAPTION}px;
            font-weight: {t.WEIGHT_MEDIUM};
            min-height: 18px;
        }}
        QPushButton#DSSegmentTab:hover {{
            color: {c.TEXT_PRIMARY};
            background-color: {c.BG_HOVER};
        }}
        QPushButton#DSSegmentTab[active="true"] {{
            background-color: {c.BG_ELEVATED};
            color: {c.TEXT_PRIMARY};
            font-weight: {t.WEIGHT_SEMIBOLD};
            border: 1px solid {c.BORDER_DEFAULT};
        }}
        QPushButton#DSSegmentTab[active="true"]:hover {{
            background-color: {c.BG_HOVER};
            border-color: {c.BORDER_DEFAULT};
        }}

        /* History Dialog Filter Tabs (Zero layout shift: identical 1px border in all states) */
        QPushButton#HistoryFilterTab {{
            background-color: transparent;
            color: {c.TEXT_SECONDARY};
            border: 1px solid transparent;
            border-radius: {s.RADIUS_MD}px;
            padding: 0px {s.SPACE_3}px;
            font-size: {t.SIZE_CAPTION}px;
            font-weight: {t.WEIGHT_MEDIUM};
            min-height: {s.CONTROL_HEIGHT}px;
            max-height: {s.CONTROL_HEIGHT}px;
        }}
        QPushButton#HistoryFilterTab:hover {{
            color: {c.TEXT_PRIMARY};
            background-color: {c.BG_HOVER};
            border: 1px solid transparent;
        }}
        QPushButton#HistoryFilterTab[active="true"] {{
            background-color: {c.BG_SURFACE};
            color: {c.TEXT_PRIMARY};
            font-weight: {t.WEIGHT_SEMIBOLD};
            border: 1px solid {c.BORDER_DEFAULT};
        }}
        QPushButton#HistoryFilterTab:focus {{
            border: 1px solid {c.BORDER_FOCUS};
            outline: none;
            padding: 0px {s.SPACE_3}px;
        }}
        QPushButton#HistoryFilterTab[active="true"]:focus {{
            border: 1px solid {c.ACCENT_PRIMARY};
            outline: none;
            padding: 0px {s.SPACE_3}px;
        }}

        /* Rounded dialog tables (aligned headers, rounded selection, slim scrollbars) */
        QTableWidget#HistoryTable, QTableWidget#LibraryTable {{
            background-color: {c.BG_SURFACE};
            alternate-background-color: {c.BG_SUBTLE};
            border: 1px solid {c.BORDER_DEFAULT};
            border-radius: {s.RADIUS_MD}px;
            gridline-color: transparent;
            outline: none;
        }}
        QTableWidget#HistoryTable QHeaderView, QTableWidget#LibraryTable QHeaderView {{
            background-color: transparent;
            border: none;
            border-bottom: 1px solid {c.BORDER_DEFAULT};
        }}
        QTableWidget#HistoryTable QHeaderView::section, QTableWidget#LibraryTable QHeaderView::section {{
            background-color: {c.BG_CANVAS};
            color: {c.TEXT_MUTED};
            font-weight: {t.WEIGHT_SEMIBOLD};
            font-size: {t.SIZE_CAPTION}px;
            padding: 0px 14px 0px {s.SPACE_2}px;
            border: none;
            border-right: 1px solid {c.BORDER_SUBTLE};
            min-height: 32px;
            max-height: 32px;
        }}
        QTableWidget#HistoryTable QHeaderView::section:first, QTableWidget#LibraryTable QHeaderView::section:first {{
            border-top-left-radius: {s.RADIUS_MD}px;
        }}
        QTableWidget#HistoryTable QHeaderView::section:last, QTableWidget#LibraryTable QHeaderView::section:last {{
            border-top-right-radius: {s.RADIUS_MD}px;
            border-right: none;
        }}
        QTableWidget#HistoryTable::item, QTableWidget#LibraryTable::item {{
            padding: 0px {s.SPACE_2}px;
            height: {s.CONTROL_HEIGHT}px;
            border-bottom: 1px solid {c.BORDER_SUBTLE};
            border-right: 1px solid {c.BORDER_SUBTLE};
        }}
        QTableWidget#HistoryTable::item:selected, QTableWidget#LibraryTable::item:selected {{
            background-color: {c.SELECTION_BG};
            color: {c.SELECTION_FG};
            border-radius: {s.RADIUS_SM}px;
        }}
        QTableWidget#HistoryTable QScrollBar:vertical, QTableWidget#LibraryTable QScrollBar:vertical {{
            background: transparent;
            width: 8px;
            margin: 4px 2px 4px 0px;
            border-radius: 4px;
        }}
        QTableWidget#HistoryTable QScrollBar:horizontal, QTableWidget#LibraryTable QScrollBar:horizontal {{
            background: transparent;
            height: 8px;
            margin: 0px 4px 2px 4px;
            border-radius: 4px;
        }}
        QTableWidget#HistoryTable QScrollBar::handle:vertical, QTableWidget#LibraryTable QScrollBar::handle:vertical,
        QTableWidget#HistoryTable QScrollBar::handle:horizontal, QTableWidget#LibraryTable QScrollBar::handle:horizontal {{
            background: {c.BORDER_DEFAULT};
            min-height: 24px;
            min-width: 24px;
            border-radius: 4px;
        }}
        QTableWidget#HistoryTable QScrollBar::handle:vertical:hover, QTableWidget#LibraryTable QScrollBar::handle:vertical:hover,
        QTableWidget#HistoryTable QScrollBar::handle:horizontal:hover, QTableWidget#LibraryTable QScrollBar::handle:horizontal:hover {{
            background: {c.BORDER_STRONG};
        }}

        /* === Borderless Library Tabs & Inline Cast Editor Card === */
        QTabWidget#LibraryTabs::pane {{
            border: none;
            background-color: transparent;
            padding: 0px;
        }}
        QTabWidget#LibraryTabs QTabBar {{
            border: none;
            background-color: transparent;
        }}
        QFrame#LibraryEditorCard {{
            background-color: {c.BG_CANVAS};
            border: 1px solid {c.BORDER_DEFAULT};
            border-radius: {s.RADIUS_MD}px;
        }}

        /* === Legacy Tab Widgets (compat until retirement) === */
        QTabWidget#SidebarTabs::pane {{
            border: 1px solid {c.BORDER_DEFAULT};
            border-radius: {s.RADIUS_LG}px;
            background-color: {c.BG_SURFACE};
        }}
        QTabBar::tab {{
            background-color: transparent;
            color: {c.TEXT_SECONDARY};
            border: 1px solid {c.BORDER_DEFAULT};
            border-radius: {s.RADIUS_MD}px;
            padding: 6px 14px;
            min-height: 18px;
            margin: 0px 6px 2px 0px;
            font-weight: {t.WEIGHT_SEMIBOLD};
            font-size: {t.SIZE_CAPTION}px;
        }}
        QTabBar::tab:selected {{
            background-color: {c.BG_ELEVATED};
            color: {c.TEXT_PRIMARY};
            border-color: {c.BORDER_DEFAULT};
        }}
        QTabBar::tab:hover:!selected {{
            background-color: {c.BG_HOVER};
            color: {c.TEXT_PRIMARY};
        }}

        /* === Empty Drop Zone === */
        QFrame#DropZoneCard, QFrame#FilterEmptyCard {{
            background-color: {c.BG_CANVAS};
            border: 2px dashed {c.BORDER_DEFAULT};
            border-radius: {s.RADIUS_LG}px;
            padding: 28px 36px;
            min-width: 380px;
            max-width: 480px;
        }}
        QFrame#FilterEmptyCard {{
            border: 1px solid {c.BORDER_DEFAULT};
        }}
        QFrame#DropZoneCard[dragActive="true"] {{
            border: 2px dashed {c.ACCENT_PRIMARY};
            background-color: {c.SELECTION_BG};
        }}
        QLabel#DropZoneTitle {{
            font-size: {t.SIZE_DISPLAY}px;
            font-weight: {t.WEIGHT_BOLD};
            color: {c.TEXT_PRIMARY};
        }}
        QLabel#DropZoneSub {{
            font-size: {t.SIZE_CAPTION}px;
            color: {c.TEXT_MUTED};
        }}
        QFrame.shortcut-pill, QLabel.shortcut-pill {{
            background-color: {c.BG_HOVER};
            color: {c.TEXT_SECONDARY};
            border: 1px solid {c.BORDER_DEFAULT};
            border-radius: {s.RADIUS_MD}px;
            padding: 2px 7px;
            font-size: {t.SIZE_CAPTION}px;
            font-weight: {t.WEIGHT_SEMIBOLD};
        }}

        /* === Activity Strip (VS Code / STAAD.Pro Seam) === */
        QFrame#ActivityStrip {{
            background-color: {c.BG_ELEVATED};
            border-left: 1px solid {c.BORDER_DEFAULT};
            min-width: 36px;
            max-width: 36px;
        }}
        QToolButton.activity-strip-tab {{
            background-color: transparent;
            border: 1px solid transparent;
            border-radius: {s.RADIUS_MD}px;
            min-width: 32px;
            max-width: 32px;
            min-height: 32px;
            max-height: 32px;
            padding: 0px;
        }}
        QToolButton.activity-strip-tab:hover {{
            background-color: {c.BG_HOVER};
            border-color: {c.BORDER_SUBTLE};
        }}
        QToolButton.activity-strip-tab[active="true"] {{
            background-color: {c.BG_SURFACE};
            border-left: 2px solid {c.ACCENT_PRIMARY};
            border-top: 1px solid {c.BORDER_DEFAULT};
            border-bottom: 1px solid {c.BORDER_DEFAULT};
            border-right: 1px solid transparent;
            border-top-left-radius: 0px;
            border-bottom-left-radius: 0px;
        }}

        /* === Right Drawer Container === */
        QWidget#RightDrawerContainer {{
            background-color: {c.BG_SURFACE};
            border: none;
        }}
        QStackedWidget#RightDrawerStack {{
            background-color: {c.BG_SURFACE};
            border: none;
        }}
        QFrame#RightDrawerHeader {{
            background-color: {c.BG_CANVAS};
            border-bottom: 1px solid {c.BORDER_DEFAULT};
            min-height: 32px;
            max-height: 32px;
            padding: 0px 8px;
        }}
        QLabel#RightDrawerTitle {{
            color: {c.TEXT_SECONDARY};
            font-size: 12px;
            font-weight: 600;
            letter-spacing: 0.5px;
        }}
        QFrame.wireframe-card {{
            background-color: {c.BG_CANVAS};
            border: 1px dashed {c.BORDER_DEFAULT};
            border-radius: {s.RADIUS_MD}px;
            padding: 24px 16px;
        }}
        QLabel.wireframe-title {{
            font-size: {t.SIZE_SECTION}px;
            font-weight: {t.WEIGHT_BOLD};
            color: {c.TEXT_PRIMARY};
        }}
        QLabel.wireframe-desc {{
            font-size: {t.SIZE_BODY}px;
            color: {c.TEXT_MUTED};
        }}

        /* === Clip Inspector Panel === */
        #SidebarWidget, QFrame#ClipInspectorPanel {{
            background-color: {c.BG_SURFACE};
            border: none;
        }}
        QLabel#InspectorHeader {{
            font-size: {t.SIZE_SECTION}px;
            font-weight: {t.WEIGHT_BOLD};
            color: {c.TEXT_PRIMARY};
        }}
        QLabel#InspectorSubtle {{
            color: {c.TEXT_MUTED};
            font-size: {t.SIZE_CAPTION}px;
        }}
        QLabel#InspectorFieldLabel {{
            color: {c.TEXT_MUTED};
            font-size: {t.SIZE_CAPTION}px;
            font-weight: {t.WEIGHT_BOLD};
            letter-spacing: 0.4px;
        }}
        QLabel#ClipIdBadge {{
            background-color: transparent;
            color: {c.TEXT_MUTED};
            border: none;
            padding: 0px;
            font-family: {t.FONT_FAMILY_MONO};
            font-size: {t.SIZE_MONO_BADGE}px;
            font-weight: {t.WEIGHT_SEMIBOLD};
        }}
        QFrame#FilenamePreviewCard, QFrame#InspectorMediaCard {{
            background-color: {c.BG_CANVAS};
            border: 1px solid {c.BORDER_DEFAULT};
            border-radius: 8px;
        }}
        QScrollArea#InspectorScroll {{
            background-color: transparent;
            border: none;
        }}
        QScrollArea#InspectorScroll > QWidget > QWidget {{
            background-color: transparent;
        }}
        QScrollArea#InspectorScroll QScrollBar:vertical {{
            background: transparent;
            width: 8px;
            margin: 4px 2px 4px 0px;
            border-radius: 4px;
        }}
        QScrollArea#InspectorScroll QScrollBar::handle:vertical {{
            background: {c.BORDER_DEFAULT};
            min-height: 24px;
            border-radius: 4px;
        }}
        QScrollArea#InspectorScroll QScrollBar::handle:vertical:hover {{
            background: {c.BORDER_STRONG};
        }}
        QLabel#InspectorSpecKey {{
            color: {c.TEXT_MUTED};
            font-size: {t.SIZE_CAPTION}px;
            font-weight: {t.WEIGHT_MEDIUM};
        }}
        QLabel#InspectorSpecVal {{
            color: {c.TEXT_PRIMARY};
            font-size: {t.SIZE_CAPTION}px;
            font-weight: {t.WEIGHT_SEMIBOLD};
        }}
        QLabel#InspectorStatusPill {{
            font-size: {t.SIZE_MONO_BADGE}px;
            font-weight: {t.WEIGHT_SEMIBOLD};
            padding: 1px 8px;
            border-radius: {s.RADIUS_SM}px;
            background-color: {c.BG_ELEVATED};
            color: {c.TEXT_SECONDARY};
        }}
        QLabel#InspectorStatusPill[status="ready"] {{
            color: {c.ACCENT_TEXT};
            background-color: {c.SELECTION_BG};
        }}
        QLabel#InspectorStatusPill[status="warning"] {{
            color: {c.ACCENT_WARNING};
            background-color: {c.BG_ELEVATED};
        }}
        QLabel#InspectorStatusPill[status="danger"] {{
            color: {c.ACCENT_DANGER};
            background-color: {c.BADGE_DANGER_BG};
        }}
        QPlainTextEdit#McpJsonPreview {{
            font-family: {t.FONT_FAMILY_MONO};
            font-size: {t.SIZE_MONO}px;
        }}
        QFrame#InspectorHeader {{
            background-color: {c.BG_SURFACE};
            border: none;
            border-bottom: 1px solid {c.BORDER_DEFAULT};
            min-height: 31px;
            max-height: 31px;
        }}
        QLabel#InspectorTitle {{
            font-weight: {t.WEIGHT_SEMIBOLD};
            font-size: {t.SIZE_CAPTION}px;
            color: {c.TEXT_SECONDARY};
        }}
        QPushButton#InspectorCloseBtn {{
            background: transparent;
            border: 1px solid transparent;
            border-radius: {s.RADIUS_MD}px;
            padding: 2px;
        }}
        QPushButton#InspectorCloseBtn:hover {{
            background-color: {c.BG_HOVER};
            border-color: {c.BORDER_DEFAULT};
        }}
        QPushButton#CopyPreviewBtn {{
            background: transparent;
            border: 1px solid {c.BORDER_DEFAULT};
            border-radius: {s.RADIUS_MD}px;
            color: {c.TEXT_MUTED};
            font-size: {t.SIZE_MONO_BADGE}px;
            font-weight: {t.WEIGHT_SEMIBOLD};
            padding: 2px 8px;
        }}
        QPushButton#CopyPreviewBtn:hover {{
            background-color: {c.BG_HOVER};
            color: {c.TEXT_PRIMARY};
            border-color: {c.BORDER_STRONG};
        }}
        QFrame#ThumbnailBox {{
            background-color: {c.BG_INSET};
            border: 1px solid {c.BORDER_DEFAULT};
            border-radius: {s.RADIUS_MD}px;
        }}
        QLabel#ThumbnailLabel {{
            background: transparent;
            color: {c.TEXT_MUTED};
        }}
        QFrame.meta-pill, QLabel.meta-pill {{
            background-color: {c.BG_HOVER};
            color: {c.TEXT_SECONDARY};
            border: 1px solid {c.BORDER_DEFAULT};
            border-radius: {s.RADIUS_MD}px;
            padding: 1px 8px;
            font-size: {t.SIZE_MONO_BADGE}px;
            font-weight: {t.WEIGHT_SEMIBOLD};
        }}
        QLabel.meta-pill-tag {{
            color: {c.TEXT_MUTED};
            font-size: {t.SIZE_MONO_BADGE}px;
            font-weight: {t.WEIGHT_BOLD};
        }}
        QLabel.meta-pill-value {{
            color: {c.TEXT_PRIMARY};
            font-size: {t.SIZE_BODY}px;
            font-weight: {t.WEIGHT_BOLD};
        }}
        QLabel.cast-chip, QPushButton.cast-chip {{
            background-color: {c.BG_ELEVATED};
            color: {c.TEXT_SECONDARY};
            border: 1px solid {c.BORDER_DEFAULT};
            border-radius: {s.RADIUS_PILL}px;
            padding: 1px 9px;
            font-size: {t.SIZE_CAPTION}px;
            font-weight: {t.WEIGHT_SEMIBOLD};
            min-height: 16px;
        }}
        QLabel.cast-chip:hover, QPushButton.cast-chip:hover {{
            border-color: {c.BORDER_STRONG};
            color: {c.TEXT_PRIMARY};
        }}
        QLabel.cast-chip[selected="true"], QPushButton.cast-chip[active="true"] {{
            background-color: {c.BG_ELEVATED};
            color: {c.TEXT_PRIMARY};
            border-color: {c.BORDER_DEFAULT};
        }}

        /* === Heroine Chips Input Component === */
        QFrame#CastChipsInput {{
            background-color: {c.BG_SURFACE};
            border: 1px solid {c.BORDER_DEFAULT};
            border-radius: {s.RADIUS_MD}px;
            min-height: 28px;
        }}
        QFrame#CastChipsInput:hover {{
            border-color: {c.BORDER_STRONG};
        }}
        QFrame#CastChipsInput[focused="true"] {{
            border: 1px solid {c.BORDER_FOCUS};
            background-color: {c.BG_SURFACE};
        }}
        QFrame#HeroineChip {{
            background-color: {c.BG_SUBTLE};
            border: 1px solid {c.BORDER_DEFAULT};
            border-radius: 4px;
            min-height: 20px;
            max-height: 22px;
        }}
        QFrame#HeroineChip:hover {{
            border-color: {c.BORDER_STRONG};
            background-color: {c.BG_HOVER};
        }}
        QFrame#HeroineChip QPushButton#HeroineChipRemoveBtn {{
            border: none;
            background: transparent;
            padding: 0;
        }}
        QLineEdit#InlineHeroineEdit {{
            background: transparent;
            border: none;
            color: {c.TEXT_PRIMARY};
            font-size: {t.SIZE_BODY}px;
            padding: 0px 4px;
            min-height: 20px;
        }}
        QListWidget#HeroineCompleterPopup {{
            background-color: {c.BG_ELEVATED};
            border: 1px solid {c.BORDER_DEFAULT};
            border-radius: {s.RADIUS_LG}px;
            color: {c.TEXT_PRIMARY};
            font-size: {t.SIZE_BODY}px;
            outline: none;
            padding: 4px;
        }}
        QListWidget#HeroineCompleterPopup::item {{
            padding: 6px 8px;
            border-radius: {s.RADIUS_MD}px;
        }}
        QListWidget#HeroineCompleterPopup::item:hover {{
            background-color: {c.BG_HOVER};
        }}
        QListWidget#HeroineCompleterPopup::item:selected {{
            background-color: {c.SELECTION_BG};
            color: {c.TEXT_PRIMARY};
        }}

        /* === Progress Bars === */
        QProgressBar {{
            background-color: {c.BG_SUBTLE};
            border: 1px solid {c.BORDER_DEFAULT};
            border-radius: {s.RADIUS_SM}px;
            text-align: center;
            font-size: {t.SIZE_MONO_BADGE}px;
            font-weight: {t.WEIGHT_BOLD};
            color: {c.TEXT_PRIMARY};
            min-height: 10px;
        }}
        QProgressBar::chunk {{
            background-color: {c.ACCENT_PRIMARY};
            border-radius: {s.RADIUS_SM - 1}px;
        }}
        /* Progress dialog bar geometry (colors/radii inherit from QProgressBar) */
        QProgressBar#FileLoadProgressBar {{
            padding: 2px;
        }}
        QProgressBar#FileLoadProgressBar::chunk {{
            margin: 0px;
        }}

        /* === Unified Status Bar === */
        QStatusBar {{
            background-color: {c.BG_SURFACE};
            border-top: 1px solid {c.BORDER_DEFAULT};
            color: {c.TEXT_MUTED};
            font-size: {t.SIZE_CAPTION}px;
        }}
        QStatusBar::item {{
            border: none;
        }}
        QStatusBar QLabel {{
            color: {c.TEXT_MUTED};
            padding: 0 4px;
        }}

        /* Vertical separators inside dialog action bars */
        QFrame.v-divider {{
            background-color: {c.BORDER_DEFAULT};
            border: none;
            max-width: 1px;
        }}

        /* === Splitters === */
        QSplitter::handle {{
            background-color: transparent;
        }}
        QSplitter::handle:horizontal {{
            width: 1px;
        }}
        QSplitter#DSMasterDetailSplitter::handle:horizontal {{
            width: 1px;
            background-color: {c.BORDER_DEFAULT};
        }}
        QSplitter::handle:vertical {{
            height: 1px;
        }}
        QSplitter::handle:hover,
        QSplitter#DSMasterDetailSplitter::handle:hover {{
            background-color: {c.BORDER_STRONG};
        }}
        QSplitter::handle:pressed,
        QSplitter#DSMasterDetailSplitter::handle:pressed {{
            background-color: {c.BORDER_STRONG};
        }}

        /* === Minimal Sleek Scrollbars === */
        QScrollBar:vertical {{
            background: transparent;
            width: 10px;
            margin: 0px;
        }}
        QScrollBar::handle:vertical {{
            background: {c.BORDER_DEFAULT};
            min-height: 28px;
            border-radius: {s.RADIUS_SM}px;
        }}
        QScrollBar::handle:vertical:hover {{
            background: {c.BORDER_STRONG};
        }}
        QScrollBar::add-line:vertical, QScrollBar::sub-line:vertical {{
            height: 0px;
        }}
        QScrollBar::add-page:vertical, QScrollBar::sub-page:vertical {{
            background: transparent;
        }}
        QScrollBar:horizontal {{
            background: transparent;
            height: 10px;
            margin: 0px;
        }}
        QScrollBar::handle:horizontal {{
            background: {c.BORDER_DEFAULT};
            min-width: 28px;
            border-radius: {s.RADIUS_SM}px;
        }}
        QScrollBar::handle:horizontal:hover {{
            background: {c.BORDER_STRONG};
        }}
        QScrollBar::add-line:horizontal, QScrollBar::sub-line:horizontal {{
            width: 0px;
        }}
        QScrollBar::add-page:horizontal, QScrollBar::sub-page:horizontal {{
            background: transparent;
        }}
        QScrollBar::handle:vertical:pressed, QScrollBar::handle:horizontal:pressed {{
            background: {c.BORDER_STRONG};
        }}
        QAbstractScrollArea::corner {{
            background: transparent;
            border: none;
        }}

        /* === Audited Semantic Rules (replaces inline setStyleSheet calls) === */
        QFrame#CommandBarSeparator {{
            color: {c.BORDER_DEFAULT};
            max-height: 16px;
            margin: 6px 0px;
        }}
        QLabel#ToolbarTemplateLabel {{
            font-size: {t.SIZE_CAPTION}px;
            font-weight: {t.WEIGHT_SEMIBOLD};
            color: {c.TEXT_SECONDARY};
        }}
        QLabel#AboutVersionLabel {{
            font-weight: {t.WEIGHT_BOLD};
            font-size: 14px;
            color: {c.ACCENT_TEXT};
        }}
        QLabel#PaginationLabel {{
            color: {c.TEXT_SECONDARY};
            font-size: {t.SIZE_CAPTION}px;
            font-weight: {t.WEIGHT_MEDIUM};
            padding: 0 4px;
        }}
        QLabel#DrawerEmptyView {{
            color: {c.TEXT_MUTED};
            font-size: {t.SIZE_BODY}px;
            padding: 40px 10px;
        }}
        QLabel#ClipIdDisplay {{
            font-family: {t.FONT_FAMILY_MONO};
            font-size: 14px;
            font-weight: {t.WEIGHT_BOLD};
            color: {c.ACCENT_TEXT};
        }}
        QFrame#DrawerDivider {{
            background-color: {c.BORDER_SUBTLE};
            border: none;
            margin: 6px 0;
        }}
        QLabel#MultiSummaryLabel {{
            font-size: {t.SIZE_SECTION}px;
            font-weight: {t.WEIGHT_BOLD};
            color: {c.TEXT_PRIMARY};
        }}
        QFrame#StatsCard {{
            background-color: {c.BG_SUBTLE};
            border: 1px solid {c.BORDER_DEFAULT};
            border-radius: {s.RADIUS_MD}px;
            padding: 6px 10px;
        }}
        QLabel#MultiDetailsLabel {{
            color: {c.TEXT_SECONDARY};
            font-size: {t.SIZE_CAPTION}px;
            font-weight: {t.WEIGHT_SEMIBOLD};
        }}
        QLabel#MultiSubLabel {{
            color: {c.TEXT_MUTED};
            font-size: {t.SIZE_CAPTION}px;
        }}
        QLabel#DrawerCalloutLabel {{
            color: {c.TEXT_MUTED};
            font-size: {t.SIZE_CAPTION}px;
        }}
        QLabel#DrawerSectionLabel {{
            font-size: {t.SIZE_CAPTION}px;
            font-weight: {t.WEIGHT_SEMIBOLD};
            color: {c.TEXT_SECONDARY};
            margin-top: 2px;
        }}
        QFrame#SpecPill {{
            background-color: {c.BG_SUBTLE};
            border: 1px solid {c.BORDER_DEFAULT};
            border-radius: {s.RADIUS_MD}px;
            padding: 2px 6px;
        }}
        QLabel#SpecPillTag {{
            color: {c.TEXT_MUTED};
            font-size: {t.SIZE_CAPTION}px;
            font-weight: {t.WEIGHT_SEMIBOLD};
            border: none;
            background: transparent;
        }}
        QLabel#SpecPillVal {{
            color: {c.TEXT_PRIMARY};
            font-size: {t.SIZE_CAPTION}px;
            font-weight: {t.WEIGHT_SEMIBOLD};
            border: none;
            background: transparent;
        }}
        QLabel#LibraryStatusPill {{
            font-weight: {t.WEIGHT_SEMIBOLD};
            padding: 2px 8px;
            border-radius: {s.RADIUS_SM}px;
        }}
        QLabel#LibraryStatusPill[status="connected"] {{
            background-color: {c.BG_HOVER};
            color: {c.ACCENT_SUCCESS};
            border: 1px solid {c.BORDER_DEFAULT};
        }}
        QLabel#LibraryStatusPill[status="error"] {{
            background-color: {c.BADGE_DANGER_BG};
            color: {c.BADGE_DANGER_FG};
            border: 1px solid {c.BADGE_DANGER_BORDER};
        }}
        QLabel#LibraryStatusPill[status="unconfigured"] {{
            background-color: {c.BADGE_MUTED_BG};
            color: {c.BADGE_MUTED_FG};
            border: 1px solid {c.BADGE_MUTED_BORDER};
            font-weight: {t.WEIGHT_MEDIUM};
        }}
        QLabel#PreflightMetricValue {{
            font-size: 20px;
            font-weight: {t.WEIGHT_BOLD};
            color: {c.TEXT_PRIMARY};
        }}
        QLabel#PreflightMetricValue[tone="success"] {{ color: {c.ACCENT_SUCCESS}; }}
        QLabel#PreflightMetricValue[tone="warning"] {{ color: {c.ACCENT_WARNING}; }}
        QLabel#PreflightMetricValue[tone="danger"]  {{ color: {c.ACCENT_DANGER}; }}
        QLabel#PreflightMetricValue[tone="accent"]  {{ color: {c.ACCENT_TEXT}; }}
        QLabel#PreflightMetricTitle {{
            font-size: {t.SIZE_CAPTION}px;
            font-weight: {t.WEIGHT_SEMIBOLD};
            color: {c.TEXT_MUTED};
        }}
        QLabel#SpotlightMutedLabel {{
            color: {c.TEXT_MUTED};
            font-size: {t.SIZE_CAPTION}px;
        }}
        QLabel#SpotlightPreviewTitle {{
            font-weight: {t.WEIGHT_BOLD};
            font-size: {t.SIZE_DISPLAY}px;
            color: {c.TEXT_PRIMARY};
        }}
        QLabel#SpotlightPreviewSub {{
            font-size: {t.SIZE_BODY}px;
            color: {c.TEXT_SECONDARY};
        }}
        QLabel#SpotlightOverviewHeader {{
            font-weight: {t.WEIGHT_SEMIBOLD};
            font-size: {t.SIZE_CAPTION}px;
            color: {c.TEXT_SECONDARY};
        }}
        QLabel#SpotlightOverviewBody {{
            font-size: {t.SIZE_BODY}px;
            color: {c.TEXT_PRIMARY};
        }}
        QLabel#CastChipName {{
            color: {c.TEXT_PRIMARY};
        }}
        QLabel#CastMixedLabel {{
            color: {c.TEXT_MUTED};
            font-style: italic;
            font-size: {t.SIZE_CAPTION}px;
        }}
        QToolButton#InspectorMenuBtn {{
            background-color: {c.BG_SURFACE};
            border: 1px solid {c.BORDER_STRONG};
            border-radius: {s.RADIUS_MD}px;
            padding: 0px;
        }}
        QToolButton#InspectorMenuBtn:hover {{
            background-color: {c.BG_HOVER};
            border-color: {c.TEXT_MUTED};
        }}
        QToolButton#InspectorMenuBtn::menu-indicator {{
            image: none;
            width: 0px;
        }}
        QPushButton[variant="danger-solid"] {{
            background-color: {c.ACCENT_DANGER_FILL};
            color: {c.TEXT_ON_DANGER};
            border: 1px solid {c.ACCENT_DANGER_FILL};
        }}
        QPushButton[variant="danger-solid"]:hover {{
            background-color: {c.ACCENT_DANGER_HOVER};
            border-color: {c.ACCENT_DANGER_HOVER};
        }}

        /* === Smooth Antialiased Controls (border/fill rendered via QPainter) === */
        QPushButton[smoothBorder="true"],
        QPushButton[smoothBorder="true"]:hover,
        QPushButton[smoothBorder="true"]:pressed,
        QPushButton[smoothBorder="true"]:checked,
        QPushButton[smoothBorder="true"]:checked:focus,
        QPushButton[smoothBorder="true"]:focus,
        QPushButton[smoothBorder="true"]:disabled,
        QPushButton[smoothBorder="true"][hasMenu="true"][menuOpen="true"],
        QPushButton.token-chip[smoothBorder="true"],
        QPushButton.token-chip[smoothBorder="true"]:hover,
        QToolButton[smoothBorder="true"],
        QToolButton#InspectorMenuBtn[smoothBorder="true"],
        QToolButton#InspectorMenuBtn[smoothBorder="true"]:hover,
        QLineEdit[smoothBorder="true"],
        QLineEdit[smoothBorder="true"]:hover,
        QLineEdit[smoothBorder="true"]:focus,
        QLineEdit[smoothBorder="true"]:disabled,
        QLineEdit#PillSearch[smoothBorder="true"],
        QLineEdit#CommandBarSearch[smoothBorder="true"],
        QLineEdit#SearchFilterEdit[smoothBorder="true"],
        QLineEdit#LibrarySearch[smoothBorder="true"],
        QLineEdit#PillSearch[smoothBorder="true"]:hover,
        QLineEdit#CommandBarSearch[smoothBorder="true"]:hover,
        QLineEdit#SearchFilterEdit[smoothBorder="true"]:hover,
        QLineEdit#LibrarySearch[smoothBorder="true"]:hover,
        QLineEdit#PillSearch[smoothBorder="true"]:focus,
        QLineEdit#CommandBarSearch[smoothBorder="true"]:focus,
        QLineEdit#SearchFilterEdit[smoothBorder="true"]:focus,
        QLineEdit#LibrarySearch[smoothBorder="true"]:focus,
        QComboBox[smoothBorder="true"],
        QComboBox[smoothBorder="true"]:hover,
        QComboBox[smoothBorder="true"]:focus,
        QComboBox[smoothBorder="true"]:disabled,
        QFrame[smoothBorder="true"],
        QFrame#TemplatePreviewCard[smoothBorder="true"],
        QFrame#FilenamePreviewCard[smoothBorder="true"],
        QFrame#InspectorMediaCard[smoothBorder="true"],
        QFrame#LibraryEditorCard[smoothBorder="true"],
        QFrame#DropZoneCard[smoothBorder="true"],
        QFrame#FilterEmptyCard[smoothBorder="true"],
        QFrame#DropZoneCard[dragActive="true"][smoothBorder="true"],
        QLabel#SelectionCountPill[smoothBorder="true"] {{
            background-color: transparent;
            border-color: transparent;
        }}
    """
