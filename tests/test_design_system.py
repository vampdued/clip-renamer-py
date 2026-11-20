"""Unit tests for the modular PySide6 Design System."""

import dataclasses
import re

import pytest

from PySide6.QtCore import Qt, QEvent
from PySide6.QtGui import QKeyEvent
from PySide6.QtWidgets import QApplication

app = QApplication.instance() or QApplication([])

from design_system import (
    ThemeManager,
    get_tokens,
    DSButton,
    DSLineEdit,
    DSSearchInput,
    DSSegmentedTabs,
    DSTableWidget,
    DSDialog,
    DSMenu,
)
from design_system.styles import build_stylesheet
from design_system.tokens import (
    ColorTokens,
    DARK_TOKENS,
    LIGHT_TOKENS,
    SpatialTokens,
    active_tokens,
    set_active_theme,
)


@pytest.fixture(autouse=True)
def _restore_app_theme():
    """Design-system tests apply an app-wide stylesheet/palette; restore both
    afterwards so later tests (e.g. inspector geometry) see a clean app."""
    old_sheet = app.styleSheet()
    old_palette = app.palette()
    yield
    app.setStyleSheet(old_sheet)
    app.setPalette(old_palette)


def test_design_system_tokens():
    dark = get_tokens("dark")
    light = get_tokens("light")

    assert dark.BG_CANVAS == "#1b1c1f"
    assert dark.ACCENT_PRIMARY == "#4c8dff"
    assert dark.ACCENT_COMMIT == "#4c8dff"
    assert dark.ACCENT_PRESS == "#4888f8"
    assert dark.ACCENT_SUCCESS == "#3fb27f"
    assert dark.ACCENT_DANGER_FILL == "#c93b1c"  # white on it is 5.09:1
    assert dark.ACCENT_DANGER_HOVER == "#b23216"  # white on it is 6.25:1
    assert dark.TEXT_ON_DANGER == "#ffffff"
    assert dark.TEXT_PRIMARY == "#f1f3f4"
    assert dark.ACCENT_TEXT == "#4c8dff"

    assert light.BG_CANVAS == "#f6f7f8"
    assert light.ACCENT_PRIMARY == "#4c8dff"
    assert light.ACCENT_COMMIT == "#4c8dff"
    assert light.ACCENT_PRESS == "#4888f8"
    assert light.ACCENT_SUCCESS == "#1e7a45"
    assert light.ACCENT_DANGER_FILL == "#c2381a"  # white on it is 5.42:1
    assert light.ACCENT_DANGER_HOVER == "#a82e14"  # white on it is 6.85:1
    assert light.TEXT_ON_DANGER == "#ffffff"
    assert light.TEXT_PRIMARY == "#202124"
    assert light.ACCENT_TEXT == "#2b5fd9"


def test_token_attribute_completeness_and_hex_validity():
    """Verify that every field in ColorTokens is defined, valid 6-digit hex, and identical across themes."""
    hex_pattern = re.compile(r"^#[0-9a-fA-F]{6}$")
    fields = dataclasses.fields(ColorTokens)
    assert len(fields) > 30

    for f in fields:
        dark_val = getattr(DARK_TOKENS, f.name)
        light_val = getattr(LIGHT_TOKENS, f.name)

        assert isinstance(dark_val, str) and dark_val, f"Dark token {f.name} must be a non-empty string"
        assert isinstance(light_val, str) and light_val, f"Light token {f.name} must be a non-empty string"
        assert hex_pattern.match(dark_val), f"Dark token {f.name} ({dark_val}) is not valid #RRGGBB hex"
        assert hex_pattern.match(light_val), f"Light token {f.name} ({light_val}) is not valid #RRGGBB hex"


def test_token_attribute_error_on_unknown_tokens():
    """Verify that accessing non-existent tokens raises AttributeError (guards against BG_BASE bugs)."""
    dark = get_tokens("dark")
    light = get_tokens("light")

    for obj in (dark, light, active_tokens()):
        with pytest.raises(AttributeError):
            _ = getattr(obj, "BG_BASE")
        with pytest.raises(AttributeError):
            _ = getattr(obj, "FG_PRIMARY")
        with pytest.raises(AttributeError):
            _ = getattr(obj, "BACKGROUND")

        assert hasattr(obj, "BG_SURFACE")
        assert hasattr(obj, "TEXT_PRIMARY")
        assert not hasattr(obj, "BG_BASE")


def test_active_theme_switching():
    """Verify active_tokens tracks set_active_theme accurately."""
    set_active_theme("dark")
    assert active_tokens() is DARK_TOKENS
    assert active_tokens().BG_CANVAS == DARK_TOKENS.BG_CANVAS

    set_active_theme("light")
    assert active_tokens() is LIGHT_TOKENS
    assert active_tokens().BG_CANVAS == LIGHT_TOKENS.BG_CANVAS


def test_design_system_stylesheet_compilation():
    dark_tokens = get_tokens("dark")
    qss_dark = build_stylesheet(dark_tokens)
    assert "QPushButton[variant=\"primary\"]" in qss_dark
    assert dark_tokens.ACCENT_PRIMARY in qss_dark

    light_tokens = get_tokens("light")
    qss_light = build_stylesheet(light_tokens)
    assert light_tokens.ACCENT_PRIMARY in qss_light


def test_design_system_menu_and_focus_selectors():
    qss = build_stylesheet(get_tokens("light"))
    for selector in (
        "QMenuBar::item:selected",
        "QMenu::icon",
        "QCheckBox::indicator:focus",
        "QCheckBox:focus",
        "QScrollBar::handle:vertical:pressed",
        "QAbstractScrollArea::corner",
        "QTableWidget:focus",
        "QToolTip",
    ):
        assert selector in qss

    # Popup windows must be translucent for the QSS border-radius to show.
    menu = DSMenu("TestMenu")
    assert menu.testAttribute(Qt.WidgetAttribute.WA_TranslucentBackground)
    assert menu.windowFlags() & Qt.WindowType.FramelessWindowHint


def _qss_block(qss: str, selector: str) -> str:
    """Returns the declaration block for the first exact selector match in the compiled QSS."""
    match = re.search(re.escape(selector) + r"\s*\{([^}]*)\}", qss)
    assert match, f"selector not found in stylesheet: {selector}"
    return match.group(1)


def test_radius_role_map():
    """Studio 2.0 radius roles: 6px controls/chips, 8px surfaces/popups, 14px tag chips only."""
    qss = build_stylesheet(get_tokens("light"))

    # Controls and chips share one radius (6px)
    for selector in (
        "QLabel#SelectionCountPill",
        "QPushButton#InspectorToggleBtn",
        "QPushButton.filter-pill",
        "QPushButton.token-chip",
        "QToolButton",
        "QLabel.badge-pill",
        "QMenuBar::item",
        "QMenu::item",
        "QListWidget::item, QListView::item",
        "QFrame.meta-pill, QLabel.meta-pill",
        "QFrame.shortcut-pill, QLabel.shortcut-pill",
        "QPushButton#InspectorCloseBtn",
        "QPushButton#CopyPreviewBtn",
        "QComboBox QAbstractItemView::item",
    ):
        assert "border-radius: 6px" in _qss_block(qss, selector), selector

    # Surfaces and popups share one radius (10px per AGENTS-DESIGN.md Section 7)
    for selector in (
        "QToolTip",
        "QMenu",
        "QComboBox QAbstractItemView",
        "QFrame#DSCard",
        "QFrame#PreviewCard",
        "QFrame#DSCardElevated",
        "QFrame#DropZoneCard",
        "QFrame.panel-inset",
        "QFrame#ActressResultCard",
        "QFrame#TemplatePreviewCard",
        "QScrollArea#ResultsScroll",
        "QFrame#DSSegmentContainer",
    ):
        assert "border-radius: 10px" in _qss_block(qss, selector), selector

    # Pills survive only for true tag chips; the old one-offs are gone
    assert "border-radius: 14px" in _qss_block(qss, "QLabel.cast-chip, QPushButton.cast-chip")
    assert qss.count("border-radius: 14px") == 1
    assert "border-radius: 11px" not in qss
    assert "border-radius: 12px" not in qss


def test_junction_hairline_rules():
    """Splitters and pane edges render exactly one hairline."""
    qss = build_stylesheet(get_tokens("light"))

    assert "background-color: transparent" in _qss_block(qss, "QSplitter::handle")
    assert "border-left" not in _qss_block(qss, "#SidebarWidget")
    assert "border-left" not in _qss_block(qss, "QFrame#DetailDrawer")
    assert "border-top: none" in _qss_block(qss, "QTableWidget#ClipTable")


def test_ds_button_variants_and_sizes():
    btn = DSButton("Test", variant="primary", size="sm", icon_name="plus")
    assert btn.property("variant") == "primary"
    assert btn.property("buttonSize") == "sm"
    assert not btn.icon().isNull()

    # Change variant and size
    btn.set_variant("commit")
    assert btn.property("variant") == "commit"

    btn.set_size("lg")
    assert btn.property("buttonSize") == "lg"

    # Callback execution
    clicked = []
    btn_callback = DSButton("Click Me", callback=lambda: clicked.append(True))
    btn_callback.click()
    assert len(clicked) == 1


def test_ds_line_edit_and_search_input():
    edit = DSLineEdit(placeholder="Enter name…", leading_icon="film", clearable=True)
    assert edit.placeholderText() == "Enter name…"
    assert edit.isClearButtonEnabled()

    search = DSSearchInput(placeholder="Search…")
    assert search.placeholderText() == "Search…"

    # Search signal
    results = []
    search.searchChanged.connect(lambda s: results.append(s))
    search.setText("test query")
    assert "test query" in results

    # Escape key clears search
    esc_event = QKeyEvent(QEvent.Type.KeyPress, Qt.Key.Key_Escape, Qt.KeyboardModifier.NoModifier)
    search.keyPressEvent(esc_event)
    assert search.text() == ""


def test_ds_segmented_tabs():
    tabs = DSSegmentedTabs(["Tab 1", "Tab 2", "Tab 3"])
    assert tabs.current_index() == 0

    selected = []
    tabs.currentChanged.connect(lambda idx: selected.append(idx))

    tabs.set_current_index(1)
    assert tabs.current_index() == 1
    assert selected == [1]

    # Keyboard arrow navigation
    left_key = QKeyEvent(QEvent.Type.KeyPress, Qt.Key.Key_Left, Qt.KeyboardModifier.NoModifier)
    tabs.keyPressEvent(left_key)
    assert tabs.current_index() == 0

    right_key = QKeyEvent(QEvent.Type.KeyPress, Qt.Key.Key_Right, Qt.KeyboardModifier.NoModifier)
    tabs.keyPressEvent(right_key)
    assert tabs.current_index() == 1


def test_ds_segmented_tabs_icons():
    """Tab icons must be explicit: size set, themed glyph applied, bad index ignored."""
    tabs = DSSegmentedTabs(["Tab 1", "Tab 2"])
    tabs.set_tab_icon(0, "database")

    first = tabs._buttons[0]
    assert not first.icon().isNull()
    assert first.iconSize().width() == 16
    assert first.iconSize().height() == 16

    # Out-of-range indexes are ignored rather than raising.
    tabs.set_tab_icon(99, "users")

    tabs.set_tab_icon(1, "users", size=20)
    assert tabs._buttons[1].iconSize().width() == 20


def test_ds_table_widget():
    table = DSTableWidget()
    table.set_columns(["Col 1", "Col 2", "Col 3"])
    assert table.columnCount() == 3
    assert not table.alternatingRowColors()  # No zebra striping (AGENTS-DESIGN.md Section 7)
    assert table.textElideMode() == Qt.TextElideMode.ElideMiddle  # Middle elision (AGENTS-DESIGN.md Section 8)
    assert (
        table.verticalHeader().defaultSectionSize() == SpatialTokens.ROW_HEIGHT
    )  # 36px rows (AGENTS-DESIGN.md Section 7)


def test_ds_dialog():
    dlg = DSDialog(title="Test Modal", subtitle="Subtitle test", icon_name="sparkles")
    assert dlg.windowTitle() == "Test Modal"
    btn = dlg.add_action_button("OK", variant="primary")
    assert isinstance(btn, DSButton)
    assert btn.property("variant") == "primary"


def test_theme_manager_apply():
    mgr = ThemeManager()
    mgr.apply(app, "dark")
    assert mgr.current_theme == "dark"

    mgr.apply(app, "light")
    assert mgr.current_theme == "light"


def test_ds_search_input_live_clear_and_signals():
    search = DSSearchInput(placeholder="Search clips…")
    assert search.placeholderText() == "Search clips…"
    assert search.objectName() == "PillSearch"
    assert hasattr(search, "_clear_action")
    assert not search._clear_action.isVisible()

    # Track signals
    changed_queries = []
    cleared_count = []
    search.searchChanged.connect(lambda q: changed_queries.append(q))
    search.textCleared.connect(lambda: cleared_count.append(True))

    # Typing text shows clear button
    search.setText("matrix")
    assert changed_queries == ["matrix"]
    assert search._clear_action.isVisible()

    # Triggering clear action clears text and emits textCleared
    search._clear_action.trigger()
    assert search.text() == ""
    assert len(cleared_count) == 1
    assert not search._clear_action.isVisible()

    # Escape key clears text and emits textCleared
    search.setText("avatar")
    assert search._clear_action.isVisible()
    esc = QKeyEvent(QEvent.Type.KeyPress, Qt.Key.Key_Escape, Qt.KeyboardModifier.NoModifier)
    search.keyPressEvent(esc)
    assert search.text() == ""
    assert len(cleared_count) == 2
    assert not search._clear_action.isVisible()

    # update_icons works cleanly
    search.update_icons(icon_color="#ffffff", clear_color="#ef4444")
    assert not search._leading_action.icon().isNull()
    assert not search._clear_action.icon().isNull()


def test_font_engine_configuration_and_tokens():
    from design_system.tokens import TypographyTokens
    from design_system.font_config import configure_font_engine
    from PySide6.QtCore import QLoggingCategory
    from PySide6.QtGui import QFont

    # 1. Verify TypographyTokens contains Nirmala UI for complex Indic scripts
    tokens = TypographyTokens()
    assert '"Inter"' in tokens.FONT_FAMILY_SANS
    assert '"Segoe UI Variable"' in tokens.FONT_FAMILY_SANS
    assert '"Nirmala UI"' in tokens.FONT_FAMILY_SANS

    # 2. Configure font engine and verify substitutions and logging rules
    configure_font_engine()

    substitutes = [s.lower() for s in QFont.substitutes("Segoe UI Variable")]
    assert "nirmala ui" in substitutes or "segoe ui" in substitutes

    cat = QLoggingCategory("qt.text.font.db")
    assert not cat.isWarningEnabled()


def test_ds_master_detail_view():
    from design_system import DSMasterDetailView
    from PySide6.QtWidgets import QLabel
    from PySide6.QtGui import QResizeEvent
    from PySide6.QtCore import QSize

    m = QLabel("Master")
    d = QLabel("Detail")
    view = DSMasterDetailView(m, d, initial_ratio=(0.4, 0.6), min_master_width=300, min_detail_width=380)
    view.resize(1000, 600)
    view.resizeEvent(QResizeEvent(QSize(1000, 600), QSize(0, 0)))
    sizes = view.splitter.sizes()
    assert len(sizes) == 2
    assert sizes[0] >= 300
    assert sizes[1] >= 380
