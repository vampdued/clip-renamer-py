import sys
import os
from pathlib import Path
import base64
import subprocess
import re
import threading
import time
import uuid
import logging
from logging.handlers import RotatingFileHandler
from typing import List, Dict, Any, Optional, Set, Tuple

from PySide6.QtCore import (
    Qt,
    Signal,
    Slot,
    QObject,
    QLockFile,
    QBuffer,
    QIODevice,
    QTimer,
    QSize,
    QByteArray,
    QThreadPool,
    QEvent,
    QUrl,
)
from PySide6.QtGui import (
    QAction,
    QColor,
    QKeySequence,
    QIcon,
    QDragEnterEvent,
    QDropEvent,
    QPixmap,
    QActionGroup,
    QShortcut,
)
from PySide6.QtWidgets import (
    QApplication,
    QMainWindow,
    QWidget,
    QVBoxLayout,
    QHBoxLayout,
    QPushButton,
    QLabel,
    QFileDialog,
    QMessageBox,
    QDialog,
    QStyleFactory,
    QSplitter,
    QFrame,
)

# Presentation layer (modular ui package)
from ui import (
    FIELD_ATTRS,
    VIDEO_EXTENSIONS,
    ClipEdit,
    ClipInspectorPanel,
    ClipTableController,
    CommandToolBar,
    EmptyDropZoneOverlay,
    ClipDatabaseDialog,
    DatabaseManagerDialog,
    MediaProbeQueue,
    MovieEnrichment,
    RenameHistoryDialog,
    RenamePlanDialog,
    RenameSummaryDialog,
    TemplateBuilderDialog,
)
from ui.seq_worker import SeqSignals, start_seq_job
from ui.widgets.right_drawer import RightDrawerContainer
from ui.wireframe_panels import CoverArtWireframePanel, MkvPropertiesWireframePanel
from ui.controllers.undo_commands import (
    ClipFieldsCommand,
    ClipFieldState,
    ClipsCommand,
    RenameBatchCommand,
)
from undo_stack import UndoStack
from design_system import (
    DSTableWidget,
    DSButton,
    DSSearchInput,
    DSMenu,
    ThemeManager,
    configure_font_engine,
    apply_application_font,
    set_active_theme,
    DSActivityStrip,
)
from design_system.icons import get_icon
from design_system.tokens import active_tokens
from version import __version__
import clip_identity
import library_publisher
import tmdb
from database import (
    get_database,
    ActressRepository,
    ActivityRepository,
    ClipRecorder,
    ClipRecordModel,
    ClipRepository,
    HistoryRepository,
    FirstRunSeeder,
)
from rename_engine import (
    VideoFile,
    RenameEngine,
    RenameOptions,
    RenamePlan,
    MAX_PATH_LEN,
    UndoResult,
)
from media_utils import (
    MediaInspector,
    ToolAvailability,
)
from settings_store import (
    DEFAULT_MOVIE_SEARCH_MODE,
    SettingsStore,
    VALID_MOVIE_SEARCH_MODES,
)
from template_engine import FACTORY_PRESETS
from instance_registry import get_instance, list_instances, register_instance, unregister_instance
from snapshot_transport import LOOPBACK_HOST, SnapshotError, SnapshotServer, send_activation
from control_plane import (
    AlreadyUndoneError,
    ControlPlaneError,
    NotFoundError,
    NotUndoneError,
    RevisionMismatchError,
    build_control_plane_from_handles,
    op_clip_edit,
    op_codebook_add,
    op_codebook_edit,
    op_execute,
    op_redo_data_edit,
    op_template_add,
    op_template_delete,
    op_template_edit,
    op_templates_detail,
    op_undo,
    op_undo_data_edit,
    op_undo_data_edit_group,
    plan_to_dict,
)
from dispatcher import dispatch, gui_context
from clip_metadata_reconciler import ClipMetadataReconciler, RevisionState
from data_directory import (
    ARG_FLAG,
    DATABASE_NAME,
    LOG_NAME,
    PROJECTS_DIRNAME,
    SETTINGS_NAME,
    THUMBNAILS_DIRNAME,
    TMDB_CACHE_NAME,
    TMDB_PHOTOS_DIRNAME,
    DataDirectory,
    get_data_directory,
    is_ephemeral,
    legacy_search_dirs,
    migrate_legacy_data,
    resolve_data_dir,
    set_data_directory,
)
from project_store import (
    PROJECT_SUFFIX,
    ProjectData,
    ProjectError,
    build_rename_map,
    clip_from_dict,
    clip_to_dict,
    _own_process_created_filetime,
    is_recovery_sidecar_path,
    push_recent,
    recovery_sidecar_name,
    resolve_existing_path,
)
from ui.controllers.project_session import ProjectLockedError, ProjectSession
from ui.dialogs.relink_dialog import RelinkDialog

# Supported video extensions — single source: ui.widgets.modern_widgets.VIDEO_EXTENSIONS (F-069).
logger = logging.getLogger(__name__)
FFMPEG_PATH = 'ffmpeg'  # Assume in PATH or set absolute path
FFPROBE_PATH = 'ffprobe'  # Assume in PATH or set absolute path
# Legacy relative names, kept only as fallbacks for callers that pass no path.
SETTINGS_FILE = SETTINGS_NAME
COLLISION_STRATEGIES = ["ask", "skip", "suffix", "overwrite"]
LOG_FILE = LOG_NAME


def configure_logging(log_path: Optional[str] = None):
    logger = logging.getLogger('clip_renamer')
    if logger.handlers:
        return logger
    logger.setLevel(logging.INFO)
    handler = RotatingFileHandler(log_path or LOG_FILE, maxBytes=512_000, backupCount=3, encoding='utf-8')
    fmt = logging.Formatter('%(asctime)s | %(levelname)s | %(message)s')
    handler.setFormatter(fmt)
    logger.addHandler(handler)
    # Also stderr minimal stream for warnings/errors
    console = logging.StreamHandler()
    console.setLevel(logging.WARNING)
    console.setFormatter(fmt)
    logger.addHandler(console)
    logger.info('Logging initialized.')
    return logger


## Theming is owned by design_system.ThemeManager (Studio 2.0 tokens + QSS)


# --- Application Logo & Icon Resolution ---


def get_app_logo_path() -> Optional[str]:
    """Resolve path to the application icon/logo, checking PyInstaller bundle and local dir."""
    candidates = [
        os.path.join(getattr(sys, "_MEIPASS", ""), "assets/icons/app.ico") if getattr(sys, "_MEIPASS", None) else None,
        os.path.join(getattr(sys, "_MEIPASS", ""), "assets/icons/app_icon.png")
        if getattr(sys, "_MEIPASS", None)
        else None,
        "assets/icons/app.ico",
        "assets/icons/app_icon.png",
    ]
    for c in candidates:
        if c and os.path.exists(c):
            return c
    return None


def get_app_icon() -> QIcon:
    """Return QIcon loaded from the best available application logo asset."""
    path = get_app_logo_path()
    if path:
        icon = QIcon(path)
        if not icon.isNull():
            return icon
    return get_icon("film", size=48)


def get_app_logo_pixmap(width: int = 24, height: int = 24) -> Optional[QPixmap]:
    """Return scaled QPixmap of the application logo."""
    path = get_app_logo_path()
    if path:
        pm = QPixmap(path)
        if not pm.isNull():
            return pm.scaled(
                width, height, Qt.AspectRatioMode.KeepAspectRatio, Qt.TransformationMode.SmoothTransformation
            )
    return None


# --- Main Application Window ---

#: Longest side (px) of a served window capture; larger windows are scaled
#: down proportionally before encoding so the base64 payload stays bounded.
_SCREENSHOT_MAX_SIDE = 2560

#: Hard cap on the base64 capture payload. The transport client refuses
#: responses over MAX_RESPONSE_BYTES (8 MiB); stay well under it.
_SCREENSHOT_MAX_BASE64 = 7 * 1024 * 1024

#: How long the snapshot-listener thread waits for the GUI thread to answer
#: a capture request before giving up (the client budget is 5s).
_SCREENSHOT_HOP_TIMEOUT_S = 4.0


class _ScreenshotBridge(QObject):
    """Cross-thread hop for screenshot requests (Phase 3 transport, Tier 2).

    The snapshot listener's handler threads must never touch widgets —
    ``QWidget.grab()`` belongs on the GUI thread. The provider callable
    emits :attr:`requested` (holder dict, ``threading.Event``) from a
    handler thread; the window's slot, queued onto the GUI thread by Qt,
    fills the holder and sets the event. A modal dialog's nested event
    loop still delivers the slot, so captures land while dialogs are open.
    """

    requested = Signal(object, object)


class _ActivationBridge(QObject):
    """Cross-thread hop for window activation requests (live GUI copilot)."""

    requested = Signal(object, object)


class _WorkingSetBridge(QObject):
    """Cross-thread hop for live working set read and update requests (copilot)."""

    get_requested = Signal(object, object, object)
    update_requested = Signal(list, bool, float, object, object)


class DSTemplateSelectButton(DSButton):
    """Accessible dropdown menu button for naming template preset selection with fixed width."""

    currentTextChanged = Signal(str)

    def __init__(self, parent: Optional[QWidget] = None):
        super().__init__("Canonical (Default)", variant="default", size="sm", parent=parent)
        self.setObjectName("ToolbarPresetCombo")
        self.setFixedWidth(200)
        self.setFixedHeight(28)
        self._menu = DSMenu(self)
        self.setMenu(self._menu)
        self._items: List[str] = []
        self._full_text: str = "Canonical (Default)"
        self._signals_blocked: bool = False

    def clear(self) -> None:
        self._items.clear()
        self._menu.clear()

    def addItems(self, items: List[str]) -> None:
        for item in items:
            self.addItem(item)

    def addItem(self, text: str) -> None:
        self._items.append(text)
        action = self._menu.addAction(text)
        action.setCheckable(True)
        if text == self.currentText():
            action.setChecked(True)
        action.triggered.connect(lambda checked=False, t=text: self._on_item_triggered(t))

    def _on_item_triggered(self, text: str) -> None:
        self.setCurrentText(text)
        if not self._signals_blocked:
            self.currentTextChanged.emit(text)

    def count(self) -> int:
        return len(self._items)

    def itemText(self, idx: int) -> str:
        return self._items[idx] if 0 <= idx < len(self._items) else ""

    def currentText(self) -> str:
        return getattr(self, "_full_text", self.text())

    def findText(self, text: str) -> int:
        try:
            return self._items.index(text)
        except ValueError:
            return -1

    def setCurrentIndex(self, idx: int) -> None:
        if 0 <= idx < len(self._items):
            self.setCurrentText(self._items[idx])

    def setCurrentText(self, text: str) -> None:
        self._full_text = text
        fm = self.fontMetrics()
        elided = fm.elidedText(text, Qt.TextElideMode.ElideRight, 136)
        self.setText(elided)
        self.setToolTip(f"Active naming template preset: {text}")
        for action in self._menu.actions():
            action.setChecked(action.text() == text)

    def blockSignals(self, b: bool) -> bool:
        self._signals_blocked = b
        return super().blockSignals(b)


def _create_vsep() -> QFrame:
    sep = QFrame()
    sep.setFrameShape(QFrame.Shape.VLine)
    sep.setFrameShadow(QFrame.Shadow.Plain)
    sep.setObjectName("CommandBarSeparator")
    return sep


class ClipRenamerApp(QMainWindow):
    #: Emitted on the GUI thread after a background auto-publish finishes.
    #: (current path, PublishResult) — tests and status surfaces can await it.
    library_publish_finished = Signal(str, object)

    RE_STRUCTURED_FILENAME = re.compile(
        r"^(?P<movie_name_dotted>.+?)\.(?P<year>\d{4}|XXXX)\.(?P<resolution>[^.]+)\.(?P<source_format>[^.]+)\.(?P<heroines>[A-Z0-9]{3,}|HN0)((?:\.(?P<scene_tag_dotted>.+))?)\.(?P<ext>[^.]+)$",
        re.IGNORECASE,
    )
    COL_ORIGINAL = 0
    COL_MOVIE = 1
    COL_YEAR = 2
    COL_RESOLUTION = 3
    COL_SOURCE = 4
    COL_MEDIA_FORMAT = 5
    COL_CAST = 6
    COL_SCENE = 7
    COL_DURATION = 8
    COL_NEW_NAME = 9
    TOTAL_COLUMNS = 10

    # Human labels for the same fields (used in Undo/Redo command labels).
    EDIT_FIELD_LABELS = {
        "movie": "Movie",
        "year": "Year",
        "source": "Source",
        "cast": "Cast",
        "scene_tag": "Scene tag",
    }

    def __init__(self, data_dir: Optional[DataDirectory] = None, migrated_count: int = 0):
        super().__init__()
        self.setWindowTitle("Video Clip Renamer Pro")
        self.setWindowIcon(get_app_icon())
        self._apply_initial_geometry()
        self.current_theme = "light"
        self.theme_manager = ThemeManager()
        self.migrated_count = migrated_count

        # The single Data Directory owns every durable artefact (ADR-0006).
        # Injected for tests; otherwise resolved from flag/env/Portable Mode/default.
        self.data_dir = (data_dir or get_data_directory()).ensure()
        self.settings_path = str(self.data_dir.file(SETTINGS_NAME))
        self.log_path = str(self.data_dir.file(LOG_NAME))
        self.database_path = str(self.data_dir.file(DATABASE_NAME))
        self.tmdb_cache_path = str(self.data_dir.file(TMDB_CACHE_NAME))
        self.tmdb_photo_dir = str(self.data_dir.file(TMDB_PHOTOS_DIRNAME))

        # Database & Data Access Layer
        self.db = get_database(self.database_path)
        self.actress_repo = ActressRepository(self.db)
        self.clip_repo = ClipRepository(self.db)
        self.history_repo = HistoryRepository(self.db, clip_repo=self.clip_repo)
        # First-run actress seeding when the database is unpopulated.
        FirstRunSeeder(
            self.db,
            tmdb_cache_path=self.tmdb_cache_path,
        ).run_auto_migration_if_needed()

        self.rename_history: List[Dict[str, Any]] = self.load_history()
        self.heroine_data: Dict[str, Dict[str, Any]] = self._heroine_data_from_repo()
        self.heroine_names: List[str] = sorted(list(self.heroine_data.keys()))
        # Live activity feed: the headless control plane (CLI / MCP) records
        # one row per mutation here; the poll timer below surfaces them live.
        # The GUI also logs its own user actions (actor="user", stamped with
        # this instance's gui_instance_id) so agents polling the feed see
        # what the user did — the same shape as control-plane rows.
        self.activity_repo = ActivityRepository(self.db)
        self._last_activity_id: int = self.activity_repo.latest_id()
        self._activity_poll_warned: bool = False
        # Phase 4 live rescan: deferred remote changes for rows the user has
        # staged (unsaved) edits on — normpath(old path) -> new path (or None
        # for an in-place re-probe, e.g. clip_edit-shaped {"paths"} events).
        # Path-keyed so sorting/removal can't misattribute them.
        self._stale_moves: Dict[str, Optional[str]] = {}
        # Set by main() after _register_gui_instance; None in tests/headless.
        self.gui_instance_id: Optional[str] = None
        # Phase 3 live snapshot: the GUI main thread publishes ONE dict here
        # (reference swap, atomic in CPython); the loopback listener thread
        # only ever reads it. Never mutated in place after publication.
        self._latest_snapshot: Dict[str, Any] = {}
        # The loopback SnapshotServer, started by start_snapshot_listener()
        # (called from main(), not here, so tests stay listener-free).
        self._snapshot_server: Optional[SnapshotServer] = None
        # Tier 2 screenshot hop: listener thread -> GUI thread (see
        # _ScreenshotBridge). Created here so its thread affinity is the
        # GUI thread's; the slot it queues to is _serve_screenshot_request.
        self._screenshot_bridge = _ScreenshotBridge()
        self._screenshot_bridge.requested.connect(self._serve_screenshot_request)
        self._activation_bridge = _ActivationBridge()
        self._activation_bridge.requested.connect(self._serve_activation_request)
        self._working_set_bridge = _WorkingSetBridge()
        self._working_set_bridge.get_requested.connect(self._serve_working_set_get_request)
        self._working_set_bridge.update_requested.connect(self._serve_working_set_update_request)
        self._history_dialog = None
        self._actress_dialog = None
        # TMDB deep client: encapsulates credentials, proxy, SQLite cache, and photo storage.
        self.tmdb_client = tmdb.TmdbClient(
            db_path=self.tmdb_cache_path,
            photo_dir=self.tmdb_photo_dir,
            settings_path=self.settings_path,
        )
        self.tmdb_cache = self.tmdb_client.cache
        self.rename_engine = RenameEngine(
            tmdb_cache=self.tmdb_cache,
            actress_repo=self.actress_repo,
            history_repo=self.history_repo,
            clip_repo=self.clip_repo,
        )
        # Projects each clip's resolved identity into a durable Clip Record.
        self.clip_recorder = ClipRecorder(self.clip_repo, self.actress_repo, tmdb_cache=self.tmdb_cache)
        # The Clip Record is canonical; projects and recovery sidecars are
        # working-set snapshots. One reconciler owns the revision comparison
        # and hydration mapping for both load paths.
        self.metadata_reconciler = ClipMetadataReconciler(self.clip_repo)
        self.last_selected_dir = os.path.expanduser("~")
        self.processing_cancelled = False
        self.thumbnail_cache_dir = str(self.data_dir.file(THUMBNAILS_DIRNAME))
        os.makedirs(self.thumbnail_cache_dir, exist_ok=True)
        self.setAcceptDrops(True)
        # NFO generation setting (default: enabled)
        self.generate_nfo = True
        # Internal state flags
        self._file_dialog_open = False
        # Thread pool for async media info + thumbnail jobs
        self.thread_pool = QThreadPool.globalInstance()
        try:
            max_threads = max(2, (os.cpu_count() // 2) if os.cpu_count() else 2)
        except Exception:
            max_threads = 2
        self.thread_pool.setMaxThreadCount(max_threads)
        # Bounded, cancellable probe queue
        self.probe_queue = MediaProbeQueue(parent=self)
        self.probe_queue.probe_completed.connect(self._on_async_probe_complete)
        self.probe_queue.progress_updated.connect(self._on_probe_progress_updated)
        self.probe_queue.queue_drained.connect(self._on_probe_queue_drained)
        # Phase 3: keep the published live snapshot current as probing proceeds.
        self.probe_queue.progress_updated.connect(self._refresh_snapshot)
        self.probe_queue.queue_drained.connect(self._refresh_snapshot)
        # Background processing aggregation & tool availability flags
        self._pending_probe_jobs: int = 0
        self._batch_background_errors: List[str] = []
        self._batch_background_warnings: List[str] = []
        self._ffmpeg_missing_alerted = False
        self._ffprobe_missing_alerted = False
        self.ffmpeg_available = False
        self.ffprobe_available = False
        self._tools_detected = False
        self._media_inspector = MediaInspector()
        # Initialize logging (after basic attributes exist)
        self.logger = configure_logging(self.log_path)
        self.logger.info('Application startup sequence initiated.')
        self.logger.info('Data Directory: %s', self.data_dir.root)

        # Project session: the active .crproj file, its lock, its dirty state,
        # and the crash-recovery sidecar. Nothing is ever written to a project
        # file except an explicit save (ADR-0009). The sidecar is per-process
        # (recovery.<pid>.crproj; on Windows the name also carries the
        # writer's creation time) so concurrent instances never share one.
        self.project_session = ProjectSession(
            self.data_dir.file(PROJECTS_DIRNAME),
            app_version=__version__,
            recovery_path=str(self.data_dir.file(recovery_sidecar_name(os.getpid(), _own_process_created_filetime()))),
            parent=self,
        )
        self.project_session.bind_snapshot(self._collect_project_data)
        self.recent_projects: List[str] = []
        self._loading_project: bool = False
        self._closing: bool = False
        self._applying_probe: bool = False
        self._clip_path_set: frozenset = frozenset()

        # Session command stack behind Undo/Redo (Ctrl+Z / Ctrl+Y / Ctrl+Shift+Z).
        # Cleared on every project switch — a command addresses clips of exactly
        # one working set. `_applying_command` suppresses re-recording while a
        # command replays; `_suppress_recording` silences view-level rebuilds.
        self.undo_stack = UndoStack(limit=100)
        self._applying_command: bool = False
        self._suppress_recording: bool = False

        self.load_settings()  # Load theme first (may set theme & density)
        self.create_widgets()
        self.create_actions()
        self.setup_layouts()
        self.create_menus()
        self.create_status_bar()
        self.connect_signals()
        self.apply_theme(self.current_theme)  # Apply loaded theme
        # Defer restore slightly so sizes exist
        QTimer.singleShot(0, self.restore_ui_state)
        # Perform backend tool detection once startup UI is ready
        QTimer.singleShot(0, self.detect_backend_tools_once)
        # Explicit-save lifecycle: launch blank; only an unclean previous exit
        # leaves a recovery sidecar worth offering (ADR-0009).
        QTimer.singleShot(0, self._maybe_offer_recovery)
        # Live activity feed: surface CLI/MCP mutations about once a second.
        self._activity_timer = QTimer(self)
        self._activity_timer.timeout.connect(self._poll_activity_events)
        self._activity_timer.start(1000)
        # Phase 3: publish the first live-GUI snapshot; the refresh triggers
        # below keep it current for the rest of the session.
        self._refresh_snapshot()

    def _apply_initial_geometry(self):
        """Sizes the main window to fit comfortably on the current display."""
        screen = QApplication.primaryScreen()
        if screen is None:
            self.setGeometry(100, 100, 1400, 900)
            self.setMinimumSize(1200, 750)
            return
        avail = screen.availableGeometry()
        width = min(1400, max(960, avail.width() - 80))
        height = min(900, max(600, avail.height() - 80))
        self.setGeometry(
            avail.x() + max(0, (avail.width() - width) // 2),
            avail.y() + max(0, (avail.height() - height) // 2),
            width,
            height,
        )
        self.setMinimumSize(min(1200, width), min(750, height))

    def _clamp_window_to_screen(self):
        """Shrinks an oversized (restored) window and nudges it fully on-screen."""
        if self.isMaximized() or self.isFullScreen():
            return  # respect an explicitly maximized/fullscreen session
        screen = self.screen() or QApplication.primaryScreen()
        if screen is None:
            return
        avail = screen.availableGeometry()
        width = min(self.width(), avail.width() - 20)
        height = min(self.height(), avail.height() - 60)
        if width != self.width() or height != self.height():
            self.resize(width, height)
        # Keep the whole frame (title bar included) inside the available area
        frame = self.frameGeometry()
        x = min(max(frame.x(), avail.x()), avail.right() - frame.width() + 1)
        y = min(max(frame.y(), avail.y()), avail.bottom() - frame.height() + 1)
        if (x, y) != (frame.x(), frame.y()):
            self.move(x, y)

    def showEvent(self, event):
        super().showEvent(event)
        if not getattr(self, "_startup_clamp_scheduled", False):
            self._startup_clamp_scheduled = True
            # Deferred past window mapping: an immediate resize right after
            # restoreGeometry can be swallowed by the platform window manager.
            QTimer.singleShot(150, self._clamp_window_to_screen)

    def detect_backend_tools_once(self):
        """Detect availability of ffmpeg/ffprobe once at startup and inform user if missing."""
        if self._tools_detected:
            return
        tools = self._media_inspector.check_tools()
        self.ffmpeg_available = tools.ffmpeg
        self.ffprobe_available = tools.ffprobe
        self._tools_detected = True
        self.logger.info(
            f"Tool detect: ffmpeg_available={self.ffmpeg_available} ffprobe_available={self.ffprobe_available}"
        )
        missing_msgs = []
        if not self.ffmpeg_available:
            missing_msgs.append(f"{FFMPEG_PATH} not found: thumbnails disabled.")
        if not self.ffprobe_available:
            missing_msgs.append(f"{FFPROBE_PATH} not found: media metadata probing disabled.")
        if missing_msgs:
            missing_msgs.append(
                "Install ffmpeg (e.g. `winget install Gyan.FFmpeg` on Windows) and add it to PATH, "
                "then use Tools > Recheck FFmpeg / FFprobe."
            )
            # Flag so later background handlers don't re-alert
            if not self.ffmpeg_available:
                self._ffmpeg_missing_alerted = True
            if not self.ffprobe_available:
                self._ffprobe_missing_alerted = True
                # Disable selection/drag only if user can't probe (still allow rename of existing list)
                # We'll keep selection enabled so user can still load and rename manually typed info.
            QMessageBox.warning(self, "Tool Availability", "\n".join(missing_msgs))
            if not self.ffprobe_available:
                self.statusBar().showMessage(
                    "Media inspection unavailable — install ffprobe to read resolution and HDR."
                )
        else:
            self.statusBar().showMessage("All backend tools detected.")
        self.logger.info('Backend tool detection completed.')

    def _ensure_backend_tools_detected(self):
        """Make sure the tool state is known before a probe batch reads it.

        Detection is deferred so startup stays snappy, but a user can drop files in
        before that timer fires. Reading a not-yet-detected flag would look like
        "ffmpeg is missing", so probing would be skipped and the "Missing Tools"
        alert raised for tools that are actually installed.
        """
        if not self._tools_detected:
            self.detect_backend_tools_once()

    def load_settings(self):
        store = getattr(self, 'settings_store', None)
        if store is None or store.filepath != self.settings_path:
            self.settings_store = SettingsStore(self.settings_path)
            store = self.settings_store
        cfg = store.load()
        self.current_theme = cfg.theme
        if self.current_theme in ("light", "dark"):
            set_active_theme(self.current_theme)
        self.last_selected_dir = cfg.last_dir
        self.collision_strategy = cfg.collision_strategy if cfg.collision_strategy in COLLISION_STRATEGIES else "ask"
        self.movie_search_mode = (
            getattr(cfg, "movie_search_mode", DEFAULT_MOVIE_SEARCH_MODE) or DEFAULT_MOVIE_SEARCH_MODE
        )
        if self.movie_search_mode not in VALID_MOVIE_SEARCH_MODES:
            self.movie_search_mode = DEFAULT_MOVIE_SEARCH_MODE
        self.generate_nfo = cfg.generate_nfo
        self.library_catalogue_path = getattr(cfg, "library_catalogue_path", None) or None
        ffmpeg_cfg = getattr(cfg, "ffmpeg_path", None)
        ffprobe_cfg = getattr(cfg, "ffprobe_path", None)
        if ffmpeg_cfg or ffprobe_cfg:
            self._media_inspector = MediaInspector(
                ffmpeg_path=ffmpeg_cfg or FFMPEG_PATH,
                ffprobe_path=ffprobe_cfg or FFPROBE_PATH,
            )
        self.active_template_preset = getattr(cfg, "active_template_preset", "Canonical (Default)")
        self.custom_naming_presets = dict(getattr(cfg, "custom_naming_presets", {}) or {})
        self.recent_projects = [str(p) for p in (getattr(cfg, "recent_projects", None) or [])]
        self.all_naming_presets = {**FACTORY_PRESETS, **self.custom_naming_presets}
        if self.active_template_preset not in self.all_naming_presets:
            self.active_template_preset = "Canonical (Default)"
        self.active_template_pattern = self.all_naming_presets.get(
            self.active_template_preset, FACTORY_PRESETS["Canonical (Default)"]
        )
        self._saved_geometry_b64 = cfg.win_geometry
        self._saved_state_b64 = cfg.win_state
        self._saved_splitter_state_b64 = cfg.horizontal_splitter_state
        self._saved_col_widths = cfg.column_widths
        self._saved_visible_cols = cfg.visible_columns
        self._saved_sidebar_visible = getattr(cfg, 'sidebar_expanded', cfg.sidebar_visible)
        self._saved_sidebar_tab = getattr(cfg, 'active_sidebar_tab', 'inspector')
        self._saved_drawer_width = getattr(cfg, 'drawer_width', 380)

    def save_settings(self):
        store = getattr(self, 'settings_store', None)
        if store is None or store.filepath != self.settings_path:
            self.settings_store = SettingsStore(self.settings_path)
            store = self.settings_store

        # Capture geometry/state safely (only if widgets created)
        win_geom = None
        win_st = None
        splitter_st = None
        sidebar_vis = getattr(self, '_saved_sidebar_visible', True)
        active_tab = getattr(self, '_saved_sidebar_tab', 'inspector')
        drawer_w = getattr(self, '_saved_drawer_width', 380)
        col_widths = getattr(self, '_saved_col_widths', None)
        visible_cols = getattr(self, '_saved_visible_cols', None)

        try:
            from base64 import b64encode

            if self.isVisible():
                win_geom = b64encode(self.saveGeometry().data()).decode('ascii')
                win_st = b64encode(self.saveState().data()).decode('ascii')
            if hasattr(self, 'main_splitter'):
                splitter_st = b64encode(self.main_splitter.saveState().data()).decode('ascii')
                sizes = self.main_splitter.sizes()
                if len(sizes) > 1 and sizes[1] > 100:
                    drawer_w = sizes[1]
            if hasattr(self, 'sidebar_widget'):
                sidebar_vis = not self.sidebar_widget.isHidden()
            if hasattr(self, 'activity_strip') and self.activity_strip.active_tab():
                active_tab = self.activity_strip.active_tab()
            elif hasattr(self, 'drawer_container') and self.drawer_container.current_tab_id():
                active_tab = self.drawer_container.current_tab_id()
            if hasattr(self, 'table_controller'):
                col_widths = self.table_controller.column_widths()
            if hasattr(self, 'table_controller'):
                visible_cols = self.table_controller.get_visible_columns()
        except Exception as e:
            logger.info("%s", f"Warning: could not persist UI layout: {e}")

        # Phase 1d: preset bodies are plane-owned now. This whole-settings
        # save must never write the window's possibly-stale in-memory
        # presets over a fresher disk state (e.g. a plane add/edit/delete
        # from this window's own template dialog, or another writer), so
        # presets are re-read from disk here; every other key still comes
        # from the window, as before.
        try:
            fresh_presets = dict(SettingsStore(self.settings_path).load().custom_naming_presets or {})
        except Exception as exc:
            self.logger.warning("Could not re-read presets before settings save: %s", exc)
            fresh_presets = dict(getattr(self, "custom_naming_presets", {}) or {})

        store.update(
            theme=self.current_theme,
            last_dir=self.last_selected_dir,
            collision_strategy=getattr(self, 'collision_strategy', 'ask'),
            generate_nfo=getattr(self, 'generate_nfo', True),
            library_catalogue_path=getattr(self, 'library_catalogue_path', None),
            active_template_preset=getattr(self, 'active_template_preset', 'Canonical (Default)'),
            custom_naming_presets=fresh_presets,
            win_geometry=win_geom,
            win_state=win_st,
            horizontal_splitter_state=splitter_st,
            sidebar_visible=sidebar_vis,
            sidebar_expanded=sidebar_vis,
            active_sidebar_tab=active_tab,
            drawer_width=drawer_w,
            column_widths=col_widths,
            visible_columns=visible_cols,
            recent_projects=list(getattr(self, "recent_projects", [])),
            auto_save=True,
        )

    def toggle_sidebar(self):
        if not hasattr(self, 'sidebar_widget') or not hasattr(self, 'main_splitter'):
            return
        is_visible = not self.sidebar_widget.isHidden()
        new_state = not is_visible
        if not new_state:
            sizes = self.main_splitter.sizes()
            if len(sizes) > 1 and sizes[1] > 100:
                self._last_sidebar_width = sizes[1]
            self.sidebar_widget.setVisible(False)
            if hasattr(self, 'activity_strip'):
                self.activity_strip.clear_active_tab()
        else:
            self.sidebar_widget.setVisible(True)
            last_w = getattr(self, '_last_sidebar_width', getattr(self, '_saved_drawer_width', 380))
            sizes = self.main_splitter.sizes()
            if len(sizes) > 1:
                total_w = sum(sizes)
                self.main_splitter.setSizes([max(100, total_w - last_w), last_w])
            if hasattr(self, 'activity_strip') and hasattr(self, 'drawer_container'):
                active = self.drawer_container.current_tab_id() or "inspector"
                self.activity_strip.set_active_tab(active, emit_signal=False)
        if hasattr(self, 'sidebar_toggle_btn'):
            self.sidebar_toggle_btn.setChecked(new_state)
        if hasattr(self, 'toggle_sidebar_action'):
            self.toggle_sidebar_action.setChecked(new_state)

    @Slot(str)
    def _on_activity_tab_activated(self, tab_id: str):
        """Handle tab activation from DSActivityStrip."""
        if hasattr(self, 'drawer_container'):
            self.drawer_container.set_active_page(tab_id)
            if hasattr(self, 'table_controller'):
                selected_clips = [
                    self.table_controller.video_for_row(row) for row in self.table_controller.get_selected_row_indices()
                ]
                valid_clips = [c for c in selected_clips if c]
                self.drawer_container.bind_active_page(valid_clips)

        # If drawer was collapsed, expand it
        if hasattr(self, 'sidebar_widget') and self.sidebar_widget.isHidden():
            self.toggle_sidebar()

    def activate_drawer_tab(self, tab_id: str):
        """Activate the specified drawer tab via keyboard shortcut or programmatic call."""
        if hasattr(self, 'activity_strip'):
            self.activity_strip.set_active_tab(tab_id, emit_signal=True)

    def _on_escape_key(self):
        """Return keyboard focus to file table on Escape."""
        if hasattr(self, 'file_table'):
            self.file_table.setFocus()

    def update_selection_counter(self):
        if not hasattr(self, 'selection_count_label') or not hasattr(self, 'table_controller'):
            return
        total = self.table_controller.row_count()
        selected = self.table_controller.selected_count()
        if selected > 0:
            self.selection_count_label.setText(f"{selected} of {total} selected")
            if hasattr(self, 'rename_btn'):
                self.rename_btn.setText(f"Rename selected ({selected})")
                self.rename_btn.setEnabled(True)
        else:
            self.selection_count_label.setText(f"{total} files")
            if hasattr(self, 'rename_btn'):
                self.rename_btn.setText("Rename selected")
                self.rename_btn.setEnabled(False)

    def create_widgets(self):
        self.central_widget = QWidget()
        self.central_widget.setObjectName("CentralWidget")
        self.setCentralWidget(self.central_widget)
        # Command toolbar (top 3-zone layout)
        self.command_bar = CommandToolBar()
        self.command_bar.setObjectName("CommandBar")

        # Left zone: Add Files, Undo, Redo, Select dropdown, Remove
        left_box = QWidget()
        left_layout = QHBoxLayout(left_box)
        left_layout.setContentsMargins(0, 0, 0, 0)
        left_layout.setSpacing(6)

        self.select_files_btn = DSButton("Add files…", variant="default", size="sm", icon_name="plus")
        self.select_files_btn.setFixedHeight(28)
        self.select_files_btn.clicked.connect(self.select_files)
        left_layout.addWidget(self.select_files_btn)

        left_layout.addWidget(_create_vsep())

        self.undo_btn = DSButton("", variant="ghost", size="sm", icon_name="undo")
        self.undo_btn.setFixedSize(28, 28)
        self.undo_btn.setToolTip("Undo (Ctrl+Z)")
        self.undo_btn.setAccessibleName("Undo")
        self.undo_btn.clicked.connect(self.undo_session_command)
        self.undo_btn.setEnabled(False)
        left_layout.addWidget(self.undo_btn)

        self.redo_btn = DSButton("", variant="ghost", size="sm", icon_name="redo")
        self.redo_btn.setFixedSize(28, 28)
        self.redo_btn.setToolTip("Redo (Ctrl+Y)")
        self.redo_btn.setAccessibleName("Redo")
        self.redo_btn.clicked.connect(self.redo_session_command)
        self.redo_btn.setEnabled(False)
        left_layout.addWidget(self.redo_btn)

        left_layout.addWidget(_create_vsep())

        self.select_menu = DSMenu(self)
        self.select_all_action = self.select_menu.addAction("Select all", self.select_all_files)
        self.select_all_action.setShortcut(QKeySequence.StandardKey.SelectAll)
        self.select_none_action = self.select_menu.addAction("Select none", self.select_no_files)
        self.invert_action = self.select_menu.addAction("Invert selection", self.invert_selection)
        self._tag_action(self.select_all_action, "check_square")
        self._tag_action(self.select_none_action, "clear")
        self._tag_action(self.invert_action, "invert")

        # Backwards-compatibility aliases for tests and icon manager
        self.select_all_btn = self.select_all_action
        self.select_none_btn = self.select_none_action

        self.select_btn = DSButton("Select", variant="default", size="sm", icon_name="check_square")
        self.select_btn.setFixedHeight(28)
        self.select_btn.setMenu(self.select_menu)
        left_layout.addWidget(self.select_btn)

        self.remove_files_btn = DSButton("Remove", variant="ghost", size="sm", icon_name="trash")
        self.remove_files_btn.setFixedHeight(28)
        self.remove_files_btn.setToolTip("Remove selected clips from list (Delete)")
        self.remove_files_btn.clicked.connect(self.remove_selected_files)
        left_layout.addWidget(self.remove_files_btn)

        self.command_bar._layout.addWidget(left_box)
        self.command_bar.add_spacer()

        # Center zone: Search pill with Ctrl+F shortcut
        self.search_edit = DSSearchInput(placeholder="Search clips… (Ctrl+F)")
        self.search_edit.setObjectName("PillSearch")
        self.search_edit.setAccessibleName("Search clips")
        self.search_edit.setFixedHeight(28)
        self.search_edit.searchChanged.connect(self.filter_table)
        self.search_shortcut = QShortcut(QKeySequence("Ctrl+F"), self)
        self.search_shortcut.activated.connect(lambda: (self.search_edit.setFocus(), self.search_edit.selectAll()))
        self.spotlight_shortcut = QShortcut(QKeySequence("Ctrl+K"), self)
        self.spotlight_shortcut.activated.connect(self._open_spotlight_search)
        self.spotlight_actresses_shortcut = QShortcut(QKeySequence("Ctrl+Shift+K"), self)
        self.spotlight_actresses_shortcut.activated.connect(self._open_spotlight_actresses)
        self.command_bar._layout.addWidget(self.search_edit)

        self.command_bar.add_spacer()

        # Right zone: Template Preset Selector + Selection count pill + Inspector toggle
        right_box = QWidget()
        right_layout = QHBoxLayout(right_box)
        right_layout.setContentsMargins(0, 0, 0, 0)
        right_layout.setSpacing(6)

        # Clustered template group
        template_group = QWidget()
        t_layout = QHBoxLayout(template_group)
        t_layout.setContentsMargins(0, 0, 0, 0)
        t_layout.setSpacing(4)

        template_lbl = QLabel("Template:")
        template_lbl.setObjectName("ToolbarTemplateLabel")
        t_layout.addWidget(template_lbl)

        self.preset_combo = DSTemplateSelectButton(self)
        self.preset_combo.setObjectName("ToolbarPresetCombo")
        self.preset_combo.setFixedWidth(200)
        self.preset_combo.setFixedHeight(28)
        self.preset_combo.setToolTip("Active naming template preset")
        self.preset_combo.setAccessibleName("Naming template preset")
        template_lbl.setBuddy(self.preset_combo)
        self._refresh_preset_combo()
        self.preset_combo.currentTextChanged.connect(self._on_preset_changed)
        t_layout.addWidget(self.preset_combo)

        self.template_config_btn = DSButton("", variant="ghost", size="sm", icon_name="sliders")
        self.template_config_btn.setToolTip("Customize naming templates and presets")
        self.template_config_btn.setAccessibleName("Customize naming templates")
        self.template_config_btn.setFixedSize(28, 28)
        self.template_config_btn.clicked.connect(self.show_template_dialog)
        self.template_config_btn.setVisible(False)
        t_layout.addWidget(self.template_config_btn)

        right_layout.addWidget(template_group)
        right_layout.addWidget(_create_vsep())

        self.sidebar_toggle_btn = DSButton("", variant="default", size="sm", icon_name="sidebar")
        self.sidebar_toggle_btn.setObjectName("InspectorToggleBtn")
        self.sidebar_toggle_btn.setFixedSize(28, 28)
        self.sidebar_toggle_btn.setCheckable(True)
        self.sidebar_toggle_btn.setChecked(True)
        self.sidebar_toggle_btn.setToolTip("Toggle clip inspector (Ctrl+B)")
        self.sidebar_toggle_btn.setAccessibleName("Toggle clip inspector")
        self.sidebar_toggle_btn.clicked.connect(self.toggle_sidebar)
        right_layout.addWidget(self.sidebar_toggle_btn)

        self.command_bar._layout.addWidget(right_box)

        # Main Table & Controller
        self.file_table = DSTableWidget()
        self.file_table.setObjectName("ClipTable")
        self.file_table.setAccessibleName("Video clips table")
        self.table_controller = ClipTableController(
            table=self.file_table,
            rename_engine=self.rename_engine,
            parent=self,
        )
        # The clip list lives in the controller: read it via `clips`, never alias it.
        self.table_controller.selection_changed.connect(self.on_file_select_table)
        self.table_controller.item_play_requested.connect(self._play_clip_by_row)
        self.table_controller.item_inspect_requested.connect(self._inspect_clip_by_row)
        self.table_controller.item_open_folder_requested.connect(self._open_folder_by_row)
        self.table_controller.clips_removed.connect(self.probe_queue.cancel_filepaths)
        # A removed row must also retire its phantom "Reload stale row(s)"
        # offer: the prune pass in _update_stale_reload_button drops deferred
        # entries whose row is gone and hides the button when none remain.
        self.table_controller.clips_removed.connect(lambda _paths: self._update_stale_reload_button())
        self.table_controller.clips_mutated.connect(lambda _: self._update_empty_state())
        self.table_controller.clips_mutated.connect(lambda _: self.update_selection_counter())
        # Project dirty tracking: content changes only. Browsing (filter, search,
        # sort) never marks the project modified, and probe results are filtered
        # out in `_on_project_mutation` — the stored snapshot stays authoritative.
        self.table_controller.clips_mutated.connect(self._on_clips_changed)
        self.table_controller.clip_updated.connect(self._on_project_mutation)
        self.project_session.dirty_changed.connect(lambda _dirty: self._refresh_project_title())

        if getattr(self, '_saved_visible_cols', None):
            self.table_controller.set_visible_columns(self._saved_visible_cols)
        self.table_controller.column_visibility_changed.connect(lambda _: self.save_settings())

        self.table_controller.add_files_requested.connect(self.select_files)

        # Cast Bridge choreography lives in the MovieEnrichment coordinator;
        # the window only wires its signals.
        self.movie_enrichment = MovieEnrichment(
            tmdb_client=self.tmdb_client,
            table_controller=self.table_controller,
            parent=self,
        )

        # Empty Drop Zone Overlay
        self.empty_drop_zone = EmptyDropZoneOverlay(
            parent=self.table_controller.viewport, on_add_clicked=self.select_files
        )
        self.empty_drop_zone.filesDropped.connect(self.process_selected_files)
        self.table_controller.viewport.installEventFilter(self)

        # Unified Inspector Controls (encapsulated in ClipInspectorPanel)
        self.inspector_panel = ClipInspectorPanel(
            heroine_names=self.heroine_names,
            heroine_data=self.heroine_data,
            tmdb_cache=self.tmdb_cache,
            parent=self,
            tmdb_client=self.tmdb_client,
            settings_store=getattr(self, "settings_store", None),
            show_header=False,
        )

        # 1. Pinned Activity Strip (36 px) flush to right seam
        self.activity_strip = DSActivityStrip(self)
        self.activity_strip.add_tab("inspector", "Clip inspector", "sliders", "Alt+1")

        # 2. Right Drawer Container (hosting StackedWidget)
        self.drawer_container = RightDrawerContainer(self)
        self.drawer_container.register_page("inspector", "Clip inspector", self.inspector_panel)

        self.cover_art_panel = None
        self.mkv_props_panel = None
        self.activity_strip.setVisible(os.environ.get("CLIP_RENAMER_SHOW_WIREFRAMES") == "1")
        if os.environ.get("CLIP_RENAMER_SHOW_WIREFRAMES") == "1":
            self.activity_strip.add_tab("cover_art", "Cover art & posters", "image", "Alt+2")
            self.activity_strip.add_tab("mkv_props", "MKV properties", "layers", "Alt+3")
            self.cover_art_panel = CoverArtWireframePanel(self)
            self.mkv_props_panel = MkvPropertiesWireframePanel(self)
            self.drawer_container.register_page("cover_art", "Cover art & posters", self.cover_art_panel)
            self.drawer_container.register_page("mkv_props", "MKV stream properties", self.mkv_props_panel)

        self.sidebar_widget = self.drawer_container

        # Connect strip & drawer signals
        self.activity_strip.tabActivated.connect(self._on_activity_tab_activated)
        self.activity_strip.collapseRequested.connect(self.toggle_sidebar)
        self.drawer_container.collapseRequested.connect(self.toggle_sidebar)

        # The panel is a module: the window hands clips in and receives edits out.
        self.inspector_panel.closeRequested.connect(self.toggle_sidebar)
        self.inspector_panel.playThumbnailRequested.connect(self.play_selected_video)
        self.inspector_panel.personChosen.connect(self._on_person_chosen)
        self.inspector_panel.copyPreviewRequested.connect(self._on_preview_copied)
        self.inspector_panel.editsApplied.connect(self.apply_unified_edits)
        self.inspector_panel.formChanged.connect(self.update_preview_from_form)
        # Phase 3: typed-but-unapplied form values are the snapshot's staged edits.
        self.inspector_panel.formChanged.connect(self._refresh_snapshot)
        self.inspector_panel.movieSearchRequested.connect(self.movie_enrichment.search_movie)
        self.inspector_panel.movieTmdbLinkRequested.connect(self._on_tmdb_movie_link)
        self.inspector_panel.movieChosen.connect(self.movie_enrichment.announce_movie)
        self.inspector_panel.movie_palette.searchModeChanged.connect(self._on_search_mode_changed)
        self.movie_enrichment.statusMessage.connect(self.statusBar().showMessage)
        self.movie_enrichment.candidatesReady.connect(self.inspector_panel.show_movie_candidates)
        self.movie_enrichment.movieIdentityReady.connect(self._on_movie_identity)
        self.movie_enrichment.movieCastReady.connect(self.inspector_panel.set_movie_cast)
        self.movie_enrichment.previewRefreshRequested.connect(self.update_preview_from_form)

        # Global action buttons (status bar)
        self.history_btn = DSButton("History", variant="ghost", size="sm", icon_name="history")
        self.rename_btn = DSButton("Rename selected", variant="primary", size="sm", icon_name="rename")
        self.rename_btn.setEnabled(False)

    def restore_ui_state(self):
        # Called after widgets and layouts are created
        from base64 import b64decode

        try:
            if getattr(self, '_saved_geometry_b64', None):
                self.restoreGeometry(QByteArray(b64decode(self._saved_geometry_b64)))
                self._clamp_window_to_screen()
            if getattr(self, '_saved_state_b64', None):
                self.restoreState(QByteArray(b64decode(self._saved_state_b64)))
            if getattr(self, '_saved_splitter_state_b64', None) and hasattr(self, 'main_splitter'):
                self.main_splitter.restoreState(QByteArray(b64decode(self._saved_splitter_state_b64)))
            if hasattr(self, 'main_splitter'):
                # Guarantee horizontal orientation regardless of legacy or corrupted state
                if self.main_splitter.orientation() != Qt.Orientation.Horizontal:
                    self.main_splitter.setOrientation(Qt.Orientation.Horizontal)
                    self.main_splitter.setSizes([850, 380])
                elif not self.main_splitter.sizes() or self.main_splitter.sizes()[0] < 100:
                    self.main_splitter.setSizes([850, 380])
            saved_tab = getattr(self, '_saved_sidebar_tab', 'inspector')
            if hasattr(self, 'drawer_container'):
                self.drawer_container.set_active_page(saved_tab)
            if hasattr(self, '_saved_sidebar_visible') and hasattr(self, 'sidebar_widget'):
                is_vis = self._saved_sidebar_visible
                self.sidebar_widget.setVisible(is_vis)
                if hasattr(self, 'activity_strip'):
                    if is_vis:
                        self.activity_strip.set_active_tab(saved_tab, emit_signal=False)
                    else:
                        self.activity_strip.clear_active_tab()
                if hasattr(self, 'sidebar_toggle_btn'):
                    self.sidebar_toggle_btn.setChecked(is_vis)
                if hasattr(self, 'toggle_sidebar_action'):
                    self.toggle_sidebar_action.setChecked(is_vis)
            if getattr(self, '_saved_col_widths', None) and hasattr(self, 'table_controller'):
                if (
                    sum(self._saved_col_widths) > self.file_table.viewport().width()
                    and self.table_controller.row_count() == 0
                ):
                    self.table_controller.auto_fit_columns()
                else:
                    self.table_controller.set_column_widths(self._saved_col_widths)
            elif hasattr(self, 'table_controller'):
                self.table_controller.auto_fit_columns()
        except Exception as e:
            logger.info("%s", f"Warning: could not restore UI layout: {e}")
        finally:
            self._update_empty_state()

    def setup_layouts(self):
        main_layout = QVBoxLayout(self.central_widget)
        main_layout.setContentsMargins(0, 0, 0, 0)
        main_layout.setSpacing(0)

        # 1. Top command toolbar
        main_layout.addWidget(self.command_bar)

        # 2. Work Area (Splitter + Activity Strip outside the splitter)
        self.work_area = QWidget(self.central_widget)
        self.work_area.setObjectName("WorkAreaWidget")
        work_layout = QHBoxLayout(self.work_area)
        work_layout.setContentsMargins(0, 0, 0, 0)
        work_layout.setSpacing(0)

        # 3. Main Horizontal Splitter (Table on left, Drawer on right)
        self.main_splitter = QSplitter(Qt.Orientation.Horizontal)
        self.main_splitter.addWidget(self.file_table)
        self.main_splitter.addWidget(self.sidebar_widget)
        self.main_splitter.setCollapsible(0, False)
        self.main_splitter.setCollapsible(1, True)
        self.main_splitter.setSizes([850, 380])

        work_layout.addWidget(self.main_splitter, 1)
        work_layout.addWidget(self.activity_strip, 0)

        main_layout.addWidget(self.work_area, 1)
        self._update_empty_state()

    def _make_action(self, icon_name: str, text: str, parent: Optional[QWidget] = None) -> QAction:
        """Creates a QAction with a themed vector icon that survives theme switches.

        The glyph name is stamped on the action so ``update_all_icons`` can
        re-resolve it on a theme change instead of every caller remembering to.
        """
        action = QAction(get_icon(icon_name), text, parent or self)
        action.setProperty("vectorIcon", icon_name)
        return action

    def _tag_action(self, action: QAction, icon_name: str) -> QAction:
        """Adds the themed vector icon to an action created by a menu builder."""
        action.setIcon(get_icon(icon_name))
        action.setProperty("vectorIcon", icon_name)
        return action

    def create_actions(self):
        self.quit_action = self._make_action("log_out", "&Quit")
        self.quit_action.setShortcut(QKeySequence.StandardKey.Quit)
        self.quit_action.triggered.connect(self.close)

        self.select_files_action = self._make_action("folder", "Select &Files...")
        self.select_files_action.setShortcut("Ctrl+O")
        self.select_files_action.triggered.connect(self.select_files)

        # Project file actions (ADR-0007). Ctrl+O stays "Select Files".
        self.new_project_action = self._make_action("file_plus", "&New Project")
        self.new_project_action.setShortcut("Ctrl+N")
        self.new_project_action.triggered.connect(self.new_project)
        self.open_project_action = self._make_action("folder", "&Open Project...")
        self.open_project_action.setShortcut("Ctrl+Shift+O")
        self.open_project_action.triggered.connect(self.open_project_dialog)
        self.save_project_action = self._make_action("save", "&Save Project")
        self.save_project_action.setShortcut("Ctrl+S")
        self.save_project_action.triggered.connect(self.save_project)
        self.save_project_as_action = self._make_action("save", "Save Project &As...")
        self.save_project_as_action.setShortcut("Ctrl+Shift+S")
        self.save_project_as_action.triggered.connect(self.save_project_as_dialog)

        self.preview_all_action = self._make_action("preview", "Preview &All New Names")
        self.preview_all_action.triggered.connect(self.preview_all)
        self.dry_run_action = self._make_action("play", "Dry-Run Rename Plan")
        self.dry_run_action.triggered.connect(self.show_dry_run_dialog)
        self.undo_action = self._make_action("undo", "&Undo")
        self.undo_action.setShortcut(QKeySequence("Ctrl+Z"))
        self.undo_action.setEnabled(False)
        self.undo_action.triggered.connect(self.undo_session_command)
        self.redo_action = self._make_action("redo", "&Redo")
        self.redo_action.setShortcuts([QKeySequence("Ctrl+Y"), QKeySequence("Ctrl+Shift+Z")])
        self.redo_action.setEnabled(False)
        self.redo_action.triggered.connect(self.redo_session_command)

        self.history_action = self._make_action("history", "&View Rename History")
        self.history_action.triggered.connect(self.show_history_window)

        self.res_action = QAction("Use standard resolutions (e.g., 2160p)", self)
        self.res_action.setCheckable(True)
        self.res_action.setChecked(True)

        self.media_format_action = QAction("Include media format (HDR/DoVi)", self)
        self.media_format_action.setCheckable(True)
        self.media_format_action.setChecked(True)

        self.nfo_generation_action = QAction("Generate .NFO files on rename", self)
        self.nfo_generation_action.setCheckable(True)
        self.nfo_generation_action.setChecked(self.generate_nfo)  # Use loaded setting
        self.nfo_generation_action.triggered.connect(self.toggle_nfo_generation)

        # --- Theme Actions ---
        self.light_theme_action = self._make_action("sun", "Light")
        self.light_theme_action.setCheckable(True)
        self.light_theme_action.triggered.connect(lambda: self.set_theme("light"))

        self.dark_theme_action = self._make_action("moon", "Dark")
        self.dark_theme_action.setCheckable(True)
        self.dark_theme_action.triggered.connect(lambda: self.set_theme("dark"))

        self.theme_action_group = QActionGroup(self)
        self.theme_action_group.addAction(self.light_theme_action)
        self.theme_action_group.addAction(self.dark_theme_action)
        if self.current_theme == "dark":
            self.dark_theme_action.setChecked(True)
        else:
            self.light_theme_action.setChecked(True)

        # Collision strategy submenu actions
        self.collision_actions = {}
        for strat in COLLISION_STRATEGIES:
            act = QAction(strat.capitalize(), self)
            act.setCheckable(True)
            act.triggered.connect(lambda checked, s=strat: self.set_collision_strategy(s))
            self.collision_actions[strat] = act
        # Ensure one is checked
        self.collision_strategy = getattr(self, 'collision_strategy', 'ask')
        if self.collision_strategy not in COLLISION_STRATEGIES:
            self.collision_strategy = 'ask'
        self.collision_actions[self.collision_strategy].setChecked(True)

        # Movie Search Mode submenu actions
        self.movie_search_mode = getattr(self, "movie_search_mode", DEFAULT_MOVIE_SEARCH_MODE)
        self.movie_search_mode_group = QActionGroup(self)
        self.movie_search_mode_actions = {}
        modes = [
            ("hybrid", "Hybrid (Default)"),
            ("cache_only", "Cache Only (Offline)"),
            ("live_only", "Live Only"),
        ]
        for mode_key, label in modes:
            act = QAction(label, self)
            act.setCheckable(True)
            act.triggered.connect(lambda checked, m=mode_key: self.set_movie_search_mode(m))
            self.movie_search_mode_group.addAction(act)
            self.movie_search_mode_actions[mode_key] = act
        if self.movie_search_mode in self.movie_search_mode_actions:
            self.movie_search_mode_actions[self.movie_search_mode].setChecked(True)
        else:
            self.movie_search_mode = DEFAULT_MOVIE_SEARCH_MODE
            self.movie_search_mode_actions[DEFAULT_MOVIE_SEARCH_MODE].setChecked(True)
        # Inspector / Sidebar
        self.toggle_sidebar_action = self._make_action("sidebar", "Toggle &Inspector")
        self.toggle_sidebar_action.setShortcut("Ctrl+B")
        self.toggle_sidebar_action.setCheckable(True)
        self.toggle_sidebar_action.setChecked(True)
        self.toggle_sidebar_action.triggered.connect(self.toggle_sidebar)

        # Drawer tool tabs shortcuts (Alt+1 / Alt+2 / Alt+3) & Escape navigation
        self.tab1_shortcut = QShortcut(QKeySequence("Alt+1"), self)
        self.tab1_shortcut.activated.connect(lambda: self.activate_drawer_tab("inspector"))
        self.tab2_shortcut = QShortcut(QKeySequence("Alt+2"), self)
        self.tab2_shortcut.activated.connect(lambda: self.activate_drawer_tab("cover_art"))
        self.tab3_shortcut = QShortcut(QKeySequence("Alt+3"), self)
        self.tab3_shortcut.activated.connect(lambda: self.activate_drawer_tab("mkv_props"))
        self.esc_shortcut = QShortcut(QKeySequence("Escape"), self)
        self.esc_shortcut.activated.connect(self._on_escape_key)

        # Log related
        self.open_log_action = self._make_action("file_text", "Open Log File")
        self.open_log_action.triggered.connect(self.open_log_file)
        # About
        self.about_action = self._make_action("info", "About Clip Renamer")
        self.about_action.triggered.connect(self.show_about_dialog)

        # Edit menu remove clips action
        self.remove_clips_action = self._make_action("trash", "&Remove Selected Clips")
        self.remove_clips_action.setShortcut(QKeySequence.StandardKey.Delete)
        self.remove_clips_action.setShortcutContext(Qt.ShortcutContext.WidgetWithChildrenShortcut)
        self.remove_clips_action.triggered.connect(self.remove_selected_files)

        # View menu preview refresh
        self.refresh_previews_action = self._make_action("refresh", "&Refresh Previews")
        self.refresh_previews_action.setShortcut(QKeySequence("F5"))
        self.refresh_previews_action.triggered.connect(self.preview_all)

    def _create_file_menu(self, menubar) -> None:
        file_menu = DSMenu("&File", self)
        menubar.addMenu(file_menu)
        file_menu.addAction(self.select_files_action)
        file_menu.addSeparator()
        file_menu.addAction(self.new_project_action)
        file_menu.addAction(self.open_project_action)
        self.recent_projects_menu = DSMenu("Recent &Projects", file_menu)
        self._tag_action(self.recent_projects_menu.menuAction(), "history")
        file_menu.addMenu(self.recent_projects_menu)
        file_menu.addAction(self.save_project_action)
        file_menu.addAction(self.save_project_as_action)
        file_menu.addSeparator()
        file_menu.addAction(self.quit_action)

    def _create_edit_menu(self, menubar) -> None:
        edit_menu = DSMenu("&Edit", self)
        menubar.addMenu(edit_menu)
        edit_menu.addAction(self.undo_action)
        edit_menu.addAction(self.redo_action)
        edit_menu.addSeparator()
        edit_menu.addAction(self.select_all_action)
        edit_menu.addAction(self.select_none_action)
        edit_menu.addAction(self.invert_action)
        edit_menu.addSeparator()
        self.spotlight_action = self._make_action("search", "Spotlight &Search…")
        self.spotlight_action.setShortcut(QKeySequence("Ctrl+K"))
        self.spotlight_action.triggered.connect(self._open_spotlight_search)
        edit_menu.addAction(self.spotlight_action)
        self.spotlight_actresses_action = self._make_action("users", "Spotlight &Actresses…")
        self.spotlight_actresses_action.setShortcut(QKeySequence("Ctrl+Shift+K"))
        self.spotlight_actresses_action.triggered.connect(self._open_spotlight_actresses)
        edit_menu.addAction(self.spotlight_actresses_action)
        edit_menu.addSeparator()
        edit_menu.addAction(self.remove_clips_action)

    def _sync_view_columns_menu(self) -> None:
        if hasattr(self, 'table_controller') and hasattr(self, 'columns_menu'):
            self.table_controller.populate_column_menu(self.columns_menu)

    def _create_view_menu(self, menubar) -> None:
        view_menu = DSMenu("&View", self)
        menubar.addMenu(view_menu)
        view_menu.addAction(self.toggle_sidebar_action)
        view_menu.addSeparator()
        self.columns_menu = DSMenu("&Columns", view_menu)
        self.columns_menu.setIcon(get_icon("sliders"))
        self.columns_menu.menuAction().setProperty("vectorIcon", "sliders")
        self.columns_menu.aboutToShow.connect(self._sync_view_columns_menu)
        self._sync_view_columns_menu()
        view_menu.addMenu(self.columns_menu)
        view_menu.addSeparator()
        view_menu.addAction(self.refresh_previews_action)

    def _create_tools_menu(self, menubar) -> None:
        tools_menu = DSMenu("&Tools", self)
        menubar.addMenu(tools_menu)
        tools_menu.addAction(self.preview_all_action)
        tools_menu.addAction(self.dry_run_action)
        tools_menu.addSeparator()
        self.clip_database_action = tools_menu.addAction(get_icon("database"), "Database Manager…")
        self.clip_database_action.setProperty("vectorIcon", "database")
        self.clip_database_action.setShortcut("Ctrl+Shift+D")
        self.clip_database_action.triggered.connect(lambda: self.open_database_manager(initial_tab=0))
        tools_menu.addAction(self.history_action)
        tools_menu.addSeparator()
        self.mcp_setup_action = tools_menu.addAction(get_icon("sparkles"), "AI / MCP Setup…")
        self.mcp_setup_action.setProperty("vectorIcon", "sparkles")
        self.mcp_setup_action.triggered.connect(self.show_mcp_setup_dialog)
        self.recheck_tools_action = tools_menu.addAction(get_icon("refresh"), "Recheck FFmpeg / FFprobe")
        self.recheck_tools_action.setProperty("vectorIcon", "refresh")
        self.recheck_tools_action.triggered.connect(self.recheck_backend_tools)
        self.open_data_dir_action = tools_menu.addAction(get_icon("folder"), "Open Data Folder")
        self.open_data_dir_action.setProperty("vectorIcon", "folder")
        self.open_data_dir_action.triggered.connect(self.open_data_directory)
        tools_menu.addSeparator()
        tools_menu.addAction(self.open_log_action)

    def _create_settings_menu(self, menubar) -> None:
        settings_menu = DSMenu("&Settings", self)
        menubar.addMenu(settings_menu)
        theme_menu = DSMenu("&Theme", settings_menu)
        settings_menu.addMenu(theme_menu)
        theme_menu.addAction(self.light_theme_action)
        theme_menu.addAction(self.dark_theme_action)
        settings_menu.addSeparator()
        collision_menu = DSMenu("File Collision Strategy", settings_menu)
        settings_menu.addMenu(collision_menu)
        for strat in COLLISION_STRATEGIES:
            collision_menu.addAction(self.collision_actions[strat])
        settings_menu.addSeparator()
        settings_menu.addAction(self.res_action)
        settings_menu.addAction(self.media_format_action)
        settings_menu.addAction(self.nfo_generation_action)
        settings_menu.addSeparator()
        movie_search_menu = DSMenu("Movie Search Mode", settings_menu)
        settings_menu.addMenu(movie_search_menu)
        for act in self.movie_search_mode_actions.values():
            movie_search_menu.addAction(act)
        settings_menu.addSeparator()
        self.manage_actresses_action = settings_menu.addAction(get_icon("users"), "Manage cast directory…")
        self.manage_actresses_action.setProperty("vectorIcon", "users")
        self.manage_actresses_action.triggered.connect(lambda: self.open_database_manager(initial_tab=1))
        self.templates_action = settings_menu.addAction(get_icon("template"), "Naming Templates && Presets…")
        self.templates_action.setProperty("vectorIcon", "template")
        self.templates_action.triggered.connect(self.show_template_dialog)
        self.tmdb_token_action = settings_menu.addAction(get_icon("sparkles"), "TMDB API Token…")
        self.tmdb_token_action.setProperty("vectorIcon", "sparkles")
        self.tmdb_token_action.triggered.connect(self.show_tmdb_token_dialog)
        settings_menu.addSeparator()
        self.library_menu = DSMenu("Library Catalogue", settings_menu)
        self._tag_action(self.library_menu.menuAction(), "book_open")
        settings_menu.addMenu(self.library_menu)
        self.library_catalogue_action = self.library_menu.addAction(get_icon("book_open"), "")
        self.library_catalogue_action.setProperty("vectorIcon", "book_open")
        self.library_catalogue_action.triggered.connect(self.choose_library_catalogue)
        self.clear_library_catalogue_action = self.library_menu.addAction(get_icon("clear"), "Clear Library Catalogue")
        self.clear_library_catalogue_action.setProperty("vectorIcon", "clear")
        self.clear_library_catalogue_action.triggered.connect(self.clear_library_catalogue)
        self._update_library_indicator()

    def _create_help_menu(self, menubar) -> None:
        from PySide6.QtGui import QDesktopServices

        help_menu = DSMenu("&Help", self)
        menubar.addMenu(help_menu)
        help_menu.addAction(self.about_action)
        self.docs_action = self._make_action("external_link", "Documentation & GitHub…")
        self.docs_action.triggered.connect(
            lambda: QDesktopServices.openUrl(QUrl("https://github.com/vampdued/clip-renamer-py"))
        )
        help_menu.addAction(self.docs_action)

    def create_menus(self):
        menubar = self.menuBar()
        self._create_file_menu(menubar)
        self._create_edit_menu(menubar)
        self._create_view_menu(menubar)
        self._create_tools_menu(menubar)
        self._create_settings_menu(menubar)
        self._create_help_menu(menubar)
        self._refresh_recent_projects_menu()

    def show_about_dialog(self):
        from ui.dialogs.about_dialog import AboutDialog

        batch_count = self.history_repo.count() if hasattr(self, "history_repo") and self.history_repo else 0
        thread_count = self.thread_pool.maxThreadCount() if hasattr(self, "thread_pool") and self.thread_pool else 1

        dlg = AboutDialog(
            self,
            ffmpeg_available=self.ffmpeg_available,
            ffprobe_available=self.ffprobe_available,
            log_path=self.log_path,
            settings_path=self.settings_path,
            data_dir_path=str(self.data_dir.root),
            storage_mode=self.data_dir.mode,
            batch_count=batch_count,
            thread_count=thread_count,
            instance_id=self.gui_instance_id,
        )
        dlg.exec()

    def open_data_directory(self):
        from PySide6.QtGui import QDesktopServices

        QDesktopServices.openUrl(QUrl.fromLocalFile(str(self.data_dir.root)))

    def show_mcp_setup_dialog(self):
        from ui.dialogs.mcp_setup_dialog import McpSetupDialog

        dlg = McpSetupDialog(
            self,
            data_dir_path=str(self.data_dir.root),
            instance_id=self.gui_instance_id,
        )
        dlg.exec()

    def recheck_backend_tools(self):
        MediaInspector.reset_tool_cache()
        self._tools_detected = False
        self.detect_backend_tools_once()

    def create_status_bar(self):
        status_bar = self.statusBar()
        status_bar.setSizeGripEnabled(False)
        if getattr(self, "migrated_count", 0) > 0:
            status_bar.showMessage(f"Migrated {self.migrated_count} legacy files into ClipRenamerData/", 5000)
        else:
            status_bar.showMessage("Ready. Drag and drop video files here or use 'Select Files'.")

        self.selection_count_label = QLabel("0 files")
        self.selection_count_label.setObjectName("SelectionCountPill")
        self.selection_count_label.setFixedHeight(22)
        self.selection_count_label.setAlignment(Qt.AlignmentFlag.AlignCenter)

        self.status_actions_widget = QWidget()
        actions_layout = QHBoxLayout(self.status_actions_widget)
        actions_layout.setContentsMargins(0, 0, 12, 0)
        actions_layout.setSpacing(6)
        actions_layout.addWidget(self.selection_count_label)
        actions_layout.addWidget(_create_vsep())
        actions_layout.addWidget(self.history_btn)
        actions_layout.addWidget(self.rename_btn)
        status_bar.addPermanentWidget(self.status_actions_widget)
        # Phase 4 live rescan: one-click reload for stale-badged rows. Hidden
        # unless a remote event touched rows with staged (unsaved) edits.
        self._stale_reload_btn = QPushButton("Refresh from records")
        self._stale_reload_btn.setIcon(get_icon("refresh"))
        self._stale_reload_btn.setIconSize(QSize(14, 14))
        self._stale_reload_btn.setToolTip(
            "Rows whose Clip Record changed after this project was saved (or whose\n"
            "path moved in another instance). Your saved overrides were kept.\n"
            "Click to hydrate them from their current Clip Records."
        )
        self._stale_reload_btn.setVisible(False)
        self._stale_reload_btn.clicked.connect(self._reload_stale_rows)
        status_bar.addPermanentWidget(self._stale_reload_btn)

    def connect_signals(self):
        self.res_action.triggered.connect(self.refresh_resolutions_and_previews)
        self.res_action.triggered.connect(self._sync_controller_format_options)
        self.media_format_action.triggered.connect(self._on_format_options_changed)
        # NOTE: Button signals for select/add/remove were already connected when creating
        # the buttons via CommandToolBar.add_button(..., clicked=callback). Keeping
        # additional connections here caused each slot to execute twice per click,
        # which manifested most visibly as the file dialog reopening immediately.
        # Duplicate connections removed.
        # The controller owns the table's signals: selection flows through its
        # selection_changed, and cell edits through its single on_cell_changed.
        # clip_updated refreshes the inspector when the focused row is edited.
        self.table_controller.clip_updated.connect(self._on_clip_cell_updated)
        self.table_controller.cell_edit_committed.connect(self._on_cell_edit_committed)
        self.table_controller.clips_about_to_remove.connect(self._on_clips_about_to_remove)
        # Keep the Undo/Redo actions (labels, enabled state) in step with the stack.
        self.undo_stack.set_changed_callback(self._refresh_undo_redo_actions)
        self._refresh_undo_redo_actions()
        # Phase 3: selection changes republish the live GUI snapshot.
        self.table_controller.selection_changed.connect(self._refresh_snapshot)
        self.rename_btn.clicked.connect(self.rename_files)
        self.history_btn.clicked.connect(self.show_history_window)
        # Align the table controller's live-preview formatter with the active template
        self._sync_controller_format_options()

    def _sync_controller_format_options(self):
        """Keeps the table controller's live-preview formatter aligned with the active template.

        Without this, controller-generated previews (initial load, async probe
        completions) fall back to the legacy dotted formatter while the inspector
        preview uses the active template pattern — the "style flip" inconsistency.
        """
        if not hasattr(self, 'table_controller'):
            return
        options = self._rename_options()
        self.table_controller.set_options(
            template_pattern=options.template_pattern,
            include_media_format=options.include_media_format,
            use_standard_res=self.res_action.isChecked() if hasattr(self, 'res_action') else True,
        )

    def _on_format_options_changed(self):
        self._on_project_mutation()
        self._sync_controller_format_options()
        self.refresh_all_previews()

    def set_theme(self, theme_name: str):
        """Sets and applies the chosen theme, then saves it."""
        # Accept only known themes from ThemeManager
        if theme_name not in ("light", "dark"):
            return
        self.current_theme = theme_name
        self.apply_theme(theme_name)
        self.save_settings()

    def apply_theme(self, theme_name: str):
        app = QApplication.instance()
        # Sets the active token set, palette, and compiled QSS; every registered
        # vector icon (DSButton, DSSearchInput, DSMenu) re-tints itself.
        self.theme_manager.apply(app, theme_name)
        if hasattr(self, 'inspector_panel'):
            self.inspector_panel.refresh_theme(theme_name)
        if hasattr(self, 'drawer_container'):
            self.drawer_container.refresh_theme(theme_name)
        # Progress-bar specifics live in the design-system QSS (FileLoadProgressBar)
        self.update_all_icons()

    def update_all_icons(self):
        """Re-tints the window's QAction glyphs after a theme change.

        Each action was stamped with its glyph name by ``_make_action`` /
        ``_tag_action``, so this pass re-resolves the name instead of keeping a
        parallel list that could drift from the construction sites. DSButton /
        DSSearchInput instances re-tint themselves through the design_system
        icon refresh registry, so they need nothing here.
        """
        for action in self.findChildren(QAction):
            icon_name = action.property("vectorIcon")
            if icon_name:
                action.setIcon(get_icon(icon_name))

        self._stale_reload_btn.setIcon(get_icon("refresh"))
        if hasattr(self, "empty_drop_zone"):
            self.empty_drop_zone.refresh_icons()

    @Slot(str)
    def _on_preview_copied(self, text: str) -> None:
        """Acknowledge a preview copy that the panel already put on the clipboard."""
        self._last_copied_preview = text
        self.statusBar().showMessage("Copied new filename to clipboard.", 2500)

    def play_selected_video(self):
        selected_rows = self.table_controller.get_selected_row_indices()
        if selected_rows:
            self._play_clip_by_row(selected_rows[0])

    def invert_selection(self):
        self.table_controller.invert_selection()
        self.update_selection_counter()

    def set_collision_strategy(self, strategy: str):
        if strategy not in COLLISION_STRATEGIES:
            return
        self.collision_strategy = strategy
        self._on_project_mutation()
        # Update checked states
        for strat, act in self.collision_actions.items():
            act.setChecked(strat == strategy)
        self.save_settings()

    def set_movie_search_mode(self, mode: str) -> None:
        if mode not in VALID_MOVIE_SEARCH_MODES:
            return
        self.movie_search_mode = mode
        store = getattr(self, "settings_store", None)
        if store is not None:
            try:
                store.update(movie_search_mode=mode, auto_save=True)
            except Exception as err:
                logger.debug("Failed saving movie_search_mode setting: %s", err)
        if hasattr(self, "inspector_panel") and self.inspector_panel._movie_palette:
            self.inspector_panel._movie_palette.set_search_mode(mode, persist=False)
        if hasattr(self, "movie_search_mode_actions"):
            act = self.movie_search_mode_actions.get(mode)
            if act and not act.isChecked():
                act.setChecked(True)

    def _on_search_mode_changed(self, mode: str) -> None:
        self.movie_search_mode = mode
        if hasattr(self, "movie_search_mode_actions"):
            act = self.movie_search_mode_actions.get(mode)
            if act and not act.isChecked():
                act.setChecked(True)

    def toggle_nfo_generation(self):
        """Toggle NFO file generation on/off."""
        self.generate_nfo = self.nfo_generation_action.isChecked()
        self._on_project_mutation()
        self.save_settings()
        status = "enabled" if self.generate_nfo else "disabled"
        self.statusBar().showMessage(f"NFO file generation {status}", 3000)

    # ------------------------------------------------------------------
    # Session undo / redo (Ctrl+Z / Ctrl+Y / Ctrl+Shift+Z)
    # ------------------------------------------------------------------

    def _push_command(self, command) -> None:
        """Records one undoable working-set change on the session stack."""
        self.undo_stack.push(command)
        self._on_project_mutation()

    def _refresh_undo_redo_actions(self) -> None:
        """Keeps the Undo/Redo actions (labels + enabled state) in step."""
        undo_label = self.undo_stack.undo_label
        undo_text = f"&Undo {undo_label}" if undo_label else "&Undo"
        if hasattr(self, "undo_action"):
            self.undo_action.setText(undo_text)
            self.undo_action.setEnabled(self.undo_stack.can_undo)
        if hasattr(self, "undo_btn"):
            self.undo_btn.setEnabled(self.undo_stack.can_undo)
            self.undo_btn.setToolTip(f"Undo {undo_label} (Ctrl+Z)" if undo_label else "Undo (Ctrl+Z)")

        redo_label = self.undo_stack.redo_label
        redo_text = f"&Redo {redo_label}" if redo_label else "&Redo"
        if hasattr(self, "redo_action"):
            self.redo_action.setText(redo_text)
            self.redo_action.setEnabled(self.undo_stack.can_redo)
        if hasattr(self, "redo_btn"):
            self.redo_btn.setEnabled(self.undo_stack.can_redo)
            self.redo_btn.setToolTip(f"Redo {redo_label} (Ctrl+Y)" if redo_label else "Redo (Ctrl+Y)")

    @Slot()
    def undo_session_command(self) -> None:
        self._run_session_command("undo")

    def _undo_batch_via_plane(self, batch_id: int) -> UndoResult:
        """Undo one rename batch through the control plane (Step 1).

        The single undo_fn for session RenameBatchCommands (own executes and
        poll-mirrored ones) and the History dialog's batch branch: the plane
        performs the same engine undo and records the canonical ``"undo"``
        row (details.batch_id, moves payload) that the poll's History rebuild
        and mirrored-command drop key on. The legacy ``gui.undo`` row carried
        details={} so other windows did neither.

        No ``instance_id`` argument: :meth:`_build_plane` already stamps this
        window's gui_instance_id, and op_undo's instance_id is a *targeting*
        knob for another instance's data dir (a stale registry id would raise
        NotFoundError) — not a stamp. A missing batch raises NotFoundError
        from the op where the engine returned (0, [issue]); that surface is
        preserved here so a pruned batch degrades to an issue line, not a
        failed session undo.
        """
        try:
            result = dispatch(
                self._build_plane(),
                op_undo,
                ctx=self._dispatch_ctx(),
                _op_id="undo",
                batch_id=batch_id,
                confirmed=True,
                kind="batch",
            )
        except NotFoundError as exc:
            return UndoResult(0, [str(exc)])
        return UndoResult(result["success_count"], list(result["issues"]))

    def _hydrate_video(self, video) -> None:
        """Refresh one working-set clip from its re-read record + mirror its row.

        The post-op half of a plane field undo/redo: the op inverse is
        canonical, so the table follows the record — never the other way
        round. A missing record leaves the clip untouched (the op would
        already have refused in that case).
        """
        record = self.clip_repo.get_by_path(video.filepath)
        if record is not None:
            self.metadata_reconciler.hydrate(video, record)
        row = self._video_row(video)
        if 0 <= row < self.table_controller.row_count():
            self.table_controller.set_field_cells(row, video, set(self.table_controller.EDIT_FIELD_COLUMNS))
            self.table_controller.update_preview_for_video(video)

    def _fields_via_plane(self, command, direction: str) -> UndoResult:
        """Undo/redo one ClipFieldsCommand through the plane where it has data-edit ids (Step 3).

        Per clip, in command order: no id → the memory applier, exactly as
        today. With an id, the op path runs and the op inverse (undo) or
        forward payload (redo) is canonical — the memory applier is NOT
        also run, or name/code canonicalisation would diverge. After a
        successful op the clip hydrates from the record.
        - Already in the desired state (undone out-of-band, or never
          undone): hydrate only, no warning — the record is already right.
        - Stack-order refusal (RevisionMismatchError) or any other plane
          error: NEVER force-undo. The table falls back to the memory
          applier and the failure joins the single visible warning below,
          so the table/record divergence is disclosed, never silent.
        Bulk is partial-failure shaped by construction: each clip attempts
        independently and all failures land in ONE dialog, mirroring how
        bulk edit presents partial saves.
        """
        states = command.before if direction == "undo" else command.after
        ids = list(command.data_edit_ids or [])
        ids += [None] * (len(states) - len(ids))
        issues: List[str] = []
        reverted = 0
        for state, edit_id in zip(states, ids):
            video = state.video
            if edit_id is None:
                command.applier(video, state.fields)
                reverted += 1
                continue
            try:
                if direction == "undo":
                    dispatch(
                        self._build_plane(),
                        op_undo_data_edit,
                        ctx=self._dispatch_ctx(),
                        _op_id="undo_data_edit",
                        edit_id=edit_id,
                        confirmed=True,
                    )
                else:
                    dispatch(
                        self._build_plane(),
                        op_redo_data_edit,
                        ctx=self._dispatch_ctx(),
                        _op_id="redo_data_edit",
                        edit_id=edit_id,
                        confirmed=True,
                    )
            except (AlreadyUndoneError, NotUndoneError):
                self._hydrate_video(video)
                reverted += 1
                continue
            except RevisionMismatchError:
                command.applier(video, state.fields)
                issues.append(video.filename)
                continue
            except ControlPlaneError as exc:
                command.applier(video, state.fields)
                issues.append(f"{video.filename}: {exc}")
                continue
            self._hydrate_video(video)
            reverted += 1
        if issues:
            if direction == "undo":
                QMessageBox.warning(
                    self,
                    "Undo Partially Applied",
                    f"{len(issues)} clip(s) could not be reverted in the saved record — a newer "
                    "edit sits on top, so only the table shows the old values. Undo the newer "
                    "edit first to fully revert:\n" + "\n".join(issues[:5]),
                )
            else:
                QMessageBox.warning(
                    self,
                    "Redo Partially Applied",
                    f"{len(issues)} clip(s) could not be re-applied in the saved record — the "
                    "record changed after the undo, so only the table shows the new values. "
                    "Re-apply them by hand if still wanted:\n" + "\n".join(issues[:5]),
                )
        return UndoResult(reverted, issues)

    @Slot()
    def redo_session_command(self) -> None:
        self._run_session_command("redo")

    def _run_session_command(self, direction: str) -> None:
        """Runs one command off the session stack; issues go to the status bar."""
        if self._applying_command:
            return
        self._applying_command = True
        try:
            command = self.undo_stack.undo() if direction == "undo" else self.undo_stack.redo()
        except Exception as exc:
            self.logger.warning("Session %s failed: %s", direction, exc)
            self.statusBar().showMessage(f"{direction.capitalize()} failed: {exc}")
            return
        finally:
            self._applying_command = False

        if command is None:
            self.statusBar().showMessage(f"Nothing to {direction}.")
            return

        label = getattr(command, "label", "change")
        message = f"{'Undid' if direction == 'undo' else 'Redid'}: {label}"
        result = getattr(command, "last_result", None)
        issues = list(getattr(result, "issues", None) or [])
        if issues:
            message += f" — {len(issues)} issue(s)"
            self.logger.warning("Session %s issues: %s", direction, "; ".join(str(i) for i in issues))
        self.statusBar().showMessage(message, 5000)

        # The working set changed: mark the project dirty and re-sync the
        # view (explicit-save lifecycle: nothing autosaves).
        try:
            self.project_session.mark_dirty()
        except Exception:
            pass
        # The History dialog's State column (Applied/Partial/Undone) would
        # otherwise show the pre-command state until the next activity event.
        self.rename_history = self.load_history()
        if self._history_dialog is not None:
            self._history_dialog.refresh(self.rename_history, self._load_data_edit_dicts())
        # Live-GUI feed: the undo already happened through the plane (the
        # command's undo_fn is _undo_batch_via_plane), which recorded the
        # canonical "undo" row — no gui.undo row anymore (Step 1).
        self.update_selection_counter()
        self._update_empty_state()
        if self.table_controller.has_selection():
            self.on_file_select_table()

    # --------------------------------------------------- recording hooks ---

    def _on_cell_edit_committed(self, row: int, field: str, old_value, new_value) -> None:
        """Records a validated table-cell edit as an undoable command."""
        if self._applying_command or self._loading_project or self._suppress_recording or not field:
            return
        video = self.table_controller.video_for_row(row)
        if video is None:
            return
        label = self.EDIT_FIELD_LABELS.get(field, field.replace("_", " ").title())
        self._push_command(
            ClipFieldsCommand(
                label=f"{label} edit",
                before=[ClipFieldState(video, {field: old_value})],
                after=[ClipFieldState(video, {field: new_value})],
                applier=self._apply_clip_fields,
            )
        )

    def _on_clips_about_to_remove(self, videos) -> None:
        """Records a removal (or a clear) as an undoable command."""
        if not videos or self._applying_command or self._loading_project or self._suppress_recording:
            return
        entries = sorted((self._video_row(v), v) for v in videos)
        self._push_command(
            ClipsCommand(
                label=f"Remove {len(entries)} clip(s)",
                entries=entries,
                was_add=False,
                adder=self._add_clip_entry,
                remover=self._remove_clip_entry,
            )
        )

    def _record_clips_added(self, entries) -> None:
        """Records one add-clips command for a drop or file-selection batch."""
        if not entries or self._applying_command or self._loading_project or self._suppress_recording:
            return
        self._push_command(
            ClipsCommand(
                label=f"Add {len(entries)} clip(s)",
                entries=list(entries),
                was_add=True,
                adder=self._add_clip_entry,
                remover=self._remove_clip_entry,
            )
        )

    def _record_field_changes(self, changes, label: str, data_edit_ids: Optional[List[Optional[int]]] = None) -> None:
        """Pushes one command for a batch of (video, before, after) field diffs.

        When ``data_edit_ids`` is given (one id per change, aligned with
        ``changes``; None for a clip with no data-edit row), the command
        undoes/redoes through the plane (Step 3) instead of the memory
        applier. No ids — cell edits, copilot applications — means the
        command stays memory-only, exactly as before.
        """
        if not changes or self._applying_command or self._loading_project or self._suppress_recording:
            return
        command = ClipFieldsCommand(
            label=label,
            before=[ClipFieldState(video, before) for video, before, _ in changes],
            after=[ClipFieldState(video, after) for video, _, after in changes],
            applier=self._apply_clip_fields,
            data_edit_ids=data_edit_ids,
        )
        if data_edit_ids is not None:
            command.undo_fn = lambda cmd: self._fields_via_plane(cmd, "undo")
            command.redo_fn = lambda cmd: self._fields_via_plane(cmd, "redo")
        self._push_command(command)

    # -------------------------------------------------- command callbacks ---

    def _video_row(self, video: VideoFile) -> int:
        """The row currently showing a clip (len(clips) when it is not in the table)."""
        try:
            return self.table_controller.video_files.index(video)
        except ValueError:
            return len(self.table_controller.video_files)

    def _add_clip_entry(self, index: int, video: VideoFile) -> None:
        """Re-inserts a clip for undo/redo (position restored, clamped)."""
        self.table_controller.insert_video(video, index)
        self._update_empty_state()
        self.update_selection_counter()

    def _remove_clip_entry(self, video: VideoFile) -> None:
        """Removes a clip by identity for undo/redo."""
        self.table_controller.remove_video(video)
        self._update_empty_state()
        self.update_selection_counter()

    def _snapshot_fields(self, video: VideoFile) -> Dict[str, Any]:
        """All command-carryable field values of a clip, in domain form."""
        return {
            "movie": video.movie_name,
            "year": video.year,
            "source": video.source,
            "cast": list(video.cast),
            "scene_tag": video.scene_tag,
            "tmdb_movie_id": getattr(video, "tmdb_movie_id", None),
            "media_type": getattr(video, "media_type", None),
            "content_type": getattr(video, "content_type", None),
        }

    def _changed_fields(self, before: Dict[str, Any], after: Dict[str, Any]) -> Dict[str, Any]:
        """The names/values that differ between two field snapshots."""
        return {name: value for name, value in after.items() if value != before.get(name)}

    def _apply_clip_fields(self, video: VideoFile, fields: Dict[str, Any]) -> None:
        """Writes one captured field state onto a clip and mirrors its row.

        The single applier behind every ClipFieldsCommand (cell edits,
        inspector applies, cast chips).
        """
        for name, value in fields.items():
            attr = FIELD_ATTRS.get(name)
            if attr is not None:
                setattr(video, attr, list(value) if name == "heroines" else value)
            elif name in ("tmdb_movie_id", "media_type", "content_type"):
                setattr(video, name, value)
        row = self._video_row(video)
        if 0 <= row < self.table_controller.row_count():
            self.table_controller.set_field_cells(row, video, set(fields))
            self.table_controller.update_preview_for_video(video)

    def _sync_table_after_batch_state_change(self, batch_id: int) -> None:
        """Retargets table rows after an undo / re-apply of a rename batch.

        Rows whose files moved are pointed at their new location so previews,
        probing, and later renames keep working without a full table rebuild;
        items whose clips are not in the table are left alone (the batch may
        predate this session).
        """
        if getattr(self, "history_repo", None) is None:
            return
        batch = self.history_repo.get_batch(batch_id)
        if batch is None:
            return
        touched = 0
        for item in batch.items:
            if item.status not in ("success", "renamed"):
                continue
            if item.undo_state == "undone":
                source, target = item.dst_path, item.src_path
            else:
                source, target = item.src_path, item.dst_path
            if not source or not target:
                continue
            if not os.path.exists(target):
                continue
            video = self.table_controller.get_video_by_filepath(source)
            if video is None:
                continue
            video.retarget(target)
            row = self._video_row(video)
            self.table_controller.update_preview_for_video(video)
            if 0 <= row < self.table_controller.row_count():
                self.table_controller.refresh_row(row)
            touched += 1
        if touched:
            self._update_empty_state()
            if self.table_controller.has_selection():
                self.on_file_select_table()

    def _drop_batch_commands(self, batch_id: int) -> None:
        """Drops stack commands for a batch another actor reverted or re-applied."""
        self.undo_stack.drop(lambda cmd: isinstance(cmd, RenameBatchCommand) and cmd.batch_id == batch_id)

    def filter_table(self, text: str):
        self.table_controller.filter_by_text(text)

    def eventFilter(self, watched, event):
        if hasattr(self, 'empty_drop_zone') and hasattr(self, 'table_controller'):
            if watched == self.table_controller.viewport and event.type() == QEvent.Type.Resize:
                self.empty_drop_zone.setGeometry(self.table_controller.viewport.rect())
                if self.table_controller.row_count() == 0 and not getattr(self, '_saved_col_widths', None):
                    self.table_controller.auto_fit_columns()
        return super().eventFilter(watched, event)

    def _update_empty_state(self):
        if not hasattr(self, 'empty_drop_zone') or not hasattr(self, 'table_controller'):
            return
        is_empty = self.table_controller.row_count() == 0
        self.empty_drop_zone.setVisible(is_empty)
        if is_empty:
            self.file_table.horizontalScrollBar().setValue(0)
            self.file_table.verticalScrollBar().setValue(0)
            self.file_table.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
            self.file_table.setVerticalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
            self.empty_drop_zone.setGeometry(self.table_controller.viewport.rect())
            self.empty_drop_zone.raise_()
        else:
            self.file_table.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAsNeeded)
            self.file_table.setVerticalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAsNeeded)

    def dragEnterEvent(self, event: QDragEnterEvent):
        if event.mimeData().hasUrls():
            urls = event.mimeData().urls()
            if any(url.toLocalFile().lower().endswith(VIDEO_EXTENSIONS) for url in urls if url.isLocalFile()):
                event.acceptProposedAction()
            else:
                event.ignore()
        else:
            event.ignore()

    def dragLeaveEvent(self, event):
        event.accept()

    def dropEvent(self, event: QDropEvent):
        files_to_process = []
        if event.mimeData().hasUrls():
            for url in event.mimeData().urls():
                if url.isLocalFile():
                    path = url.toLocalFile()
                    if os.path.isfile(path) and path.lower().endswith(VIDEO_EXTENSIONS):
                        files_to_process.append(path)
                    elif os.path.isdir(path):
                        for root, _, filenames in os.walk(path):
                            for filename in filenames:
                                if filename.lower().endswith(VIDEO_EXTENSIONS):
                                    files_to_process.append(os.path.join(root, filename))

            if files_to_process:
                self.process_selected_files(files_to_process)
            event.acceptProposedAction()
        else:
            event.ignore()

    def process_selected_files(self, filepaths: List[str]):
        if not filepaths:
            return
        self.logger.info(f"Process request for {len(filepaths)} file(s)")

        current_paths_in_table = {vf.filepath for vf in self.table_controller.clips}
        files_to_process = sorted(
            list(set(os.path.normpath(fp) for fp in filepaths if os.path.normpath(fp) not in current_paths_in_table))
        )

        if not files_to_process:
            self.statusBar().showMessage("All selected files are already in the list.")
            return

        # If previous batch still has unsurfaced issues, surface before resetting
        if getattr(self, '_pending_probe_jobs', 0) > 0 and (
            self._batch_background_errors or self._batch_background_warnings
        ):
            self._show_batch_background_summary()
        # Reset for new batch
        self._pending_probe_jobs = 0
        self._batch_background_errors = []
        self._batch_background_warnings = []
        self.last_selected_dir = os.path.dirname(files_to_process[0])
        # Settings are now saved on close or theme change

        # Add quickly with placeholder data, then schedule via bounded MediaProbeQueue
        new_videos_added_count = 0
        valid_fps_to_probe = []
        added_entries: List[Tuple[int, VideoFile]] = []
        for filepath in files_to_process:
            if os.path.splitext(filepath)[1].lower() in VIDEO_EXTENSIONS:
                video = VideoFile(filepath)
                # Identity is resolved on add and made durable immediately, so
                # previews, edits, and later renames all name the same record.
                self.rename_engine.resolve_clip_id(video)
                self._record_clip(video, current_path=video.filepath)
                # Placeholder media info
                video.media_info = {
                    'width': 0,
                    'height': 0,
                    'video_codec': 'Loading',
                    'duration': '…',
                    'media_format': '…',
                    'resolution': '…',
                }
                row = self.table_controller.add_video(video)
                added_entries.append((row, video))
                new_videos_added_count += 1
                valid_fps_to_probe.append(video.filepath)

        if added_entries:
            # One command for the whole drop/selection, not one per file.
            self._record_clips_added(added_entries)

        if valid_fps_to_probe:
            self._queue_probe_batch(valid_fps_to_probe)

        self.statusBar().showMessage(
            f"Queued {new_videos_added_count} new files for analysis. Total: {len(self.table_controller.clips)}."
        )
        self.logger.info(
            f"Queued {new_videos_added_count} new files for analysis (total now {len(self.table_controller.clips)})."
        )
        self.update_selection_counter()
        if self.table_controller.row_count() > 0 and self.table_controller.selected_count() == 0:
            self.table_controller.select_row(0)

    @Slot(dict)
    def _on_async_probe_complete(self, payload: Dict[str, Any]):
        """Handle completion of async media probe."""
        if payload.get('errors'):
            self._batch_background_errors.extend(payload['errors'])
        if payload.get('warnings'):
            self._batch_background_warnings.extend(payload['warnings'])
        ffmpeg_missing = payload.get('ffmpeg_missing', False)
        ffprobe_missing = payload.get('ffprobe_missing', False)

        self._applying_probe = True
        try:
            self.table_controller.update_probe_result(
                payload,
                use_standard_res=self.res_action.isChecked(),
            )
        finally:
            self._applying_probe = False

        # Refresh inspector if the completed file is in active selection
        selected = self.table_controller.selected_videos()
        if any(os.path.normpath(v.filepath) == os.path.normpath(payload.get('filepath', '')) for v in selected):
            self.on_file_select_table()

        if ffmpeg_missing or ffprobe_missing:
            self.handle_backend_tool_availability(ffmpeg_missing, ffprobe_missing)

    @Slot(int, int)
    def _on_probe_progress_updated(self, completed: int, total: int):
        if total > 0 and completed < total:
            self.statusBar().showMessage(f"Analyzing media files: {completed}/{total} completed…")
        elif total > 0 and completed >= total:
            self.statusBar().showMessage(f"Media analysis complete ({total} files).", 4000)

    @Slot()
    def _on_probe_queue_drained(self):
        if self._batch_background_errors or self._batch_background_warnings:
            self._show_batch_background_summary()
        self.logger.info('All probe jobs finished.')

    def _show_batch_background_summary(self):
        if not (self._batch_background_errors or self._batch_background_warnings):
            return
        sections: List[str] = []
        if self._batch_background_errors:
            sections.append("<b>Errors:</b>")
            for msg in sorted(set(self._batch_background_errors)):
                sections.append(f"&nbsp;• {msg}")
        if self._batch_background_warnings:
            if sections:
                sections.append("<br>")
            sections.append("<b>Warnings:</b>")
            for msg in sorted(set(self._batch_background_warnings)):
                sections.append(f"&nbsp;• {msg}")
        html = "<div style='white-space:pre-wrap'>" + "<br>".join(sections) + "</div>"
        QMessageBox.information(self, "Background Processing Report", html)
        self._batch_background_errors.clear()
        self._batch_background_warnings.clear()

    def handle_backend_tool_availability(self, ffmpeg_missing: bool, ffprobe_missing: bool):
        msgs = []
        if ffmpeg_missing and not self._ffmpeg_missing_alerted:
            msgs.append(f"{FFMPEG_PATH} not found. Thumbnail generation disabled.")
            self._ffmpeg_missing_alerted = True
        if ffprobe_missing and not self._ffprobe_missing_alerted:
            msgs.append(f"{FFPROBE_PATH} not found. Media info probing disabled.")
            self._ffprobe_missing_alerted = True
        if msgs:
            msgs.append("Install ffmpeg (it includes ffprobe) and add its folder to PATH, then restart the app.")
            # The user keeps the file list and the rename workflow: tools only drive
            # probing and thumbnails, and locking selection out would make the app
            # unusable even though details can be typed by hand.
            QMessageBox.warning(self, "Missing Tools", "\n".join(msgs))
            self.logger.warning("; ".join(msgs))

    def select_all_files(self):
        self.table_controller.select_all()

    def select_no_files(self):
        self.table_controller.select_none()

    def remove_selected_files(self):
        if not self.table_controller.get_selected_row_indices():
            QMessageBox.information(self, "Info", "No files selected for removal.")
            return
        removed = self.table_controller.remove_selected_clips()
        self.update_selection_counter()
        self._update_empty_state()
        self.statusBar().showMessage(
            f"Removed {len(removed)} files. {self.table_controller.row_count()} files remaining."
        )

    def _add_video_to_table(self, video: VideoFile):
        self.table_controller.add_video(video)
        self._update_empty_state()

    def _heroine_data_from_repo(self) -> Dict[str, Dict[str, Any]]:
        """The in-memory Codebook working set, projected from the actress repository.

        The actress database is the single source of truth; this dict is a
        read snapshot the UI (completers, inspector, dialogs) consumes.
        """
        if hasattr(self, "actress_repo") and self.actress_repo:
            return self.actress_repo.as_codebook_dict()
        return {}

    def load_history(self) -> List[Dict[str, Any]]:
        """History lives in a single store: the SQLite HistoryRepository."""
        if getattr(self, "history_repo", None) is not None:
            return self.history_repo.as_legacy_history()
        return []

    def _record_user_activity(self, operation: str, summary: str, affected: Optional[Dict[str, Any]] = None) -> None:
        """Log one of the user's own GUI actions to the live activity feed.

        Same shape as the control plane's rows (actor="user" + this GUI's
        instance_id + structured ``affected`` targets), so agents polling the
        feed see what the user did. Observability only: never raises, never
        breaks the operation — the feed contract of _record_activity.
        """
        try:
            self.activity_repo.record(
                "user",
                operation,
                summary,
                affected=dict(affected or {}),
                instance_id=getattr(self, "gui_instance_id", None),
            )
        except Exception as exc:
            self.logger.warning("Could not record user activity event: %s", exc)

    def _poll_activity_events(self) -> None:
        """Surface control-plane (CLI/MCP) mutations live in the GUI.

        Runs about once a second. Rebuilds the cached history from the
        repository (never trusts a stale list) and pushes fresh data into any
        open History/Actress dialogs. Never raises: a failed poll is logged
        once and retried on the next tick.

        Watermarking is per-event (F-073): ``_last_activity_id`` advances only
        past events the tick fully handled. A failed event stops the tick and
        is retried next tick — a partial failure can no longer silently drop
        events. Every handler is therefore retry-safe (history/codebook
        rebuilds are idempotent; the undo-stack push is batch_id-idempotent).
        """
        try:
            events = self.activity_repo.since(self._last_activity_id)
        except Exception as exc:
            if not self._activity_poll_warned:
                self.logger.warning("Activity feed poll failed (will retry silently): %s", exc)
                self._activity_poll_warned = True
            return
        if not events:
            return
        latest = events[-1]
        self.statusBar().showMessage(f"[{latest.actor}] {latest.summary}", 5000)
        # Rebuild, don't repaint: the cached lists may be arbitrarily stale.
        # Caches are always refreshed (so dialogs opened later see fresh
        # data); open dialogs additionally get the new data pushed live.
        history_rebuilt = False
        codebook_reloaded = False
        for ev in events:
            try:
                history_rebuilt = self._poll_apply_history(ev, history_rebuilt)
                self._poll_apply_undo_stack(ev)
                codebook_reloaded = self._poll_apply_codebook(ev, codebook_reloaded)
                self._poll_apply_rescan(ev)
            except Exception as exc:
                self.logger.warning(
                    "Activity feed event #%s (%s) failed; watermark held, will retry next tick: %s",
                    ev.id,
                    ev.operation,
                    exc,
                )
                break
            self._last_activity_id = ev.id or self._last_activity_id

    def _poll_apply_history(self, ev, rebuilt: bool) -> bool:
        """Rebuild cached history for data-changing ops — once per tick (F-073)."""
        if rebuilt:
            return True
        if ev.operation in ("execute", "undo", "redo", "clip.edit", "codebook.edit", "template.edit", "template.add"):
            self.rename_history = self.load_history()
            if self._history_dialog is not None:
                self._history_dialog.refresh(self.rename_history, self._load_data_edit_dicts())
            return True
        return False

    def _poll_apply_undo_stack(self, ev) -> None:
        """Mirror external rename batches on the session stack (F-073).

        Idempotent by batch_id: a retried tick must not push the same batch
        twice. An external undo drops the matching command instead.
        """
        details = ev.details if isinstance(ev.details, dict) else {}
        batch_id = details.get("batch_id")
        if not isinstance(batch_id, int):
            return
        # Own-instance user undos are already applied locally — the undone
        # command sits in the redo branch, and drop() removes from BOTH
        # branches, so processing our own row would kill Ctrl+Y (Step 1).
        # The actor check is load-bearing (mirrors _poll_apply_rescan): a
        # CLI/MCP undo targeted at this window carries our id yet is
        # external work whose mirror must drop.
        if ev.instance_id == self.gui_instance_id and ev.actor == "user":
            return
        if ev.operation == "execute":
            if not self.undo_stack.has(lambda cmd: isinstance(cmd, RenameBatchCommand) and cmd.batch_id == batch_id):
                self._push_command(
                    RenameBatchCommand(
                        label=f"[{ev.actor}] rename batch #{batch_id}",
                        batch_id=batch_id,
                        undo_fn=self._undo_batch_via_plane,
                        redo_fn=self.rename_engine.reapply_batch,
                        sync_fn=self._sync_table_after_batch_state_change,
                    )
                )
        elif ev.operation == "undo":
            self._drop_batch_commands(batch_id)

    def _poll_apply_codebook(self, ev, reloaded: bool) -> bool:
        """Reload the codebook cache on external adds — once per tick (F-073)."""
        if reloaded:
            return True
        if ev.operation == "codebook_add":
            self._reload_codebook_cache()
            self._push_codebook_to_dialog()
            return True
        return False

    def _poll_apply_rescan(self, ev) -> None:
        """Dispatch one event to the Phase 4 live rescan (F-073).

        Own-instance *user* events are already applied locally — skip them.
        The actor check is load-bearing: a CLI/MCP call that targets this
        GUI is recorded in this GUI's feed with this instance_id, yet it is
        still external work this window has not applied, so it must rescan.
        Two GUIs on one data dir stay covered by the instance_id check:
        GUI #1's user edit carries a different id and refreshes GUI #2.
        """
        if ev.operation == "gui.copilot_update":
            return
        if ev.instance_id == self.gui_instance_id and ev.actor == "user":
            return
        self._handle_remote_activity_event(ev)

    # ------------------------------------------------------------------
    # Phase 4 — cross-instance live rescan (build plan §3.4)
    # ------------------------------------------------------------------
    # The 1s poll above detects execute/undo/data-edit events from OTHER
    # instances and refreshes only what changed, through the controller's
    # PUBLIC interface (refresh_row / sync_video_from_row / clips). The
    # window never touches the table widget directly — the sealed
    # window<->controller seam is load-bearing.

    def _handle_remote_activity_event(self, event) -> None:
        """Dispatch one other-instance event on its affected_json keys.

        Generic: later phases add tools whose events carry these same keys
        (moves / paths / codebook_ids / templates) and plug in with no new
        wiring. Empty or unknown shapes toast only (the status-bar toast in
        the poll above) — a rescan never wipes the table on a malformed
        event. Never raises.
        """
        try:
            affected = getattr(event, "affected", None)
            if not isinstance(affected, dict) or not affected:
                return
            # Each key dispatches in its own try: a raise in one handler must
            # never skip the other keys (or the toast the poll already showed).
            if isinstance(affected.get("moves"), list):
                try:
                    self._rescan_clip_moves(affected["moves"])
                except Exception as exc:
                    self.logger.warning("Live rescan: clip moves failed: %s", exc)
            if isinstance(affected.get("paths"), list):
                try:
                    self._rescan_clip_paths(affected["paths"])
                except Exception as exc:
                    self.logger.warning("Live rescan: clip paths failed: %s", exc)
            if isinstance(affected.get("codebook_ids"), list):
                try:
                    self._reload_codebook_cache()
                    self._push_codebook_to_dialog()
                except Exception as exc:
                    self.logger.warning("Live rescan: codebook refresh failed: %s", exc)
            if isinstance(affected.get("templates"), list):
                try:
                    self._reload_template_presets()
                except Exception as exc:
                    self.logger.warning("Live rescan: template refresh failed: %s", exc)
        except Exception as exc:
            self.logger.warning("Live rescan dispatch failed: %s", exc)

    def _staged_paths_by_norm(self) -> Set[str]:
        """Normpath'd clip paths with staged (unsaved) inspector edits."""
        try:
            staged = self._snapshot_staged_edits()
        except Exception as exc:
            self.logger.warning("Live rescan: could not read staged edits: %s", exc)
            return set()
        return {os.path.normpath(p) for p in staged if isinstance(p, str) and p}

    def _rescan_clip_moves(self, moves: List[Any]) -> None:
        """Applies another instance's rename/undo moves to the clip table.

        For each {"old","new"} pair the controller swaps the row's path
        reference BEFORE re-probing (the old src path no longer exists on
        disk — never mark it "missing"); affected paths are then re-probed
        asynchronously via the existing probe queue, and completion repaints
        the row through the normal probe-completed path. Rows with staged
        (unsaved) edits are never stomped: they get a stale badge and a
        reload offer instead. A move whose old matches a deferred *target*
        (a second remote rename while the first is still stale-deferred)
        extends that entry's chain instead of being dropped.
        """
        if not moves:
            return
        staged = self._staged_paths_by_norm()
        relocated: List[str] = []
        deferred = 0
        for move in moves:
            if not isinstance(move, dict):
                continue
            old = move.get("old") or ""
            new = move.get("new") or ""
            if not isinstance(old, str) or not isinstance(new, str) or not old or not new:
                continue
            old_norm = os.path.normpath(old)
            if old_norm in staged:
                if self._defer_row_as_stale(old, new):
                    deferred += 1
                continue
            chained_key = self._chained_stale_key(old_norm)
            if chained_key is not None:
                self._stale_moves[chained_key] = new
                deferred += 1
                self._update_stale_reload_button()
                continue
            if self.table_controller.relocate_video(old, new) is None:
                self.logger.warning("Live rescan: no row for renamed path %r", old)
                continue
            relocated.append(new)
        if relocated:
            self._enqueue_rescan_probe(relocated)
        self._toast_rescan_result(relocated=len(relocated), deferred=deferred, kind="renamed")

    def _chained_stale_key(self, old_norm: str) -> Optional[str]:
        """Deferred-entry key whose *target* the move's old path continues.

        ``_stale_moves`` is keyed by normpath(old path) -> new path. When a
        row is stale-deferred as old->new1, the row still references the
        original old path — so a later remote move new1->new2 finds no row
        and would be dropped. Returning the entry's key lets the caller
        extend the chain (old->new2) instead.
        """
        for key, target in self._stale_moves.items():
            if isinstance(target, str) and os.path.normpath(target) == old_norm:
                return key
        return None

    def _hydrate_video_from_clip_record(self, path: str, row: int) -> None:
        """Applies the current Clip Record to the row's in-memory clip.

        The activity feed carries paths only, so the Clip Record is the source
        of truth for an external edit. Matching goes through the reconciler
        (Clip ID first, then path), and the shared ``hydrate`` mapping keeps
        live-rescan, recovery, and explicit stale-row refresh in lockstep.
        Missing records are a no-op (the row may be an unrecorded clip).
        """
        video = self.table_controller.video_for_row(row)
        if video is None:
            return
        try:
            record = self.metadata_reconciler.record_for(video)
        except Exception as exc:
            self.logger.warning("Live rescan: could not load clip record for %r: %s", path, exc)
            return
        if record is None:
            return
        self.metadata_reconciler.hydrate(video, record)
        self.table_controller.update_preview_for_video(video)

    def _rescan_clip_paths(self, paths: List[Any]) -> None:
        """Re-probes clips another instance edited (clip_edit-shaped events)."""
        if not paths:
            return
        staged = self._staged_paths_by_norm()
        to_probe: List[str] = []
        deferred = 0
        for path in paths:
            if not isinstance(path, str) or not path:
                continue
            if os.path.normpath(path) in staged:
                if self._defer_row_as_stale(path, None):
                    deferred += 1
                continue
            row = self.table_controller.row_for_path(path)
            if row is None:
                self.logger.warning("Live rescan: no row for edited path %r", path)
                continue
            self._hydrate_video_from_clip_record(path, row)
            self.table_controller.refresh_row(row)
            to_probe.append(path)
        if to_probe:
            self._enqueue_rescan_probe(to_probe)
        self._toast_rescan_result(relocated=len(to_probe), deferred=deferred, kind="updated")

    def _toast_rescan_result(self, relocated: int, deferred: int, kind: str) -> None:
        """One summary toast per rescan batch — never per row."""
        if deferred:
            self.statusBar().showMessage(
                f"{deferred} row(s) changed elsewhere but have your unsaved edits "
                "\u2014 kept your edits, marked stale. Click \u2018Reload stale "
                "row(s)\u2019 to refresh.",
                8000,
            )
        elif relocated:
            self.statusBar().showMessage(f"Live rescan: refreshed {relocated} {kind} row(s).", 5000)

    def _defer_row_as_stale(self, old_path: str, new_path: Optional[str]) -> bool:
        """Badges a staged-edit row stale instead of stomping it.

        Returns True when the row was badged. The deferred change
        (old path -> new path, or None for an in-place re-probe) waits in
        _stale_moves for the one-click reload.
        """
        row = self.table_controller.row_for_path(old_path)
        if row is None:
            self.logger.warning("Live rescan: no row for stale path %r", old_path)
            return False
        self.table_controller.mark_row_stale(row)
        self._stale_moves[os.path.normpath(old_path)] = new_path
        self._update_stale_reload_button()
        return True

    def _update_stale_reload_button(self) -> None:
        """Shows the one-click reload affordance only while stale rows exist."""
        btn = getattr(self, "_stale_reload_btn", None)
        if btn is None:
            return
        for old_norm in [k for k in self._stale_moves if self.table_controller.row_for_path(k) is None]:
            del self._stale_moves[old_norm]
        count = len(self._stale_moves)
        btn.setText(f"\u21bb Refresh from records ({count})")
        btn.setVisible(count > 0)

    @Slot()
    def _reload_stale_rows(self) -> None:
        """One-click refresh for stale-badged rows.

        Applies each deferred remote change (path swap or an in-place hydrate
        from the current Clip Record), re-probes asynchronously, clears the
        badge, and rebinds the inspector so the form mirrors the refreshed
        rows. This is the user's explicit consent: the previously protected
        saved view is discarded in favour of the current record.
        """
        if not self._stale_moves:
            return
        pending = dict(self._stale_moves)
        self._stale_moves.clear()
        to_probe: List[str] = []
        reloaded = 0
        for old_norm, new_path in pending.items():
            row = self.table_controller.row_for_path(old_norm)
            if row is None:
                continue  # row removed meanwhile; its badge paint went with it
            self.table_controller.mark_row_stale(row, False)
            if new_path:
                if self.table_controller.relocate_video(old_norm, new_path) is None:
                    continue
                to_probe.append(new_path)
            else:
                self._hydrate_video_from_clip_record(old_norm, row)
                self.table_controller.refresh_row(row)
                to_probe.append(old_norm)
            reloaded += 1
        # The inspector may still show the discarded staged form: rebind it
        # onto the fresh clips so the form mirrors the reloaded rows.
        try:
            if self.table_controller.has_selection():
                self.on_file_select_table()
        except Exception as exc:
            self.logger.warning("Stale reload: could not rebind inspector: %s", exc)
        if to_probe:
            self._enqueue_rescan_probe(to_probe)
        self._update_stale_reload_button()
        self.statusBar().showMessage(f"Refreshed {reloaded} row(s) from Clip Records.", 5000)

    def _enqueue_rescan_probe(self, filepaths: List[str]) -> None:
        """Re-probes paths asynchronously via the existing probe queue.

        Never blocks the UI thread: completion flows through the normal
        _on_async_probe_complete -> update_probe_result path, which repaints
        the media cells and regenerates the preview. The queue dedupes
        already-pending paths, so a rescan racing an in-flight probe is a
        safe no-op.
        """
        if not filepaths:
            return
        self._ensure_backend_tools_detected()
        self.probe_queue.enqueue_batch(
            [os.path.normpath(p) for p in filepaths],
            use_standard_res=self.res_action.isChecked(),
            include_media_format=self.media_format_action.isChecked(),
            probe_enabled=self.ffprobe_available,
            thumb_enabled=self.ffmpeg_available,
            cache_dir=self.thumbnail_cache_dir,
            tools=ToolAvailability(ffmpeg=self.ffmpeg_available, ffprobe=self.ffprobe_available),
        )

    def _reload_codebook_cache(self) -> None:
        """Rebuilds the in-memory Codebook working set from the repository."""
        self.heroine_data = self._heroine_data_from_repo()
        self.heroine_names = sorted(list(self.heroine_data.keys()))
        self.rename_engine.resolver.invalidate()

    def _push_codebook_to_dialog(self) -> None:
        """Pushes fresh codebook data into the open Actress Manager, if any.

        Never stomps the user's staged edits: refresh_from_repo() returns
        False when the working set is dirty, and we toast instead — the
        dialog keeps its view while the cache underneath is fresh.
        """
        if self._actress_dialog is None:
            return
        if not self._actress_dialog.refresh_from_repo():
            self.statusBar().showMessage("Actress Manager has unsaved changes \u2014 kept your edits.", 5000)

    def _reload_template_presets(self) -> None:
        """Reloads naming presets after another instance saved templates.

        Reads the settings file fresh (another instance's template save wrote it
        via save_settings), then applies exactly the post-save treatment the
        local template dialog uses: combo refresh, controller format options,
        preview regeneration. Never raises.
        """
        try:
            store = getattr(self, "settings_store", None)
            if store is None:
                return
            cfg = store.load()
            self.custom_naming_presets = dict(cfg.custom_naming_presets or {})
            self.all_naming_presets = {**FACTORY_PRESETS, **self.custom_naming_presets}
            if self.active_template_preset not in self.all_naming_presets:
                self.active_template_preset = "Canonical (Default)"
            self.active_template_pattern = self.all_naming_presets[self.active_template_preset]
            self._refresh_preset_combo()
            self._sync_controller_format_options()
            self.preview_all()
        except Exception as exc:
            self.logger.warning("Live rescan: could not reload template presets: %s", exc)
            return
        self.statusBar().showMessage("Template presets updated from another instance.", 5000)

    # ------------------------------------------------------------------
    # Phase 3 — read-only live GUI snapshot (build plan §3.3)
    # ------------------------------------------------------------------
    # The GUI main thread publishes ONE dict on self._latest_snapshot
    # (reference swap, atomic in CPython); the loopback listener thread only
    # reads it. Every method below is a pure read: no DB writes, no registry
    # writes, no widget mutation. Observation only — there is deliberately no
    # code path here that can click, focus, or type.

    def _refresh_snapshot(self, *args: Any) -> None:
        """Republish the live snapshot. Best-effort: never raises, never mutates.

        Connected to selection/form/probe-queue signals (extra signal args are
        ignored) and called explicitly on dialog open/close.
        """
        try:
            self._latest_snapshot = self._build_snapshot()
        except Exception as exc:
            # The listener keeps serving the last good snapshot; a failed
            # rebuild must never disturb the GUI.
            self.logger.warning("Could not rebuild GUI snapshot: %s", exc)

    def _build_snapshot(self) -> Dict[str, Any]:
        """Read current in-memory GUI state into a fresh JSON-able dict."""
        selection: List[str] = []
        controller = getattr(self, "table_controller", None)
        if controller is not None:
            try:
                selection = [v.filepath for v in (controller.selected_videos() or []) if getattr(v, "filepath", None)]
            except Exception:
                selection = []

        open_dialogs: List[str] = []
        if getattr(self, "_history_dialog", None) is not None:
            open_dialogs.append("history")
        if getattr(self, "_actress_dialog", None) is not None:
            open_dialogs.append("actress_manager")

        pending = 0
        active: Optional[str] = None
        queue = getattr(self, "probe_queue", None)
        if queue is not None:
            try:
                pending = int(queue.pending_count() or 0)
            except Exception:
                pending = 0
            try:
                active_paths = sorted(queue.active_filepaths())
                active = active_paths[0] if active_paths else None
            except Exception:
                active = None

        focused_table: Optional[str] = None
        try:
            widget = QApplication.focusWidget()
            table = getattr(controller, "table", None)
            while widget is not None and table is not None:
                if widget is table:
                    focused_table = "clips"
                    break
                widget = widget.parent()
        except Exception:
            focused_table = None

        sidebar_expanded = bool(not self.sidebar_widget.isHidden()) if hasattr(self, "sidebar_widget") else True
        active_tab = "inspector"
        if hasattr(self, "activity_strip") and self.activity_strip.active_tab():
            active_tab = self.activity_strip.active_tab()
        elif hasattr(self, "drawer_container") and self.drawer_container.current_tab_id():
            active_tab = self.drawer_container.current_tab_id()

        return {
            "selection": selection,
            "open_dialogs": open_dialogs,
            "staged_edits": self._snapshot_staged_edits(),
            "probe_queue": {"pending": pending, "active": active},
            "focused_table": focused_table,
            "sidebar": {
                "expanded": sidebar_expanded,
                "active_tab": active_tab,
            },
        }

    def _snapshot_staged_edits(self) -> Dict[str, Dict[str, Any]]:
        """Typed-but-unapplied inspector form values, keyed by clip src path.

        After ``bind()`` the form mirrors the clip, so only user-typed
        differences show up here. In bulk mode blank fields keep each clip's
        own value (the apply rule), so blanks are not reported as staged.
        """
        panel = getattr(self, "inspector_panel", None)
        if panel is None or getattr(panel, "mode", "empty") == "empty":
            return {}
        try:
            edit = panel.collect()
        except Exception:
            return {}
        bulk = bool(getattr(panel, "is_bulk", False))
        staged: Dict[str, Dict[str, Any]] = {}
        for clip in panel.bound_clips:
            own = ClipEdit.from_clip(clip)
            diff: Dict[str, Any] = {}
            for name in ("movie", "year", "source", "cast", "scene_tag"):
                new_value = getattr(edit, name)
                if bulk and not new_value:
                    continue
                if new_value != getattr(own, name):
                    diff[name] = new_value
            if diff:
                path = getattr(clip, "filepath", "") or ""
                if not path:
                    continue  # filepath-less clips must not collapse onto one "" key
                staged[path] = diff
        return staged

    # ------------------------------------------------------------------
    # Tier 2 — main-window screenshot for visual QA (gui.screenshot)
    # ------------------------------------------------------------------
    # The privacy boundary is structural: the ONLY capture in this path is
    # ``self.grab()`` on this main window. No QScreen/desktop API exists
    # here, so nothing outside the application window can ever be served,
    # and any failure raises instead of widening the capture. Rendering the
    # window into a pixmap mutates no state: no DB, no registry, no widget
    # changes — the snapshot purity guarantee is untouched. Note the
    # capture renders the WIDGET, not the screen: visible, occluded,
    # minimized, or not-yet-shown, it serves the window's own rendering —
    # never a picture of what is on the desktop.

    def _capture_window_payload(self) -> Dict[str, Any]:
        """Listener-thread provider for window captures. Blocks, bounded.

        Runs on a snapshot-handler thread: hands the grab to the GUI thread
        via the bridge and waits for the answer. Raises on timeout or
        capture failure — the transport turns that into a clean error
        envelope; the GUI is never disturbed either way.
        """
        holder: Dict[str, Any] = {}
        done = threading.Event()
        self._screenshot_bridge.requested.emit(holder, done)
        if not done.wait(timeout=_SCREENSHOT_HOP_TIMEOUT_S):
            # Nobody is waiting for this capture any more: flag it so the
            # queued slot, when the GUI thread eventually delivers it,
            # skips the grab + PNG encode instead of burning GUI-thread
            # time on a payload no one will read.
            holder["abandoned"] = True
            raise RuntimeError("the GUI thread did not answer the capture request in time")
        if "error" in holder:
            raise RuntimeError(holder["error"])
        return holder["payload"]

    def _handle_activation_request(self) -> Dict[str, Any]:
        """Listener-thread provider for window activation requests. Blocks, bounded."""
        holder: Dict[str, Any] = {}
        done = threading.Event()
        self._activation_bridge.requested.emit(holder, done)
        if not done.wait(timeout=2.0):
            raise RuntimeError("the GUI thread did not answer the activation request in time")
        if "error" in holder:
            raise RuntimeError(holder["error"])
        return holder.get("payload", {"status": "activated"})

    @Slot(object, object)
    def _serve_activation_request(self, holder: Dict[str, Any], done: threading.Event) -> None:
        try:
            self.handle_activation()
            holder["payload"] = {"status": "activated"}
        except Exception as exc:
            holder["error"] = str(exc)
        finally:
            done.set()

    def handle_activation(self) -> None:
        """Brings the application window to foreground."""
        self.showNormal()
        self.raise_()
        self.activateWindow()

    def _handle_working_set_get_request(self, paths: Optional[List[str]] = None) -> Dict[str, Any]:
        """Listener-thread provider for working set read requests. Blocks, bounded."""
        holder: Dict[str, Any] = {}
        done = threading.Event()
        self._working_set_bridge.get_requested.emit(paths, holder, done)
        if not done.wait(timeout=2.0):
            raise SnapshotError(
                "the GUI thread did not answer the working set read request in time", code="operational"
            )
        if "error" in holder:
            err = holder["error"]
            if isinstance(err, dict):
                raise SnapshotError(err.get("message", "Working set read failed"), code=err.get("code", "operational"))
            raise SnapshotError(str(err), code="operational")
        return holder.get("payload", {})

    @Slot(object, object, object)
    def _serve_working_set_get_request(
        self, paths: Optional[List[str]], holder: Dict[str, Any], done: threading.Event
    ) -> None:
        try:
            holder["payload"] = self.get_working_set_state(paths)
        except Exception as exc:
            holder["error"] = {"code": "operational", "message": str(exc)}
        finally:
            done.set()

    def get_working_set_state(self, paths: Optional[List[str]] = None) -> Dict[str, Any]:
        """Read the live table working set into a JSON-serializable dictionary."""
        videos = getattr(self.table_controller, "video_files", []) or []
        filter_set = None
        if paths:
            filter_set = {os.path.normcase(os.path.normpath(p)) for p in paths if p}

        serialized_clips: List[Dict[str, Any]] = []
        for row_idx, v in enumerate(videos):
            p = getattr(v, "filepath", "") or ""
            norm_p = os.path.normcase(os.path.normpath(p)) if p else ""
            if filter_set is not None and norm_p not in filter_set:
                continue
            media_info = getattr(v, "media_info", {}) or {}
            proposed = getattr(v, "new_filename", None) or getattr(v, "filename", "") or ""
            serialized_clips.append(
                {
                    "row_index": row_idx,
                    "path": p,
                    "clip_id": getattr(v, "clip_id", "") or "",
                    "movie": getattr(v, "movie_name", "") or "",
                    "year": getattr(v, "year", "") or "",
                    "cast": list(getattr(v, "heroines", []) or []),
                    "source": getattr(v, "source", "") or "",
                    "format": media_info.get("media_format", "") or "",
                    "resolution": media_info.get("resolution", "") or "",
                    "scene": getattr(v, "scene_tag", "") or "",
                    "proposed_name": proposed,
                }
            )

        project_session = getattr(self, "project_session", None)
        return {
            "instance_id": getattr(self, "gui_instance_id", None),
            "project_path": getattr(project_session, "path", None) if project_session else None,
            "is_dirty": bool(getattr(project_session, "is_dirty", False)) if project_session else False,
            "total_count": len(videos),
            "clips": serialized_clips,
        }

    def _handle_working_set_update_request(
        self, updates: List[Dict[str, Any]], preserve_focused: bool, deadline: float
    ) -> Dict[str, Any]:
        """Listener-thread provider for working set update requests. Blocks, bounded."""
        holder: Dict[str, Any] = {}
        done = threading.Event()
        self._working_set_bridge.update_requested.emit(updates, preserve_focused, deadline, holder, done)
        remaining = max(0.1, deadline - time.monotonic())
        if not done.wait(timeout=remaining):
            raise SnapshotError(
                "the GUI thread did not answer the working set update request in time", code="operational"
            )
        if "error" in holder:
            err = holder["error"]
            if isinstance(err, dict):
                raise SnapshotError(
                    err.get("message", "Working set update failed"), code=err.get("code", "operational")
                )
            raise SnapshotError(str(err), code="operational")
        return holder.get("payload", {})

    @Slot(list, bool, float, object, object)
    def _serve_working_set_update_request(
        self,
        updates: List[Dict[str, Any]],
        preserve_focused: bool,
        deadline: float,
        holder: Dict[str, Any],
        done: threading.Event,
    ) -> None:
        if QApplication.activeModalWidget() is not None:
            holder["error"] = {"code": "gui_busy", "message": "Cannot apply update while a modal dialog is open"}
            done.set()
            return
        if time.monotonic() > deadline:
            holder["error"] = {"code": "timeout", "message": "Working set update request deadline expired"}
            done.set()
            return
        try:
            holder["payload"] = self.apply_working_set_update(updates, preserve_focused)
        except Exception as exc:
            holder["error"] = {"code": "operational", "message": str(exc)}
        finally:
            done.set()

    def apply_working_set_update(self, updates: List[Dict[str, Any]], preserve_focused: bool = True) -> Dict[str, Any]:
        """Apply a batch of working set field updates to the live table with atomic undo."""
        videos = getattr(self.table_controller, "video_files", []) or []
        by_clip_id = {}
        by_path = {}
        for row, v in enumerate(videos):
            cid = clip_identity.normalize_clip_id(getattr(v, "clip_id", None))
            if cid:
                by_clip_id[cid] = (row, v)
            p = getattr(v, "filepath", None)
            if p:
                norm_p = os.path.normcase(os.path.normpath(p))
                by_path[norm_p] = (row, v)

        changes = []
        preserved_conflicts: List[str] = []
        unmatched_items: List[str] = []
        applied_count = 0
        affected_clip_ids: List[str] = []
        affected_paths: List[str] = []

        for item in updates:
            raw_cid = item.get("clip_id")
            cid = clip_identity.normalize_clip_id(raw_cid)
            p = item.get("path") or item.get("filepath")
            norm_p = os.path.normcase(os.path.normpath(p)) if p else None

            matched_video: Optional[VideoFile] = None
            matched_row: Optional[int] = None
            if cid and cid in by_clip_id:
                matched_row, matched_video = by_clip_id[cid]
            elif norm_p and norm_p in by_path:
                matched_row, matched_video = by_path[norm_p]

            if matched_video is None or matched_row is None:
                unmatched_items.append(raw_cid or p or "unknown")
                continue

            if preserve_focused and self.inspector_panel.is_editing_clip(matched_video):
                conflict_id = getattr(matched_video, "clip_id", "") or getattr(matched_video, "filepath", "")
                preserved_conflicts.append(conflict_id)
                continue

            before = self._snapshot_fields(matched_video)

            if "movie" in item:
                matched_video.movie_name = str(item["movie"]) if item["movie"] is not None else ""
            elif "movie_name" in item:
                matched_video.movie_name = str(item["movie_name"]) if item["movie_name"] is not None else ""

            if "year" in item:
                matched_video.year = str(item["year"]) if item["year"] is not None else ""

            if "source" in item:
                matched_video.source = str(item["source"]) if item["source"] is not None else ""

            if "cast" in item:
                h = item["cast"]
                matched_video.cast = list(h) if isinstance(h, (list, tuple)) else ([str(h)] if h else [])

            if "scene" in item:
                matched_video.scene_tag = str(item["scene"]) if item["scene"] is not None else ""
            elif "scene_tag" in item:
                matched_video.scene_tag = str(item["scene_tag"]) if item["scene_tag"] is not None else ""

            if "tmdb_movie_id" in item:
                matched_video.tmdb_movie_id = item["tmdb_movie_id"]
            if "media_type" in item:
                matched_video.media_type = item["media_type"]
            if "content_type" in item:
                matched_video.content_type = item["content_type"]

            after = self._snapshot_fields(matched_video)
            diff_after = self._changed_fields(before, after)
            if diff_after:
                changes.append((matched_video, {name: before[name] for name in diff_after}, diff_after))
                self.table_controller.set_field_cells(matched_row, matched_video, set(diff_after))
                self.table_controller.update_preview_for_video(matched_video)
                applied_count += 1
                if getattr(matched_video, "clip_id", None):
                    affected_clip_ids.append(matched_video.clip_id)
                if getattr(matched_video, "filepath", None):
                    affected_paths.append(matched_video.filepath)
            else:
                applied_count += 1

        if changes:
            self._record_field_changes(changes, f"Copilot update ({len(changes)} clips)")
            self.statusBar().showMessage(f"Copilot updated {applied_count} clips via MCP", 4000)
            # Sanctioned single writer for gui.copilot_update rows (undo
            # migration: deliberately NOT plane-routed). The applied clip
            # ids/paths are known only here, during GUI application — the
            # snapshot bridge returns counts, not applied targets — and
            # actor "copilot" is not in the plane's actor vocabulary
            # (cli/mcp/user). The poll exclusion on this exact operation
            # name in _poll_apply_rescan is load-bearing: copilot updates
            # are working-set memory only, so dispatching the row to other
            # windows would re-probe records that never changed.
            # DOUBLE-ROW TRAP: if op_working_set_update ever records its
            # own row, this GUI row must be deleted in the same commit.
            try:
                self.activity_repo.record(
                    "copilot",
                    "gui.copilot_update",
                    f"Copilot updated {applied_count} clip(s) via MCP",
                    affected={"clip_ids": affected_clip_ids, "paths": affected_paths},
                    instance_id=getattr(self, "gui_instance_id", None),
                )
            except Exception as exc:
                self.logger.warning("Could not record copilot activity: %s", exc)
            self._refresh_snapshot()
            if self.table_controller.has_selection():
                self.on_file_select_table()

        return {
            "status": "success",
            "updated_count": applied_count,
            "preserved_conflicts": preserved_conflicts,
            "unmatched_items": unmatched_items,
            "undo_available": True,
        }

    @Slot(object, object)
    def _serve_screenshot_request(self, holder: Dict[str, Any], done: threading.Event) -> None:
        """GUI-thread slot: grab this window and hand the payload back."""
        if holder.get("abandoned"):
            # The requester already timed out and raised; do not spend
            # GUI-thread time grabbing and encoding for no reader.
            done.set()
            return
        try:
            holder["payload"] = self._grab_window_png()
        except Exception as exc:
            holder["error"] = str(exc)
        finally:
            done.set()

    def _grab_window_png(self) -> Dict[str, Any]:
        """PNG-encode THIS window. Runs on the GUI thread."""
        pixmap = self.grab()
        if pixmap.isNull() or pixmap.width() <= 0 or pixmap.height() <= 0:
            raise RuntimeError("the main window could not be rendered for capture")
        if pixmap.width() > _SCREENSHOT_MAX_SIDE or pixmap.height() > _SCREENSHOT_MAX_SIDE:
            pixmap = pixmap.scaled(
                _SCREENSHOT_MAX_SIDE,
                _SCREENSHOT_MAX_SIDE,
                Qt.AspectRatioMode.KeepAspectRatio,
                Qt.TransformationMode.SmoothTransformation,
            )
        data = self._encode_png_base64(pixmap)
        if len(data) > _SCREENSHOT_MAX_BASE64:
            # One halving retry before giving up: a dense capture at the
            # side cap can still exceed the payload bound as PNG.
            pixmap = pixmap.scaled(
                max(1, pixmap.width() // 2),
                max(1, pixmap.height() // 2),
                Qt.AspectRatioMode.KeepAspectRatio,
                Qt.TransformationMode.SmoothTransformation,
            )
            data = self._encode_png_base64(pixmap)
        if len(data) > _SCREENSHOT_MAX_BASE64:
            raise RuntimeError("the window capture exceeds the payload size bound")
        return {
            "format": "png",
            "encoding": "base64",
            "width": pixmap.width(),
            "height": pixmap.height(),
            "data": data,
        }

    @staticmethod
    def _encode_png_base64(pixmap: QPixmap) -> str:
        buffer = QBuffer()
        buffer.open(QIODevice.OpenModeFlag.WriteOnly)
        if not pixmap.save(buffer, "PNG"):
            raise RuntimeError("PNG encoding of the window capture failed")
        return base64.b64encode(bytes(buffer.data())).decode("ascii")

    def start_snapshot_listener(self) -> None:
        """Bind the loopback snapshot listener (best-effort; never breaks startup).

        Called from ``main()`` before instance registration so the port and
        token land in the registry entry. Idempotent.
        """
        if self._snapshot_server is not None:
            return
        try:
            server = SnapshotServer(
                get_snapshot=lambda: self._latest_snapshot,
                get_screenshot=self._capture_window_payload,
                on_activate=self._handle_activation_request,
                get_working_set=self._handle_working_set_get_request,
                update_working_set=self._handle_working_set_update_request,
            )
            server.start()
            self._snapshot_server = server
            self.logger.info("GUI snapshot listener on %s:%d", LOOPBACK_HOST, server.port)
        except Exception as exc:
            self.logger.warning("Could not start GUI snapshot listener: %s", exc)
            self._snapshot_server = None

    def stop_snapshot_listener(self) -> None:
        """Close the listener. Wired to ``QApplication.aboutToQuit``.

        The accept thread is a daemon and the socket close unblocks it
        immediately, so this can never wedge GUI shutdown.
        """
        server, self._snapshot_server = self._snapshot_server, None
        if server is not None:
            try:
                server.stop()
            except Exception as exc:
                self.logger.warning("Could not stop GUI snapshot listener: %s", exc)

    def snapshot_endpoint(self) -> tuple:
        """``(port, token)`` of the live listener, or ``(None, None)``."""
        server = self._snapshot_server
        if server is None:
            return (None, None)
        return (server.port, server.token)

    def open_database_manager(self, initial_tab: int = 0):
        """Opens the consolidated Database Manager dialog (Clips, Performers, Library)."""
        dlg = DatabaseManagerDialog(
            clip_repo=self.clip_repo,
            history_repo=self.history_repo,
            activity_repo=self.activity_repo,
            heroine_data=self.heroine_data,
            library_path=getattr(self, "library_catalogue_path", None),
            tmdb_cache=getattr(self, "tmdb_cache", None),
            actress_repo=getattr(self, "actress_repo", None),
            thread_pool=self.thread_pool,
            rescan_callback=self._rescan_clip_paths,
            instance_id=getattr(self, "gui_instance_id", None),
            initial_tab=initial_tab,
            parent=self,
            plane=self._build_plane(),
        )
        dlg.libraryPathChanged.connect(self._on_database_manager_library_path_changed)

        self._refresh_snapshot()
        try:
            dlg.exec()
        finally:
            self._refresh_snapshot()

        staged = dlg.get_staged_records()
        if staged:
            self.stage_database_clips(staged)

        if dlg.has_actress_changes():
            self.heroine_data = self._heroine_data_from_repo()
            self.rename_engine.resolver.invalidate()
            self.heroine_names = sorted(list(self.heroine_data.keys()))
            self.table_controller.refresh_heroine_completer_widgets(self.heroine_names, self.heroine_data)
            self.inspector_panel.set_heroine_data(self.heroine_data, self.heroine_names)
            # No summary activity row: the plane ops in the dialog's save
            # already emitted per-entry codebook_add/edit/delete rows, which
            # is what other GUIs rescan on. A summary row would double-log.
            for name, data in self.heroine_data.items():
                tid = data.get("tmdb_id")
                if tid:
                    self._enrich_tmdb_cache(name, int(tid), "")
            self.clip_recorder.invalidate()

    @Slot(str)
    def _on_database_manager_library_path_changed(self, new_path: str):
        self.library_catalogue_path = new_path or None
        self.save_settings()
        self._update_library_indicator()

    def open_clip_database_dialog(self):
        """Opens the Clip Database Manager dialog to browse, edit, and stage records."""
        import ui

        if ClipDatabaseDialog is not ui.ClipDatabaseDialog:
            dlg = ClipDatabaseDialog(
                clip_repo=self.clip_repo,
                history_repo=self.history_repo,
                activity_repo=self.activity_repo,
                library_path=getattr(self, "library_catalogue_path", None),
                thread_pool=self.thread_pool,
                rescan_callback=self._rescan_clip_paths,
                instance_id=getattr(self, "gui_instance_id", None),
                parent=self,
                plane=self._build_plane(),
            )
            if dlg.exec():
                staged = dlg.get_staged_records()
                if staged:
                    self.stage_database_clips(staged)
            return
        self.open_database_manager(initial_tab=0)

    def stage_database_clips(self, records: List[ClipRecordModel]) -> None:
        """Stages records from the Clip Database Manager into the active rename table.

        Deduplicates against the current working set by clip_id and normalized path.
        For new clips, creates a VideoFile, hydrates it via ClipMetadataReconciler.hydrate(),
        and appends it to the table.
        """
        if not records:
            return

        existing_by_clip_id = {}
        existing_by_path = {}
        for row, v in enumerate(self.table_controller.video_files):
            cid = clip_identity.normalize_clip_id(getattr(v, "clip_id", None))
            if cid:
                existing_by_clip_id[cid] = (row, v)
            if v.path:
                norm_p = os.path.normcase(os.path.normpath(v.path))
                existing_by_path[norm_p] = (row, v)

        new_videos: List[VideoFile] = []
        rows_to_select: List[int] = []

        for rec in records:
            cid = clip_identity.normalize_clip_id(rec.clip_id)
            norm_p = os.path.normcase(os.path.normpath(rec.path))

            matched_row = None
            if cid and cid in existing_by_clip_id:
                matched_row = existing_by_clip_id[cid][0]
            elif norm_p in existing_by_path:
                matched_row = existing_by_path[norm_p][0]

            if matched_row is not None:
                rows_to_select.append(matched_row)
            else:
                video = VideoFile(rec.path)
                self.metadata_reconciler.hydrate(video, rec)
                new_videos.append(video)

        if new_videos:
            for video in new_videos:
                self._add_video_to_table(video)
                self.table_controller.update_preview_for_video(video)

            self.undo_stack.push(
                ClipsCommand(
                    add_fn=self._add_clip_entry,
                    remove_fn=self._remove_clip_entry,
                    row_fn=self._video_row,
                    added=new_videos,
                    description=f"Stage {len(new_videos)} clip(s) from Database",
                )
            )
            start_row = self.table_controller.row_count() - len(new_videos)
            rows_to_select.extend(range(start_row, self.table_controller.row_count()))

        if rows_to_select:
            self.table_controller.select_row(rows_to_select[0])

        self._update_empty_state()
        self.update_selection_counter()
        self.activateWindow()
        self.raise_()
        self.statusBar().showMessage(f"Staged {len(new_videos)} new clip(s) from database ({len(records)} selected).")

    def show_manage_actresses_dialog(self):
        self.open_database_manager(initial_tab=1)

    def show_tmdb_token_dialog(self):
        from ui.dialogs.tmdb_token_dialog import TmdbTokenDialog

        TmdbTokenDialog(self).exec()

    def _open_spotlight_search(self) -> None:
        """Opens the Two-Tier Spotlight Search Palette pre-populated with focused clip context."""
        query = ""
        selected = self.table_controller.selected_videos() if hasattr(self, "table_controller") else []
        if selected and getattr(selected[0], "movie_name", ""):
            query = selected[0].movie_name
        elif hasattr(self, "inspector_panel") and self.inspector_panel.movie_edit.text().strip():
            query = self.inspector_panel.movie_edit.text().strip()

        if hasattr(self, "inspector_panel"):
            palette = self.inspector_panel.movie_palette
            palette.open_for_query(query=query)
            palette.exec()

    def _open_spotlight_actresses(self) -> None:
        """Opens the Spotlight Palette pre-focused in Actresses mode with clip heroines."""
        active_heroines = []
        selected = self.table_controller.selected_videos() if hasattr(self, "table_controller") else []
        if selected and getattr(selected[0], "heroines", None):
            active_heroines = list(selected[0].cast)
        elif hasattr(self, "inspector_panel") and hasattr(self.inspector_panel, "cast_input"):
            active_heroines = self.inspector_panel.cast_input.cast()

        if hasattr(self, "inspector_panel"):
            palette = self.inspector_panel.movie_palette
            palette.open_for_actresses(active_heroines=active_heroines)
            palette.exec()

    def _update_library_indicator(self) -> None:
        """Refresh the Settings entry's connected / not configured indicator."""
        path = (getattr(self, "library_catalogue_path", None) or "").strip()
        action = getattr(self, "library_catalogue_action", None)
        if action is None:
            return
        if path:
            basename = os.path.basename(path)
            action.setText(f"Library Catalogue: Connected ({basename})")
            action.setStatusTip(f"Publish Clip Records to {path} after each rename")
            if hasattr(self, "library_menu"):
                self.library_menu.setTitle(f"Library Catalogue: Connected ({basename})")
        else:
            action.setText("Library Catalogue: Not configured")
            action.setStatusTip("Choose an external SQLite library catalogue to publish Clip Records after each rename")
            if hasattr(self, "library_menu"):
                self.library_menu.setTitle("Library Catalogue: Not configured")
        clear_action = getattr(self, "clear_library_catalogue_action", None)
        if clear_action is not None:
            clear_action.setEnabled(bool(path))

    @Slot()
    def choose_library_catalogue(self):
        """File picker for the library catalogue (#23): the path persists in settings."""
        current = (getattr(self, "library_catalogue_path", None) or "").strip()
        start_dir = os.path.dirname(current) if current else getattr(self, "last_selected_dir", os.path.expanduser("~"))
        path, _ = QFileDialog.getOpenFileName(
            self,
            "Choose Library Catalogue",
            start_dir,
            "SQLite databases (*.sqlite *.sqlite3 *.db);;All files (*)",
        )
        if not path:
            return
        self.library_catalogue_path = path
        self.save_settings()
        self._update_library_indicator()
        self.statusBar().showMessage(f"Library catalogue set: {path}", 4000)

    @Slot()
    def clear_library_catalogue(self):
        """Forget the library catalogue path (#23): back to not configured."""
        self.library_catalogue_path = None
        self.save_settings()
        self._update_library_indicator()
        self.statusBar().showMessage("Library catalogue cleared: auto-publish disabled.", 4000)

    def _auto_publish_after_rename(self, current_path: str) -> None:
        """Start a background publish for one renamed clip, best-effort (#23).

        The Clip Record is read on the GUI thread (its SQLite connection is
        owned there), then the library write runs on a worker thread. A locked
        or offline library can therefore never freeze the rename loop. A
        failure is visible in the activity feed and the status bar; it never
        rolls back the rename that just succeeded.
        """
        library_path = (getattr(self, "library_catalogue_path", None) or "").strip()
        if not library_path:
            return
        try:
            record = self.clip_repo.get_by_path(current_path)
        except Exception as exc:  # never let the publish path break the rename flow
            self.logger.warning("Library auto-publish skipped for %s: %s", current_path, exc)
            return
        if record is None:
            return

        signals = SeqSignals(self)
        signals.done.connect(lambda _seq, result: self._finish_auto_publish(current_path, result))
        signals.failed.connect(
            lambda _seq, error: self._finish_auto_publish(
                current_path,
                library_publisher.PublishResult(
                    clip_id=record.clip_id or "",
                    published=False,
                    reason="error",
                    error=error,
                ),
            )
        )
        start_seq_job(
            0,
            lambda: library_publisher.publish_record_best_effort(record, library_path),
            signals,
        )

    def _finish_auto_publish(self, current_path: str, result) -> None:
        """Surface one background publish result on the GUI thread."""
        if result is None:
            return
        if result.reason == "error":
            summary = f"Library publish failed for {os.path.basename(current_path)}: {result.error}"
            self._record_user_activity(
                "library.publish.failed",
                summary,
                affected={"clip_id": result.clip_id, "path": current_path, "error": result.error},
            )
            self.statusBar().showMessage(summary, 6000)
        elif result.reason == "conflict":
            summary = (
                f"Library publish skipped for {os.path.basename(current_path)}: "
                f"the path already carries a different Clip ID ({result.conflict_clip_id})"
            )
            self.logger.warning("Library auto-publish conflict for %s: %s", result.clip_id, result.conflict_clip_id)
            self._record_user_activity(
                "library.publish.conflict",
                summary,
                affected={
                    "clip_id": result.clip_id,
                    "path": current_path,
                    "conflict_clip_id": result.conflict_clip_id,
                },
            )
            self.statusBar().showMessage(summary, 6000)
        else:
            self.logger.info(
                "Library auto-publish: %s -> scene %s (%s)",
                result.clip_id,
                result.scene_id,
                result.reason,
            )
        self.library_publish_finished.emit(current_path, result)

    def _resolve_codebook_key(self, name: str) -> Optional[str]:
        """Canonical Codebook key for a name that may be an alias spelling."""
        wanted = name.strip().casefold()
        for key, entry in self.heroine_data.items():
            if key.casefold() == wanted:
                return key
            if any(str(alias).casefold() == wanted for alias in entry.get("aliases") or []):
                return key
        return None

    @Slot(dict)
    def _on_person_chosen(self, person: Dict[str, Any]):
        """Record a picked TMDB/cached actress in the actress database.

        Phase 1b: the pick routes through the control plane instead of the
        repository — new entries via ``op_codebook_add``, existing entries
        via merge-safe ``op_codebook_edit`` (field-scoped, revision-checked).
        The plane emits the activity row (actor "user", this window's
        instance id), so other GUIs rescan the pick and this window's own
        poll skips it; the old ``gui.codebook_*`` log call is gone. The
        plane write lands BEFORE the in-memory working set mutates, so a
        refused write (stale revision, TMDB clash) leaves the window's
        snapshot untouched and surfaces as a warning dialog, never a silent
        drop or a diverged snapshot.
        """
        name = (person.get("name") or "").strip()
        tid = person.get("tmdb_id")
        if not name or not tid:
            return  # legacy codebook pick or free text — nothing to store
        tid = int(tid)
        code = "TMDB%d" % tid
        key = self._resolve_codebook_key(name)
        entry = self.heroine_data.get(key) if key else None
        new_aliases = [a for a in (person.get("aliases") or []) if a and a.casefold() != name.casefold()]
        # Merge the pick's aliases the way the working set always has, but
        # without mutating it yet: the plane write must succeed first.
        merged_aliases = list(entry.get("aliases") or []) if entry is not None else list(new_aliases)
        if entry is not None:
            if key.casefold() != name.casefold():
                # Picked under another spelling: both spellings stay on one entry.
                new_aliases.append(name)
            for a in new_aliases:
                if a.casefold() == key.casefold():
                    continue  # a canonical name is not an alias of itself
                if all(str(x).casefold() != a.casefold() for x in merged_aliases):
                    merged_aliases.append(a)
        profile_path = person.get("profile_path") or None
        if hasattr(self, "actress_repo") and self.actress_repo:
            try:
                self._write_codebook_pick(name, code, tid, merged_aliases, profile_path)
            except Exception as exc:
                self.logger.warning("Codebook pick for %r failed: %s", name, exc)
                QMessageBox.warning(self, "Codebook Pick", f"Could not save '{name}' ({code}):\n{exc}")
                return
        # Plane write succeeded (or this window has no repo): now mirror it
        # in the working set, exactly as before.
        if entry is None:
            entry = self.heroine_data[name] = {
                "aliases": merged_aliases,
                "code": code,
                "tmdb_id": tid,
                "profile_path": profile_path,
            }
            key = name
        else:
            # Lazy upgrade: a legacy HN actress identified via TMDB flips to TMDB<id>.
            entry["code"] = code
            entry["tmdb_id"] = tid
            if profile_path:
                entry["profile_path"] = profile_path
            entry["aliases"] = merged_aliases

        # The repository changed: drop the resolvers' built indexes so both
        # the filename path and the Clip Record projection see it.
        self.rename_engine.resolver.invalidate()
        self.clip_recorder.invalidate()

        self.heroine_names = sorted(self.heroine_data.keys())
        self.inspector_panel.set_heroine_data(self.heroine_data, self.heroine_names)
        # Fetch the full record + photo into the local cache (background).
        if person.get("source") != "cache":
            self._enrich_tmdb_cache(name, tid, person.get("known_for") or "")

    def _write_codebook_pick(self, name: str, code: str, tid: int, aliases: list, profile_path: Optional[str]) -> None:
        """Route one codebook pick through the plane (Phase 1b).

        Resolution mirrors ``apply_codebook_entry``: by name (canonical or
        alias), then by TMDB id, re-homing to the TMDB holder when the id
        already belongs to another entry — never two rows for one TMDB
        person. New entries go through ``op_codebook_add``; existing ones
        through ``op_codebook_edit`` with only the fields that actually
        changed, so a re-pick of an unchanged entry writes nothing (no
        revision bump, no undo row). ``confirmed=True``: a pick click is
        the explicit user gesture the recorded confirm contract names.
        """
        plane = self._build_plane()
        repo = plane.actress_repo
        existing = repo.get_by_name(name)
        if existing is None:
            existing = repo.get_by_tmdb_id(tid)
        if existing is None:
            dispatch(
                plane,
                op_codebook_add,
                ctx=self._dispatch_ctx(),
                _op_id="codebook_add",
                name=name,
                code=code,
                aliases=aliases,
                tmdb_id=tid,
                profile_path=profile_path,
                confirmed=True,
                instance_id=getattr(self, "gui_instance_id", None),
            )
            return
        if existing.tmdb_id != tid:
            holder = repo.get_by_tmdb_id(tid)
            if holder is not None and holder.id != existing.id:
                existing = holder
        fields: Dict[str, Any] = {}
        if existing.code != code:
            fields["code"] = code
        if existing.tmdb_id != tid:
            fields["tmdb_id"] = tid
        if profile_path and existing.profile_path != profile_path:
            fields["profile_path"] = profile_path
        if {str(a).casefold() for a in (existing.aliases or [])} != {str(a).casefold() for a in aliases}:
            fields["aliases"] = aliases
        if not fields:
            return
        dispatch(
            plane,
            op_codebook_edit,
            ctx=self._dispatch_ctx(),
            _op_id="codebook_edit",
            entry_id=existing.id,
            expected_revision=existing.revision,
            fields=fields,
            confirmed=True,
            instance_id=getattr(self, "gui_instance_id", None),
        )

    def _enrich_tmdb_cache(self, name: str, tid: int, known_for: str):
        client = getattr(self, "tmdb_client", None)
        if not client or not client.has_token():
            return
        signals = SeqSignals(self)
        signals.failed.connect(lambda _seq, err: logger.warning("TMDB cache enrich failed for %s: %s", name, err))
        start_seq_job(
            0,
            lambda: client.enrich_person(int(tid), known_for=known_for, strict=False),
            signals,
        )

    @Slot(str, str, str)
    def _on_movie_identity(self, title: str, year: str, url: str) -> None:
        self.inspector_panel.set_movie_identity(title, year)
        self.inspector_panel.set_movie_link(url)

    @Slot(str)
    def _on_tmdb_movie_link(self, url: str):
        if url:
            from PySide6.QtGui import QDesktopServices

            QDesktopServices.openUrl(QUrl(url))

    def _refresh_preset_combo(self):
        if not hasattr(self, "preset_combo"):
            return
        self.preset_combo.blockSignals(True)
        self.preset_combo.clear()
        self.preset_combo.addItems(list(self.all_naming_presets.keys()))
        idx = self.preset_combo.findText(self.active_template_preset)
        if idx >= 0:
            self.preset_combo.setCurrentIndex(idx)
        self.preset_combo.blockSignals(False)

    @Slot(str)
    def _on_preset_changed(self, preset_name: str):
        if not preset_name or preset_name not in self.all_naming_presets:
            return
        self.active_template_preset = preset_name
        self.active_template_pattern = self.all_naming_presets[preset_name]
        self._on_project_mutation()
        self.save_settings()
        self._sync_controller_format_options()
        self.preview_all()
        self.statusBar().showMessage(f"Template preset switched to '{preset_name}'.", 3000)

    @Slot()
    def show_template_dialog(self):
        # Phase 1d: the dialog's whole-dict result is diffed against the
        # pre-dialog snapshot and each change goes through its plane op
        # (add / revision-checked edit / revision-checked delete) — the
        # plane's persist_custom_presets is the single preset writer now,
        # and a concurrent change to a preset refuses instead of being
        # silently overwritten. The window then reloads presets from the
        # plane, so failed presets revert and concurrent changes land.
        plane = self._build_plane()
        before_presets = dict(self.custom_naming_presets)
        try:
            detail = dispatch(plane, op_templates_detail, ctx=self._dispatch_ctx(), _op_id="templates_detail")
            revisions = {e["name"]: e["revision"] for e in detail["presets"] if e["source"] == "custom"}
        except Exception as exc:
            self.logger.warning("Template dialog: could not read preset revisions: %s", exc)
            revisions = {}
        dlg = TemplateBuilderDialog(
            current_preset=self.active_template_preset,
            current_pattern=self.active_template_pattern,
            custom_presets=self.custom_naming_presets,
            parent=self,
        )
        if not dlg.exec():
            return
        new_presets = dlg.get_custom_presets()
        instance_id = getattr(self, "gui_instance_id", None)
        errors: List[str] = []
        failed_names: Set[str] = set()
        for name in sorted(set(before_presets) - set(new_presets)):
            try:
                dispatch(
                    plane,
                    op_template_delete,
                    ctx=self._dispatch_ctx(),
                    _op_id="template_delete",
                    name=name,
                    expected_revision=revisions.get(name),
                    confirmed=True,
                    instance_id=instance_id,
                )
            except ControlPlaneError as exc:
                errors.append(f"Delete '{name}': {exc}")
                failed_names.add(name)
        for name in sorted(set(new_presets) - set(before_presets)):
            try:
                dispatch(
                    plane,
                    op_template_add,
                    ctx=self._dispatch_ctx(),
                    _op_id="template_add",
                    name=name,
                    pattern=new_presets[name],
                    confirmed=True,
                    instance_id=instance_id,
                )
            except ControlPlaneError as exc:
                errors.append(f"Add '{name}': {exc}")
                failed_names.add(name)
        for name in sorted(set(new_presets) & set(before_presets)):
            if new_presets[name] != before_presets[name]:
                try:
                    dispatch(
                        plane,
                        op_template_edit,
                        ctx=self._dispatch_ctx(),
                        _op_id="template_edit",
                        name=name,
                        expected_revision=revisions.get(name),
                        pattern=new_presets[name],
                        confirmed=True,
                        instance_id=instance_id,
                    )
                except ControlPlaneError as exc:
                    errors.append(f"Edit '{name}': {exc}")
                    failed_names.add(name)
        try:
            fresh = dispatch(plane, op_templates_detail, ctx=self._dispatch_ctx(), _op_id="templates_detail")
            self.custom_naming_presets = {e["name"]: e["pattern"] for e in fresh["presets"] if e["source"] == "custom"}
        except Exception as exc:
            self.logger.warning("Template dialog: could not reload presets after save: %s", exc)
            self.custom_naming_presets = new_presets
        self.all_naming_presets = {**FACTORY_PRESETS, **self.custom_naming_presets}
        chosen = dlg.get_preset_name()
        if chosen in self.all_naming_presets and chosen not in failed_names:
            # Session ad-hoc pattern, as before: the dialog's pattern text
            # is the active pattern even when it was never saved as a
            # preset — only a failed save reverts to the stored pattern.
            self.active_template_preset = chosen
            self.active_template_pattern = dlg.get_pattern()
        elif self.active_template_preset in self.all_naming_presets:
            self.active_template_pattern = self.all_naming_presets[self.active_template_preset]
        else:
            self.active_template_preset = "Canonical (Default)"
            self.active_template_pattern = self.all_naming_presets["Canonical (Default)"]
        self._on_project_mutation()
        self._refresh_preset_combo()
        # Persist the active-preset choice only: preset bodies are
        # plane-owned now, and save_settings re-reads them from disk.
        self.save_settings()
        if errors:
            QMessageBox.warning(
                self,
                "Template Presets Partially Saved",
                "Some preset changes could not be saved:\n"
                + "\n".join(errors)
                + "\n\nThose presets were left as they are on disk.",
            )
        # No summary activity row: each plane op already emitted its
        # template.add/edit/delete row for other GUIs to rescan.
        self._sync_controller_format_options()
        self.preview_all()
        self.statusBar().showMessage(f"Applied template pattern: {self.active_template_preset}", 4000)

    @Slot()
    def select_files(self):
        # Re-entrancy guard: prevents double-opening if triggered twice rapidly
        if getattr(self, "_file_dialog_open", False):
            return
        self._file_dialog_open = True
        # Disable triggers while dialog is open to avoid queued re-open
        if hasattr(self, 'select_files_btn'):
            self.select_files_btn.setEnabled(False)
        if hasattr(self, 'select_files_action'):
            self.select_files_action.setEnabled(False)
        try:
            filepaths, _ = QFileDialog.getOpenFileNames(
                self,
                "Select Video Files",
                self.last_selected_dir,
                f"Video Files ({' '.join(['*' + ext for ext in VIDEO_EXTENSIONS])});;All Files (*.*)",
            )
            if filepaths:
                self.process_selected_files(filepaths)
        finally:
            self._file_dialog_open = False
            if hasattr(self, 'select_files_btn'):
                self.select_files_btn.setEnabled(True)
            if hasattr(self, 'select_files_action'):
                self.select_files_action.setEnabled(True)

    @Slot(int, object)
    def _on_clip_cell_updated(self, row, video):
        # The controller applies the cell edit; the window only re-binds the
        # inspector when the edit landed on the currently focused row.
        if self.table_controller.current_row() == row:
            self.on_file_select_table()

    @Slot()
    def on_file_select_table(self):
        # The panel owns the mode, the mixed-value detection and the form fill;
        # the window only hands it the selected clips.
        self.update_selection_counter()
        selected_clips = [
            self.table_controller.video_for_row(row) for row in self.table_controller.get_selected_row_indices()
        ]
        valid_clips = [clip for clip in selected_clips if clip]
        self.inspector_panel.bind(valid_clips)
        if hasattr(self, 'drawer_container'):
            self.drawer_container.bind_active_page(valid_clips)

    @Slot()
    def update_preview_from_form(self):
        video = self.inspector_panel.focus_clip
        if video is None:
            self.inspector_panel.clear_preview()
            return

        edit = self.inspector_panel.effective_edit()
        cast_codes = self.rename_engine.match_cast(edit.cast)
        new_filename = self.format_filename(
            edit.movie,
            edit.year,
            video.media_info.get('resolution', ''),
            edit.source,
            cast_codes,
            edit.scene_tag,
            video.ext,
            video.media_info.get('media_format', ''),
            clip_id=self.rename_engine.resolve_clip_id(video),
        )
        self.inspector_panel.set_raw_preview(new_filename)

    @Slot()
    def apply_unified_edits(self):
        selected_rows = self.table_controller.get_selected_row_indices()
        if not selected_rows:
            return
        if len(selected_rows) == 1:
            self.update_selected_from_form()
        else:
            self.apply_bulk_edit()

    # Inspector -> plane field map (Phase 1c, item 7): snapshot names to
    # op_clip_edit agent names. The inspector form only ever changes the
    # first five; the rest are carried so a future form field maps cleanly.
    _INSPECTOR_AGENT_FIELDS = {
        "movie": "title",
        "year": "year",
        "source": "source",
        "cast": "cast",
        "scene_tag": "scene",
        "tmdb_movie_id": "tmdb_movie_id",
        "media_type": "media_type",
        "content_type": "content_type",
    }

    def _write_inspector_edit(self, video, before, after, undo_group_id=None) -> Tuple[bool, str, Optional[int]]:
        """Write one inspector edit through op_clip_edit (Phase 1c).

        Returns (ok, error_message, data_edit_id or None). Adapter rules, per the recorded design:
        - The record revision is the source of truth: the current record is
          read fresh and its revision spent, never the working set's.
        - Older non-empty values are preserved: a blank inspector field
          must not wipe a stored value (the recorder's old rule, kept).
        - No record yet (fresh import) is the recorder's creation job:
          _record_clip runs and the edit is done, since op_clip_edit is an
          edit op, not a create op.
        - The op raises where the recorder never did, so failures restore
          the clip's pre-edit values and return a plain-language message
          for the caller to show — never a silent drop, never a phantom
          table value. A revision mismatch gets the recorded wording.
        On success the clip is hydrated from the re-read record, so the
        table and the undo command capture post-write canonical values
        (resolved cast names, normalized source), as _record_clip did.
        The returned data_edit_id (Step 3) lets the session command undo
        through the plane; None means no op ran (no change, blank-preserved,
        or recorder-created), so the command stays memory-only.
        """
        changed = self._changed_fields(before, after)
        if not changed:
            return True, "", None
        record = self.clip_repo.get_by_path(video.filepath)
        if record is None:
            self._record_clip(video, current_path=video.filepath)
            return True, "", None
        current_values = {
            "movie": record.movie_title,
            "year": record.year,
            "source": record.source,
            "cast": [m.name or m.code for m in record.cast],
            "scene_tag": record.scene_tag,
            "tmdb_movie_id": record.tmdb_movie_id,
            "media_type": record.media_type,
            "content_type": record.content_type,
        }
        fields: Dict[str, Any] = {}
        for name, new_value in changed.items():
            current = current_values.get(name)
            if (new_value == "" or new_value == [] or new_value is None) and current not in ("", [], None):
                continue  # preserve the older non-empty value
            fields[self._INSPECTOR_AGENT_FIELDS[name]] = new_value
        if not fields:
            # Everything changed was a blank-over-stored-value: nothing to
            # write, and the working set must not keep the blanked values.
            self._apply_clip_fields(video, before)
            return True, "", None
        try:
            result = dispatch(
                self._build_plane(),
                op_clip_edit,
                ctx=self._dispatch_ctx(),
                _op_id="clip_edit",
                src=video.filepath,
                expected_revision=record.revision,
                fields=fields,
                confirmed=True,
                instance_id=getattr(self, "gui_instance_id", None),
                undo_group_id=undo_group_id,
            )
        except RevisionMismatchError:
            self._apply_clip_fields(video, before)
            return False, "This record changed since you opened it. Refresh the row and try your edit again.", None
        except ControlPlaneError as exc:
            self._apply_clip_fields(video, before)
            return False, str(exc), None
        updated = self.clip_repo.get_by_path(video.filepath)
        if updated is not None:
            self.metadata_reconciler.hydrate(video, updated)
        return True, "", result["data_edit_id"]

    @Slot()
    def update_selected_from_form(self):
        selected_row_indices = self.table_controller.get_selected_row_indices()
        if not selected_row_indices:
            QMessageBox.information(self, "Info", "No file selected to update.")
            return

        selected_row = selected_row_indices[0]
        video = self.table_controller.video_for_row(selected_row)
        if not video:
            return

        before = self._snapshot_fields(video)
        self.inspector_panel.collect().apply_to(video)

        # Inspector edits now go through the plane (Phase 1c): the op
        # canonicalises resolved fields and the hydrate below captures the
        # post-write working state, as the recorder did before it.
        ok, error, edit_id = self._write_inspector_edit(video, before, self._snapshot_fields(video))
        if not ok:
            QMessageBox.warning(self, "Details Not Saved", error)
            return

        after = self._snapshot_fields(video)
        changed = self._changed_fields(before, after)
        self.table_controller.set_field_cells(selected_row, video, set(self.table_controller.EDIT_FIELD_COLUMNS))
        self.table_controller.update_preview_for_video(video)
        if changed:
            before_subset = {name: before[name] for name in changed}
            self._record_field_changes([(video, before_subset, changed)], "Inspector edit", data_edit_ids=[edit_id])

        # No summary activity row: the plane op already emitted clip.edit
        # (actor "user", this window's instance id) for other GUIs to rescan.
        if changed:
            self.statusBar().showMessage(f"Details updated for '{video.filename}'. Preview generated.")
        else:
            self.statusBar().showMessage("No details changed.")

    def _rename_options(self) -> RenameOptions:
        """The one place app settings become rename policy.

        Planning, execution, and filename previews all read the policy from here,
        so a preview can never disagree with what a rename would actually do.
        """
        return RenameOptions(
            collision_strategy=getattr(self, 'collision_strategy', 'ask'),
            generate_nfo=self.generate_nfo,
            include_media_format=(
                getattr(self, "media_format_action", None) is None or self.media_format_action.isChecked()
            ),
            max_path_len=MAX_PATH_LEN,
            template_pattern=getattr(self, 'active_template_pattern', None),
        )

    def format_filename(
        self,
        movie: str,
        year: Any,
        resolution: str,
        source: str,
        cast_codes: List[str],
        scene_tag: str,
        ext: str,
        media_format: str = "",
        clip_id: str = "",
    ) -> str:
        """Preview the filename these fields would produce under the current policy."""
        options = self._rename_options()
        return self.rename_engine.format_filename(
            movie=movie,
            year=year,
            resolution=resolution,
            source=source,
            cast_codes=cast_codes,
            scene_tag=scene_tag,
            ext=ext,
            media_format=media_format,
            include_media_format=options.include_media_format,
            template_pattern=options.template_pattern,
            clip_id=clip_id,
        )

    def _selected_rows(self) -> List[int]:
        return self.table_controller.get_selected_row_indices()

    def _plan_rows(self, rows: List[int]) -> RenamePlan:
        """Build the rename plan for the given table rows under the current policy."""
        videos = [video for video in map(self.table_controller.sync_video_from_row, rows) if video is not None]
        return self.rename_engine.plan_batch(videos, self._rename_options())

    @Slot()
    def rename_files(self):
        """Renames the selected clips: plan once, then execute that plan."""
        rows = self._selected_rows()
        if not rows:
            QMessageBox.information(self, "Info", "No files selected for renaming.")
            return
        self._execute_plan(self._plan_rows(rows), confirm=True)

    def _execute_plan(self, plan: RenamePlan, confirm: bool = True) -> None:
        """Run a plan, mirror the outcome into the table, and report it.

        The single execution path — the Rename button and the dry run's "Rename Now"
        both land here, so neither can behave differently from the other.
        """
        if not plan.pending_items:
            QMessageBox.information(self, "Info", "No files checked or no changes needed.")
            return

        if confirm:
            reply = QMessageBox.question(
                self,
                "Confirm Rename",
                f"Are you sure you want to rename {len(plan.pending_items)} files?",
                QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
            )
            if reply == QMessageBox.StandardButton.No:
                return

        options = self._rename_options()

        def on_collision_prompt(src_path: str, dst_path: str) -> str:
            owner = None
            try:
                record = self.clip_repo.get_by_path(dst_path)
                owner = record.clip_id if record and record.clip_id else clip_identity.extract_clip_id(dst_path)
            except Exception:
                owner = None
            if owner:
                message = (
                    f"File '{os.path.basename(dst_path)}' already belongs to clip {owner}.\n"
                    "Overwriting replaces that clip's file; its identity will not be merged.\n\nOverwrite?"
                )
            else:
                message = f"File '{os.path.basename(dst_path)}' already exists.\nOverwrite?"
            overwrite_reply = QMessageBox.warning(
                self,
                "File Exists",
                message,
                QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No | QMessageBox.StandardButton.Cancel,
                QMessageBox.StandardButton.No,
            )
            if overwrite_reply == QMessageBox.StandardButton.Yes:
                return 'overwrite'
            elif overwrite_reply == QMessageBox.StandardButton.Cancel:
                return 'cancel'
            return 'skip'

        # Phase 1e: renames go through op_execute, not the engine directly.
        # The plan is serialized verbatim (plan_to_dict carries everything
        # execute needs); the confirmation above — or the dry run's own
        # dialog when confirm=False — is the gesture behind confirmed=True.
        # The six post-steps stay GUI-side by design: table mirroring,
        # session RenameBatchCommand, per-error dialogs, per-file record
        # writes, and best-effort auto-publish. The plane never
        # auto-publishes (F-016), and it already emitted the "execute"
        # activity row other GUIs rescan and mirror onto their stacks.
        plan_dict = plan_to_dict(
            plan,
            plan_id=uuid.uuid4().hex[:12],
            template_name=self.active_template_preset,
            template_pattern=self.active_template_pattern,
            options=options,
        )
        result = dispatch(
            self._build_plane(),
            op_execute,
            ctx=self._dispatch_ctx(),
            _op_id="execute",
            plan=plan_dict,
            confirmed=True,
            on_collision=on_collision_prompt if options.collision_strategy == 'ask' else None,
            instance_id=getattr(self, "gui_instance_id", None),
        )
        operations = result["operations"]
        renamed = result["renamed"]
        batch_id = result["batch_id"]

        # Phase 1e retarget: op_execute runs on a deserialized plan, so
        # the engine's VideoFile.retarget reached copies, not the table's
        # videos. Retarget each renamed table video by source path here,
        # using the same retarget the engine uses, so that
        # apply_renamed_operations (which resolves rows by destination
        # path) and the per-file _record_clip lookup below both find them.
        for op in operations:
            if op.get("status") != "renamed":
                continue
            video = self.table_controller.get_video_by_filepath(op.get("src", ""))
            if video is not None and op.get("dst"):
                video.retarget(op.get("dst"))

        self.table_controller.apply_renamed_operations(operations)

        # A recorded rename batch joins the session stack: Ctrl+Z restores the
        # originals, Ctrl+Y re-applies them (row paths retarget on both).
        if (
            renamed > 0
            and batch_id is not None
            and not (self._applying_command or self._loading_project or self._suppress_recording)
        ):
            self._push_command(
                RenameBatchCommand(
                    label=f"Rename {renamed} file(s)",
                    batch_id=batch_id,
                    undo_fn=self._undo_batch_via_plane,
                    redo_fn=self.rename_engine.reapply_batch,
                    sync_fn=self._sync_table_after_batch_state_change,
                )
            )

        for op in operations:
            if op.get('status') == 'error':
                QMessageBox.critical(
                    self, "Rename Error", f"Failed to rename {op.get('original_name')}:\n{op.get('error')}"
                )

        # A rename is also the moment a clip's resolved identity becomes durable.
        for op in operations:
            if op.get('status') != 'renamed':
                continue
            video = self.table_controller.get_video_by_filepath(op.get('dst', ''))
            if video is None:
                continue
            self._record_clip(
                video,
                current_path=op.get('dst'),
                original_path=op.get('src'),
                renamed=True,
            )
            # A configured library gets the renamed clip automatically. The
            # publish is best-effort: a failure is surfaced in activity and
            # never rolls back the rename.
            self._auto_publish_after_rename(op.get('dst', ''))

        self.rename_history = self.load_history()

        if renamed > 0:
            msg = f"Renamed {renamed}/{len(plan.pending_items)}"
            if result["safety_adjustments"]:
                msg += f" (adjusted {result['safety_adjustments']})"
            if result["path_too_long_skips"]:
                msg += f" (skipped {result['path_too_long_skips']} too-long)"
            self.statusBar().showMessage(msg)
            if self.table_controller.has_selection():
                self.on_file_select_table()
        else:
            self.statusBar().showMessage("No files were renamed.")

        summary_payload = {
            'total_considered': len(plan.pending_items),
            'renamed': renamed,
            'skipped': result["skipped"],
            'collisions': result["collisions"],
            'safety_adjustments': result["safety_adjustments"],
            'path_too_long_skips': result["path_too_long_skips"],
            'errors_count': result["errors_count"],
            'errors': result["errors"],
            'operations': operations,
        }
        dlg = RenameSummaryDialog(summary_payload, self)
        dlg.exec()
        self.logger.info('Displayed batch summary dialog.')

    def open_log_file(self):
        if not os.path.exists(self.log_path):
            QMessageBox.information(self, "Log", "No log file yet.")
            return
        try:
            # Open log in default editor
            if sys.platform.startswith('win'):
                os.startfile(self.log_path)  # type: ignore[attr-defined]
            elif sys.platform == 'darwin':
                subprocess.Popen(['open', self.log_path])
            else:
                subprocess.Popen(['xdg-open', self.log_path])
        except Exception as e:
            QMessageBox.warning(self, "Log", f"Could not open log: {e}")
            self.logger.error(f"Failed to open log file: {e}")

    def build_rename_plan(self, only_selected: bool = True) -> RenamePlan:
        """Plan the renames this window would run — nothing is touched on disk.

        Selected rows are planned when any are selected; otherwise every row, which
        is what the dry run has always previewed with an empty selection.
        """
        rows = self._selected_rows()
        if not only_selected or not rows:
            rows = list(range(self.table_controller.row_count()))
        return self._plan_rows(rows)

    @Slot()
    def show_dry_run_dialog(self):
        """Preview the plan, then execute the very plan that was shown."""
        plan = self.build_rename_plan(True)
        if not plan.items:
            QMessageBox.information(self, "Dry Run", "No files available to plan.")
            return

        dialog = RenamePlanDialog(plan, self)
        if dialog.exec() != QDialog.DialogCode.Accepted or not dialog.execute_plan:
            return
        # "Rename Now" is the confirmation, and the plan shown is the plan executed.
        self._execute_plan(plan, confirm=False)

    @Slot()
    def refresh_resolutions_and_previews(self):
        if not self.table_controller.clips:
            return

        for row in range(self.table_controller.row_count()):
            video = self.table_controller.video_for_row(row)
            if (
                video
                and 'width' in video.media_info
                and 'height' in video.media_info
                and video.media_info['width'] > 0
                and video.media_info['height'] > 0
            ):
                w, h = video.media_info['width'], video.media_info['height']
                new_res_str = (
                    self._media_inspector.get_standard_resolution(w, h) if self.res_action.isChecked() else f"{h}p"
                )

                video.media_info['resolution'] = new_res_str
                self.table_controller.refresh_row(row)
                self.table_controller.update_preview_for_video(video)

        self.statusBar().showMessage("Resolutions updated and all previews refreshed.")
        if self.table_controller.has_selection():
            self.on_file_select_table()

    @Slot()
    def apply_bulk_edit(self):
        target_rows = self.table_controller.get_selected_row_indices()

        if not target_rows:
            QMessageBox.information(self, "Info", "No files selected for bulk edit.")
            return

        edit = self.inspector_panel.collect()
        use_original_scene = self.inspector_panel.use_original_scene
        if not edit.has_values() and not use_original_scene:
            QMessageBox.information(self, "Info", "Please enter values to apply in bulk.")
            return

        changed_count = 0
        changes = []
        change_edit_ids: List[Optional[int]] = []
        changed_paths: List[str] = []
        failures: List[str] = []
        # One group id for the whole bulk (schema v10): the N per-record
        # rows share it, so History undoes the bulk as one step — matching
        # the session's one Bulk command. A 1-row group still renders as a
        # plain single entry (the dialog collapses only groups of 2+).
        group_id = str(uuid.uuid4())
        for row in target_rows:
            video = self.table_controller.video_for_row(row)
            if not video:
                continue

            before = self._snapshot_fields(video)
            changed = edit.apply_to(video, only_non_empty=True, use_original_scene=use_original_scene)
            if changed:
                ok, error, edit_id = self._write_inspector_edit(
                    video, before, self._snapshot_fields(video), undo_group_id=group_id
                )
                if not ok:
                    failures.append(f"{video.filename}: {error}")
                    continue
                after = self._snapshot_fields(video)
                diff_after = self._changed_fields(before, after)
                if diff_after:
                    changes.append((video, {name: before[name] for name in diff_after}, diff_after))
                    change_edit_ids.append(edit_id)
                self.table_controller.set_field_cells(row, video, set(changed) | set(diff_after))
                self.table_controller.update_preview_for_video(video)
                changed_paths.append(video.filepath)
                changed_count += 1

        if changes:
            self._record_field_changes(changes, f"Bulk edit ({len(changes)} clips)", data_edit_ids=change_edit_ids)

        # No summary activity row: each plane op already emitted clip.edit
        # for other GUIs to rescan.
        if failures:
            QMessageBox.warning(
                self,
                "Bulk Edit Partially Saved",
                f"Bulk edit saved {changed_count} clip(s); {len(failures)} could not be saved:\n"
                + "\n".join(failures[:5]),
            )
        self.statusBar().showMessage(f"Bulk edit applied to {changed_count} files.")
        if changed_count > 0 and self.table_controller.has_selection():
            self.on_file_select_table()

    @Slot()
    def preview_all(self):
        if not self.table_controller.clips:
            self.statusBar().showMessage("No files loaded to preview.")
            return

        self.table_controller.refresh_all_previews()

        self.statusBar().showMessage(f"Generated previews for {len(self.table_controller.clips)} files.")
        if self.table_controller.has_selection():
            self.update_preview_from_form()

    @Slot()
    def refresh_all_previews(self):
        self.preview_all()

    def _cached_movie_for(self, title: str) -> Optional[Dict[str, Any]]:
        """The already-resolved TMDB movie identity for a title, if the cache holds one.

        Reads the local cache only — recording a clip must never touch the network.
        """
        if not title or self.tmdb_cache is None:
            return None
        try:
            cached = self.tmdb_cache.find_movie_by_title(title)
        except Exception as exc:
            self.logger.warning("TMDB movie lookup failed for %r: %s", title, exc)
            return None
        if not cached:
            return None
        return {
            "id": cached.get("id"),
            "title": cached.get("title"),
            "year": cached.get("year"),
            "media_type": cached.get("media_type"),
        }

    def _record_clip(
        self,
        video: VideoFile,
        *,
        current_path: Optional[str] = None,
        original_path: Optional[str] = None,
        renamed: bool = False,
    ) -> Optional[ClipRecordModel]:
        """Project a clip's resolved identity into its Clip Record.

        Called when the clip is renamed and when its details are applied, so the
        durable record always reflects what the user last confirmed. The
        returned record is then hydrated back onto the clip: the write can
        preserve an older non-empty value, and the working set must carry the
        post-write revision so a saved project can detect later drift. Never
        raises: a projection problem must not fail a rename.
        """
        try:
            record = self.clip_recorder.record(
                video,
                current_path=current_path,
                original_path=original_path,
                movie=self._cached_movie_for(getattr(video, "movie_name", "")),
                renamed=renamed,
            )
        except Exception as exc:
            self.logger.warning("Could not record clip %s: %s", getattr(video, "filepath", "?"), exc)
            return None
        if record is not None:
            self.metadata_reconciler.hydrate(video, record)
        return record

    def _resolve_clip_target(self, target: Any) -> Tuple[Optional[int], str]:
        """Resolves target (row int, filepath str, or VideoFile) to (row_index, filepath)."""
        if isinstance(target, int):
            video = self.table_controller.video_for_row(target)
            return target, getattr(video, "filepath", "") if video else ""
        if isinstance(target, str):
            for idx, v in enumerate(getattr(self.table_controller, "video_files", [])):
                if getattr(v, "filepath", "") == target:
                    return idx, target
            return None, target
        if hasattr(target, "filepath"):
            fp = getattr(target, "filepath", "")
            for idx, v in enumerate(getattr(self.table_controller, "video_files", [])):
                if v is target:
                    return idx, fp
            return None, fp
        return None, ""

    def _play_clip_by_row(self, target: Any):
        _, filepath = self._resolve_clip_target(target)
        if not filepath:
            return
        if os.path.exists(filepath):
            try:
                if sys.platform == 'win32':
                    os.startfile(filepath)
                elif sys.platform == 'darwin':
                    subprocess.Popen(['open', filepath])
                else:
                    subprocess.Popen(['xdg-open', filepath])
                self.statusBar().showMessage(f"Playing '{os.path.basename(filepath)}' in default media player…", 3000)
            except Exception as e:
                self.statusBar().showMessage(f"Could not open media player: {e}", 4000)
        else:
            QMessageBox.warning(self, "File Not Found", f"Video file not found at:\n{filepath}")

    def _open_folder_by_row(self, target: Any):
        _, filepath = self._resolve_clip_target(target)
        if not filepath:
            return
        if os.path.exists(filepath):
            try:
                if sys.platform == 'win32':
                    subprocess.Popen(['explorer', f'/select,{os.path.normpath(filepath)}'])
                elif sys.platform == 'darwin':
                    subprocess.Popen(['open', '-R', filepath])
                else:
                    subprocess.Popen(['xdg-open', os.path.dirname(filepath)])
                self.statusBar().showMessage(f"Opened folder containing '{os.path.basename(filepath)}'", 3000)
            except Exception as e:
                self.statusBar().showMessage(f"Could not open folder: {e}", 4000)
        else:
            QMessageBox.warning(self, "File Not Found", f"File path not found:\n{filepath}")

    def _inspect_clip_by_row(self, target: Any):
        if hasattr(self, 'sidebar_widget') and self.sidebar_widget.isHidden():
            self.toggle_sidebar()
        if hasattr(self, 'drawer_container'):
            self.drawer_container.set_active_page("inspector")
        if hasattr(self, 'activity_strip'):
            self.activity_strip.set_active_tab("inspector", emit_signal=False)
        row_idx, _ = self._resolve_clip_target(target)
        if row_idx is not None and 0 <= row_idx < self.file_table.rowCount():
            self.table_controller.select_row(row_idx)
            self.inspector_panel.focus_movie_field()

    def _copy_table_items(self, rows: List[int], mode: str) -> str:
        lines: List[str] = []
        for r in rows:
            video = self.table_controller.video_for_row(r)
            if video:
                if mode == "name":
                    lines.append(video.new_filename or video.filename)
                elif mode == "path":
                    lines.append(video.filepath)
        if lines:
            text = "\n".join(lines)
            QApplication.clipboard().setText(text)
            noun = "filename" if mode == "name" else "filepath"
            plural = f"{len(lines)} {noun}s" if len(lines) > 1 else f"1 {noun}"
            self.statusBar().showMessage(f"Copied {plural} to clipboard.", 2500)
            return text
        return ""

    @Slot()
    def show_history_window(self):
        dialog = RenameHistoryDialog(
            self.rename_history,
            self.undo_history_entry,
            self.reapply_history_entry,
            self,
            data_edits=self._load_data_edit_dicts(),
        )
        self._history_dialog = dialog
        self._refresh_snapshot()
        try:
            dialog.exec()
        finally:
            self._history_dialog = None
            self._refresh_snapshot()
            # Rebuild the cached list — the dialog (or an external actor)
            # may have changed what the repository holds.
            self.rename_history = self.load_history()

    def _load_data_edit_dicts(self) -> List[Dict[str, Any]]:
        """Data-edit rows for the History dialog (Phase 7), most recent first."""
        if getattr(self, "history_repo", None) is None:
            return []
        try:
            return [m.to_dict() for m in self.history_repo.list_data_edits()]
        except Exception as exc:
            self.logger.warning("Could not load data edits for history dialog: %s", exc)
            return []

    @Slot(object, str)
    def undo_history_entry(self, undo_id, kind: str):
        if kind == "data_edit":
            self._undo_data_edit_entry(undo_id)
            return
        if kind == "data_edit_group":
            self._undo_data_edit_group(undo_id)
            return
        batch_id = undo_id
        known_ids = {entry.get("id") for entry in self.rename_history}
        if batch_id not in known_ids:
            return

        undo_result = self._undo_batch_via_plane(batch_id)
        self.rename_history = self.load_history()
        # The batch was reverted outside the session stack: a command for it
        # must not replay on Ctrl+Z. Re-apply from the dialog stays available.
        self._drop_batch_commands(batch_id)
        self._sync_table_after_batch_state_change(batch_id)
        # Same dirty contract as Ctrl+Z: the working set diverged from the file.
        # The plane recorded the canonical "undo" row (details.batch_id, moves
        # payload) — no gui.undo row anymore (Step 1).
        if undo_result.success_count > 0:
            self.project_session.mark_dirty()

        if undo_result.issues:
            QMessageBox.warning(
                self,
                "Undo Report",
                f"Successfully undid {undo_result.success_count} renames.\nIssues:\n- "
                + "\n- ".join(undo_result.issues),
            )

        if undo_result.success_count > 0:
            self.statusBar().showMessage(f"Successfully undid {undo_result.success_count} files.")
        else:
            self.statusBar().showMessage("Undo failed for all files in batch.")

    @Slot(int)
    def reapply_history_entry(self, batch_id: int):
        known_ids = {entry.get("id") for entry in self.rename_history}
        if batch_id not in known_ids:
            return

        reapply_result = self.rename_engine.reapply_batch(batch_id)
        self.rename_history = self.load_history()
        # Re-applied outside the session stack: drop any stale command for it.
        self._drop_batch_commands(batch_id)
        self._sync_table_after_batch_state_change(batch_id)
        # Same dirty contract as Ctrl+Y: the working set diverged from the file.
        if reapply_result.success_count > 0:
            self.project_session.mark_dirty()

        if reapply_result.issues:
            QMessageBox.warning(
                self,
                "Re-apply Report",
                f"Successfully re-applied {reapply_result.success_count} renames.\nIssues:\n- "
                + "\n- ".join(reapply_result.issues),
            )

        if reapply_result.success_count > 0:
            self.statusBar().showMessage(f"Successfully re-applied {reapply_result.success_count} files.")
        else:
            self.statusBar().showMessage("Re-apply failed for all files in batch.")

    # ------------------------------------------------------------------
    # Project files (ADR-0007)
    # ------------------------------------------------------------------

    def _project_recipe(self) -> Dict[str, Any]:
        """The naming recipe this project owns (global settings stay global)."""
        return {
            "template_preset": self.active_template_preset,
            "template_pattern": self.active_template_pattern,
            "collision_strategy": self.collision_strategy,
            "generate_nfo": bool(self.generate_nfo),
            "include_media_format": bool(self.media_format_action.isChecked()),
        }

    def _project_view(self) -> Dict[str, Any]:
        sort_column, sort_order = self.table_controller.sort_state()
        return {
            "filter_text": self.search_edit.text(),
            "sort_column": sort_column,
            "sort_order": sort_order,
        }

    def _collect_project_data(self) -> ProjectData:
        """The project snapshot: recipe + view + the current working set."""
        return ProjectData(
            recipe=self._project_recipe(),
            view=self._project_view(),
            clips=[clip_to_dict(video) for video in self.table_controller.clips],
        )

    def _on_project_mutation(self, *_args) -> None:
        if not self._loading_project and not self._applying_probe:
            session = getattr(self, "project_session", None)
            if session is not None:
                has_clips = bool(getattr(self, "table_controller", None) and self.table_controller.clips)
                is_named = bool(session.path)
                if has_clips or is_named:
                    session.mark_dirty()

    def _on_clips_changed(self, clips) -> None:
        """Mark the project dirty only when the clip *set* changes.

        Sorting and filtering rebuild the view and re-emit the same clips;
        adding, removing, or clearing clips changes the set and is content.
        """
        paths = frozenset(os.path.normcase(os.path.normpath(v.filepath)) for v in clips)
        changed = paths != self._clip_path_set
        self._clip_path_set = paths
        if changed:
            session = getattr(self, "project_session", None)
            if session is not None and not session.path and not paths:
                session.clear_dirty()
            else:
                self._on_project_mutation()

    def _maybe_offer_recovery(self) -> None:
        """Startup: launch blank, then offer the sidecar an unclean exit left behind."""
        if self._closing or self.project_session.is_open:
            return
        info = self.project_session.recovery_available()
        if info is None:
            self._refresh_project_title()
            return
        if info.session_path:
            name = os.path.splitext(os.path.basename(info.session_path))[0]
            subject = f'project "{name}"'
        else:
            subject = "an untitled session"
        when = info.saved_at or "an unknown time"
        choice = QMessageBox.question(
            self,
            "Recover Unsaved Changes",
            (
                "Clip Renamer did not shut down cleanly.\n\n"
                f"Unsaved changes from {subject} are available "
                f"(recovery point: {when}, {info.clip_count} clip(s)).\n\n"
                "Recover them now? Nothing is saved until you press Ctrl+S."
            ),
            QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
            QMessageBox.StandardButton.Yes,
        )
        if choice != QMessageBox.StandardButton.Yes:
            self.project_session.discard_recovery(info)
            self._refresh_project_title()
            self.statusBar().showMessage("Unsaved changes discarded.", 4000)
            return
        try:
            data = self.project_session.recover(info)
        except (ProjectError, ProjectLockedError) as exc:
            QMessageBox.warning(self, "Recover", str(exc))
            self._refresh_project_title()
            return
        report = self._adopt_project_data(data, recovery=True)
        if self.project_session.path:
            self._note_active_project(self.project_session.path)
        message = "Recovered unsaved changes - nothing is saved until you press Ctrl+S."
        if report.get("hydrated"):
            message += f" {report['hydrated']} clip(s) refreshed from Clip Records."
        if report.get("conflict"):
            message += f" {report['conflict']} revision conflict(s) left untouched."
        self.statusBar().showMessage(message, 9000)

    def _adopt_project_data(self, data: ProjectData, *, recovery: bool = False) -> Dict[str, Any]:
        """Rebuild the working set from a project document (the file wins)."""
        # A different working set is about to be adopted: commands address the
        # clips of exactly one project, so the session history resets.
        self.undo_stack.clear()
        self._loading_project = True
        report: Dict[str, Any] = {}
        try:
            report = self._apply_project_data(data, recovery=recovery)
        finally:
            self._loading_project = False
        self._last_project_reconcile = report
        self._refresh_project_title()
        return report

    def new_project(self) -> None:
        """Start a fresh untitled session (prompting when the current one is dirty)."""
        if not self._confirm_unsaved_changes("starting a new project"):
            return
        self.project_session.new_session()
        self.undo_stack.clear()
        self._stale_moves.clear()
        self._loading_project = True
        try:
            self.table_controller.clear()
            self.search_edit.setText("")
            self.table_controller.filter_by_text("")
        finally:
            self._loading_project = False
        self._update_stale_reload_button()
        self.update_selection_counter()
        self._update_empty_state()
        self._refresh_project_title()
        self.statusBar().showMessage("New project started.", 4000)

    def open_project_dialog(self) -> None:
        current = self.project_session.path
        start_dir = os.path.dirname(current) if current else self.project_session.projects_dir
        path, _ = QFileDialog.getOpenFileName(
            self, "Open Project", start_dir, "Clip Renamer Project (*.crproj);;All Files (*)"
        )
        if path:
            self._open_project_path(path)

    def save_project(self) -> None:
        """Ctrl+S: explicit save; an untitled session routes through Save As."""
        if self.project_session.path is None:
            self.save_project_as_dialog()
            return
        try:
            path = self.project_session.save()
        except ProjectError as exc:
            QMessageBox.warning(self, "Project", str(exc))
            return
        if path is None:
            return
        self._note_active_project(path)
        self.statusBar().showMessage(f"Project saved: {os.path.basename(path)}", 4000)

    def save_project_as_dialog(self) -> None:
        current = self.project_session.path
        suggested = current or os.path.join(self.project_session.projects_dir, f"project{PROJECT_SUFFIX}")
        path, _ = QFileDialog.getSaveFileName(
            self, "Save Project As", suggested, "Clip Renamer Project (*.crproj);;All Files (*)"
        )
        if not path:
            return
        if not path.lower().endswith(PROJECT_SUFFIX):
            path += PROJECT_SUFFIX
        if is_recovery_sidecar_path(path):
            # The session deletes its sidecar on every clean close/save —
            # saving a user project there would eat it silently.
            QMessageBox.warning(
                self,
                "Save Project As",
                "That name is reserved for crash-recovery data.\nPlease choose another file name.",
            )
            return
        try:
            saved_path = self.project_session.save_as(path)
        except (ProjectError, ProjectLockedError) as exc:
            QMessageBox.warning(self, "Project", str(exc))
            return
        self._note_active_project(saved_path)
        self.statusBar().showMessage(f"Project saved as: {os.path.basename(saved_path)}", 4000)

    def _open_project_path(self, path: str) -> None:
        if not self._confirm_unsaved_changes("opening another project"):
            return
        self._switch_project(lambda: self.project_session.open(path), announce=True)

    def _switch_project(self, loader, *, announce: bool, warn_on_error: bool = True) -> bool:
        """Load the next project and adopt it wholesale.

        Dirty handling is the caller's job (`_confirm_unsaved_changes`); this
        method only swaps the working set, refreshes bookkeeping, and remembers
        the project in the recent list.
        """
        try:
            data = loader()
        except (ProjectError, ProjectLockedError) as exc:
            self.logger.warning("Could not open project: %s", exc)
            if warn_on_error:
                QMessageBox.warning(self, "Project", str(exc))
            else:
                self.statusBar().showMessage(f"Could not open project: {exc}")
            return False
        report = self._adopt_project_data(data)
        path = self.project_session.path or ""
        if path:
            self.recent_projects = push_recent(self.recent_projects, path)
        self._refresh_recent_projects_menu()
        self._refresh_project_title()
        self.save_settings()
        if announce:
            name = os.path.basename(path) if path else ""
            message = f"Opened project: {name}"
            if report.get("stale"):
                message += f" - {report['stale']} row(s) have newer Clip Records; use Refresh from records."
            if report.get("conflict"):
                message += f" - {report['conflict']} revision conflict(s) left untouched."
            timeout = 9000 if report.get("stale") or report.get("conflict") else 5000
            self.statusBar().showMessage(message, timeout)
        return True

    def _apply_project_data(self, data: ProjectData, *, recovery: bool = False) -> Dict[str, Any]:
        """Rebuild the working set from a project document (the file wins).

        The document is authoritative for unsaved overrides: stored metadata is
        displayed as saved - clips are never re-probed wholesale, because fresh
        data would silently change what the user deliberately saved. Only clips
        that carry no probe data at all get a probe.

        The Clip Record is nevertheless canonical for durable metadata, so the
        loader compares each clip's exact ``record_revision``. A saved project
        marks rows whose records moved on (and leaves them untouched until the
        user clicks Refresh from records); a crash-recovery sidecar hydrates
        them automatically. A project revision *higher* than the record is a
        conflict and is never silently overwritten.
        """
        self.table_controller.clear()
        self._stale_moves.clear()
        self._apply_project_recipe(data.recipe)

        rename_map = self._history_rename_map(data.saved_at)
        videos: List[VideoFile] = []
        missing: List[Tuple[VideoFile, Optional[int]]] = []
        followed_count = 0
        for clip in data.clips:
            video = clip_from_dict(clip)
            if not os.path.exists(video.filepath):
                followed = resolve_existing_path(video.filepath, rename_map, expected_size=clip.get("file_size"))
                if followed and os.path.normcase(followed) != os.path.normcase(video.filepath):
                    # Same file, moved: provenance stays with the clip unchanged.
                    video.retarget(followed)
                    followed_count += 1
                else:
                    video.missing = True
                    missing.append((video, clip.get("file_size")))
            videos.append(video)

        relinked: Dict[str, str] = {}
        removed: List[str] = []
        if missing:
            relinked, removed = self._resolve_missing_clips(missing)

        removed_norm = {os.path.normcase(os.path.normpath(p)) for p in removed}
        for video, _size in missing:
            replacement = relinked.get(video.filepath)
            if replacement:
                # A relink swaps the backing file, not just its location, so
                # refresh the "From Filename" provenance from the new name.
                video.retarget(replacement)
                video.original_basename_no_ext = os.path.splitext(clip_identity.strip_clip_id(video.filename))[0]

        report = self._reconcile_project_videos(videos, recovery=recovery)
        report["followed"] += followed_count
        report["relinked"] = len(relinked)
        report["removed"] = len(removed)

        for video in videos:
            if os.path.normcase(os.path.normpath(video.filepath)) in removed_norm:
                continue
            row = self.table_controller.add_video(video)
            if video.missing:
                self._decorate_missing_row(row)

        self._apply_project_view(data.view)
        self.table_controller.refresh_all_previews()
        self.update_selection_counter()
        if self.table_controller.row_count() > 0 and self.table_controller.selected_count() == 0:
            self.table_controller.select_row(0)

        # Saved projects never auto-hydrate stale rows: they badge them and let
        # the user explicitly choose Refresh from records. Recovery already
        # hydrated above, so this pass only applies to saved documents.
        for path in report.get("stale_paths", []):
            row = self.table_controller.row_for_path(path)
            if row is None:
                continue
            self.table_controller.mark_row_stale(row)
            self._stale_moves[os.path.normpath(path)] = None
            report["stale"] += 1
        self._update_stale_reload_button()
        report["missing"] = sum(1 for video in videos if video.missing)

        self._pending_probe_jobs = 0
        self._batch_background_errors = []
        self._batch_background_warnings = []
        self.probe_queue.cancel_all()
        self._queue_probe_batch(
            [v.filepath for v in videos if not v.missing and not (v.media_info or {}).get("resolution")]
        )

        if report["followed"]:
            self.statusBar().showMessage(
                f"Followed {report['followed']} file(s) renamed since this project was saved.", 6000
            )
        elif report["missing"] and not relinked and not removed:
            self.statusBar().showMessage(f"{report['missing']} clip(s) are still missing.", 6000)
        return report

    def _reconcile_project_videos(self, videos: List[VideoFile], *, recovery: bool) -> Dict[str, Any]:
        """Compare a project's clips with their Clip Records.

        Matching is Clip ID first, then path; revision comparison is exact and
        never timestamp-based. Recovery hydrates stale/unknown rows now; a
        saved project collects their paths so the caller can badge them and
        offer the explicit Refresh from records affordance. Conflicts are
        counted and logged, never hydrated or overwritten.
        """
        report: Dict[str, Any] = {
            "hydrated": 0,
            "stale": 0,
            "stale_paths": [],
            "conflict": 0,
            "identity_conflict": 0,
            "followed": 0,
            "missing": 0,
            "relinked": 0,
            "removed": 0,
        }
        for video in videos:
            comparison = self.metadata_reconciler.compare(video)
            record = comparison.record
            # A Clip Record's current path is durable identity. Follow it only
            # when the project's path is gone and the record's path exists, so
            # two real copies are never collapsed silently.
            if (
                record is not None
                and record.path
                and os.path.exists(record.path)
                and not os.path.exists(video.filepath)
                and os.path.normcase(os.path.normpath(record.path))
                != os.path.normcase(os.path.normpath(video.filepath))
            ):
                video.retarget(record.path)
                report["followed"] += 1

            if comparison.state == RevisionState.CONFLICT:
                report["conflict"] += 1
                self.logger.warning(
                    "Project reconciliation conflict for %s: project revision %s > record revision %s",
                    video.filepath,
                    comparison.project_revision,
                    comparison.record_revision,
                )
                continue
            if comparison.state == RevisionState.IDENTITY_CONFLICT:
                report["identity_conflict"] += 1
                self.logger.warning(
                    "Project reconciliation identity conflict for %s: project %s != record %s",
                    video.filepath,
                    comparison.clip_id,
                    record.clip_id if record else None,
                )
                continue
            if comparison.state in (RevisionState.STALE, RevisionState.UNKNOWN) and record is not None:
                if recovery:
                    self.metadata_reconciler.hydrate(video, record)
                    report["hydrated"] += 1
                else:
                    report["stale_paths"].append(video.filepath)
        return report

    def _dispatch_ctx(self):
        """This window's dispatcher context (Phase 3).

        Every GUI op call routes through the dispatcher with actor
        "user" and this window's instance id; confirmation is the
        dialog/pick gesture itself, exactly as the pre-dispatcher calls
        passed ``confirmed=True``.
        """
        return gui_context(getattr(self, "gui_instance_id", None))

    def _build_plane(self):
        """Build this window's control plane from its own handles (Phase 1a).

        The single GUI construction path (F-057, pinned by the unified-plane
        design): the window owns its database connection, repositories, TMDB
        client, and engine; the plane is built from those handles exclusively
        via ``build_control_plane_from_handles`` — never by opening a second
        set of handles against the same files. This method is called on
        demand (after ``main()`` registers the window's instance id), so the
        plane always stamps the current ``gui_instance_id``; in tests and
        headless use the id stays ``None``, as before. All later migrated
        surfaces (codebook, clip-edit, templates, rename) must build their
        plane through this method, not by hand-building one.
        """
        return build_control_plane_from_handles(
            data_dir=self.data_dir,
            db=self.db,
            actress_repo=self.actress_repo,
            clip_repo=self.clip_repo,
            history_repo=self.history_repo,
            activity_repo=self.activity_repo,
            tmdb_client=self.tmdb_client,
            engine=self.rename_engine,
            settings_path=str(self.data_dir.file(SETTINGS_NAME)),
            read_only=False,
            actor="user",
            instance_id=getattr(self, "gui_instance_id", None),
        )

    def _undo_data_edit_entry(self, edit_id: int) -> None:
        """Undo one captured data edit from the History dialog (Phase 7).

        Routes through the control plane's data-edit undo — the same
        revision-checked inverse path the MCP/CLI ``undo`` uses — reusing this
        window's repo handles (no second DB connection). The dialog already
        asked for confirmation, so confirmed=True; the activity event is
        stamped with this GUI's instance_id so the 1s poll treats it as
        own-instance (no self-rescan) while other GUIs on the same data dir
        pick it up via the Phase 4 dispatch.
        """
        edit = self.history_repo.get_data_edit(edit_id)
        if edit is None:
            QMessageBox.warning(self, "Undo Data Edit", f"Unknown data edit #{edit_id}.")
            return
        plane = self._build_plane()
        try:
            result = dispatch(
                plane,
                op_undo_data_edit,
                ctx=self._dispatch_ctx(),
                _op_id="undo_data_edit",
                edit_id=edit_id,
                confirmed=True,
            )
        except Exception as exc:
            QMessageBox.warning(self, "Undo Data Edit", f"Could not undo data edit #{edit_id}:\n{exc}")
            return
        # Immediate refresh of the affected surface — the same per-key
        # treatment the Phase 4 dispatcher applies to remote events.
        try:
            operation = result.get("operation")
            if operation == "clip.edit":
                self._rescan_clip_paths([edit.target])
            elif operation == "codebook.edit":
                self._reload_codebook_cache()
                self._push_codebook_to_dialog()
            elif operation in ("template.edit", "template.add"):
                self._reload_template_presets()
        except Exception as exc:
            self.logger.warning("Data-edit undo refresh failed: %s", exc)
        self.rename_history = self.load_history()
        self.statusBar().showMessage(f"Undid data edit #{edit_id} ({result.get('operation')}).", 5000)

    def _undo_data_edit_group(self, group_id: str) -> None:
        """Undo a whole History group as one step (schema v10).

        Routes through the plane's group undo — the same revision-checked
        inverse paths single undo uses, per row — reusing this window's
        repo handles. The dialog already asked for confirmation, so
        confirmed=True; the activity events are stamped with this GUI's
        instance_id so the 1s poll treats them as own-instance (no
        self-rescan) while other GUIs pick them up via dispatch.
        Partial failure gets exactly ONE warning naming the refused rows;
        the rest still undo, never force-undone.
        """
        rows = self.history_repo.list_data_edits_by_group(group_id)
        if not rows:
            QMessageBox.warning(self, "Undo Data-Edit Group", f"Unknown data-edit group {group_id}.")
            return
        plane = self._build_plane()
        try:
            result = dispatch(
                plane,
                op_undo_data_edit_group,
                ctx=self._dispatch_ctx(),
                _op_id="undo_data_edit_group",
                group_id=group_id,
                confirmed=True,
            )
        except Exception as exc:
            QMessageBox.warning(self, "Undo Data-Edit Group", f"Could not undo data-edit group:\n{exc}")
            return
        # Immediate refresh of the affected surfaces — batched version of
        # the single path's per-operation treatment.
        try:
            undone_ids = set(result.get("undone", []))
            clip_paths = []
            needs_codebook = False
            needs_templates = False
            for edit in rows:
                if edit.id not in undone_ids:
                    continue
                if edit.operation == "clip.edit":
                    clip_paths.append(edit.target)
                elif edit.operation == "codebook.edit":
                    needs_codebook = True
                elif edit.operation in ("template.edit", "template.add"):
                    needs_templates = True
            if clip_paths:
                self._rescan_clip_paths(clip_paths)
            if needs_codebook:
                self._reload_codebook_cache()
                self._push_codebook_to_dialog()
            if needs_templates:
                self._reload_template_presets()
        except Exception as exc:
            self.logger.warning("Data-edit group undo refresh failed: %s", exc)
        self.rename_history = self.load_history()
        failed = result.get("failed", [])
        if failed:
            targets = {edit.id: edit.target for edit in rows}
            lines = "\n- ".join(f"#{f['id']} ({targets.get(f['id'], '?')}): {f['error']}" for f in failed[:5])
            QMessageBox.warning(
                self,
                "Undo Partially Applied",
                f"Undid {result.get('undone_count', 0)} edit(s) in the group.\nThese could not be undone:\n- {lines}",
            )
        self.statusBar().showMessage(f"Undid data-edit group ({result.get('undone_count', 0)} edit(s)).", 5000)

    def _apply_project_recipe(self, recipe: Dict[str, Any]) -> None:
        preset = str(recipe.get("template_preset") or "")
        pattern = str(recipe.get("template_pattern") or "")
        if preset:
            self.active_template_preset = preset
            if preset in self.all_naming_presets:
                self.active_template_pattern = self.all_naming_presets[preset]
            elif pattern:
                # The project references a preset this install no longer has:
                # show its pattern for this session without saving it globally.
                self.all_naming_presets[preset] = pattern
                self.active_template_pattern = pattern
        elif pattern:
            self.active_template_pattern = pattern
        strategy = str(recipe.get("collision_strategy") or "")
        if strategy in COLLISION_STRATEGIES:
            self.collision_strategy = strategy
            for strat, act in self.collision_actions.items():
                act.setChecked(strat == strategy)
        if "generate_nfo" in recipe:
            self.generate_nfo = bool(recipe["generate_nfo"])
            self.nfo_generation_action.setChecked(self.generate_nfo)
        if "include_media_format" in recipe:
            self.media_format_action.setChecked(bool(recipe["include_media_format"]))
        self._refresh_preset_combo()
        self._sync_controller_format_options()

    def _apply_project_view(self, view: Dict[str, Any]) -> None:
        filter_text = str(view.get("filter_text") or "")
        self.search_edit.setText(filter_text)
        self.table_controller.filter_by_text(filter_text)
        sort_column = view.get("sort_column")
        sort_order = view.get("sort_order", 0)
        self.table_controller.set_sort_state(
            sort_column if isinstance(sort_column, int) else None,
            sort_order if isinstance(sort_order, int) else 0,
        )

    def _history_rename_map(self, saved_at: str) -> Dict[str, str]:
        if not saved_at:
            return {}
        try:
            pairs = self.history_repo.renamed_items_since(saved_at)
        except Exception as exc:
            self.logger.warning("Could not read rename history for rename-following: %s", exc)
            return {}
        return build_rename_map(pairs)

    def _resolve_missing_clips(
        self, missing: List[Tuple[VideoFile, Optional[int]]]
    ) -> Tuple[Dict[str, str], List[str]]:
        dialog = RelinkDialog([(video.filepath, size) for video, size in missing], parent=self)
        if dialog.exec():
            return dialog.resolution()
        return {}, []

    def _decorate_missing_row(self, row: int) -> None:
        table = self.table_controller.table
        muted = QColor(active_tokens().TEXT_MUTED)
        for col in range(table.columnCount()):
            item = table.item(row, col)
            if item is not None:
                item.setForeground(muted)
        first = table.item(row, 0)
        if first is not None:
            first.setToolTip("File not found. Relink or remove this clip before renaming.")

    def _note_active_project(self, path: str) -> None:
        if path:
            self.recent_projects = push_recent(self.recent_projects, path)
        self._refresh_recent_projects_menu()
        self._refresh_project_title()
        self.save_settings()

    def _refresh_recent_projects_menu(self) -> None:
        menu = getattr(self, "recent_projects_menu", None)
        if menu is None:
            return
        menu.clear()
        entries = [path for path in getattr(self, "recent_projects", []) if os.path.exists(path)]
        if not entries:
            placeholder = menu.addAction("No recent projects")
            placeholder.setEnabled(False)
            return
        for entry in entries:
            label = os.path.splitext(os.path.basename(entry))[0] or entry
            action = menu.addAction(label)
            action.setToolTip(entry)
            action.triggered.connect(lambda _checked=False, target=entry: self._open_project_path(target))

    def _refresh_project_title(self) -> None:
        path = self.project_session.path
        name = os.path.splitext(os.path.basename(path))[0] if path else "Untitled"
        if self.project_session.is_dirty:
            name += " *"
        self.setWindowTitle(f"Video Clip Renamer Pro — {name}")

    def _queue_probe_batch(self, filepaths: List[str]) -> None:
        """Probe every filepath that exists, via the bounded probe queue."""
        probe_paths = [fp for fp in filepaths if os.path.exists(fp)]
        if not probe_paths:
            return
        self._ensure_backend_tools_detected()
        self.probe_queue.enqueue_batch(
            probe_paths,
            use_standard_res=self.res_action.isChecked(),
            include_media_format=self.media_format_action.isChecked(),
            probe_enabled=self.ffprobe_available,
            thumb_enabled=self.ffmpeg_available,
            cache_dir=self.thumbnail_cache_dir,
            tools=ToolAvailability(ffmpeg=self.ffmpeg_available, ffprobe=self.ffprobe_available),
        )

    def refresh_file_list(self):
        """Simple refresh by clearing and re-adding all files.

        A view-level rebuild, not a working-set change: it never touches the
        session undo history.
        """
        all_filepaths = [vf.filepath for vf in self.table_controller.clips]
        self._suppress_recording = True
        try:
            self.table_controller.clear()
            self.process_selected_files(all_filepaths)
        finally:
            self._suppress_recording = False

    def _close_logging_handlers(self) -> None:
        """Closes and removes file handlers from logger so Windows releases file locks."""
        logger = logging.getLogger("clip_renamer")
        for handler in list(logger.handlers):
            if isinstance(handler, logging.FileHandler):
                try:
                    handler.close()
                except Exception:
                    pass
                logger.removeHandler(handler)

    def shutdown(self) -> None:
        """Idempotently release durable handles, timers, and threads before destruction."""
        if getattr(self, "_is_shut_down", False):
            return
        self._is_shut_down = True
        self._closing = True

        # 1. Stop background polling timers
        if hasattr(self, "_activity_timer") and self._activity_timer.isActive():
            self._activity_timer.stop()

        # 2. Cancel probe queue and drain thread pool
        if hasattr(self, "probe_queue"):
            self.probe_queue.cancel_all()
        if hasattr(self, "thread_pool"):
            self.thread_pool.clear()
            self.thread_pool.waitForDone(500)

        # 3. Close active project session (releases QLockFile and recovery sidecar)
        session = getattr(self, "project_session", None)
        if session is not None:
            try:
                session.close()
            except Exception:
                pass

        # 4. Close database and TMDB network/cache clients
        if getattr(self, "tmdb_client", None) is not None:
            try:
                self.tmdb_client.close()
            except Exception:
                pass
        if getattr(self, "tmdb_cache", None) is not None:
            try:
                self.tmdb_cache.close()
            except Exception:
                pass
        if getattr(self, "db", None) is not None:
            try:
                self.db.close()
            except Exception:
                pass

        # 5. Flush and detach logging file handlers
        self._close_logging_handlers()

    def closeEvent(self, event):
        session = getattr(self, "project_session", None)
        if session is not None and session.is_dirty:
            if not self._confirm_unsaved_changes("closing Clip Renamer"):
                event.ignore()
                return
        try:
            self.save_settings()
        except Exception as exc:
            if hasattr(self, "logger"):
                self.logger.warning("Could not save settings on close: %s", exc)
        self.shutdown()
        super().closeEvent(event)

    def _confirm_unsaved_changes(self, action: str) -> bool:
        """Save / Don't Save / Cancel before an action that abandons the working set.

        Returns True when the caller may proceed — the session was saved, the
        changes were discarded, or nothing was dirty. Save on an untitled session
        routes through Save As; cancelling either dialog cancels the action.
        """
        if not self.project_session.is_dirty:
            return True
        path = self.project_session.path
        name = os.path.splitext(os.path.basename(path))[0] if path else "Untitled"
        box = QMessageBox(self)
        box.setWindowTitle("Unsaved changes")
        box.setIcon(QMessageBox.Icon.Warning)
        box.setText(f"Save changes to “{name}” before {action}?")
        box.setInformativeText("Your changes will be lost if you don't save them.")
        save_btn = box.addButton("Save", QMessageBox.ButtonRole.AcceptRole)
        discard_btn = box.addButton("Don't Save", QMessageBox.ButtonRole.DestructiveRole)
        cancel_btn = box.addButton("Cancel", QMessageBox.ButtonRole.RejectRole)
        box.setDefaultButton(save_btn)
        box.exec()
        clicked = box.clickedButton()
        if clicked is cancel_btn:
            return False
        if clicked is discard_btn:
            self.project_session.clear_dirty()  # abandon the work (and its sidecar)
            return True
        self.save_project()
        return not self.project_session.is_dirty


def _qt_argv(argv: List[str]) -> List[str]:
    """Strip application-level options that Qt would not understand."""
    cleaned = [argv[0]] if argv else ["clip-renamer"]
    index = 1
    while index < len(argv):
        token = argv[index]
        if token == ARG_FLAG:
            index += 2
            continue
        if token.startswith(f"{ARG_FLAG}="):
            index += 1
            continue
        cleaned.append(token)
        index += 1
    return cleaned


def _application_args(argv: Optional[List[str]]) -> List[str]:
    """The application's own arguments, without the program name.

    ``argv`` follows the usual ``main(argv)`` convention — arguments *after* the
    program name — while ``argv=None`` means "read the real command line", whose
    first entry is the program name.
    """
    return list(sys.argv[1:] if argv is None else argv)


def _argv_label() -> str:
    """Short label for this process's invocation, for the instance registry."""
    if sys.argv and sys.argv[0]:
        return os.path.basename(sys.argv[0])
    return "gui"


def _register_gui_instance(
    app,
    data_dir: DataDirectory,
    window=None,
    *,
    snapshot_port: Optional[int] = None,
    snapshot_token: Optional[str] = None,
) -> Optional[str]:
    """Register this GUI process in the shared instance registry.

    Best-effort by design: a registry failure must never stop the GUI from
    starting. Returns the instance_id, or None when registration failed.
    ``snapshot_port``/``snapshot_token`` are the Phase 3 loopback listener's
    endpoint; None when the listener could not bind. When ``window`` is
    given, its snapshot listener is also closed on ``aboutToQuit`` (the
    thread is a daemon and the socket close unblocks it, so shutdown can
    never wedge).
    """
    try:
        instance_id = register_instance(
            data_dir=data_dir.root,
            argv_label=_argv_label(),
            snapshot_port=snapshot_port,
            snapshot_token=snapshot_token,
        )
    except Exception as exc:
        logger.warning("Could not register GUI instance: %s", exc)
        return None
    try:
        # Clean shutdown removes the entry; a hard kill leaves it for the
        # reaper (PID-liveness check on the next list).
        app.aboutToQuit.connect(lambda: unregister_instance(instance_id))
        if window is not None:
            app.aboutToQuit.connect(window.stop_snapshot_listener)
    except Exception as exc:
        logger.warning("Could not hook GUI instance unregistration: %s", exc)
    return instance_id


def acquire_single_instance_lock(data_dir: DataDirectory) -> Optional[QLockFile]:
    """Acquire single-instance lock for data_dir; activates existing window on conflict.

    Returns the locked QLockFile instance if this process is the primary instance.
    Returns None if a primary instance was already running and has been activated,
    in which case the caller should exit with code 0.
    """
    lock_path = os.path.join(data_dir.root, "gui.lock")
    lock = QLockFile(lock_path)
    if lock.tryLock(0):
        return lock

    # Lock held: look for running instance registered for this data_dir
    target_data_dir = os.path.abspath(data_dir.root)
    matches = [inst for inst in list_instances() if os.path.abspath(inst.get("data_dir", "")) == target_data_dir]
    for match in matches:
        full_entry = get_instance(match["instance_id"])
        if full_entry and full_entry.get("snapshot_port") and full_entry.get("snapshot_token"):
            port = int(full_entry["snapshot_port"])
            token = str(full_entry["snapshot_token"])
            try:
                resp = send_activation(LOOPBACK_HOST, port, token, timeout_ms=1000)
                if resp.get("status") == "activated":
                    logger.info("Activated existing GUI window on port %d for data_dir %s", port, data_dir.root)
                    return None
            except Exception as exc:
                logger.warning(
                    "Failed to activate existing GUI instance %s (port %d): %s", match["instance_id"], port, exc
                )

    # If we reached here, either no instance was registered or connection failed (crashed).
    logger.info("Cleaning up stale GUI lock and re-claiming primary instance for %s", data_dir.root)
    for match in matches:
        try:
            unregister_instance(match["instance_id"])
        except Exception:
            pass
    lock.removeStaleLockFile()
    if lock.tryLock(0):
        return lock

    return lock


def main(argv: Optional[List[str]] = None) -> int:
    """Entry point: resolve Data Directory, evaluate fallback, migrate legacy artefacts, and launch GUI."""
    args = _application_args(argv)

    configure_font_engine()
    program = sys.argv[0] if sys.argv else "clip-renamer"
    app = QApplication.instance() or QApplication(_qt_argv([program] + args))

    data_dir = resolve_data_dir(argv=args)

    # If portable mode was requested but storage is read-only, prompt the user before touching host storage
    if data_dir.mode == "fallback" and os.environ.get("QT_QPA_PLATFORM") != "offscreen":
        box = QMessageBox()
        box.setIcon(QMessageBox.Icon.Warning)
        box.setWindowTitle("Portable storage write-protected")
        orig_path = str(data_dir.original_target) if data_dir.original_target else "portable storage"
        box.setText(
            f"Clip Renamer cannot write to your portable data folder:\n"
            f"{orig_path}\n\n"
            f"The location is read-only or write-protected.\n\n"
            f"To prevent data loss, you can continue using standard local storage at:\n"
            f"{data_dir.root}\n\n"
            f"Note: Changes made in this session will NOT be saved to your portable drive."
        )
        continue_btn = box.addButton("Continue to App", QMessageBox.ButtonRole.AcceptRole)
        box.addButton("Quit", QMessageBox.ButtonRole.RejectRole)
        box.exec()
        if box.clickedButton() != continue_btn:
            return 0  # User chose Quit: terminate immediately without writing to host disk

    data_dir.ensure()
    set_data_directory(data_dir)

    gui_lock = acquire_single_instance_lock(data_dir)
    if gui_lock is None:
        return 0

    moved: List[Path] = []
    if is_ephemeral(data_dir.root):
        logger.warning(
            "Data Directory %s is a temporary location; skipping the legacy migration "
            "so existing data is not moved into a directory that may be wiped.",
            data_dir.root,
        )
    elif data_dir.mode != "fallback":
        moved = migrate_legacy_data(data_dir, legacy_search_dirs())
        if moved:
            logger.warning(
                "Moved %d legacy artefact(s) into the Data Directory %s: %s",
                len(moved),
                data_dir.root,
                ", ".join(sorted(path.name for path in moved)),
            )

    app.aboutToQuit.connect(gui_lock.unlock)
    configure_font_engine()
    apply_application_font(app)
    app.setWindowIcon(get_app_icon())

    available_styles = QStyleFactory.keys()
    if "Fusion" in available_styles:
        app.setStyle(QStyleFactory.create("Fusion"))

    main_window = ClipRenamerApp(data_dir=data_dir, migrated_count=len(moved))
    main_window.show()
    # Phase 3: start the loopback snapshot listener BEFORE registering, so
    # its port/token land in the registry entry agents read. aboutToQuit
    # closes the listener (daemon thread + socket close: it can never wedge
    # GUI shutdown) and removes the registry entry.
    main_window.start_snapshot_listener()
    snapshot_port, snapshot_token = main_window.snapshot_endpoint()
    # The feed stamps this instance_id on every row the user writes,
    # so Phase 4's rescan can filter out this instance's own events.
    main_window.gui_instance_id = _register_gui_instance(
        app, data_dir, main_window, snapshot_port=snapshot_port, snapshot_token=snapshot_token
    )
    return app.exec()


if __name__ == '__main__':
    sys.exit(main())
