"""Lean utility dialogs: DryRun, History (CommandJournal), Relink, Templates, TMDB Token, MCP Setup, About."""

from __future__ import annotations

import json
import os
from collections.abc import Sequence

from PySide6.QtCore import Qt
from PySide6.QtWidgets import (
    QApplication,
    QComboBox,
    QDialog,
    QFileDialog,
    QFrame,
    QHBoxLayout,
    QHeaderView,
    QLabel,
    QLineEdit,
    QMessageBox,
    QPlainTextEdit,
    QPushButton,
    QTableWidget,
    QTableWidgetItem,
    QVBoxLayout,
    QWidget,
)

from clip_renamer.adapters.mcp_setup import run_mcp_setup, verify_stdio_connection
from clip_renamer.adapters.tmdb_http import get_keyring_token, save_keyring_token
from clip_renamer.core.facade import ClipRenamerCore
from clip_renamer.design_system import DSButton, DSFlowLayout, get_brand_mark_pixmap
from clip_renamer.domain.clip import Clip, JournalEntry, RenameOptions, RenamePlan
from clip_renamer.domain.template import FACTORY_PRESETS, TemplateEngine
from clip_renamer.version import APP_NAME, APP_VERSION


def _configure_dialog_table(table: QTableWidget) -> None:
    vh = table.verticalHeader()
    vh.setVisible(False)
    vh.setDefaultSectionSize(32)
    table.setSelectionBehavior(QTableWidget.SelectionBehavior.SelectRows)
    table.setEditTriggers(QTableWidget.EditTrigger.NoEditTriggers)
    table.setShowGrid(False)


class DryRunDialog(QDialog):
    """Displays the exact RenamePlan object before committing."""

    def __init__(self, plan: RenamePlan, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.plan = plan
        self.setWindowTitle("Dry-Run Rename Plan")
        self.resize(860, 480)
        lay = QVBoxLayout(self)
        lay.setContentsMargins(16, 16, 16, 16)
        lay.setSpacing(10)

        counts = plan.counts
        summary = QLabel(
            f"Pending: {len(plan.pending_items)}  ·  Unchanged: {counts['unchanged']}  ·  "
            f"Exists: {counts['exists']}  ·  Duplicates: {counts['duplicate-name']}  ·  Missing: {counts['missing']}"
        )
        summary.setProperty("status", "muted")
        lay.addWidget(summary)

        table = QTableWidget(len(plan.items), 3)
        table.setHorizontalHeaderLabels(["Status", "Current", "Proposed"])
        _configure_dialog_table(table)
        hdr = table.horizontalHeader()
        hdr.setSectionResizeMode(0, QHeaderView.ResizeMode.Fixed)
        table.setColumnWidth(0, 110)
        hdr.setSectionResizeMode(1, QHeaderView.ResizeMode.Interactive)
        table.setColumnWidth(1, 260)
        hdr.setSectionResizeMode(2, QHeaderView.ResizeMode.Stretch)
        for r, item in enumerate(plan.items):
            table.setItem(r, 0, QTableWidgetItem(item.status))
            table.setItem(r, 1, QTableWidgetItem(os.path.basename(item.src_path)))
            table.setItem(r, 2, QTableWidgetItem(item.proposed_name))
        lay.addWidget(table, 1)

        footer = QHBoxLayout()
        footer.setSpacing(8)
        footer.addStretch(1)
        cancel_btn = DSButton("Cancel", variant="default", callback=self.reject)
        exec_btn = DSButton("Execute Rename", variant="primary", icon_name="check", callback=self.accept)
        exec_btn.setEnabled(len(plan.pending_items) > 0)
        footer.addWidget(cancel_btn)
        footer.addWidget(exec_btn)
        lay.addLayout(footer)


class HistoryDialog(QDialog):
    """Unified CommandJournal viewer supporting Undo and Re-apply."""

    def __init__(self, core: ClipRenamerCore, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.core = core
        self.setWindowTitle("Command Journal & History")
        self.resize(840, 480)
        lay = QVBoxLayout(self)
        lay.setContentsMargins(16, 16, 16, 16)
        lay.setSpacing(10)

        self.table = QTableWidget(0, 5)
        self.table.setObjectName("HistoryTable")
        self.table.setHorizontalHeaderLabels(["ID", "When", "Actor", "Kind / Summary", "State"])
        _configure_dialog_table(self.table)
        self.table.setSelectionMode(QTableWidget.SelectionMode.SingleSelection)
        hdr = self.table.horizontalHeader()
        hdr.setSectionResizeMode(0, QHeaderView.ResizeMode.Fixed)
        self.table.setColumnWidth(0, 56)
        hdr.setSectionResizeMode(1, QHeaderView.ResizeMode.Interactive)
        self.table.setColumnWidth(1, 170)
        hdr.setSectionResizeMode(2, QHeaderView.ResizeMode.Fixed)
        self.table.setColumnWidth(2, 70)
        hdr.setSectionResizeMode(3, QHeaderView.ResizeMode.Stretch)
        hdr.setSectionResizeMode(4, QHeaderView.ResizeMode.Fixed)
        self.table.setColumnWidth(4, 90)
        self.table.itemSelectionChanged.connect(self._update_buttons)
        lay.addWidget(self.table, 1)

        btn_row = QHBoxLayout()
        btn_row.setSpacing(8)
        self.undo_btn = DSButton("Undo Selected", variant="default", icon_name="undo", callback=self._undo_selected)
        self.redo_btn = DSButton("Re-apply Selected", variant="default", icon_name="redo", callback=self._redo_selected)
        close_btn = DSButton("Close", variant="default", callback=self.accept)
        btn_row.addWidget(self.undo_btn)
        btn_row.addWidget(self.redo_btn)
        btn_row.addStretch(1)
        btn_row.addWidget(close_btn)
        lay.addLayout(btn_row)

        self._entries: list[JournalEntry] = []
        self._refresh()

    def _refresh(self) -> None:
        self._entries = self.core.store.recent_journal(limit=100)
        self.table.setRowCount(len(self._entries))
        for r, e in enumerate(self._entries):
            for c, txt in enumerate([str(e.id), e.created_at, e.actor, f"[{e.kind}] {e.summary}", e.state]):
                self.table.setItem(r, c, QTableWidgetItem(txt))
        self._update_buttons()

    def _selected_id(self) -> int | None:
        rows = sorted({idx.row() for idx in self.table.selectedIndexes()})
        if len(rows) != 1:
            return None
        row = rows[0]
        return self._entries[row].id if 0 <= row < len(self._entries) else None

    def _update_buttons(self) -> None:
        has_sel = self._selected_id() is not None
        self.undo_btn.setEnabled(has_sel)
        self.redo_btn.setEnabled(has_sel)

    def _undo_selected(self) -> None:
        jid = self._selected_id()
        if jid is None:
            return
        self.core.store.undo(jid)
        self._refresh()

    def _redo_selected(self) -> None:
        jid = self._selected_id()
        if jid is None:
            return
        self.core.store.redo(jid)
        self._refresh()


class RelinkDialog(QDialog):
    """Single-row safe missing-file relinker (never aliases multi-select rows to one file)."""

    def __init__(self, core: ClipRenamerCore, missing_clips: Sequence[Clip], parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.core = core
        self._clips = list(missing_clips)
        self.setWindowTitle("Relink Missing Clips")
        self.resize(720, 380)
        lay = QVBoxLayout(self)
        lay.setContentsMargins(16, 16, 16, 16)
        lay.setSpacing(10)

        self.table = QTableWidget(len(self._clips), 2)
        self.table.setHorizontalHeaderLabels(["Clip ID", "Missing Path"])
        _configure_dialog_table(self.table)
        self.table.setSelectionMode(QTableWidget.SelectionMode.SingleSelection)
        hdr = self.table.horizontalHeader()
        hdr.setSectionResizeMode(0, QHeaderView.ResizeMode.Interactive)
        self.table.setColumnWidth(0, 130)
        hdr.setSectionResizeMode(1, QHeaderView.ResizeMode.Stretch)
        for r, c in enumerate(self._clips):
            self.table.setItem(r, 0, QTableWidgetItem(c.clip_id))
            self.table.setItem(r, 1, QTableWidgetItem(c.current_path))
        lay.addWidget(self.table, 1)

        row = QHBoxLayout()
        row.setSpacing(8)
        locate_btn = DSButton(
            "Locate Selected File...", variant="primary", icon_name="folder", callback=self._locate_selected
        )
        close_btn = DSButton("Close", variant="default", callback=self.accept)
        row.addWidget(locate_btn)
        row.addStretch(1)
        row.addWidget(close_btn)
        lay.addLayout(row)

    def _locate_selected(self) -> None:
        r = self.table.currentRow()
        if not (0 <= r < len(self._clips)):
            return
        clip = self._clips[r]
        picked, _ = QFileDialog.getOpenFileName(self, f"Locate {clip.filename}")
        if picked:
            self.core.store.relink_clip(clip.clip_id, picked)
            self.table.setItem(r, 1, QTableWidgetItem(f"[Relinked] {picked}"))


class TemplateDialog(QDialog):
    """Edit the active workspace's naming template preset and pattern with token chips & live preview."""

    _SAMPLE_CLIP = Clip(
        clip_id="cr_1a2b3c4d5e",
        current_path="/samples/Fighter_2024.mkv",
        original_path="/samples/Fighter_2024.mkv",
        original_basename="Fighter_2024",
        filename="Fighter_2024.mkv",
        movie_title="Fighter",
        year=2024,
        resolution="2160p",
        media_format="HDR10+",
        source="WEB-DL",
        cast=("HN1",),
        scene_tag="Rooftop",
    )
    _TOKEN_CHIPS = ("{movie:dot}", "{year}", "{resolution}", "{media_format}", "{source}", "{cast}", "{scene:dot}")

    def __init__(self, core: ClipRenamerCore, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.core = core
        self.setWindowTitle("Naming Template")
        self.resize(660, 330)
        lay = QVBoxLayout(self)
        lay.setContentsMargins(16, 16, 16, 16)
        lay.setSpacing(10)

        self.preset_combo = QComboBox()
        all_presets = {**FACTORY_PRESETS, **core.config.custom_templates}
        for name in all_presets:
            self.preset_combo.addItem(name)
        cur = core.store.workspace.recipe
        idx = self.preset_combo.findText(cur.template_preset)
        if idx >= 0:
            self.preset_combo.setCurrentIndex(idx)

        self.pattern_edit = QLineEdit(cur.template_pattern)
        self.pattern_edit.setObjectName("TemplatePatternEdit")
        self.preset_combo.currentTextChanged.connect(
            lambda n: self.pattern_edit.setText(all_presets.get(n, cur.template_pattern))
        )
        self.pattern_edit.textChanged.connect(self._update_preview)

        lay.addWidget(QLabel("Preset"))
        lay.addWidget(self.preset_combo)
        lay.addWidget(QLabel("Pattern (always ends with .{clip_id}{ext})"))
        lay.addWidget(self.pattern_edit)

        chips_row = QWidget()
        chips_flow = DSFlowLayout(chips_row, margin=0, h_spacing=6, v_spacing=6)
        for tok in self._TOKEN_CHIPS:
            chip = QPushButton(tok)
            chip.setProperty("class", "token-chip")
            chip.clicked.connect(lambda _c=False, t=tok: self._insert_token(t))
            chips_flow.addWidget(chip)
        lay.addWidget(chips_row)

        preview_card = QFrame()
        preview_card.setObjectName("TemplatePreviewCard")
        pv_lay = QVBoxLayout(preview_card)
        pv_lay.setContentsMargins(12, 10, 12, 10)
        pv_lay.setSpacing(4)
        pv_title = QLabel("LIVE SAMPLE PREVIEW")
        pv_title.setObjectName("TemplatePreviewTitle")
        self.sample_preview = QLabel("")
        self.sample_preview.setObjectName("TemplatePreviewResult")
        self.sample_preview.setWordWrap(True)
        pv_lay.addWidget(pv_title)
        pv_lay.addWidget(self.sample_preview)
        lay.addWidget(preview_card)

        footer = QHBoxLayout()
        footer.setSpacing(8)
        footer.addStretch(1)
        cancel_btn = DSButton("Cancel", variant="default", callback=self.reject)
        ok_btn = DSButton("OK", variant="primary", icon_name="check", callback=self._save)
        footer.addWidget(cancel_btn)
        footer.addWidget(ok_btn)
        lay.addLayout(footer)

        self._update_preview()

    def _insert_token(self, token: str) -> None:
        self.pattern_edit.insert(token)
        self.pattern_edit.setFocus()

    def _update_preview(self) -> None:
        pat = self.pattern_edit.text().strip() or self.core.store.workspace.recipe.template_pattern
        self.sample_preview.setText(TemplateEngine.render(self._SAMPLE_CLIP, pat))

    def _save(self) -> None:
        cur = self.core.store.workspace.recipe
        self.core.store.update_recipe(
            RenameOptions(
                template_pattern=self.pattern_edit.text().strip() or cur.template_pattern,
                template_preset=self.preset_combo.currentText(),
                collision_strategy=cur.collision_strategy,
                generate_nfo=cur.generate_nfo,
                include_media_format=cur.include_media_format,
            )
        )
        self.accept()


class TmdbTokenDialog(QDialog):
    """Configure TMDB Read Access Token (OS keyring) and optional Cloudflare Worker proxy URL."""

    def __init__(self, core: ClipRenamerCore, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.core = core
        self.setWindowTitle("TMDB Credentials & Worker Gateway")
        self.resize(540, 220)
        lay = QVBoxLayout(self)
        lay.setContentsMargins(16, 16, 16, 16)
        lay.setSpacing(10)

        self.token_edit = QLineEdit(get_keyring_token())
        self.token_edit.setEchoMode(QLineEdit.EchoMode.Password)
        self.toggle_btn = DSButton("Show", variant="default")
        self.toggle_btn.setCheckable(True)
        self.toggle_btn.toggled.connect(self._toggle_token_visibility)

        tok_row = QHBoxLayout()
        tok_row.setSpacing(6)
        tok_row.addWidget(self.token_edit, 1)
        tok_row.addWidget(self.toggle_btn)

        self.proxy_edit = QLineEdit(core.config.tmdb_proxy_url)
        self.proxy_edit.setPlaceholderText("https://your-worker.workers.dev (optional)")

        lay.addWidget(QLabel("TMDB Read Access Token (stored in OS keyring)"))
        lay.addLayout(tok_row)
        lay.addWidget(QLabel("Cloudflare Worker Gateway URL (optional)"))
        lay.addWidget(self.proxy_edit)

        footer = QHBoxLayout()
        footer.setSpacing(8)
        footer.addStretch(1)
        cancel_btn = DSButton("Cancel", variant="default", callback=self.reject)
        save_btn = DSButton("Save", variant="primary", icon_name="save", callback=self._save)
        footer.addWidget(cancel_btn)
        footer.addWidget(save_btn)
        lay.addLayout(footer)

    def _toggle_token_visibility(self, visible: bool) -> None:
        self.token_edit.setEchoMode(QLineEdit.EchoMode.Normal if visible else QLineEdit.EchoMode.Password)
        self.toggle_btn.setText("Hide" if visible else "Show")

    def _save(self) -> None:
        save_keyring_token(self.token_edit.text())
        self.core.config.tmdb_proxy_url = self.proxy_edit.text().strip()
        self.core.settings_store.save(self.core.config)
        self.accept()


class McpSetupDialog(QDialog):
    """Local MCP setup dialog forwarding the active Data Directory cleanly (fixes Portable Mode bug)."""

    def __init__(self, core: ClipRenamerCore, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.core = core
        self.setWindowTitle("Local AI / MCP Setup")
        self.resize(640, 380)
        lay = QVBoxLayout(self)
        lay.setContentsMargins(16, 16, 16, 16)
        lay.setSpacing(10)

        dir_lbl = QLabel(f"Active Data Directory: {core.data_dir.root}")
        dir_lbl.setWordWrap(True)
        dir_lbl.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
        lay.addWidget(dir_lbl)

        snippet = run_mcp_setup(data_dir=core.data_dir.root, print_only=True)["snippet"]
        self.preview = QPlainTextEdit(json.dumps(snippet, indent=2))
        self.preview.setObjectName("McpJsonPreview")
        self.preview.setReadOnly(True)
        lay.addWidget(self.preview, 1)

        row = QHBoxLayout()
        row.setSpacing(8)
        cfg_btn = DSButton("Configure Local Clients", variant="primary", icon_name="sparkles", callback=self._configure)
        copy_btn = DSButton("Copy JSON", variant="default", icon_name="copy", callback=self._copy_json)
        verify_btn = DSButton("Verify Server", variant="default", icon_name="refresh", callback=self._verify)
        close_btn = DSButton("Close", variant="default", callback=self.accept)
        row.addWidget(cfg_btn)
        row.addWidget(copy_btn)
        row.addWidget(verify_btn)
        row.addStretch(1)
        row.addWidget(close_btn)
        lay.addLayout(row)

    def _copy_json(self) -> None:
        QApplication.clipboard().setText(self.preview.toPlainText())

    def _verify(self) -> None:
        res = verify_stdio_connection(self.core.data_dir.root)
        if res.get("ok"):
            QMessageBox.information(self, "MCP Verify", "Stdio MCP server initialize handshake succeeded.")
        else:
            QMessageBox.warning(self, "MCP Verify Failed", str(res.get("error") or res.get("stderr") or "Failed"))

    def _configure(self) -> None:
        res = run_mcp_setup(client="all", data_dir=self.core.data_dir.root)
        QMessageBox.information(
            self, "MCP Configured", f"Updated clients: {', '.join(res.get('configured', {}).keys())}"
        )


class AboutDialog(QDialog):
    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setWindowTitle(f"About {APP_NAME}")
        self.resize(440, 170)
        lay = QVBoxLayout(self)
        lay.setContentsMargins(16, 16, 16, 16)
        lay.setSpacing(8)

        hdr = QHBoxLayout()
        hdr.setSpacing(12)
        mark = get_brand_mark_pixmap(size=48)
        if mark is not None:
            icon_lbl = QLabel()
            icon_lbl.setPixmap(mark)
            hdr.addWidget(icon_lbl, 0, Qt.AlignmentFlag.AlignTop)

        title_col = QVBoxLayout()
        title_col.setSpacing(2)
        title_lbl = QLabel(APP_NAME)
        title_lbl.setProperty("class", "section-title")
        ver_lbl = QLabel(f"Version {APP_VERSION}")
        ver_lbl.setObjectName("AboutVersionLabel")
        title_col.addWidget(title_lbl)
        title_col.addWidget(ver_lbl)
        hdr.addLayout(title_col, 1)
        lay.addLayout(hdr)

        desc = QLabel("Clean-slate deep-module architecture with SQLite workspaces, Model/View table, and local MCP.")
        desc.setWordWrap(True)
        lay.addWidget(desc)
        lay.addStretch(1)

        footer = QHBoxLayout()
        footer.addStretch(1)
        ok_btn = DSButton("OK", variant="primary", callback=self.accept)
        footer.addWidget(ok_btn)
        lay.addLayout(footer)
