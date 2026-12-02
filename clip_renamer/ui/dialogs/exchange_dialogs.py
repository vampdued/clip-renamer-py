"""Dialogs for Data Backup / Restore and Portable Exchange Export / Import."""

from __future__ import annotations

from collections.abc import Callable, Sequence
from typing import Any

from PySide6.QtWidgets import (
    QCheckBox,
    QFileDialog,
    QFormLayout,
    QHBoxLayout,
    QLabel,
    QMessageBox,
    QPlainTextEdit,
    QVBoxLayout,
    QWidget,
)

from clip_renamer.core.exchange import ALL_EXCHANGE_SECTIONS
from clip_renamer.core.facade import ClipRenamerCore
from clip_renamer.design_system import DSButton, DSComboBox, DSDialog, DSFrame, DSLineEdit, SpatialTokens
from clip_renamer.ui.copy_format import humanize_error, plural


def _format_import_report(report: dict[str, Any]) -> str:
    prefix = "Dry-run preview (no changes written):" if report.get("dry_run") else "Import complete:"
    a = report.get("actresses", {})
    c = report.get("clips", {})
    t = report.get("templates", {})
    w = report.get("workspaces", {})
    lines = [
        prefix,
        (
            f"  Cast: +{a.get('imported', 0)} new, {a.get('merged', 0)} merged, "
            f"{a.get('overwritten', 0)} overwritten, {a.get('skipped', 0)} skipped, "
            f"{len(a.get('conflicts', []))} conflicts"
        ),
        (
            f"  Clips: +{c.get('imported', 0)} new ({c.get('missing_marked', 0)} marked missing), "
            f"{c.get('updated', 0)} updated, {c.get('skipped', 0)} skipped, "
            f"{len(c.get('conflicts', []))} conflicts"
        ),
        (
            f"  Templates: +{t.get('imported', 0)} new, {t.get('overwritten', 0)} overwritten, "
            f"{t.get('skipped', 0)} skipped"
        ),
        (
            f"  Workspaces: +{w.get('imported', 0)} new, {w.get('renamed', 0)} renamed, "
            f"{w.get('overwritten', 0)} overwritten, {w.get('skipped', 0)} skipped"
        ),
    ]
    for conflict in a.get("conflicts", [])[:5]:
        lines.append(
            f"  [Cast conflict] {conflict.get('code')} / {conflict.get('canonical_name')}: {conflict.get('reason')}"
        )
    for conflict in c.get("conflicts", [])[:5]:
        lines.append(f"  [Clip conflict] {conflict.get('clip_id')}: {conflict.get('reason')}")
    for unresolved in w.get("unresolved_clips", [])[:5]:
        lines.append(
            f"  [Workspace] '{unresolved.get('workspace')}' skipped {len(unresolved.get('missing_clip_ids', []))} missing clip IDs"
        )
    return "\n".join(lines)


class BackupDialog(DSDialog):
    """Create a hot-consistent .zip Data Backup of clip_renamer.db and settings.json."""

    def __init__(self, core: ClipRenamerCore, parent: QWidget | None = None) -> None:
        super().__init__(
            title="Backup Data",
            subtitle="Save a point-in-time snapshot of your database and settings",
            icon_name="save",
            parent=parent,
        )
        self.core = core
        self.set_preferred_size(560, 260)

        card = DSFrame(radius=float(SpatialTokens.RADIUS_MD))
        lay = QVBoxLayout(card)
        lay.setContentsMargins(14, 12, 14, 12)
        lay.setSpacing(10)

        info = QLabel(
            "Creates a compressed .zip backup containing a consistent copy of clip_renamer.db, "
            "settings.json, and a manifest. TMDB API credentials stay in your OS keyring and are never included."
        )
        info.setWordWrap(True)
        lay.addWidget(info)

        self.include_media_cb = QCheckBox("Include cached media (TMDB photos and clip thumbnails)")
        self.include_media_cb.setChecked(False)
        lay.addWidget(self.include_media_cb)
        self.content_layout.addWidget(card)

        self.add_action_button("Cancel", variant="default", callback=self.reject)
        self.backup_btn = DSButton("Create Backup…", variant="primary", icon_name="save", callback=self._run_backup)
        self.footer_layout.addWidget(self.backup_btn)

    def _run_backup(self) -> None:
        path, _ = QFileDialog.getSaveFileName(
            self,
            "Save Data Backup",
            "clip-renamer-backup.zip",
            "Backup Archives (*.zip)",
        )
        if not path:
            return
        if not path.lower().endswith(".zip"):
            path = f"{path}.zip"
        try:
            res = self.core.invoke_command(
                "backup.create",
                output_path=path,
                include_media=self.include_media_cb.isChecked(),
            )
        except Exception as exc:
            QMessageBox.warning(self, "Backup Failed", humanize_error(exc))
            return
        counts = res.get("counts", {})
        QMessageBox.information(
            self,
            "Backup Saved",
            (
                f"Saved backup to:\n{res['output_path']}\n\n"
                f"{plural(counts.get('clips', 0), 'clip')}, "
                f"{plural(counts.get('actresses', 0), 'cast member')}, "
                f"{plural(counts.get('workspaces', 0), 'workspace')}."
            ),
        )
        self.accept()


class RestoreBackupDialog(DSDialog):
    """Restore the Data Directory from a previously created .zip Data Backup."""

    def __init__(
        self,
        core: ClipRenamerCore,
        *,
        on_restored: Callable[[], None] | None = None,
        parent: QWidget | None = None,
    ) -> None:
        super().__init__(
            title="Restore Backup",
            subtitle="Replace your active database and settings from a backup archive",
            icon_name="import",
            parent=parent,
        )
        self.core = core
        self._on_restored = on_restored
        self.set_preferred_size(580, 290)

        ctrl_h = SpatialTokens().CONTROL_HEIGHT
        row = QHBoxLayout()
        row.setSpacing(8)
        self.path_edit = DSLineEdit()
        self.path_edit.setFixedHeight(ctrl_h)
        self.path_edit.setPlaceholderText("Select a .zip Data Backup archive…")
        browse_btn = DSButton("Browse…", variant="default", icon_name="folder", callback=self._browse)
        browse_btn.setFixedHeight(ctrl_h)
        row.addWidget(self.path_edit, 1)
        row.addWidget(browse_btn)
        self.content_layout.addLayout(row)

        self.restore_media_cb = QCheckBox("Restore cached media if included in backup")
        self.restore_media_cb.setChecked(True)
        self.content_layout.addWidget(self.restore_media_cb)

        note = QLabel(
            "Restoring replaces your current database and settings without merging. "
            "Automatic .pre_restore.bak safety copies are saved in your Data Directory first."
        )
        note.setProperty("status", "muted")
        note.setWordWrap(True)
        self.content_layout.addWidget(note)

        self.add_action_button("Cancel", variant="default", callback=self.reject)
        self.restore_btn = DSButton("Restore Backup", variant="danger", icon_name="import", callback=self._run_restore)
        self.footer_layout.addWidget(self.restore_btn)

    def _browse(self) -> None:
        path, _ = QFileDialog.getOpenFileName(
            self,
            "Select Data Backup",
            "",
            "Backup Archives (*.zip)",
        )
        if path:
            self.path_edit.setText(path)

    def _run_restore(self) -> None:
        path = self.path_edit.text().strip()
        if not path:
            QMessageBox.warning(self, "Missing File", "Choose a backup .zip file first.")
            return
        ans = QMessageBox.question(
            self,
            "Confirm Restore",
            "Replace the active Clip Renamer database and settings with this backup?\n\n"
            "Safety copies (.pre_restore.bak) will be created before replacing.",
        )
        if ans != QMessageBox.StandardButton.Yes:
            return
        try:
            res = self.core.invoke_command(
                "backup.restore",
                confirm=True,
                input_path=path,
                restore_media=self.restore_media_cb.isChecked(),
            )
        except Exception as exc:
            QMessageBox.warning(self, "Restore Failed", humanize_error(exc))
            return
        if self._on_restored is not None:
            self._on_restored()
        counts = res.get("counts", {})
        QMessageBox.information(
            self,
            "Restore Complete",
            (
                f"Restored {plural(counts.get('clips', 0), 'clip')}, "
                f"{plural(counts.get('actresses', 0), 'cast member')}, "
                f"and {plural(counts.get('workspaces', 0), 'workspace')}."
            ),
        )
        self.accept()


class ExportExchangeDialog(DSDialog):
    """Export Cast, Clips, Templates, and/or Workspaces to Portable Exchange JSON or CSV."""

    def __init__(
        self,
        core: ClipRenamerCore,
        *,
        default_sections: Sequence[str] = ALL_EXCHANGE_SECTIONS,
        default_scope: str = "all",
        selected_clip_ids: Sequence[str] = (),
        parent: QWidget | None = None,
    ) -> None:
        super().__init__(
            title="Export Data",
            subtitle="Share or reuse Cast, Clips, Templates, and Workspaces in JSON or CSV",
            icon_name="save",
            parent=parent,
        )
        self.core = core
        self.selected_clip_ids = list(selected_clip_ids)
        self.set_preferred_size(580, 390)

        sec_set = {s.lower() for s in default_sections}
        card = DSFrame(radius=float(SpatialTokens.RADIUS_MD))
        sec_lay = QVBoxLayout(card)
        sec_lay.setContentsMargins(14, 12, 14, 12)
        sec_lay.setSpacing(6)
        sec_lay.addWidget(QLabel("Datasets to include:"))

        self.cb_actresses = QCheckBox("Cast Directory (names, codes, aliases, TMDB IDs)")
        self.cb_actresses.setChecked("actresses" in sec_set)
        self.cb_clips = QCheckBox("Clips & Cast Assignments (includes inline resolved cast names)")
        self.cb_clips.setChecked("clips" in sec_set)
        self.cb_templates = QCheckBox("Custom Naming Templates")
        self.cb_templates.setChecked("templates" in sec_set)
        self.cb_workspaces = QCheckBox("Workspaces & Recipes")
        self.cb_workspaces.setChecked("workspaces" in sec_set)
        for cb in (self.cb_actresses, self.cb_clips, self.cb_templates, self.cb_workspaces):
            cb.toggled.connect(self._sync_controls)
            sec_lay.addWidget(cb)
        self.content_layout.addWidget(card)

        form = QFormLayout()
        form.setSpacing(10)
        ctrl_h = SpatialTokens().CONTROL_HEIGHT

        self.format_combo = DSComboBox()
        self.format_combo.setFixedHeight(ctrl_h)
        self.format_combo.addItem("Portable Exchange JSON (.json)", "json")
        self.format_combo.addItem("CSV Table (.csv — Cast or Clips only)", "csv")
        form.addRow("Format:", self.format_combo)

        self.scope_combo = DSComboBox()
        self.scope_combo.setFixedHeight(ctrl_h)
        self.scope_combo.addItem("All library clips", "all")
        self.scope_combo.addItem("Active workspace clips", "workspace")
        if self.selected_clip_ids:
            self.scope_combo.addItem(f"Selected clips ({len(self.selected_clip_ids)})", "selection")
        idx = self.scope_combo.findData(default_scope)
        if idx >= 0:
            self.scope_combo.setCurrentIndex(idx)
        form.addRow("Clip scope:", self.scope_combo)

        self.ref_cast_cb = QCheckBox("Export only cast members referenced by exported clips")
        self.ref_cast_cb.setChecked(False)
        form.addRow("", self.ref_cast_cb)

        self.content_layout.addLayout(form)

        self.add_action_button("Cancel", variant="default", callback=self.reject)
        self.export_btn = DSButton("Export…", variant="primary", icon_name="save", callback=self._run_export)
        self.footer_layout.addWidget(self.export_btn)
        self._sync_controls()

    def _selected_sections(self) -> list[str]:
        out: list[str] = []
        if self.cb_actresses.isChecked():
            out.append("actresses")
        if self.cb_clips.isChecked():
            out.append("clips")
        if self.cb_templates.isChecked():
            out.append("templates")
        if self.cb_workspaces.isChecked():
            out.append("workspaces")
        return out

    def _sync_controls(self) -> None:
        secs = self._selected_sections()
        self.export_btn.setEnabled(bool(secs))
        self.scope_combo.setEnabled("clips" in secs or "workspaces" in secs)
        self.ref_cast_cb.setEnabled("actresses" in secs)

    def _run_export(self) -> None:
        secs = self._selected_sections()
        fmt = str(self.format_combo.currentData() or "json")
        if fmt == "csv" and (len(secs) != 1 or secs[0] not in ("actresses", "clips")):
            QMessageBox.warning(
                self,
                "CSV Format",
                "CSV export supports selecting either Cast Directory or Clips & Cast Assignments alone.\n"
                "Use Portable Exchange JSON to export multiple datasets together.",
            )
            return
        default_name = f"clip-renamer-{secs[0]}.{fmt}" if len(secs) == 1 else "clip-renamer-export.json"
        file_filter = "CSV Files (*.csv)" if fmt == "csv" else "JSON Files (*.json)"
        path, _ = QFileDialog.getSaveFileName(self, "Export Portable Exchange Data", default_name, file_filter)
        if not path:
            return
        if not path.lower().endswith(f".{fmt}"):
            path = f"{path}.{fmt}"
        scope = str(self.scope_combo.currentData() or "all")
        try:
            res = self.core.invoke_command(
                "exchange.export",
                output_path=path,
                format=fmt,
                sections=secs,
                scope=scope,
                clip_ids=self.selected_clip_ids if scope == "selection" else (),
                referenced_cast_only=self.ref_cast_cb.isChecked(),
            )
        except Exception as exc:
            QMessageBox.warning(self, "Export Failed", humanize_error(exc))
            return
        counts = res.get("counts", {})
        parts = [f"{k}: {v}" for k, v in counts.items()]
        QMessageBox.information(
            self,
            "Export Complete",
            f"Exported to:\n{res['output_path']}\n\n" + ", ".join(parts),
        )
        self.accept()


class ImportExchangeDialog(DSDialog):
    """Preview and import Cast, Clips, Templates, and/or Workspaces from Portable Exchange JSON."""

    def __init__(
        self,
        core: ClipRenamerCore,
        *,
        default_sections: Sequence[str] = ALL_EXCHANGE_SECTIONS,
        on_imported: Callable[[], None] | None = None,
        parent: QWidget | None = None,
    ) -> None:
        super().__init__(
            title="Import Data",
            subtitle="Merge or import Cast, Clips, Templates, and Workspaces from JSON",
            icon_name="import",
            parent=parent,
        )
        self.core = core
        self._on_imported = on_imported
        self.set_preferred_size(680, 540)

        ctrl_h = SpatialTokens().CONTROL_HEIGHT
        file_row = QHBoxLayout()
        file_row.setSpacing(8)
        self.path_edit = DSLineEdit()
        self.path_edit.setFixedHeight(ctrl_h)
        self.path_edit.setPlaceholderText("Select a Portable Exchange .json or seed_actresses.json file…")
        browse_btn = DSButton("Browse…", variant="default", icon_name="folder", callback=self._browse)
        browse_btn.setFixedHeight(ctrl_h)
        file_row.addWidget(self.path_edit, 1)
        file_row.addWidget(browse_btn)
        self.content_layout.addLayout(file_row)

        sec_set = {s.lower() for s in default_sections}
        sec_row = QHBoxLayout()
        sec_row.setSpacing(12)
        self.cb_actresses = QCheckBox("Cast")
        self.cb_actresses.setChecked("actresses" in sec_set)
        self.cb_clips = QCheckBox("Clips")
        self.cb_clips.setChecked("clips" in sec_set)
        self.cb_templates = QCheckBox("Templates")
        self.cb_templates.setChecked("templates" in sec_set)
        self.cb_workspaces = QCheckBox("Workspaces")
        self.cb_workspaces.setChecked("workspaces" in sec_set)
        sec_row.addWidget(QLabel("Sections:"))
        for cb in (self.cb_actresses, self.cb_clips, self.cb_templates, self.cb_workspaces):
            sec_row.addWidget(cb)
        sec_row.addStretch(1)
        self.content_layout.addLayout(sec_row)

        form = QFormLayout()
        form.setSpacing(8)

        self.cast_mode = DSComboBox()
        self.cast_mode.setFixedHeight(ctrl_h)
        self.cast_mode.addItem("Merge aliases & blank fields (recommended)", "merge")
        self.cast_mode.addItem("Skip existing cast", "skip")
        self.cast_mode.addItem("Overwrite existing cast", "overwrite")
        form.addRow("Cast conflicts:", self.cast_mode)

        self.clip_mode = DSComboBox()
        self.clip_mode.setFixedHeight(ctrl_h)
        self.clip_mode.addItem("Skip existing / conflicting clips (recommended)", "skip_conflicts")
        self.clip_mode.addItem("Fill missing clip metadata", "fill_missing")
        self.clip_mode.addItem("Overwrite matching Clip IDs", "overwrite_by_id")
        form.addRow("Clip conflicts:", self.clip_mode)

        self.template_mode = DSComboBox()
        self.template_mode.setFixedHeight(ctrl_h)
        self.template_mode.addItem("Skip existing templates", "skip")
        self.template_mode.addItem("Overwrite existing templates", "overwrite")
        form.addRow("Template conflicts:", self.template_mode)

        self.workspace_mode = DSComboBox()
        self.workspace_mode.setFixedHeight(ctrl_h)
        self.workspace_mode.addItem("Rename colliding workspaces (recommended)", "rename")
        self.workspace_mode.addItem("Skip existing workspaces", "skip")
        self.workspace_mode.addItem("Overwrite existing workspaces", "overwrite")
        form.addRow("Workspace conflicts:", self.workspace_mode)

        self.content_layout.addLayout(form)

        self.preview_box = QPlainTextEdit()
        self.preview_box.setReadOnly(True)
        self.preview_box.setPlaceholderText(
            "Click 'Preview (Dry Run)' to inspect matches and conflicts before importing…"
        )
        self.content_layout.addWidget(self.preview_box, 1)

        self.preview_btn = DSButton(
            "Preview (Dry Run)", variant="default", icon_name="preview", callback=self._run_preview
        )
        self.footer_layout.insertWidget(0, self.preview_btn)
        self.add_action_button("Cancel", variant="default", callback=self.reject)
        self.import_btn = DSButton("Import", variant="primary", icon_name="import", callback=self._run_import)
        self.footer_layout.addWidget(self.import_btn)

    def _browse(self) -> None:
        path, _ = QFileDialog.getOpenFileName(self, "Select Portable Exchange JSON", "", "JSON Files (*.json)")
        if path:
            self.path_edit.setText(path)

    def _selected_sections(self) -> list[str]:
        out: list[str] = []
        if self.cb_actresses.isChecked():
            out.append("actresses")
        if self.cb_clips.isChecked():
            out.append("clips")
        if self.cb_templates.isChecked():
            out.append("templates")
        if self.cb_workspaces.isChecked():
            out.append("workspaces")
        return out

    def _invoke(self, *, dry_run: bool) -> dict[str, Any] | None:
        path = self.path_edit.text().strip()
        if not path:
            QMessageBox.warning(self, "Missing File", "Choose a JSON file to import first.")
            return None
        secs = self._selected_sections()
        if not secs:
            QMessageBox.warning(self, "No Sections", "Select at least one dataset section to import.")
            return None
        return self.core.invoke_command(
            "exchange.import",
            confirm=not dry_run,
            input_path=path,
            sections=secs,
            cast_mode=str(self.cast_mode.currentData()),
            clip_mode=str(self.clip_mode.currentData()),
            template_mode=str(self.template_mode.currentData()),
            workspace_mode=str(self.workspace_mode.currentData()),
            dry_run=dry_run,
        )

    def _run_preview(self) -> None:
        try:
            report = self._invoke(dry_run=True)
        except Exception as exc:
            QMessageBox.warning(self, "Preview Failed", humanize_error(exc))
            return
        if report is not None:
            self.preview_box.setPlainText(_format_import_report(report))

    def _run_import(self) -> None:
        try:
            report = self._invoke(dry_run=False)
        except Exception as exc:
            QMessageBox.warning(self, "Import Failed", humanize_error(exc))
            return
        if report is None:
            return
        if self._on_imported is not None:
            self._on_imported()
        QMessageBox.information(self, "Import Complete", _format_import_report(report))
        self.accept()
