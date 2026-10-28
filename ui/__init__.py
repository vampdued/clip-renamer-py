"""ui package — Central presentation layer for Clip Renamer Pro.

Organized into:
- ui.dialogs: Modal workflows (actress hub, template builder, history/undo, dry-run)
- ui.widgets: Specialized input controls, completers, and view delegates
- ui.tmdb_worker: Background worker for bulk actress TMDB enrichment
- ui.controllers: Table lifecycle and background probing

Theming and vector icons are owned by the canonical design_system package.
"""

from ui.dialogs import (
    ClipDatabaseDialog,
    DatabaseManagerDialog,
    ManageActressesDialog,
    RenameHistoryDialog,
    PublishPreflightDialog,
    RenamePlanDialog,
    RenameSummaryDialog,
    TemplateBuilderDialog,
    TmdbActressCard,
    TmdbImportDialog,
    TmdbTokenDialog,
)
from ui.inspector_panel import FIELD_ATTRS, ClipEdit, ClipInspectorPanel, display_value, highlight_filename_syntax
from ui.tmdb_worker import TmdbEnrichmentWorker
from ui.widgets import (
    VIDEO_EXTENSIONS,
    BadgeItemDelegate,
    CollapsibleSection,
    CommandToolBar,
    CommaSeparatedCompleterLineEdit,
    EmptyDropZoneOverlay,
    MonospaceItemDelegate,
    ResponsiveThumbnailLabel,
    TmdbHeroineEdit,
)
from ui.controllers import (
    ClipTableController,
    MediaProbeQueue,
    MovieEnrichment,
)

__all__ = [
    "FIELD_ATTRS",
    "VIDEO_EXTENSIONS",
    "ClipTableController",
    "MediaProbeQueue",
    "MovieEnrichment",
    "ClipInspectorPanel",
    "ClipEdit",
    "display_value",
    "highlight_filename_syntax",
    "ClipDatabaseDialog",
    "DatabaseManagerDialog",
    "ManageActressesDialog",
    "RenameHistoryDialog",
    "PublishPreflightDialog",
    "RenamePlanDialog",
    "RenameSummaryDialog",
    "TemplateBuilderDialog",
    "TmdbActressCard",
    "TmdbImportDialog",
    "TmdbTokenDialog",
    "BadgeItemDelegate",
    "CollapsibleSection",
    "CommandToolBar",
    "CommaSeparatedCompleterLineEdit",
    "EmptyDropZoneOverlay",
    "MonospaceItemDelegate",
    "ResponsiveThumbnailLabel",
    "TmdbEnrichmentWorker",
    "TmdbHeroineEdit",
]
