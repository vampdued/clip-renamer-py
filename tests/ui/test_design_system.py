"""Design-system WCAG contrast, zero inline-QSS, responsive DSDialog clamping, and MainWindow UX guards."""

from __future__ import annotations

import ast
from pathlib import Path

import pytest
from PySide6.QtCore import QRect, Qt
from PySide6.QtWidgets import QApplication

from clip_renamer.core.facade import ClipRenamerCore
from clip_renamer.design_system import (
    ColorTokens,
    DSDialog,
    SpatialTokens,
    clamp_dialog_to_screen,
)
from clip_renamer.design_system.styles import build_stylesheet
from clip_renamer.design_system.tokens import DARK_TOKENS, LIGHT_TOKENS
from clip_renamer.domain.clip import Clip
from clip_renamer.storage.data_dir import DataDirectory
from clip_renamer.ui.dialogs import (
    AboutDialog,
    DryRunDialog,
    HistoryDialog,
    LibraryDialog,
    McpSetupDialog,
    RelinkDialog,
    TemplateDialog,
    TmdbTokenDialog,
)
from clip_renamer.ui.main_window import MainWindow
from clip_renamer.ui.models import MediaBadgeDelegate

_REPO_ROOT = Path(__file__).resolve().parents[2]


def _relative_luminance(hex_color: str) -> float:
    hx = hex_color.lstrip("#")
    channels: list[float] = []
    for idx in (0, 2, 4):
        srgb = int(hx[idx : idx + 2], 16) / 255.0
        channels.append(srgb / 12.92 if srgb <= 0.03928 else ((srgb + 0.055) / 1.055) ** 2.4)
    return 0.2126 * channels[0] + 0.7152 * channels[1] + 0.0722 * channels[2]


def _contrast_ratio(fg: str, bg: str) -> float:
    l1, l2 = _relative_luminance(fg), _relative_luminance(bg)
    return (max(l1, l2) + 0.05) / (min(l1, l2) + 0.05)


@pytest.fixture(scope="module")
def qapp() -> QApplication:
    app = QApplication.instance()
    if app is None:
        app = QApplication([])
    assert isinstance(app, QApplication)
    return app


@pytest.mark.parametrize(("name", "tokens"), [("light", LIGHT_TOKENS), ("dark", DARK_TOKENS)])
def test_wcag_contrast_ratios_light_and_dark(name: str, tokens: ColorTokens) -> None:
    assert _contrast_ratio(tokens.TEXT_PRIMARY, tokens.BG_SURFACE) >= 7.0, name
    assert _contrast_ratio(tokens.TEXT_PRIMARY, tokens.BG_CANVAS) >= 7.0, name
    assert _contrast_ratio(tokens.TEXT_SECONDARY, tokens.BG_SURFACE) >= 6.0, name
    assert _contrast_ratio(tokens.TEXT_MUTED, tokens.BG_SURFACE) >= 4.5, name
    assert _contrast_ratio(tokens.TEXT_MUTED, tokens.BG_CANVAS) >= 4.5, name
    assert _contrast_ratio(tokens.TEXT_ON_ACCENT, tokens.ACCENT_PRIMARY) >= 4.5, name
    assert _contrast_ratio(tokens.TEXT_ON_COMMIT, tokens.ACCENT_COMMIT) >= 4.5, name
    assert _contrast_ratio(tokens.TEXT_ON_DANGER, tokens.ACCENT_DANGER_FILL) >= 4.5, name
    assert _contrast_ratio(tokens.ACCENT_TEXT, tokens.BG_SURFACE) >= 4.5, name
    # WCAG 1.4.11 Non-text Contrast (>= 3.0:1 on interactive control borders)
    assert _contrast_ratio(tokens.BORDER_STRONG, tokens.BG_SURFACE) >= 3.0, name
    assert _contrast_ratio(tokens.BORDER_STRONG, tokens.BG_CANVAS) >= 3.0, name
    assert _contrast_ratio(tokens.BORDER_FOCUS, tokens.BG_SURFACE) >= 3.0, name


def test_zero_inline_stylesheets_in_ui_and_compiled_qss_rules() -> None:
    offenders: list[str] = []
    ui_dir = _REPO_ROOT / "clip_renamer" / "ui"
    for py_file in sorted(ui_dir.rglob("*.py")):
        tree = ast.parse(py_file.read_text(encoding="utf-8"), filename=str(py_file))
        for node in ast.walk(tree):
            if (
                isinstance(node, ast.Call)
                and isinstance(node.func, ast.Attribute)
                and node.func.attr == "setStyleSheet"
            ):
                offenders.append(f"{py_file.relative_to(_REPO_ROOT)}:{node.lineno}")
    assert not offenders, f"Found forbidden setStyleSheet() calls in clip_renamer/ui/: {offenders}"

    for tokens in (LIGHT_TOKENS, DARK_TOKENS):
        qss = build_stylesheet(tokens)
        assert "${" not in qss
        assert f"border: 1px solid {tokens.BORDER_STRONG};" in qss
        inspector_idx = qss.index("QFrame#ClipInspectorPanel")
        assert "border: none;" in qss[inspector_idx : inspector_idx + 140]
        assert "QTableWidget#ClipTable, QTableView#ClipTable" in qss
        assert "border-top: none;" in qss
        assert "min-width: 112px;" in qss


def test_all_dialogs_use_ds_dialog_and_clamp_to_small_screen(qapp: QApplication, tmp_path: Path) -> None:
    core = ClipRenamerCore(data_dir=DataDirectory(tmp_path / "data"), seed_if_empty=False)
    try:
        win = MainWindow(core)
        sample_clip = Clip(
            clip_id="cr_a1b2c3d4e5",
            current_path=str(tmp_path / "missing.mkv"),
            original_path=str(tmp_path / "missing.mkv"),
            original_basename="missing",
            filename="missing.mkv",
            missing=True,
        )
        plan = core.store.plan_rename(check_disk=False)

        dialogs: list[DSDialog] = [
            LibraryDialog(core, win),
            DryRunDialog(plan, win),
            HistoryDialog(core, win),
            RelinkDialog(core, [sample_clip], win),
            TemplateDialog(core, win),
            TmdbTokenDialog(core, win),
            McpSetupDialog(core, win),
            AboutDialog(win),
        ]

        small_screen = QRect(100, 40, 1280, 672)
        max_w = int(1280 * 0.94)
        max_h = int(672 * 0.92)

        for dlg in dialogs:
            assert isinstance(dlg, DSDialog), type(dlg).__name__
            clamp_dialog_to_screen(dlg, target_size=dlg._preferred_size, available_geometry=small_screen)
            assert dlg.width() <= max_w, type(dlg).__name__
            assert dlg.height() <= max_h, type(dlg).__name__
            assert dlg.x() >= small_screen.x()
            assert dlg.y() >= small_screen.y()
            dlg.close()

        assert win.table_view.verticalHeader().defaultSectionSize() == SpatialTokens().ROW_HEIGHT
        win.shutdown()
        win.close()
    finally:
        core.close()


def test_main_window_filtered_empty_state_pluralization_and_accessibility(qapp: QApplication, tmp_path: Path) -> None:
    media = tmp_path / "media"
    media.mkdir()
    clip_a = media / "Kushi_2023_1080p.mp4"
    clip_a.write_bytes(b"a")

    core = ClipRenamerCore(data_dir=DataDirectory(tmp_path / "data"), seed_if_empty=False)
    try:
        win = MainWindow(core)
        assert win.left_stack.currentIndex() == 0
        assert not win.remove_btn.isEnabled()
        assert not win.rename_btn.isEnabled()
        assert not win.inspector.tmdb_btn.isEnabled()
        assert not win.inspector.movie_edit.isEnabled()
        assert win.inspector.media_card_title.text() == "QUICK SHORTCUTS"
        assert not win.inspector.play_btn.isEnabled()
        assert not win.inspector.open_folder_btn.isEnabled()
        assert win.add_btn.property("variant") == "default"
        assert win.rename_btn.property("variant") == "primary"

        ctrl_h = SpatialTokens().CONTROL_HEIGHT
        for bar_widget in (
            win.ws_combo,
            win.add_btn,
            win.remove_btn,
            win.search_edit,
            win.count_pill,
            win.rename_btn,
        ):
            assert bar_widget.height() == ctrl_h, bar_widget.objectName() or type(bar_widget).__name__
            assert bar_widget.property("smoothBorder") == "true"

        tpl_check = TemplateDialog(core, win)
        assert tpl_check.pattern_edit.text() == core.store.workspace.recipe.template_pattern
        tpl_check.close()

        assert win.table_view.textElideMode() == Qt.TextElideMode.ElideMiddle
        assert win.inspector.header_bar.height() == ctrl_h
        delegate = MediaBadgeDelegate()
        assert delegate._badge_colors("4320p", 3) == delegate._badge_colors("2160p", 3)

        # Single clip: singular "1 clip" wording, accessible names present
        core.store.stage_files([str(clip_a)], actor="gui")
        assert win.left_stack.currentIndex() == 1
        assert win.count_pill.text() == "1 clip"
        assert "Workspace: Default" in win.statusBar().currentMessage()
        assert "(s)" not in win.statusBar().currentMessage()
        win.table_view.selectRow(0)
        qapp.processEvents()
        assert win.inspector.movie_edit.isEnabled()
        assert win.inspector.platform_edit.height() == ctrl_h
        assert win.inspector.standard_edit.height() == ctrl_h

        # Inspector supports choosing BOTH Platform and Standard independently
        win.inspector.platform_edit.setText("nf")
        win.inspector.standard_edit.setText("webdl")
        win.inspector._on_apply()
        updated_clip = core.store.ordered_clips()[0]
        assert updated_clip.platform == "NF"
        assert updated_clip.standard == "WEB-DL"
        preview = core.store.get_preview(updated_clip.clip_id)
        assert preview is not None
        assert ".NF.WEB-DL." in preview.proposed_name
        assert win.inspector.clip_id_label.text() == updated_clip.clip_id
        assert win.inspector.media_card_title.text() == "FILE & MEDIA"
        assert win.inspector.play_btn.isEnabled()
        assert win.inspector.open_folder_btn.isEnabled()

        # Non-matching filter shows index 2 overlay with Clear Filter recovery
        win.search_edit.setText("nonexistent_xyz")
        win._apply_search_filter()
        win._sync_empty_state()
        assert win.left_stack.currentIndex() == 2
        assert "nonexistent_xyz" in win.filter_empty_title.text()

        win._clear_search_filter()
        assert win.left_stack.currentIndex() == 1

        for widget in (
            win.ws_combo,
            win.add_btn,
            win.remove_btn,
            win.search_edit,
            win.rename_btn,
            win.inspector.platform_menu_btn,
            win.inspector.standard_menu_btn,
            win.inspector.copy_preview_btn,
            win.inspector.tmdb_btn,
            win.inspector.apply_btn,
            win.inspector.play_btn,
            win.inspector.open_folder_btn,
        ):
            assert widget.accessibleName(), widget.objectName() or type(widget).__name__
            assert widget.toolTip(), widget.objectName() or type(widget).__name__

        win.shutdown()
        win.close()
    finally:
        core.close()
