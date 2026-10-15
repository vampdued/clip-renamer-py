"""ui package — Central presentation layer for Clip Renamer Pro.

Organized into:
- ui.dialogs: Modal workflows (actress hub, template builder, history/undo, dry-run, progress)
- ui.widgets: Specialized input controls, completers, and thumbnail workers
- ui.theme: Feather vector icons, design tokens, and Studio themes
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
from ui.theme import (
    DARK_PALETTE,
    LIGHT_PALETTE,
    IconManager,
    ThemeManager,
    get_icon,
    get_icon_manager,
    get_qss,
    get_qss_icon_path,
)
from ui.inspector_panel import ClipInspectorPanel, highlight_filename_syntax
from ui.widgets import (
    BadgeItemDelegate,
    CollapsibleSection,
    CommandToolBar,
    CommaSeparatedCompleterLineEdit,
    EmptyDropZoneOverlay,
    MediaProbeJob,
    MediaProbeSignals,
    MonospaceItemDelegate,
    ResponsiveThumbnailLabel,
    SearchLineEdit,
    TmdbEnrichmentWorker,
    TmdbHeroineEdit,
    _MediaProbeJob,
    _MediaProbeSignals,
)
from ui.controllers import (
    ClipTableController,
    MediaProbeQueue,
)

__all__ = [
    "ClipTableController",
    "MediaProbeQueue",
    "ClipInspectorPanel",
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
    "IconManager",
    "ThemeManager",
    "get_icon",
    "get_icon_manager",
    "get_qss",
    "get_qss_icon_path",
    "DARK_PALETTE",
    "LIGHT_PALETTE",
    "BadgeItemDelegate",
    "CollapsibleSection",
    "CommandToolBar",
    "CommaSeparatedCompleterLineEdit",
    "EmptyDropZoneOverlay",
    "MediaProbeJob",
    "MediaProbeSignals",
    "_MediaProbeJob",
    "_MediaProbeSignals",
    "MonospaceItemDelegate",
    "ResponsiveThumbnailLabel",
    "SearchLineEdit",
    "TmdbEnrichmentWorker",
    "TmdbHeroineEdit",
]
