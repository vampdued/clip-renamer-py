"""ui.dialogs package — Modal workflows, managers, and preview tools."""

from ui.dialogs.about_dialog import AboutDialog
from ui.dialogs.actress_manager_dialog import ManageActressesDialog
from ui.dialogs.clip_database_dialog import ClipDatabaseDialog
from ui.dialogs.database_dialog import DatabaseManagerDialog
from ui.dialogs.dry_run_dialog import RenamePlanDialog
from ui.dialogs.history_dialog import RenameHistoryDialog
from ui.dialogs.publish_preflight_dialog import PublishPreflightDialog
from ui.dialogs.spotlight_palette import SpotlightSearchPalette
from ui.dialogs.summary_dialog import RenameSummaryDialog
from ui.dialogs.template_dialog import TemplateBuilderDialog
from ui.dialogs.tmdb_import_dialog import TmdbActressCard, TmdbImportDialog
from ui.dialogs.tmdb_token_dialog import TmdbTokenDialog

__all__ = [
    "AboutDialog",
    "ClipDatabaseDialog",
    "DatabaseManagerDialog",
    "ManageActressesDialog",
    "PublishPreflightDialog",
    "RenameHistoryDialog",
    "RenamePlanDialog",
    "RenameSummaryDialog",
    "SpotlightSearchPalette",
    "TemplateBuilderDialog",
    "TmdbActressCard",
    "TmdbImportDialog",
    "TmdbTokenDialog",
]
