"""ui package — Central presentation layer for Clip Renamer Pro.

Organized into:
- ui.dialogs: Modal workflows (actress hub, template builder, history/undo, dry-run, progress)
- ui.widgets: Specialized input controls, completers, and thumbnail workers
- ui.controllers: Table lifecycle and background probing

Theming and vector icons are owned by the canonical design_system package.
"""

from ui.dialogs import (
    ManageActressesDialog,
    ProcessingDialog,
    RenameHistoryDialog,
    RenamePlanDialog,
    RenameSummaryDialog,
    TemplateBuilderDialog,
    TmdbActressCard,
    TmdbImportDialog,
    TmdbTokenDialog,
)
from ui.inspector_panel import ClipEdit, ClipInspectorPanel, display_value, highlight_filename_syntax
from ui.widgets import (
    BadgeItemDelegate,
    CollapsibleSection,
    CommandToolBar,
    CommaSeparatedCompleterLineEdit,
    EmptyDropZoneOverlay,
    MonospaceItemDelegate,
    ResponsiveThumbnailLabel,
    SearchLineEdit,
    TmdbEnrichmentWorker,
    TmdbHeroineEdit,
)
from ui.controllers import (
    ClipTableController,
    MediaProbeQueue,
    MovieEnrichment,
)

__all__ = [
    "ClipTableController",
    "MediaProbeQueue",
    "MovieEnrichment",
    "ClipInspectorPanel",
    "ClipEdit",
    "display_value",
    "highlight_filename_syntax",
    "ManageActressesDialog",
    "ProcessingDialog",
    "RenameHistoryDialog",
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
    "SearchLineEdit",
    "TmdbEnrichmentWorker",
    "TmdbHeroineEdit",
]
