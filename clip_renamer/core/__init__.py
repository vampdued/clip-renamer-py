"""Headless deep application core (0 Qt)."""

from clip_renamer.core.catalog import ActressCatalog, ActressResolverSnapshot, ResolvedActress
from clip_renamer.core.enrichment import ClipEnrichment, MovieCandidate, PersonCandidate, TmdbClient, TmdbTransport
from clip_renamer.core.errors import (
    ClipRenamerError,
    ConfirmationRequiredError,
    ConflictError,
    ExternalServiceError,
    NotFoundError,
    ValidationError,
)
from clip_renamer.core.facade import ClipRenamerCore, CommandSpec, command
from clip_renamer.core.media import FfprobeInspector, MediaProber, MediaProbeResult, ToolAvailability
from clip_renamer.core.renamer import RenameExecutor, RenamePlanner, write_kodi_nfo
from clip_renamer.core.updater import (
    InstallMode,
    PreparedUpdate,
    ReleaseInfo,
    UpdateAsset,
    UpdateCheckResult,
    UpdaterService,
    UpdateTransport,
    cleanup_updates_dir,
    detect_install_mode,
    should_auto_check,
)
from clip_renamer.core.workspace import StoreChangeEvent, WorkspaceStore

__all__ = [
    "ActressCatalog",
    "ActressResolverSnapshot",
    "ClipEnrichment",
    "ClipRenamerCore",
    "ClipRenamerError",
    "CommandSpec",
    "ConfirmationRequiredError",
    "ConflictError",
    "ExternalServiceError",
    "FfprobeInspector",
    "InstallMode",
    "MediaProbeResult",
    "MediaProber",
    "MovieCandidate",
    "NotFoundError",
    "PersonCandidate",
    "PreparedUpdate",
    "ReleaseInfo",
    "RenameExecutor",
    "RenamePlanner",
    "ResolvedActress",
    "StoreChangeEvent",
    "TmdbClient",
    "TmdbTransport",
    "ToolAvailability",
    "UpdateAsset",
    "UpdateCheckResult",
    "UpdateTransport",
    "UpdaterService",
    "ValidationError",
    "WorkspaceStore",
    "cleanup_updates_dir",
    "command",
    "detect_install_mode",
    "should_auto_check",
    "write_kodi_nfo",
]
