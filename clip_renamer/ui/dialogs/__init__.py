"""Consolidated dialogs for Clip Renamer v2.0."""

from clip_renamer.ui.dialogs.exchange_dialogs import (
    BackupDialog,
    ExportExchangeDialog,
    ImportExchangeDialog,
    RestoreBackupDialog,
)
from clip_renamer.ui.dialogs.library_dialog import LibraryDialog
from clip_renamer.ui.dialogs.update_dialog import UpdateDialog
from clip_renamer.ui.dialogs.utility_dialogs import (
    AboutDialog,
    DryRunDialog,
    HistoryDialog,
    McpSetupDialog,
    RelinkDialog,
    TemplateDialog,
    TmdbTokenDialog,
)

__all__ = [
    "AboutDialog",
    "BackupDialog",
    "DryRunDialog",
    "ExportExchangeDialog",
    "HistoryDialog",
    "ImportExchangeDialog",
    "LibraryDialog",
    "McpSetupDialog",
    "RelinkDialog",
    "RestoreBackupDialog",
    "TemplateDialog",
    "TmdbTokenDialog",
    "UpdateDialog",
]
