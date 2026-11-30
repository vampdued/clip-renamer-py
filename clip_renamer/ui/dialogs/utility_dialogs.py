"""Lean utility dialogs: DryRun, History (CommandJournal), Relink, Templates, TMDB Token, MCP Setup, About."""

from __future__ import annotations

import json
import os
from collections.abc import Callable, Sequence

from PySide6.QtCore import Qt, QTimer
from PySide6.QtWidgets import (
    QApplication,
    QFileDialog,
    QHBoxLayout,
    QHeaderView,
    QLabel,
    QLineEdit,
    QMessageBox,
    QPlainTextEdit,
    QTableWidget,
    QTableWidgetItem,
    QVBoxLayout,
    QWidget,
)

from clip_renamer.adapters.mcp_setup import run_mcp_setup, verify_stdio_connection
from clip_renamer.adapters.tmdb_http import get_keyring_token, save_keyring_token
from clip_renamer.core.facade import ClipRenamerCore
from clip_renamer.design_system import (
    DSButton,
    DSComboBox,
    DSDialog,
    DSFlowLayout,
    DSFrame,
    DSLineEdit,
    SpatialTokens,
    get_brand_mark_pixmap,
)
from clip_renamer.domain.clip import Clip, JournalEntry, RenameOptions, RenamePlan
from clip_renamer.domain.template import FACTORY_PRESETS, TemplateEngine
from clip_renamer.ui.copy_format import (
    format_actor,
    format_client_names,
    format_journal_kind,
    format_journal_state,
    format_local_timestamp,
    format_plan_status,
)
from clip_renamer.version import APP_NAME, APP_VERSION


def _configure_dialog_table(table: QTableWidget) -> None:
    vh = table.verticalHeader()
    vh.setVisible(False)
    vh.setDefaultSectionSize(SpatialTokens().ROW_HEIGHT)
    table.setSelectionBehavior(QTableWidget.SelectionBehavior.SelectRows)
    table.setEditTriggers(QTableWidget.EditTrigger.NoEditTriggers)
    table.setShowGrid(False)


class DryRunDialog(DSDialog):
    """Displays the exact RenamePlan object before committing."""

    def __init__(self, plan: RenamePlan, parent: QWidget | None = None) -> None:
        counts = plan.counts
        super().__init__(
            title="Review Rename Plan",
            subtitle=(
                f"Ready: {len(plan.pending_items)} · Unchanged: {counts['unchanged']} · "
                f"Conflicts: {counts['exists']} · Duplicates: {counts['duplicate-name']} · Missing: {counts['missing']}"
            ),
            icon_name="rename",
            parent=parent,
        )
        self.plan = plan
        self.set_preferred_size(880, 520)

        table = QTableWidget(len(plan.items), 3)
        table.setHorizontalHeaderLabels(["Status", "Current Filename", "New Filename"])
        _configure_dialog_table(table)
        hdr = table.horizontalHeader()
        hdr.setSectionResizeMode(0, QHeaderView.ResizeMode.Fixed)
        table.setColumnWidth(0, 110)
        hdr.setSectionResizeMode(1, QHeaderView.ResizeMode.Interactive)
        table.setColumnWidth(1, 260)
        hdr.setSectionResizeMode(2, QHeaderView.ResizeMode.Stretch)
        for r, item in enumerate(plan.items):
            table.setItem(r, 0, QTableWidgetItem(format_plan_status(item.status)))
            table.setItem(r, 1, QTableWidgetItem(os.path.basename(item.src_path)))
            table.setItem(r, 2, QTableWidgetItem(item.proposed_name))
        self.content_layout.addWidget(table, 1)

        self.add_action_button("Cancel", variant="default", callback=self.reject)
        pending_count = len(plan.pending_items)
        exec_label = (
            f"Rename {pending_count} {'Clip' if pending_count == 1 else 'Clips'}" if pending_count else "Rename Clips"
        )
        exec_btn = DSButton(exec_label, variant="primary", icon_name="check", callback=self.accept)
        exec_btn.setEnabled(pending_count > 0)
        exec_btn.setToolTip(
            f"Rename {pending_count} {'clip' if pending_count == 1 else 'clips'} on disk"
            if pending_count > 0
            else "No pending renames in current plan"
        )
        exec_btn.setAccessibleName("Execute Rename")
        self.footer_layout.addWidget(exec_btn)


class HistoryDialog(DSDialog):
    """Unified CommandJournal viewer supporting Undo and Re-apply."""

    def __init__(self, core: ClipRenamerCore, parent: QWidget | None = None) -> None:
        super().__init__(
            title="History",
            subtitle="Undo or re-apply recent workspace edits and renames",
            icon_name="history",
            parent=parent,
        )
        self.core = core
        self.set_preferred_size(860, 520)

        self.table = QTableWidget(0, 5)
        self.table.setObjectName("HistoryTable")
        self.table.setHorizontalHeaderLabels(["ID", "When", "Source", "Action", "State"])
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
        self.content_layout.addWidget(self.table, 1)

        self.undo_btn = DSButton("Undo Selected", variant="default", icon_name="undo", callback=self._undo_selected)
        self.redo_btn = DSButton("Re-apply Selected", variant="default", icon_name="redo", callback=self._redo_selected)
        self.footer_layout.insertWidget(0, self.undo_btn)
        self.footer_layout.insertWidget(1, self.redo_btn)
        self.add_action_button("Close", variant="default", callback=self.accept)

        self._entries: list[JournalEntry] = []
        self._refresh()

    def _refresh(self) -> None:
        self._entries = self.core.store.recent_journal(limit=100)
        self.table.setRowCount(len(self._entries))
        for r, e in enumerate(self._entries):
            row_vals = [
                str(e.id),
                format_local_timestamp(e.created_at),
                format_actor(e.actor),
                f"{format_journal_kind(e.kind)}: {e.summary}",
                format_journal_state(e.state),
            ]
            for c, txt in enumerate(row_vals):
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
        self.undo_btn.setToolTip("Undo the selected action" if has_sel else "Select an action first")
        self.redo_btn.setToolTip("Re-apply the selected action" if has_sel else "Select an action first")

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
        entry = self.core.journal_repo.get(jid)
        if entry and entry.kind == "rename_batch":
            ans = QMessageBox.question(
                self,
                "Re-apply Rename Batch",
                "Re-apply this rename batch on disk? Files will be moved back to their renamed paths.",
            )
            if ans != QMessageBox.StandardButton.Yes:
                return
        self.core.store.redo(jid)
        self._refresh()


class RelinkDialog(DSDialog):
    """Single-row safe missing-file relinker (never aliases multi-select rows to one file)."""

    def __init__(self, core: ClipRenamerCore, missing_clips: Sequence[Clip], parent: QWidget | None = None) -> None:
        super().__init__(
            title="Relink Missing Clips",
            subtitle="Locate missing source files one clip at a time",
            icon_name="link",
            parent=parent,
        )
        self.core = core
        self._clips = list(missing_clips)
        self.set_preferred_size(740, 420)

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
        self.content_layout.addWidget(self.table, 1)

        locate_btn = DSButton("Locate File…", variant="primary", icon_name="folder", callback=self._locate_selected)
        self.footer_layout.insertWidget(0, locate_btn)
        self.add_action_button("Close", variant="default", callback=self.accept)

    def _locate_selected(self) -> None:
        r = self.table.currentRow()
        if not (0 <= r < len(self._clips)):
            return
        clip = self._clips[r]
        picked, _ = QFileDialog.getOpenFileName(self, f"Locate {clip.filename}")
        if picked:
            self.core.store.relink_clip(clip.clip_id, picked)
            self.table.setItem(r, 1, QTableWidgetItem(f"Relinked: {picked}"))


class TemplateDialog(DSDialog):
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
        platform="NF",
        standard="WEB-DL",
        cast=("TMDB101",),
        scene_tag="Rooftop",
    )
    _TOKEN_CHIPS = (
        "{movie:dot}",
        "{year}",
        "{resolution}",
        "{media_format}",
        "{platform}",
        "{standard}",
        "{cast}",
        "{scene:dot}",
    )

    def __init__(self, core: ClipRenamerCore, parent: QWidget | None = None) -> None:
        super().__init__(
            title="Naming Template",
            subtitle="Choose how renamed filenames are formatted. Clip IDs stay preserved.",
            icon_name="template",
            parent=parent,
        )
        self.core = core
        self.set_preferred_size(680, 420)

        self.preset_combo = DSComboBox()
        all_presets = {**FACTORY_PRESETS, **core.config.custom_templates}
        for name in all_presets:
            self.preset_combo.addItem(name)
        cur = core.store.workspace.recipe
        idx = self.preset_combo.findText(cur.template_preset)
        if idx >= 0:
            self.preset_combo.setCurrentIndex(idx)

        self.pattern_edit = DSLineEdit()
        self.pattern_edit.setText(cur.template_pattern)
        self.pattern_edit.setObjectName("TemplatePatternEdit")
        self.preset_combo.currentTextChanged.connect(
            lambda n: self.pattern_edit.setText(all_presets.get(n, cur.template_pattern))
        )
        self.pattern_edit.textChanged.connect(self._update_preview)

        self.content_layout.addWidget(QLabel("Preset"))
        self.content_layout.addWidget(self.preset_combo)
        self.content_layout.addWidget(QLabel("Filename Pattern (Clip ID and extension are always appended)"))
        self.content_layout.addWidget(self.pattern_edit)

        chips_row = QWidget()
        chips_flow = DSFlowLayout(chips_row, margin=0, h_spacing=6, v_spacing=6)
        for tok in self._TOKEN_CHIPS:
            chip = DSButton(tok)
            chip.setProperty("class", "token-chip")
            chip.setToolTip(f"Insert {tok} token at cursor")
            chip.clicked.connect(lambda _c=False, t=tok: self._insert_token(t))
            chips_flow.addWidget(chip)
        self.content_layout.addWidget(chips_row)

        preview_card = DSFrame(radius=float(SpatialTokens.RADIUS_LG))
        preview_card.setObjectName("TemplatePreviewCard")
        pv_lay = QVBoxLayout(preview_card)
        pv_lay.setContentsMargins(12, 10, 12, 10)
        pv_lay.setSpacing(4)
        pv_title = QLabel("LIVE SAMPLE PREVIEW")
        pv_title.setObjectName("TemplatePreviewTitle")
        self.sample_preview = QLabel("")
        self.sample_preview.setObjectName("TemplatePreviewResult")
        self.sample_preview.setMinimumHeight(40)
        self.sample_preview.setWordWrap(True)
        pv_lay.addWidget(pv_title)
        pv_lay.addWidget(self.sample_preview)
        self.content_layout.addWidget(preview_card)

        self.add_action_button("Cancel", variant="default", callback=self.reject)
        ok_btn = DSButton("Save Template", variant="primary", icon_name="check", callback=self._save)
        self.footer_layout.addWidget(ok_btn)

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


class TmdbTokenDialog(DSDialog):
    """Configure TMDB Read Access Token (OS keyring) and optional Cloudflare Worker proxy URL."""

    def __init__(self, core: ClipRenamerCore, parent: QWidget | None = None) -> None:
        super().__init__(
            title="TMDB Credentials & Worker Gateway",
            subtitle="Credentials are stored securely in your OS keyring.",
            icon_name="globe",
            parent=parent,
        )
        self.core = core
        self.set_preferred_size(560, 310)

        self.token_edit = DSLineEdit()
        self.token_edit.setText(get_keyring_token())
        self.token_edit.setEchoMode(QLineEdit.EchoMode.Password)
        self.token_edit.setAccessibleName("TMDB Read Access Token")
        self.toggle_btn = DSButton("Show", variant="default")
        self.toggle_btn.setCheckable(True)
        self.toggle_btn.setToolTip("Show or hide TMDB token")
        self.toggle_btn.setAccessibleName("Toggle TMDB token visibility")
        self.toggle_btn.toggled.connect(self._toggle_token_visibility)

        tok_row = QHBoxLayout()
        tok_row.setSpacing(6)
        tok_row.addWidget(self.token_edit, 1)
        tok_row.addWidget(self.toggle_btn)

        self.proxy_edit = DSLineEdit(placeholder="https://your-worker.workers.dev")
        self.proxy_edit.setText(core.config.tmdb_proxy_url)
        self.proxy_edit.setAccessibleName("Cloudflare Worker Gateway URL")

        self.content_layout.addWidget(QLabel("TMDB Read Access Token"))
        self.content_layout.addLayout(tok_row)
        self.content_layout.addWidget(QLabel("Proxy URL (optional)"))
        self.content_layout.addWidget(self.proxy_edit)

        self.add_action_button("Cancel", variant="default", callback=self.reject)
        save_btn = DSButton("Save", variant="primary", icon_name="save", callback=self._save)
        self.footer_layout.addWidget(save_btn)

    def _toggle_token_visibility(self, visible: bool) -> None:
        self.token_edit.setEchoMode(QLineEdit.EchoMode.Normal if visible else QLineEdit.EchoMode.Password)
        self.toggle_btn.setText("Hide" if visible else "Show")

    def _save(self) -> None:
        save_keyring_token(self.token_edit.text())
        self.core.config.tmdb_proxy_url = self.proxy_edit.text().strip()
        self.core.settings_store.save(self.core.config)
        self.accept()


class McpSetupDialog(DSDialog):
    """Local MCP setup dialog forwarding the active Data Directory cleanly (fixes Portable Mode bug)."""

    def __init__(self, core: ClipRenamerCore, parent: QWidget | None = None) -> None:
        super().__init__(
            title="Local AI / MCP Setup",
            subtitle="Connect local AI clients to your active Data Folder",
            icon_name="sparkles",
            parent=parent,
        )
        self.core = core
        self.set_preferred_size(680, 440)

        dir_lbl = QLabel(f"Data Folder: {core.data_dir.root}")
        dir_lbl.setWordWrap(True)
        dir_lbl.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
        self.content_layout.addWidget(dir_lbl)

        snippet = run_mcp_setup(data_dir=core.data_dir.root, print_only=True)["snippet"]
        self.preview = QPlainTextEdit(json.dumps(snippet, indent=2))
        self.preview.setObjectName("McpJsonPreview")
        self.preview.setReadOnly(True)
        self.content_layout.addWidget(self.preview, 1)

        cfg_btn = DSButton("Configure Local Clients", variant="primary", icon_name="sparkles", callback=self._configure)
        self.copy_btn = DSButton("Copy JSON", variant="default", icon_name="copy", callback=self._copy_json)
        copy_btn = self.copy_btn
        verify_btn = DSButton("Verify Server", variant="default", icon_name="refresh", callback=self._verify)
        self.footer_layout.insertWidget(0, cfg_btn)
        self.footer_layout.insertWidget(1, copy_btn)
        self.footer_layout.insertWidget(2, verify_btn)
        self.add_action_button("Close", variant="default", callback=self.accept)

    def _copy_json(self) -> None:
        QApplication.clipboard().setText(self.preview.toPlainText())
        self.copy_btn.setText("Copied!")
        QTimer.singleShot(1500, lambda: self.copy_btn.setText("Copy JSON"))

    def _verify(self) -> None:
        res = verify_stdio_connection(self.core.data_dir.root)
        if res.get("ok"):
            QMessageBox.information(
                self, "Connection Verified", "Connection verified. Your local AI client can connect to Clip Renamer."
            )
        else:
            QMessageBox.warning(
                self,
                "Verification Failed",
                str(res.get("error") or res.get("stderr") or "Unable to connect to the local MCP server."),
            )

    def _configure(self) -> None:
        res = run_mcp_setup(client="all", data_dir=self.core.data_dir.root)
        QMessageBox.information(
            self, "Clients Configured", f"Updated: {format_client_names(list(res.get('configured', {}).keys()))}"
        )


class AboutDialog(DSDialog):
    def __init__(
        self,
        parent: QWidget | None = None,
        *,
        on_check_updates: Callable[[], None] | None = None,
    ) -> None:
        super().__init__(title="", parent=parent)
        self.setWindowTitle(f"About {APP_NAME}")
        self.set_preferred_size(460, 220)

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
        self.content_layout.addLayout(hdr)

        desc = QLabel(
            "Fast batch video clip organizer with TMDB cast matching, custom naming templates, and local AI copilot support."
        )
        desc.setWordWrap(True)
        self.content_layout.addWidget(desc)
        self.content_layout.addStretch(1)

        if on_check_updates is not None:

            def _trigger_updates() -> None:
                self.accept()
                on_check_updates()

            self.check_updates_btn = self.add_action_button(
                "Check for Updates…", variant="default", callback=_trigger_updates
            )
        self.add_action_button("OK", variant="primary", callback=self.accept)
