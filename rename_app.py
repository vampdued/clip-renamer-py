import sys
import os
import json
import copy
import subprocess
import re
import logging
from logging.handlers import RotatingFileHandler
from typing import List, Dict, Any, Optional

from PySide6.QtCore import (
    Qt,
    Slot,
    Signal,
    QTimer,
    QByteArray,
    QThreadPool,
    qVersion,
    QEvent,
    QObject,
    QRunnable,
    QUrl,
)
from PySide6.QtGui import (
    QAction,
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
    QCheckBox,
    QFileDialog,
    QMessageBox,
    QDialog,
    QStyleFactory,
    QSplitter,
    QComboBox,
    QFrame,
    QTableWidgetSelectionRange,
)

# Presentation layer (modular ui package)
from ui import (
    ClipInspectorPanel,
    ClipTableController,
    CommandToolBar,
    CommaSeparatedCompleterLineEdit,
    EmptyDropZoneOverlay,
    ManageActressesDialog,
    MediaProbeQueue,
    RenameHistoryDialog,
    RenamePlanDialog,
    RenameSummaryDialog,
    TemplateBuilderDialog,
    highlight_filename_syntax,
)
from design_system import DSTableWidget, DSButton, DSSearchInput, DSMenu, ThemeManager
from design_system.icons import get_icon
from design_system.tokens import active_tokens
from version import __version__
import tmdb
from database import (
    get_database,
    ActressModel,
    ActressRepository,
    HistoryRepository,
    LegacyDataMigrator,
)
from rename_engine import (
    VideoFile,
    RenameEngine,
    RenameOptions,
    MAX_PATH_LEN,
)
from media_utils import (
    ToolAvailability,
    _determine_media_format,
    check_tools,
    get_media_info,
    generate_thumbnail,
    get_standard_resolution,
)
from settings_store import SettingsStore
from template_engine import FACTORY_PRESETS

# Supported video extensions
VIDEO_EXTS = {'.mp4', '.mkv', '.avi', '.mov', '.webm'}
FFMPEG_PATH = 'ffmpeg'  # Assume in PATH or set absolute path
FFPROBE_PATH = 'ffprobe'  # Assume in PATH or set absolute path
SETTINGS_FILE = 'settings.json'
COLLISION_STRATEGIES = ["ask", "skip", "suffix", "overwrite"]
LOG_FILE = 'app.log'


def configure_logging():
    logger = logging.getLogger('clip_renamer')
    if logger.handlers:
        return logger
    logger.setLevel(logging.INFO)
    handler = RotatingFileHandler(LOG_FILE, maxBytes=512_000, backupCount=3, encoding='utf-8')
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
        os.path.join(getattr(sys, "_MEIPASS", ""), "app.ico") if getattr(sys, "_MEIPASS", None) else None,
        os.path.join(getattr(sys, "_MEIPASS", ""), "app_icon.png") if getattr(sys, "_MEIPASS", None) else None,
        "app.ico",
        "app_icon.png",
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
    return get_icon("film")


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
class ClipRenamerApp(QMainWindow):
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
    COL_HEROINES = 6
    COL_SCENE = 7
    COL_DURATION = 8
    COL_NEW_NAME = 9
    TOTAL_COLUMNS = 10

    def __init__(self):
        super().__init__()
        self.setWindowTitle("Video Clip Renamer Pro")
        self.setWindowIcon(get_app_icon())
        self._apply_initial_geometry()
        self.current_theme = "light"
        self.theme_manager = ThemeManager()
        self.history_file = 'rename_history.json'

        # Database & Data Access Layer
        self.db = get_database("clip_renamer.db")
        self.actress_repo = ActressRepository(self.db)
        self.history_repo = HistoryRepository(self.db)
        # Transparent auto-migration of legacy flat files into SQLite if DB is unpopulated
        LegacyDataMigrator(self.db).run_auto_migration_if_needed()

        self.rename_history: List[Dict[str, Any]] = self.load_history()
        self.heroine_data: Dict[str, Dict[str, Any]] = self.load_heroine_codes()
        self.heroine_names: List[str] = sorted(list(self.heroine_data.keys()))
        # TMDB deep client: encapsulates credentials, proxy, SQLite cache, and photo storage.
        self.tmdb_client = tmdb.TmdbClient()
        self.tmdb_cache = self.tmdb_client.cache
        self.video_files: List[VideoFile] = []
        self.rename_engine = RenameEngine(
            self.heroine_data, self.tmdb_cache, actress_repo=self.actress_repo, history_repo=self.history_repo
        )
        self.last_selected_dir = os.path.expanduser("~")
        self.processing_cancelled = False
        self.thumbnail_cache_dir = ".thumbnails"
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
        # Background processing aggregation & tool availability flags
        self._pending_probe_jobs: int = 0
        self._batch_background_errors: List[str] = []
        self._batch_background_warnings: List[str] = []
        self._ffmpeg_missing_alerted = False
        self._ffprobe_missing_alerted = False
        self.ffmpeg_available = False
        self.ffprobe_available = False
        # Initialize logging (after basic attributes exist)
        self.logger = configure_logging()
        self.logger.info('Application startup sequence initiated.')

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
        tools = check_tools()
        self.ffmpeg_available = tools.ffmpeg
        self.ffprobe_available = tools.ffprobe
        self.logger.info(
            f"Tool detect: ffmpeg_available={self.ffmpeg_available} ffprobe_available={self.ffprobe_available}"
        )
        missing_msgs = []
        if not self.ffmpeg_available:
            missing_msgs.append(f"{FFMPEG_PATH} not found: thumbnails disabled.")
        if not self.ffprobe_available:
            missing_msgs.append(f"{FFPROBE_PATH} not found: media metadata probing disabled.")
        if missing_msgs:
            # Flag so later background handlers don't re-alert
            if not self.ffmpeg_available:
                self._ffmpeg_missing_alerted = True
            if not self.ffprobe_available:
                self._ffprobe_missing_alerted = True
                # Disable selection/drag only if user can't probe (still allow rename of existing list)
                # We'll keep selection enabled so user can still load and rename manually typed info.
            QMessageBox.warning(self, "Tool Availability", "\n".join(missing_msgs))
            if not self.ffprobe_available:
                self.statusBar().showMessage("ffprobe missing – media probing disabled.")
        else:
            self.statusBar().showMessage("All backend tools detected.")
        self.logger.info('Backend tool detection completed.')

    def load_settings(self):
        store = getattr(self, 'settings_store', None)
        if store is None or store.filepath != SETTINGS_FILE:
            self.settings_store = SettingsStore(SETTINGS_FILE)
            store = self.settings_store
        cfg = store.load()
        self.current_theme = cfg.theme
        self.last_selected_dir = cfg.last_dir
        self.collision_strategy = cfg.collision_strategy if cfg.collision_strategy in COLLISION_STRATEGIES else "ask"
        self.generate_nfo = cfg.generate_nfo
        self.active_template_preset = getattr(cfg, "active_template_preset", "Canonical (Default)")
        self.custom_naming_presets = dict(getattr(cfg, "custom_naming_presets", {}) or {})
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
        self._saved_sidebar_visible = cfg.sidebar_visible

    def save_settings(self):
        store = getattr(self, 'settings_store', None)
        if store is None or store.filepath != SETTINGS_FILE:
            self.settings_store = SettingsStore(SETTINGS_FILE)
            store = self.settings_store

        # Capture geometry/state safely (only if widgets created)
        win_geom = None
        win_st = None
        splitter_st = None
        sidebar_vis = getattr(self, '_saved_sidebar_visible', True)
        col_widths = getattr(self, '_saved_col_widths', None)
        visible_cols = getattr(self, '_saved_visible_cols', None)

        try:
            from base64 import b64encode

            if self.isVisible():
                win_geom = b64encode(self.saveGeometry().data()).decode('ascii')
                win_st = b64encode(self.saveState().data()).decode('ascii')
            if hasattr(self, 'main_splitter'):
                splitter_st = b64encode(self.main_splitter.saveState().data()).decode('ascii')
            if hasattr(self, 'sidebar_widget'):
                sidebar_vis = not self.sidebar_widget.isHidden()
            if hasattr(self, 'file_table') and self.file_table.columnCount() > 0:
                col_widths = [self.file_table.columnWidth(c) for c in range(self.file_table.columnCount())]
            if hasattr(self, 'table_controller'):
                visible_cols = self.table_controller.get_visible_columns()
        except Exception as e:
            print(f"Warning: could not persist UI layout: {e}")

        store.update(
            theme=self.current_theme,
            last_dir=self.last_selected_dir,
            collision_strategy=getattr(self, 'collision_strategy', 'ask'),
            generate_nfo=getattr(self, 'generate_nfo', True),
            active_template_preset=getattr(self, 'active_template_preset', 'Canonical (Default)'),
            custom_naming_presets=getattr(self, 'custom_naming_presets', {}),
            win_geometry=win_geom,
            win_state=win_st,
            horizontal_splitter_state=splitter_st,
            sidebar_visible=sidebar_vis,
            column_widths=col_widths,
            visible_columns=visible_cols,
            auto_save=True,
        )

    def toggle_sidebar(self):
        if not hasattr(self, 'sidebar_widget'):
            return
        is_visible = not self.sidebar_widget.isHidden()
        new_state = not is_visible
        self.sidebar_widget.setVisible(new_state)
        if hasattr(self, 'sidebar_toggle_btn'):
            self.sidebar_toggle_btn.setChecked(new_state)
        if hasattr(self, 'toggle_sidebar_action'):
            self.toggle_sidebar_action.setChecked(new_state)

    def update_selection_counter(self):
        if not hasattr(self, 'selection_count_label') or not hasattr(self, 'file_table'):
            return
        total = self.file_table.rowCount()
        selected = len(self.file_table.selectionModel().selectedRows()) if self.file_table.selectionModel() else 0
        if selected > 0:
            self.selection_count_label.setText(f"{selected} of {total} selected")
        else:
            self.selection_count_label.setText(f"{total} files")

    def create_widgets(self):
        self.central_widget = QWidget()
        self.setCentralWidget(self.central_widget)
        # Command toolbar (top 3-zone layout)
        self.command_bar = CommandToolBar()
        self.command_bar.setObjectName("CommandBar")

        # Left zone: Brand chip, Add Files, Select dropdown, Remove
        left_box = QWidget()
        left_layout = QHBoxLayout(left_box)
        left_layout.setContentsMargins(0, 0, 0, 0)
        left_layout.setSpacing(6)

        # Sleek Brand Chip
        self.brand_badge = QFrame()
        self.brand_badge.setObjectName("BrandBadge")
        brand_layout = QHBoxLayout(self.brand_badge)
        brand_layout.setContentsMargins(4, 2, 8, 2)
        brand_layout.setSpacing(6)

        self.brand_logo_label = QLabel()
        self.brand_logo_label.setObjectName("BrandLogoLabel")
        logo_pm = get_app_logo_pixmap(22, 22)
        if logo_pm:
            self.brand_logo_label.setPixmap(logo_pm)
        brand_layout.addWidget(self.brand_logo_label)

        self.brand_title_label = QLabel("Clip Renamer")
        self.brand_title_label.setObjectName("BrandTitleLabel")
        self.brand_title_label.setStyleSheet("font-weight: 700; font-size: 11px; letter-spacing: 0.3px;")
        brand_layout.addWidget(self.brand_title_label)

        left_layout.addWidget(self.brand_badge)

        self.select_files_btn = DSButton("Add Files…", variant="primary", size="sm", icon_name="plus")
        self.select_files_btn.clicked.connect(self.select_files)
        left_layout.addWidget(self.select_files_btn)

        self.select_menu = DSMenu(self)
        self.select_all_action = self.select_menu.addAction("Select All", self.select_all_files)
        self.select_all_action.setShortcut(QKeySequence.StandardKey.SelectAll)
        self.select_none_action = self.select_menu.addAction("Select None", self.select_no_files)
        self.invert_action = self.select_menu.addAction("Invert Selection", self.invert_selection)

        self.select_btn = DSButton("Select", variant="default", size="sm", icon_name="select_all")
        self.select_btn.setMenu(self.select_menu)
        left_layout.addWidget(self.select_btn)

        # Backwards-compatibility aliases for tests and icon manager
        self.select_all_btn = self.select_all_action
        self.select_none_btn = self.select_none_action

        self.remove_files_btn = DSButton("Remove", variant="danger", size="sm", icon_name="trash")
        self.remove_files_btn.clicked.connect(self.remove_selected_files)
        left_layout.addWidget(self.remove_files_btn)

        self.command_bar._layout.addWidget(left_box)
        self.command_bar.add_spacer()

        # Center zone: Search pill with Ctrl+F shortcut
        self.search_edit = DSSearchInput(placeholder="Search clips… (Ctrl+F)")
        self.search_edit.setObjectName("PillSearch")
        self.search_edit.searchChanged.connect(self.filter_table)
        self.search_shortcut = QShortcut(QKeySequence("Ctrl+F"), self)
        self.search_shortcut.activated.connect(lambda: (self.search_edit.setFocus(), self.search_edit.selectAll()))
        self.command_bar._layout.addWidget(self.search_edit)

        self.command_bar.add_spacer()

        # Center-Right zone: Template Preset Selector
        template_box = QWidget()
        template_layout = QHBoxLayout(template_box)
        template_layout.setContentsMargins(0, 0, 0, 0)
        template_layout.setSpacing(6)

        template_lbl = QLabel("Template:")
        template_lbl.setStyleSheet("font-size: 11px; font-weight: 600; color: palette(text);")
        template_layout.addWidget(template_lbl)

        self.preset_combo = QComboBox()
        self.preset_combo.setObjectName("ToolbarPresetCombo")
        self.preset_combo.setMinimumWidth(160)
        self.preset_combo.setFixedHeight(28)
        self.preset_combo.setToolTip("Active naming template preset")
        self._refresh_preset_combo()
        self.preset_combo.currentTextChanged.connect(self._on_preset_changed)
        template_layout.addWidget(self.preset_combo)

        self.template_config_btn = DSButton("", variant="ghost", size="sm", icon_name="template")
        self.template_config_btn.setToolTip("Customize Naming Templates & Presets")
        self.template_config_btn.clicked.connect(self.show_template_dialog)
        template_layout.addWidget(self.template_config_btn)

        self.command_bar._layout.addWidget(template_box)
        self.command_bar.add_spacer()

        # Right zone: Selection count pill + Inspector toggle
        right_box = QWidget()
        right_layout = QHBoxLayout(right_box)
        right_layout.setContentsMargins(0, 0, 0, 0)
        right_layout.setSpacing(8)

        self.selection_count_label = QLabel("0 files")
        self.selection_count_label.setObjectName("SelectionCountPill")
        right_layout.addWidget(self.selection_count_label)

        self.sidebar_toggle_btn = DSButton("Inspector", variant="default", size="sm", icon_name="sidebar")
        self.sidebar_toggle_btn.setObjectName("InspectorToggleBtn")
        self.sidebar_toggle_btn.setCheckable(True)
        self.sidebar_toggle_btn.setChecked(True)
        self.sidebar_toggle_btn.setToolTip("Toggle Right Sidebar Inspector (Ctrl+B)")
        self.sidebar_toggle_btn.clicked.connect(self.toggle_sidebar)
        right_layout.addWidget(self.sidebar_toggle_btn)

        self.command_bar._layout.addWidget(right_box)

        # Bulk edit controls (bound to unified inspector controls)
        self.bulk_use_original_for_scene_checkbox = QCheckBox("From Filename for all")
        self.bulk_use_original_for_scene_checkbox.setVisible(False)

        # Main Table & Controller
        self.file_table = DSTableWidget()
        self.table_controller = ClipTableController(
            table=self.file_table,
            rename_engine=self.rename_engine,
            parent=self,
        )
        self.video_files = self.table_controller.video_files
        self.table_controller.selection_changed.connect(self.on_file_select_table)
        self.table_controller.item_play_requested.connect(self._play_clip_by_row)
        self.table_controller.item_inspect_requested.connect(self._inspect_clip_by_row)
        self.table_controller.item_open_folder_requested.connect(self._open_folder_by_row)
        self.table_controller.clips_removed.connect(self.probe_queue.cancel_filepaths)
        self.table_controller.clips_mutated.connect(lambda _: self._update_empty_state())
        self.table_controller.clips_mutated.connect(lambda _: self.update_selection_counter())

        if getattr(self, '_saved_visible_cols', None):
            self.table_controller.set_visible_columns(self._saved_visible_cols)
        self.table_controller.column_visibility_changed.connect(lambda _: self.save_settings())

        self.file_table.addFilesRequested.connect(self.select_files)

        # Empty Drop Zone Overlay
        self.empty_drop_zone = EmptyDropZoneOverlay(parent=self.file_table.viewport(), on_add_clicked=self.select_files)
        self.empty_drop_zone.filesDropped.connect(self.process_selected_files)
        self.file_table.viewport().installEventFilter(self)

        # Unified Inspector Controls (encapsulated in ClipInspectorPanel)
        self.inspector_panel = ClipInspectorPanel(
            heroine_names=self.heroine_names,
            heroine_data=self.heroine_data,
            tmdb_cache=self.tmdb_cache,
            parent=self,
        )
        self.sidebar_widget = self.inspector_panel
        self.movie_edit = self.inspector_panel.movie_edit
        self.year_edit = self.inspector_panel.year_edit
        self.source_edit = self.inspector_panel.source_edit
        self.heroines_edit = self.inspector_panel.heroines_edit
        self.scene_tag_edit = self.inspector_panel.scene_tag_edit
        self.use_original_filename_as_scene_btn = self.inspector_panel.use_original_filename_as_scene_btn
        self.bulk_use_original_for_scene_checkbox = self.inspector_panel.bulk_use_original_for_scene_checkbox
        self.resolution_label = self.inspector_panel.resolution_label
        self.media_format_label = self.inspector_panel.media_format_label
        self.duration_label = self.inspector_panel.duration_label
        self.preview_label = self.inspector_panel.preview_label
        self.copy_preview_btn = self.inspector_panel.copy_preview_btn
        self.action_btn = self.inspector_panel.action_btn
        self.update_btn = self.action_btn
        self.bulk_apply_btn = self.action_btn
        self.bulk_movie_edit = self.movie_edit
        self.bulk_year_edit = self.year_edit
        self.bulk_source_edit = self.source_edit
        self.bulk_heroines_edit = self.heroines_edit
        self.bulk_scene_edit = self.scene_tag_edit
        self.sidebar_tabs = self.inspector_panel.sidebar_tabs
        self.thumbnail_label = self.inspector_panel.thumbnail_label
        self.sidebar_close_btn = self.inspector_panel.sidebar_close_btn
        self.inspector_scroll = self.inspector_panel.inspector_scroll

        # Connect inspector panel internal action signals
        self.sidebar_close_btn.clicked.connect(self.toggle_sidebar)
        self.thumbnail_label.clicked.connect(self.play_selected_video)
        self.heroines_edit.person_chosen.connect(self._on_person_chosen)
        self.copy_preview_btn.clicked.connect(self.copy_preview_to_clipboard)
        self.inspector_panel.movieSearchRequested.connect(self._on_tmdb_movie_search)
        self.inspector_panel.movieTmdbLinkRequested.connect(self._on_tmdb_movie_link)
        self.inspector_panel.movie_popup.movie_chosen.connect(self._apply_matched_movie)

        # Global action buttons
        self.rename_btn = QPushButton(" Rename Selected Files")
        self.preview_all_btn = QPushButton(" Preview All")
        self.history_btn = QPushButton(" View History")
        self.rename_btn.setProperty("class", "primary-action")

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
            if hasattr(self, '_saved_sidebar_visible') and hasattr(self, 'sidebar_widget'):
                self.sidebar_widget.setVisible(self._saved_sidebar_visible)
                if hasattr(self, 'sidebar_toggle_btn'):
                    self.sidebar_toggle_btn.setChecked(self._saved_sidebar_visible)
                if hasattr(self, 'toggle_sidebar_action'):
                    self.toggle_sidebar_action.setChecked(self._saved_sidebar_visible)
            if getattr(self, '_saved_col_widths', None) and hasattr(self, 'file_table'):
                widths = self._saved_col_widths
                if isinstance(widths, list) and len(widths) == self.file_table.columnCount():
                    for i, w in enumerate(widths):
                        if isinstance(w, int) and w > 10:
                            self.file_table.setColumnWidth(i, w)
        except Exception as e:
            print(f"Warning: could not restore UI layout: {e}")

    def setup_layouts(self):
        main_layout = QVBoxLayout(self.central_widget)
        main_layout.setContentsMargins(8, 6, 8, 4)
        main_layout.setSpacing(6)

        # 1. Top command toolbar
        main_layout.addWidget(self.command_bar)

        # 2. Main Horizontal Splitter (Table on left, Sidebar on right)
        self.main_splitter = QSplitter(Qt.Orientation.Horizontal)
        self.main_splitter.addWidget(self.file_table)

        # 3. Right Sidebar Inspector Panel (encapsulated in ClipInspectorPanel)
        self.main_splitter.addWidget(self.sidebar_widget)
        self.main_splitter.setCollapsible(0, False)
        self.main_splitter.setCollapsible(1, True)
        self.main_splitter.setSizes([850, 380])
        main_layout.addWidget(self.main_splitter, 1)
        self._update_empty_state()

    def create_actions(self):
        self.quit_action = QAction("&Quit", self)
        self.quit_action.setShortcut(QKeySequence.StandardKey.Quit)
        self.quit_action.triggered.connect(self.close)

        self.select_files_action = QAction("Select &Files...")
        self.select_files_action.setShortcut("Ctrl+O")
        self.select_files_action.triggered.connect(self.select_files)

        self.preview_all_action = QAction("Preview &All New Names")
        self.preview_all_action.triggered.connect(self.preview_all)
        self.dry_run_action = QAction("Dry-Run Rename Plan", self)
        self.dry_run_action.triggered.connect(self.show_dry_run_dialog)
        self.undo_last_batch_action = QAction("Undo Last Rename Batch", self)
        self.undo_last_batch_action.setShortcut("Ctrl+Z")
        self.undo_last_batch_action.triggered.connect(self.undo_last_batch)

        self.history_action = QAction("&View Rename History")
        self.history_action.triggered.connect(self.show_history_window)

        self.res_action = QAction("Use Standard Resolutions (e.g., 2160p)", self)
        self.res_action.setCheckable(True)
        self.res_action.setChecked(True)

        self.media_format_action = QAction("Include Media Format (HDR/DoVi)", self)
        self.media_format_action.setCheckable(True)
        self.media_format_action.setChecked(True)

        self.nfo_generation_action = QAction("Generate .NFO Files on Rename", self)
        self.nfo_generation_action.setCheckable(True)
        self.nfo_generation_action.setChecked(self.generate_nfo)  # Use loaded setting
        self.nfo_generation_action.triggered.connect(self.toggle_nfo_generation)

        # --- Theme Actions ---
        self.light_theme_action = QAction("Light", self)
        self.light_theme_action.setCheckable(True)
        self.light_theme_action.triggered.connect(lambda: self.set_theme("light"))

        self.dark_theme_action = QAction("Dark", self)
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
        # Inspector / Sidebar
        self.toggle_sidebar_action = QAction("Toggle &Inspector", self)
        self.toggle_sidebar_action.setShortcut("Ctrl+B")
        self.toggle_sidebar_action.setCheckable(True)
        self.toggle_sidebar_action.setChecked(True)
        self.toggle_sidebar_action.triggered.connect(self.toggle_sidebar)

        # Log related
        self.open_log_action = QAction("Open Log File", self)
        self.open_log_action.triggered.connect(self.open_log_file)
        # About
        self.about_action = QAction("About Clip Renamer", self)
        self.about_action.triggered.connect(self.show_about_dialog)

    def create_menus(self):
        menubar = self.menuBar()
        file_menu = DSMenu("&File", self)
        menubar.addMenu(file_menu)
        file_menu.addAction(self.select_files_action)
        file_menu.addAction(self.history_action)
        file_menu.addAction(self.undo_last_batch_action)
        file_menu.addSeparator()
        file_menu.addAction(self.quit_action)

        view_menu = DSMenu("&View", self)
        menubar.addMenu(view_menu)
        view_menu.addAction(self.toggle_sidebar_action)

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
        manage_actresses_action = settings_menu.addAction("Manage Actresses")
        manage_actresses_action.triggered.connect(self.show_manage_actresses_dialog)
        templates_action = settings_menu.addAction("Custom Naming Templates…")
        templates_action.triggered.connect(self.show_template_dialog)
        tmdb_token_action = settings_menu.addAction("TMDB API Token\u2026")
        tmdb_token_action.triggered.connect(self.show_tmdb_token_dialog)

        tools_menu = DSMenu("&Tools", self)
        menubar.addMenu(tools_menu)
        tools_menu.addAction(self.preview_all_action)
        tools_menu.addAction(self.dry_run_action)
        tools_action_templates = tools_menu.addAction("Naming Templates…")
        tools_action_templates.triggered.connect(self.show_template_dialog)
        tools_menu.addSeparator()
        tools_menu.addAction(self.open_log_action)
        help_menu = DSMenu("&Help", self)
        menubar.addMenu(help_menu)
        help_menu.addAction(self.about_action)

    def show_about_dialog(self):
        ffmpeg_status = 'Available' if self.ffmpeg_available else 'Missing'
        ffprobe_status = 'Available' if self.ffprobe_available else 'Missing'
        log_path = os.path.abspath(LOG_FILE)
        try:
            qt_version = qVersion()
        except Exception:
            qt_version = 'Unknown'
        text = (
            f"<b>Clip Renamer</b><br>Version: {__version__}<br><br>"
            f"Qt Version: {qt_version}<br>"
            f"Threads (max): {self.thread_pool.maxThreadCount()}<br>"
            f"ffmpeg: {ffmpeg_status}<br>ffprobe: {ffprobe_status}<br>"
            f"Log File: {log_path}<br><br>"
            f"Settings File: {os.path.abspath(SETTINGS_FILE)}<br>"
            f"History File: {os.path.abspath(self.history_file)}"
        )
        QMessageBox.information(self, "About Clip Renamer", text)

    def create_status_bar(self):
        status_bar = self.statusBar()
        status_bar.setSizeGripEnabled(False)
        status_bar.showMessage("Ready. Drag and drop video files here or use 'Select Files'.")

        self.status_actions_widget = QWidget()
        actions_layout = QHBoxLayout(self.status_actions_widget)
        actions_layout.setContentsMargins(0, 0, 4, 0)
        actions_layout.setSpacing(6)
        actions_layout.addWidget(self.preview_all_btn)
        actions_layout.addWidget(self.history_btn)
        actions_layout.addWidget(self.rename_btn)
        status_bar.addPermanentWidget(self.status_actions_widget)

    def connect_signals(self):
        self.res_action.triggered.connect(self.refresh_resolutions_and_previews)
        self.res_action.triggered.connect(self._sync_controller_format_options)
        self.media_format_action.triggered.connect(self._on_format_options_changed)
        # NOTE: Button signals for select/add/remove were already connected when creating
        # the buttons via CommandToolBar.add_button(..., clicked=callback). Keeping
        # additional connections here caused each slot to execute twice per click,
        # which manifested most visibly as the file dialog reopening immediately.
        # Duplicate connections removed.
        self.inspector_panel.applyRequested.connect(self.apply_unified_edits)
        self.bulk_use_original_for_scene_checkbox.stateChanged.connect(self.on_bulk_use_original_scene_checkbox_changed)
        self.file_table.itemSelectionChanged.connect(self.on_file_select_table)
        self.file_table.cellChanged.connect(self.on_table_cell_changed)
        self.movie_edit.textChanged.connect(self.update_preview_from_form)
        self.year_edit.textChanged.connect(self.update_preview_from_form)
        self.source_edit.textChanged.connect(self.update_preview_from_form)
        self.heroines_edit.textChanged.connect(self.update_preview_from_form)
        self.scene_tag_edit.textChanged.connect(self.update_preview_from_form)
        self.use_original_filename_as_scene_btn.clicked.connect(self.set_scene_from_original_filename)
        self.rename_btn.clicked.connect(self.rename_files)
        self.preview_all_btn.clicked.connect(self.preview_all)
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
        self.table_controller.set_options(
            template_pattern=getattr(self, 'active_template_pattern', None),
            include_media_format=self.media_format_action.isChecked()
            if hasattr(self, 'media_format_action')
            else True,
            use_standard_res=self.res_action.isChecked() if hasattr(self, 'res_action') else True,
        )

    def _on_format_options_changed(self):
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
        tokens = active_tokens()
        self.preview_label.setStyleSheet("")
        self.thumbnail_label.setStyleSheet("")  # style via QSS object name
        if hasattr(self, 'inspector_panel'):
            self.inspector_panel.current_theme = theme_name
        # Add specific styling for progress dialog bar without polluting global QSS
        app.setStyleSheet(
            app.styleSheet()
            + f"\nQProgressBar#FileLoadProgressBar {{ padding: 2px; text-align: center; border: 1px solid {tokens.BORDER_DEFAULT}; border-radius: 4px; }} QProgressBar#FileLoadProgressBar::chunk {{ margin: 0px; border-radius: 3px; }}"
        )
        self.update_all_icons()
        # The syntax-highlighted preview embeds token colors — re-render it
        if getattr(self, '_raw_preview_text', ''):
            self.inspector_panel.set_raw_preview(self._raw_preview_text)

    def update_all_icons(self):
        """Re-tints legacy icon bearers: menu actions and plain QPushButtons.

        DSButton / DSSearchInput instances re-tint themselves through the
        design_system icon refresh registry when the theme changes.
        """
        tokens = active_tokens()
        self.select_files_action.setIcon(get_icon("folder"))
        self.preview_all_action.setIcon(get_icon("preview"))
        self.history_action.setIcon(get_icon("history"))
        if hasattr(self, 'select_all_btn'):
            self.select_all_btn.setIcon(get_icon("check_square"))
        if hasattr(self, 'select_none_btn'):
            self.select_none_btn.setIcon(get_icon("clear"))
        if hasattr(self, 'invert_action'):
            self.invert_action.setIcon(get_icon("invert"))
        self.preview_all_btn.setIcon(get_icon("preview"))
        self.history_btn.setIcon(get_icon("history"))
        self.rename_btn.setIcon(get_icon("rename", color_override=tokens.TEXT_ON_COMMIT))
        if hasattr(self, 'sidebar_close_btn'):
            self.sidebar_close_btn.setIcon(get_icon("close"))
        if hasattr(self, 'empty_drop_zone'):
            self.empty_drop_zone.refresh_icons()

    def copy_preview_to_clipboard(self) -> str:
        text = getattr(self, '_raw_preview_text', None)
        if not text:
            import re

            text = self.preview_label.text().strip()
            text = re.sub(r'<[^>]+>', '', text).strip()
        if text and text != "N/A" and "No preview" not in text:
            text = text.replace('\u200b', '').replace('&#8203;', '')
            QApplication.clipboard().setText(text)
            self._last_copied_preview = text
            self.statusBar().showMessage("Copied new filename to clipboard.", 2500)
            if hasattr(self, 'copy_preview_btn'):
                self.copy_preview_btn.setText("Copied!")
                self.copy_preview_btn.set_vector_icon("check")
                QTimer.singleShot(1500, self._reset_copy_btn)
            return text
        return ""

    def _reset_copy_btn(self):
        if hasattr(self, 'copy_preview_btn'):
            self.copy_preview_btn.setText("Copy")
            self.copy_preview_btn.set_vector_icon("copy")

    def play_selected_video(self):
        selected_rows = (
            self.file_table.selected_row_indices()
            if hasattr(self.file_table, 'selected_row_indices')
            else [idx.row() for idx in self.file_table.selectionModel().selectedRows()]
        )
        if selected_rows:
            self._play_clip_by_row(selected_rows[0])

    def invert_selection(self):
        if hasattr(self, 'table_controller'):
            self.table_controller.invert_selection()
        else:
            selection_model = self.file_table.selectionModel()
            if not selection_model:
                return
            total = self.file_table.rowCount()
            cols = self.file_table.columnCount()
            for row in range(total):
                is_sel = selection_model.isRowSelected(row, self.file_table.rootIndex())
                self.file_table.setRangeSelected(QTableWidgetSelectionRange(row, 0, row, cols - 1), not is_sel)
        self.update_selection_counter()

    def set_collision_strategy(self, strategy: str):
        if strategy not in COLLISION_STRATEGIES:
            return
        self.collision_strategy = strategy
        # Update checked states
        for strat, act in self.collision_actions.items():
            act.setChecked(strat == strategy)
        self.save_settings()

    def toggle_nfo_generation(self):
        """Toggle NFO file generation on/off."""
        self.generate_nfo = self.nfo_generation_action.isChecked()
        self.save_settings()
        status = "enabled" if self.generate_nfo else "disabled"
        self.statusBar().showMessage(f"NFO file generation {status}", 3000)

    @Slot()
    def undo_last_batch(self):
        if not self.rename_history:
            self.statusBar().showMessage("No rename history to undo.")
            return
        undo_result = self.rename_engine.undo_batch(-1, self.history_file)
        self.rename_history = self.load_history()
        if undo_result.success_count > 0:
            self.refresh_file_list()
        msg = f"Undid {undo_result.success_count} file(s)."
        if undo_result.issues:
            msg += f" Issues: {len(undo_result.issues)}"
        self.statusBar().showMessage(msg)
        if undo_result.issues:
            print("Undo issues:\n- " + "\n- ".join(undo_result.issues))

    def filter_table(self, text: str):
        if hasattr(self, 'table_controller'):
            self.table_controller.filter_by_text(text)
        else:
            text_lower = text.lower().strip()
            for row in range(self.file_table.rowCount()):
                match_any = False
                if not text_lower:
                    match_any = True
                else:
                    for col in [
                        self.COL_ORIGINAL,
                        self.COL_MOVIE,
                        self.COL_HEROINES,
                        self.COL_SCENE,
                        self.COL_NEW_NAME,
                    ]:
                        item = self.file_table.item(row, col)
                        if item and text_lower in item.text().lower():
                            match_any = True
                            break
                self.file_table.setRowHidden(row, not match_any)

    @Slot(int)
    def on_bulk_use_original_scene_checkbox_changed(self, state: int):
        if state == Qt.CheckState.Checked.value:
            self.bulk_scene_edit.setEnabled(False)
            self.bulk_scene_edit.setPlaceholderText("Using original filename for scene")
        else:
            self.bulk_scene_edit.setEnabled(True)
            self.bulk_scene_edit.setPlaceholderText("")
        self.update_preview_from_form()

    def eventFilter(self, watched, event):
        if hasattr(self, 'empty_drop_zone') and hasattr(self, 'file_table'):
            if watched == self.file_table.viewport() and event.type() == QEvent.Type.Resize:
                self.empty_drop_zone.setGeometry(self.file_table.viewport().rect())
        return super().eventFilter(watched, event)

    def _update_empty_state(self):
        if not hasattr(self, 'empty_drop_zone') or not hasattr(self, 'file_table'):
            return
        is_empty = self.file_table.rowCount() == 0
        self.empty_drop_zone.setVisible(is_empty)
        if is_empty:
            self.empty_drop_zone.setGeometry(self.file_table.viewport().rect())
            self.empty_drop_zone.raise_()

    def dragEnterEvent(self, event: QDragEnterEvent):
        if event.mimeData().hasUrls():
            urls = event.mimeData().urls()
            if any(url.toLocalFile().lower().endswith(tuple(VIDEO_EXTS)) for url in urls if url.isLocalFile()):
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
                    if os.path.isfile(path) and path.lower().endswith(tuple(VIDEO_EXTS)):
                        files_to_process.append(path)
                    elif os.path.isdir(path):
                        for root, _, filenames in os.walk(path):
                            for filename in filenames:
                                if filename.lower().endswith(tuple(VIDEO_EXTS)):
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

        current_paths_in_table = {vf.filepath for vf in self.video_files}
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
        for filepath in files_to_process:
            if os.path.splitext(filepath)[1].lower() in VIDEO_EXTS:
                video = VideoFile(filepath)
                # Placeholder media info
                video.media_info = {
                    'width': 0,
                    'height': 0,
                    'video_codec': 'Loading',
                    'duration': '…',
                    'media_format': '…',
                    'resolution': '…',
                }
                self.table_controller.add_video(video)
                new_videos_added_count += 1
                valid_fps_to_probe.append(video.filepath)

        if valid_fps_to_probe:
            self.probe_queue.enqueue_batch(
                valid_fps_to_probe,
                use_standard_res=self.res_action.isChecked(),
                include_media_format=self.media_format_action.isChecked(),
                probe_enabled=self.ffprobe_available,
                thumb_enabled=self.ffmpeg_available,
                cache_dir=self.thumbnail_cache_dir,
                tools=ToolAvailability(ffmpeg=self.ffmpeg_available, ffprobe=self.ffprobe_available),
            )

        self.statusBar().showMessage(
            f"Queued {new_videos_added_count} new files for analysis. Total: {len(self.video_files)}."
        )
        self.logger.info(f"Queued {new_videos_added_count} new files for analysis (total now {len(self.video_files)}).")
        self.update_selection_counter()
        if self.file_table.rowCount() > 0 and not self.file_table.selectedItems():
            self.file_table.selectRow(0)

    @Slot(dict)
    def _on_async_probe_complete(self, payload: Dict[str, Any]):
        """Handle completion of async media probe."""
        if payload.get('errors'):
            self._batch_background_errors.extend(payload['errors'])
        if payload.get('warnings'):
            self._batch_background_warnings.extend(payload['warnings'])
        ffmpeg_missing = payload.get('ffmpeg_missing', False)
        ffprobe_missing = payload.get('ffprobe_missing', False)

        self.table_controller.update_probe_result(
            payload,
            use_standard_res=self.res_action.isChecked(),
        )

        # Refresh inspector if the completed file is in active selection
        selected = self.table_controller.get_selected_videos()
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
            # Disable operations that rely on probing
            self.select_files_btn.setEnabled(False)
            self.select_files_action.setEnabled(False)
            self.setAcceptDrops(False)
        if msgs:
            QMessageBox.critical(self, "Missing Tools", "\n".join(msgs))
            self.logger.warning("; ".join(msgs))

    def select_all_files(self):
        if hasattr(self, 'table_controller'):
            self.table_controller.select_all()
        else:
            self.file_table.selectAll()

    def select_no_files(self):
        if hasattr(self, 'table_controller'):
            self.table_controller.select_none()
        else:
            self.file_table.clearSelection()

    def remove_selected_files(self):
        if hasattr(self, 'table_controller'):
            if not self.table_controller.get_selected_row_indices():
                QMessageBox.information(self, "Info", "No files selected for removal.")
                return
            removed = self.table_controller.remove_selected_clips()
            self.update_selection_counter()
            self._update_empty_state()
            self.statusBar().showMessage(
                f"Removed {len(removed)} files. {self.table_controller.row_count()} files remaining."
            )
        else:
            selected_rows = sorted(
                list(set(index.row() for index in self.file_table.selectionModel().selectedRows())), reverse=True
            )
            if not selected_rows:
                QMessageBox.information(self, "Info", "No files selected for removal.")
                return
            for row in selected_rows:
                del self.video_files[row]
                self.file_table.removeRow(row)
            self.update_selection_counter()
            self._update_empty_state()
            self.statusBar().showMessage(
                f"Removed {len(selected_rows)} files. {self.file_table.rowCount()} files remaining."
            )

    def _add_video_to_table(self, video: VideoFile):
        if hasattr(self, 'table_controller'):
            self.table_controller.add_video(video)
        self._update_empty_state()

    def load_heroine_codes(self, filename='heroine_codes.json') -> Dict[str, Dict[str, Any]]:
        if hasattr(self, "actress_repo") and self.actress_repo and self.actress_repo.count() > 0:
            return self.actress_repo.as_codebook_dict()
        try:
            with open(filename, 'r', encoding='utf-8') as f:
                data = json.load(f)
            return {k: v for k, v in data.items() if isinstance(v, dict) and 'code' in v}
        except (FileNotFoundError, json.JSONDecodeError):
            return {}

    def load_history(self) -> List[Dict[str, Any]]:
        if hasattr(self, "history_repo") and self.history_repo and self.history_repo.count() > 0:
            batches = self.history_repo.as_legacy_history()
            if batches:
                return batches
        if os.path.exists(self.history_file):
            try:
                with open(self.history_file, 'r', encoding='utf-8') as f:
                    return json.load(f)
            except Exception:
                pass
        return []

    def save_history(self):
        try:
            with open(self.history_file, 'w', encoding='utf-8') as f:
                json.dump(self.rename_history, f, indent=2)
        except Exception as e:
            QMessageBox.warning(self, "Warning", f"Could not save history: {e}")

    def show_manage_actresses_dialog(self):
        dialog = ManageActressesDialog(
            self.heroine_data,
            self,
            tmdb_cache=getattr(self, "tmdb_cache", None),
            actress_repo=getattr(self, "actress_repo", None),
        )
        if dialog.exec() == QDialog.DialogCode.Accepted:
            # The dialog owns persistence.  Assign only after its atomic write
            # succeeded, so Cancel (and a failed Save) cannot touch the parent.
            self.heroine_data = copy.deepcopy(dialog.heroine_data)
            self.rename_engine.heroine_data = self.heroine_data
            self.heroine_names = sorted(list(self.heroine_data.keys()))
            for row in range(self.file_table.rowCount()):
                heroine_cell = self.file_table.cellWidget(row, self.COL_HEROINES)
                if isinstance(heroine_cell, CommaSeparatedCompleterLineEdit):
                    heroine_cell.autocomplete_list = self.heroine_names
                    heroine_cell.heroine_data = self.heroine_data
            for _w in (getattr(self, "heroines_edit", None), getattr(self, "bulk_heroines_edit", None)):
                if _w is not None:
                    _w.heroine_data = self.heroine_data
                    _w.heroine_names = self.heroine_names
            # A selected TMDB person is deliberately not enriched until Save:
            # cancelling management must not mutate the offline cache either.
            for name, data in self.heroine_data.items():
                tid = data.get("tmdb_id")
                if tid:
                    self._enrich_tmdb_cache(name, int(tid), "")

            # Sync to actress_repo
            if hasattr(self, "actress_repo") and self.actress_repo:
                existing_models = {m.canonical_name: m for m in self.actress_repo.get_all()}
                for old_name in set(existing_models.keys()) - set(self.heroine_data.keys()):
                    self.actress_repo.delete(old_name)
                for name, d in self.heroine_data.items():
                    model = ActressModel(
                        canonical_name=name,
                        code=d.get("code", ""),
                        tmdb_id=d.get("tmdb_id"),
                        aliases=d.get("aliases", []),
                        profile_path=d.get("profile_path"),
                        local_photo=d.get("local_photo"),
                        known_for=d.get("known_for"),
                        is_favorite=bool(d.get("is_favorite", False)),
                        tags=d.get("tags", []),
                    )
                    self.actress_repo.upsert(model)

    def show_tmdb_token_dialog(self):
        from tmdb_token_dialog import TmdbTokenDialog

        TmdbTokenDialog(self).exec()

    @Slot(dict)
    def _on_person_chosen(self, person: Dict[str, Any]):
        """Upsert heroine_codes.json when a TMDB/cached actress is picked."""
        name = (person.get("name") or "").strip()
        tid = person.get("tmdb_id")
        if not name or not tid:
            return  # legacy codebook pick or free text — nothing to store
        tid = int(tid)
        code = "TMDB%d" % tid
        entry = self.heroine_data.get(name)
        new_aliases = [a for a in (person.get("aliases") or []) if a and a != name]
        if entry is None:
            self.heroine_data[name] = {
                "aliases": new_aliases,
                "code": code,
                "tmdb_id": tid,
                "profile_path": person.get("profile_path"),
            }
        else:
            # Lazy upgrade: a legacy HN actress identified via TMDB flips to TMDB<id>.
            entry["code"] = code
            entry["tmdb_id"] = tid
            if person.get("profile_path"):
                entry["profile_path"] = person.get("profile_path")
            for a in new_aliases:
                if a not in entry.setdefault("aliases", []):
                    entry["aliases"].append(a)
        try:
            with open("heroine_codes.json", "w", encoding="utf-8") as f:
                json.dump(self.heroine_data, f, indent=2, ensure_ascii=False)
        except IOError as e:
            print(f"Warning: could not save heroine_codes.json: {e}")

        if hasattr(self, "actress_repo") and self.actress_repo:
            model = ActressModel(
                canonical_name=name,
                code=code,
                tmdb_id=tid,
                aliases=new_aliases,
                profile_path=person.get("profile_path"),
            )
            self.actress_repo.upsert(model)

        self.heroine_names = sorted(self.heroine_data.keys())
        for _w in (getattr(self, "heroines_edit", None), getattr(self, "bulk_heroines_edit", None)):
            if _w is not None:
                _w.heroine_data = self.heroine_data
                _w.heroine_names = self.heroine_names
        # Fetch the full record + photo into the local cache (background).
        if person.get("source") != "cache":
            self._enrich_tmdb_cache(name, tid, person.get("known_for") or "")

    def _enrich_tmdb_cache(self, name: str, tid: int, known_for: str):
        client = getattr(self, "tmdb_client", None)
        if not client or not client.has_token():
            return
        import threading

        def work():
            try:
                client.enrich_person(int(tid), known_for=known_for, strict=False)
            except Exception as e:
                print(f"TMDB cache enrich failed for {name}: {e}")

        threading.Thread(target=work, daemon=True).start()

    @Slot(str)
    def _on_tmdb_movie_search(self, query: str):
        """Searches TMDB for a movie or TV title, showing candidates or auto-applying."""
        query = query.strip()
        if not query:
            return

        # 1. Check local cache first
        cached = self.tmdb_cache.find_movie_by_title(query)
        if cached and cached.get("cast"):
            self._apply_matched_movie(cached)
            self.statusBar().showMessage(f"Loaded '{cached['title']}' from local cache.", 3000)
            return

        # 2. Check token / proxy
        if not self.tmdb_client.has_token():
            cached_hits = self.tmdb_cache.search_cached_movies(query)
            if cached_hits:
                self.inspector_panel.show_movie_candidates(cached_hits)
            else:
                self.statusBar().showMessage(
                    "TMDB token not configured — add it in Settings → TMDB API Token.",
                    4000,
                )
            return

        self.statusBar().showMessage(f"Searching TMDB for '{query}'…", 2000)

        class _MovieSearchSignals(QObject):
            done = Signal(list)
            failed = Signal(str)

        signals = _MovieSearchSignals(self)

        def on_done(results):
            if not results:
                self.statusBar().showMessage(f"No TMDB matches found for '{query}'.", 3500)
            elif len(results) == 1:
                self._apply_matched_movie(results[0])
            else:
                self.inspector_panel.show_movie_candidates(results)

        def on_failed(err):
            self.statusBar().showMessage(f"TMDB search failed: {err}", 4000)

        signals.done.connect(on_done)
        signals.failed.connect(on_failed)

        class _SearchJob(QRunnable):
            def run(self_job):
                try:
                    res = self.tmdb_client.search_media(query)
                    signals.done.emit(res)
                except Exception as exc:
                    signals.failed.emit(str(exc))

        QThreadPool.globalInstance().start(_SearchJob())

    @Slot(dict)
    def _apply_matched_movie(self, movie_data: Dict[str, Any]):
        title = movie_data.get("title", "")
        year = str(movie_data.get("year", ""))
        tmdb_id = movie_data.get("id")
        media_type = movie_data.get("media_type", "movie")
        url = movie_data.get("url") or (f"https://www.themoviedb.org/{media_type}/{tmdb_id}" if tmdb_id else "")

        # Update inspector fields
        self.movie_edit.blockSignals(True)
        self.year_edit.blockSignals(True)
        if title:
            self.movie_edit.setText(title)
        if year:
            self.year_edit.setText(year)
        self.movie_edit.blockSignals(False)
        self.year_edit.blockSignals(False)
        self.inspector_panel.set_movie_link(url)

        # Bulk or single table update
        selected_videos = self.table_controller.get_selected_videos()
        if selected_videos:
            self.file_table.blockSignals(True)
            for v in selected_videos:
                if title:
                    v.movie_name = title
                if year:
                    v.year = year
                self.table_controller.update_preview_for_video(v)
            self.table_controller._sync_table_rows()
            self.file_table.blockSignals(False)
            self.table_controller.clips_mutated.emit(self.table_controller.video_files)

        self.update_preview_from_form()

        # Fetch credits if not already present
        cast = movie_data.get("cast")
        if cast:
            self.inspector_panel.set_movie_cast(cast)
        elif tmdb_id and self.tmdb_client.has_token():

            class _CreditSignals(QObject):
                done = Signal(list)

            c_signals = _CreditSignals(self)

            def on_credits_done(credits_list):
                movie_data["cast"] = credits_list
                self.tmdb_cache.save_movie(movie_data)
                self.inspector_panel.set_movie_cast(credits_list)

            c_signals.done.connect(on_credits_done)

            class _CreditsJob(QRunnable):
                def run(self_job):
                    try:
                        c_list = self.tmdb_client.get_media_credits(tmdb_id, media_type=media_type)
                        c_signals.done.emit(c_list)
                    except Exception:
                        c_signals.done.emit([])

            QThreadPool.globalInstance().start(_CreditsJob())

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
        self.save_settings()
        self._sync_controller_format_options()
        self.preview_all()
        self.statusBar().showMessage(f"Template preset switched to '{preset_name}'.", 3000)

    @Slot()
    def show_template_dialog(self):
        dlg = TemplateBuilderDialog(
            current_preset=self.active_template_preset,
            current_pattern=self.active_template_pattern,
            custom_presets=self.custom_naming_presets,
            parent=self,
        )
        if dlg.exec():
            self.custom_naming_presets = dlg.get_custom_presets()
            self.all_naming_presets = {**FACTORY_PRESETS, **self.custom_naming_presets}
            self.active_template_preset = dlg.get_preset_name()
            self.active_template_pattern = dlg.get_pattern()
            self._refresh_preset_combo()
            self.save_settings()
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
                f"Video Files ({' '.join(['*' + ext for ext in VIDEO_EXTS])});;All Files (*.*)",
            )
            if filepaths:
                self.process_selected_files(filepaths)
        finally:
            self._file_dialog_open = False
            if hasattr(self, 'select_files_btn'):
                self.select_files_btn.setEnabled(True)
            if hasattr(self, 'select_files_action'):
                self.select_files_action.setEnabled(True)

    def generate_thumbnail_for_video(self, video: VideoFile) -> Optional[str]:
        return generate_thumbnail(video.filepath, self.thumbnail_cache_dir)

    def get_media_info(self, filepath: str) -> Dict[str, Any]:
        return get_media_info(filepath)

    def determine_media_format(
        self, color_space: str, color_transfer: str, color_primaries: str, side_data_list: List[Dict], filepath: str
    ) -> str:
        return _determine_media_format(color_space, color_transfer, color_primaries, side_data_list, filepath)

    def get_standard_resolution(self, width: int, height: int) -> str:
        return get_standard_resolution(width, height)

    @Slot()
    def on_file_select_table(self):
        self.update_selection_counter()
        selected_rows = self.file_table.selectionModel().selectedRows() if self.file_table.selectionModel() else []
        selected_count = len(selected_rows)

        # Context-sensitive tab switching based on selection count for compatibility
        if hasattr(self, 'sidebar_tabs'):
            if selected_count > 1:
                self.sidebar_tabs.setCurrentIndex(1)  # Bulk Edit
            elif selected_count == 1:
                self.sidebar_tabs.setCurrentIndex(0)  # Single Edit

        if selected_count == 0:
            for editor in [self.movie_edit, self.year_edit, self.source_edit, self.heroines_edit, self.scene_tag_edit]:
                editor.clear()
                editor.setEnabled(False)
            self.resolution_label.setText("N/A")
            self.media_format_label.setText("N/A")
            self.duration_label.setText("N/A")
            self._raw_preview_text = ""
            self.preview_label.clear()
            self.action_btn.setEnabled(False)
            self.action_btn.setText("Update Details")
            self.action_btn.set_variant("commit")
            self.use_original_filename_as_scene_btn.setEnabled(False)
            self.use_original_filename_as_scene_btn.setVisible(True)
            self.bulk_use_original_for_scene_checkbox.setVisible(False)
            self.thumbnail_label.set_empty_message("Select a video to preview")
            if hasattr(self, "inspector_panel"):
                self.inspector_panel.clear_movie_cast()
                self.inspector_panel.set_preview_scope_hint(False)
            return

        for editor in [
            self.movie_edit,
            self.year_edit,
            self.source_edit,
            self.heroines_edit,
            self.scene_tag_edit,
            self.action_btn,
        ]:
            editor.setEnabled(True)

        if selected_count == 1:
            # Single clip mode
            self.use_original_filename_as_scene_btn.setVisible(True)
            self.use_original_filename_as_scene_btn.setEnabled(True)
            self.bulk_use_original_for_scene_checkbox.setVisible(False)
            self.action_btn.setText("Update Selected Clip")
            self.action_btn.set_variant("commit")
            self.action_btn.set_vector_icon("check")
            if hasattr(self, "inspector_panel"):
                self.inspector_panel.set_preview_scope_hint(False)

            selected_row = selected_rows[0].row()
            video = self._get_video_for_row(selected_row)
            if video:
                self.movie_edit.blockSignals(True)
                self.year_edit.blockSignals(True)
                self.source_edit.blockSignals(True)
                self.heroines_edit.blockSignals(True)
                self.scene_tag_edit.blockSignals(True)

                self.movie_edit.setPlaceholderText("Movie or series title…")
                self.year_edit.setPlaceholderText("YYYY")
                self.source_edit.setPlaceholderText("e.g. WEB-DL")
                self.heroines_edit.setPlaceholderText("Type a name — TMDB search with photos...")
                self.scene_tag_edit.setPlaceholderText("e.g. Song, Climax…")

                self.movie_edit.setText(video.movie_name)
                self.year_edit.setText(video.year)
                self.source_edit.setText(video.source)
                self.heroines_edit.setText(", ".join(video.heroines))
                self.scene_tag_edit.setText(video.scene_tag)
                self.resolution_label.setText(video.media_info.get('resolution', 'Unknown'))
                self.media_format_label.setText(video.media_info.get('media_format', 'UNK'))
                self.duration_label.setText(str(video.media_info.get('duration', 'Unknown')))

                if video.thumbnail_path and os.path.exists(video.thumbnail_path):
                    self.thumbnail_label.set_pixmap(QPixmap(video.thumbnail_path))
                else:
                    self.thumbnail_label.set_empty_message("No preview available")

                self.movie_edit.blockSignals(False)
                self.year_edit.blockSignals(False)
                self.source_edit.blockSignals(False)
                self.heroines_edit.blockSignals(False)
                self.scene_tag_edit.blockSignals(False)

                if hasattr(self, "inspector_panel") and hasattr(self, "tmdb_cache"):
                    if video.movie_name:
                        cached = self.tmdb_cache.find_movie_by_title(video.movie_name)
                        if cached:
                            self.inspector_panel.set_movie_cast(cached.get("cast", []))
                            tmdb_id = cached.get("id")
                            media_type = cached.get("media_type", "movie")
                            url = cached.get("url") or (
                                f"https://www.themoviedb.org/{media_type}/{tmdb_id}" if tmdb_id else ""
                            )
                            self.inspector_panel.set_movie_link(url)
                        else:
                            self.inspector_panel.clear_movie_cast()
                    else:
                        self.inspector_panel.clear_movie_cast()

                self.update_preview_from_form()
        else:
            # Multi-clip bulk mode (2+ clips)
            self.use_original_filename_as_scene_btn.setVisible(False)
            self.bulk_use_original_for_scene_checkbox.setVisible(True)
            self.action_btn.setText(f"Apply to All {selected_count} Selected Clips")
            self.action_btn.set_variant("primary")
            self.action_btn.set_vector_icon("pencil")
            if hasattr(self, "inspector_panel"):
                self.inspector_panel.set_preview_scope_hint(True)

            selected_videos = [self._get_video_for_row(r.row()) for r in selected_rows]
            selected_videos = [v for v in selected_videos if v]

            # Smart detection: check if values are shared or mixed
            movies = set(v.movie_name for v in selected_videos if v.movie_name)
            years = set(v.year for v in selected_videos if v.year)
            sources = set(v.source for v in selected_videos if v.source)
            heroines_sets = set(", ".join(v.heroines) for v in selected_videos if v.heroines)
            scenes = set(v.scene_tag for v in selected_videos if v.scene_tag)

            self.movie_edit.blockSignals(True)
            self.year_edit.blockSignals(True)
            self.source_edit.blockSignals(True)
            self.heroines_edit.blockSignals(True)
            self.scene_tag_edit.blockSignals(True)

            if len(movies) == 1 and len(selected_videos) == len([v for v in selected_videos if v.movie_name]):
                movie_name = list(movies)[0]
                self.movie_edit.setText(movie_name)
                self.movie_edit.setPlaceholderText("Movie or series title…")
                if hasattr(self, "inspector_panel") and hasattr(self, "tmdb_cache"):
                    cached = self.tmdb_cache.find_movie_by_title(movie_name)
                    if cached:
                        self.inspector_panel.set_movie_cast(cached.get("cast", []))
                        tmdb_id = cached.get("id")
                        media_type = cached.get("media_type", "movie")
                        url = cached.get("url") or (
                            f"https://www.themoviedb.org/{media_type}/{tmdb_id}" if tmdb_id else ""
                        )
                        self.inspector_panel.set_movie_link(url)
                    else:
                        self.inspector_panel.clear_movie_cast()
            else:
                self.movie_edit.clear()
                self.movie_edit.setPlaceholderText("(Mixed — leave blank to keep)")
                if hasattr(self, "inspector_panel"):
                    self.inspector_panel.clear_movie_cast()

            if len(years) == 1 and len(selected_videos) == len([v for v in selected_videos if v.year]):
                self.year_edit.setText(list(years)[0])
                self.year_edit.setPlaceholderText("YYYY")
            else:
                self.year_edit.clear()
                self.year_edit.setPlaceholderText("Mixed")

            if len(sources) == 1 and len(selected_videos) == len([v for v in selected_videos if v.source]):
                self.source_edit.setText(list(sources)[0])
                self.source_edit.setPlaceholderText("e.g. WEB-DL")
            else:
                self.source_edit.clear()
                self.source_edit.setPlaceholderText("Mixed")

            if len(heroines_sets) == 1 and len(selected_videos) == len([v for v in selected_videos if v.heroines]):
                self.heroines_edit.setText(list(heroines_sets)[0])
                self.heroines_edit.setPlaceholderText("Type a name…")
            else:
                self.heroines_edit.clear()
                self.heroines_edit.setPlaceholderText("(Mixed — leave blank to keep)")

            if len(scenes) == 1 and len(selected_videos) == len([v for v in selected_videos if v.scene_tag]):
                self.scene_tag_edit.setText(list(scenes)[0])
            else:
                self.scene_tag_edit.clear()
            self.scene_tag_edit.setPlaceholderText("(Leave blank to keep existing)")

            first_v = selected_videos[0] if selected_videos else None
            if first_v:
                self.resolution_label.setText(first_v.media_info.get('resolution', 'Unknown'))
                self.media_format_label.setText(first_v.media_info.get('media_format', 'UNK'))
                self.duration_label.setText(str(first_v.media_info.get('duration', 'Unknown')))
                if first_v.thumbnail_path and os.path.exists(first_v.thumbnail_path):
                    self.thumbnail_label.set_pixmap(QPixmap(first_v.thumbnail_path))
                else:
                    self.thumbnail_label.set_empty_message("No preview available")
            else:
                self.resolution_label.setText("N/A")
                self.media_format_label.setText("N/A")
                self.duration_label.setText("N/A")

            self.movie_edit.blockSignals(False)
            self.year_edit.blockSignals(False)
            self.source_edit.blockSignals(False)
            self.heroines_edit.blockSignals(False)
            self.scene_tag_edit.blockSignals(False)

            self.update_preview_from_form()

    @Slot(int, int)
    def on_table_cell_changed(self, row, column):
        video = self._get_video_for_row(row)
        if not video:
            return

        item = self.file_table.item(row, column)
        if not item:
            return
        new_value = item.text()

        changed = False
        if column == self.COL_MOVIE and video.movie_name != new_value:
            video.movie_name = new_value
            changed = True
        elif column == self.COL_YEAR and video.year != new_value:
            if re.match(r'^(19[5-9]\d|20\d{2})?$', new_value) or not new_value:
                video.year = new_value
                changed = True
            else:
                QMessageBox.warning(self, "Invalid Year", "Year must be 1950-2099 or empty.")
                self.file_table.blockSignals(True)
                item.setText(video.year)
                self.file_table.blockSignals(False)
        elif column == self.COL_SOURCE and video.source != new_value:
            video.source = new_value
            changed = True
        elif column == self.COL_HEROINES:
            new_heroines = [h.strip() for h in new_value.split(',') if h.strip()]
            if video.heroines != new_heroines:
                video.heroines = new_heroines
                changed = True
        elif column == self.COL_SCENE and video.scene_tag != new_value:
            video.scene_tag = new_value
            changed = True

        if changed:
            self.update_preview_for_item(row, video)
            if self.file_table.currentRow() == row:
                self.on_file_select_table()

    @Slot()
    def update_preview_from_form(self):
        selected_row_indices = self.file_table.selectionModel().selectedRows()
        if not selected_row_indices:
            self._raw_preview_text = ""
            self.preview_label.clear()
            return

        selected_row = selected_row_indices[0].row()
        video = self._get_video_for_row(selected_row)
        if not video:
            self._raw_preview_text = ""
            self.preview_label.clear()
            return

        movie = self.movie_edit.text().strip()
        year = self.year_edit.text().strip()
        source = self.source_edit.text().strip()
        scene = self.scene_tag_edit.text().strip()
        heroine_list = [h.strip() for h in self.heroines_edit.text().split(',') if h.strip()]

        if len(selected_row_indices) > 1:
            # Bulk mode: blank fields keep each clip's own value, so preview the
            # first selected clip with the pending overrides applied — never the
            # engine fallbacks for blank form fields.
            movie = movie or video.movie_name
            year = year or video.year
            source = source or video.source
            if self.bulk_use_original_for_scene_checkbox.isChecked():
                scene = video.original_basename_no_ext
            else:
                scene = scene or video.scene_tag
            heroine_list = heroine_list or list(video.heroines)

        heroine_codes = self.match_heroines(heroine_list)

        new_filename = self.format_filename(
            movie,
            year,
            video.media_info.get('resolution', ''),
            source,
            heroine_codes,
            scene,
            video.ext,
            video.media_info.get('media_format', ''),
        )
        self._raw_preview_text = new_filename
        self.preview_label.setText(self._highlight_filename_syntax(new_filename))

    def _highlight_filename_syntax(self, filename: str) -> str:
        return highlight_filename_syntax(filename)

    @Slot()
    def apply_unified_edits(self):
        selected_rows = self.file_table.selectionModel().selectedRows() if self.file_table.selectionModel() else []
        if not selected_rows:
            return
        if len(selected_rows) == 1:
            self.update_selected_from_form()
        else:
            self.apply_bulk_edit()

    @Slot()
    def update_selected_from_form(self):
        selected_row_indices = self.file_table.selectionModel().selectedRows()
        if not selected_row_indices:
            QMessageBox.information(self, "Info", "No file selected to update.")
            return

        selected_row = selected_row_indices[0].row()
        video = self._get_video_for_row(selected_row)
        if not video:
            return

        video.movie_name = self.movie_edit.text()
        video.year = self.year_edit.text()
        video.source = self.source_edit.text()
        video.heroines = [h.strip() for h in self.heroines_edit.text().split(',') if h.strip()]
        video.scene_tag = self.scene_tag_edit.text()

        heroine_codes = self.match_heroines(video.heroines)
        video.new_filename = self.format_filename(
            video.movie_name,
            video.year,
            video.media_info.get('resolution', ''),
            video.source,
            heroine_codes,
            video.scene_tag,
            video.ext,
            video.media_info.get('media_format', ''),
        )

        self.file_table.blockSignals(True)
        self.file_table.item(selected_row, self.COL_MOVIE).setText(video.movie_name)
        self.file_table.item(selected_row, self.COL_YEAR).setText(video.year)
        self.file_table.item(selected_row, self.COL_SOURCE).setText(video.source)
        self.file_table.item(selected_row, self.COL_HEROINES).setText(", ".join(video.heroines))
        self.file_table.item(selected_row, self.COL_SCENE).setText(video.scene_tag)
        self.file_table.item(selected_row, self.COL_NEW_NAME).setText(video.new_filename)
        self.file_table.blockSignals(False)

        self.statusBar().showMessage(f"Details updated for '{video.filename}'. Preview generated.")

    @Slot()
    def set_scene_from_original_filename(self):
        selected_row_indices = self.file_table.selectionModel().selectedRows()
        if not selected_row_indices:
            QMessageBox.information(self, "Info", "Please select a file first.")
            return

        selected_row = selected_row_indices[0].row()
        video = self._get_video_for_row(selected_row)
        if not video:
            return

        self.scene_tag_edit.setText(video.original_basename_no_ext)

    def match_heroines(self, input_names: List[str]) -> List[str]:
        return self.rename_engine.match_heroines(input_names)

    def format_filename(
        self,
        movie: str,
        year: Any,
        resolution: str,
        source: str,
        heroine_codes: List[str],
        scene_tag: str,
        ext: str,
        media_format: str = "",
    ) -> str:
        include_media_format = (
            getattr(self, "media_format_action", None) is None or self.media_format_action.isChecked()
        )
        pattern = getattr(self, "active_template_pattern", None)
        return self.rename_engine.format_filename(
            movie=movie,
            year=year,
            resolution=resolution,
            source=source,
            heroine_codes=heroine_codes,
            scene_tag=scene_tag,
            ext=ext,
            media_format=media_format,
            include_media_format=include_media_format,
            template_pattern=pattern,
        )

    @Slot()
    def rename_files(self):
        selected_indices = self.file_table.selectionModel().selectedRows()
        selected_rows = [index.row() for index in selected_indices]

        if not selected_rows:
            QMessageBox.information(self, "Info", "No files selected for renaming.")
            return

        selected_videos = []
        for row_idx in selected_rows:
            if 0 <= row_idx < len(self.video_files):
                video = self.video_files[row_idx]
                video._table_row = row_idx
                video.movie_name = self.file_table.item(row_idx, self.COL_MOVIE).text()
                video.year = self.file_table.item(row_idx, self.COL_YEAR).text()
                video.source = self.file_table.item(row_idx, self.COL_SOURCE).text()
                video.heroines = [
                    h.strip() for h in self.file_table.item(row_idx, self.COL_HEROINES).text().split(',') if h.strip()
                ]
                video.scene_tag = self.file_table.item(row_idx, self.COL_SCENE).text()
                selected_videos.append(video)

        include_media_format = (
            getattr(self, "media_format_action", None) is None or self.media_format_action.isChecked()
        )
        options = RenameOptions(
            collision_strategy=getattr(self, 'collision_strategy', 'ask'),
            generate_nfo=self.generate_nfo,
            include_media_format=include_media_format,
            history_file=self.history_file,
            max_path_len=MAX_PATH_LEN,
            template_pattern=getattr(self, 'active_template_pattern', None),
        )

        plan = self.rename_engine.plan_batch(selected_videos, options)
        items_to_rename = [item for item in plan.items if item.status != "unchanged"]

        if not items_to_rename:
            QMessageBox.information(self, "Info", "No files checked or no changes needed.")
            return

        if not getattr(self, '_skip_rename_confirmation_once', False):
            reply = QMessageBox.question(
                self,
                "Confirm Rename",
                f"Are you sure you want to rename {len(items_to_rename)} files?",
                QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
            )
            if reply == QMessageBox.StandardButton.No:
                return
        else:
            self._skip_rename_confirmation_once = False

        def on_collision_prompt(src_path: str, dst_path: str) -> str:
            overwrite_reply = QMessageBox.warning(
                self,
                "File Exists",
                f"File '{os.path.basename(dst_path)}' already exists.\nOverwrite?",
                QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No | QMessageBox.StandardButton.Cancel,
                QMessageBox.StandardButton.No,
            )
            if overwrite_reply == QMessageBox.StandardButton.Yes:
                return 'overwrite'
            elif overwrite_reply == QMessageBox.StandardButton.Cancel:
                return 'cancel'
            return 'skip'

        self.file_table.blockSignals(True)
        batch_result = self.rename_engine.execute_batch(
            plan=plan,
            options=options,
            on_collision=on_collision_prompt if options.collision_strategy == 'ask' else None,
        )

        for op in batch_result.operations:
            row = op.get('row')
            if row is not None and 0 <= row < self.file_table.rowCount():
                if op.get('status') == 'renamed':
                    new_name = op.get('new_name')
                    dst = op.get('dst')
                    self.file_table.item(row, self.COL_ORIGINAL).setText(new_name)
                    self.file_table.item(row, self.COL_ORIGINAL).setData(Qt.ItemDataRole.UserRole, dst)
                    self.file_table.item(row, self.COL_NEW_NAME).setText("")
                elif op.get('status') == 'error':
                    QMessageBox.critical(
                        self, "Rename Error", f"Failed to rename {op.get('original_name')}:\n{op.get('error')}"
                    )

        self.file_table.blockSignals(False)

        self.rename_history = self.load_history()

        if batch_result.renamed > 0:
            msg = f"Renamed {batch_result.renamed}/{batch_result.total_considered}"
            if batch_result.safety_adjustments:
                msg += f" (adjusted {batch_result.safety_adjustments})"
            if batch_result.path_too_long_skips:
                msg += f" (skipped {batch_result.path_too_long_skips} too-long)"
            self.statusBar().showMessage(msg)
            if self.file_table.selectionModel().hasSelection():
                self.on_file_select_table()
        else:
            self.statusBar().showMessage("No files were renamed.")

        summary_payload = {
            'total_considered': batch_result.total_considered,
            'renamed': batch_result.renamed,
            'skipped': batch_result.skipped,
            'collisions': batch_result.collisions,
            'safety_adjustments': batch_result.safety_adjustments,
            'path_too_long_skips': batch_result.path_too_long_skips,
            'errors_count': batch_result.errors_count,
            'errors': batch_result.errors,
            'operations': batch_result.operations,
        }
        dlg = RenameSummaryDialog(summary_payload, self)
        dlg.exec()
        self.logger.info('Displayed batch summary dialog.')

    def open_log_file(self):
        if not os.path.exists(LOG_FILE):
            QMessageBox.information(self, "Log", "No log file yet.")
            return
        try:
            # Open log in default editor
            if sys.platform.startswith('win'):
                os.startfile(LOG_FILE)  # type: ignore[attr-defined]
            elif sys.platform == 'darwin':
                subprocess.Popen(['open', LOG_FILE])
            else:
                subprocess.Popen(['xdg-open', LOG_FILE])
        except Exception as e:
            QMessageBox.warning(self, "Log", f"Could not open log: {e}")
            self.logger.error(f"Failed to open log file: {e}")

    def build_rename_plan(self, only_selected: bool = True) -> List[Dict[str, Any]]:
        target_rows: List[int]
        if only_selected and self.file_table.selectionModel().hasSelection():
            target_rows = [idx.row() for idx in self.file_table.selectionModel().selectedRows()]
        else:
            target_rows = list(range(self.file_table.rowCount()))

        target_videos = []
        for row in target_rows:
            video = self._get_video_for_row(row)
            if video:
                video._table_row = row
                target_videos.append(video)

        include_media_format = (
            getattr(self, "media_format_action", None) is None or self.media_format_action.isChecked()
        )
        options = RenameOptions(
            collision_strategy=getattr(self, "collision_strategy", "ask"),
            generate_nfo=self.generate_nfo,
            include_media_format=include_media_format,
            history_file=self.history_file,
            max_path_len=MAX_PATH_LEN,
            template_pattern=getattr(self, 'active_template_pattern', None),
        )

        plan = self.rename_engine.plan_batch(target_videos, options)
        plan_dicts: List[Dict[str, Any]] = []
        for item in plan.items:
            plan_dicts.append(
                {
                    'row': item.row,
                    'original_name': item.original_name,
                    'proposed_name': item.proposed_name,
                    'status': item.status,
                    'src_path': item.src_path,
                    'dst_path': item.dst_path,
                    'video': item.video,
                }
            )
        return plan_dicts

    @Slot()
    def show_dry_run_dialog(self):
        plan = self.build_rename_plan(True)
        if not plan:
            QMessageBox.information(self, "Dry Run", "No files available to plan.")
            return
        dialog = RenamePlanDialog(plan, self)
        if dialog.exec() == QDialog.DialogCode.Accepted and dialog.execute_plan:
            # Prepare a filtered list of plan entries that should rename
            selected_plan = [
                p
                for p in plan
                if p['status'].startswith('will-rename') or 'exists' in p['status'] or 'duplicate-name' in p['status']
            ]
            if not selected_plan:
                QMessageBox.information(self, "Rename", "No pending renames in the plan.")
                return
            # Build simplified structure consumed by rename_files internals
            # We'll temporarily monkey-patch the selection model to emulate selection of rows in selected_plan
            # Simpler approach: directly replicate pre-rename preparation code.
            files_to_rename_data = []
            for entry in selected_plan:
                video = entry['video']
                dst_path = entry['dst_path']
                if os.path.normpath(video.filepath) != os.path.normpath(dst_path):
                    files_to_rename_data.append({'video': video, 'dst_path': dst_path, 'row': entry['row']})
            if not files_to_rename_data:
                QMessageBox.information(self, "Rename", "No applicable rename tasks.")
                return
            # Flag to skip second confirmation
            self._skip_rename_confirmation_once = True
            # Re-use core rename logic by temporarily injecting our list (small refactor would be cleaner, but minimal invasive change here)
            # Easiest: copy block from rename_files – but to avoid duplication, we'll trigger rename_files after selecting rows
            # Select target rows first
            self.file_table.clearSelection()
            for entry in selected_plan:
                self.file_table.selectRow(entry['row'])
            # Proceed
            self.rename_files()

    @Slot()
    def refresh_resolutions_and_previews(self):
        if not self.video_files:
            return

        self.file_table.blockSignals(True)
        for row in range(self.file_table.rowCount()):
            video = self._get_video_for_row(row)
            if (
                video
                and 'width' in video.media_info
                and 'height' in video.media_info
                and video.media_info['width'] > 0
                and video.media_info['height'] > 0
            ):
                w, h = video.media_info['width'], video.media_info['height']
                new_res_str = self.get_standard_resolution(w, h) if self.res_action.isChecked() else f"{h}p"

                video.media_info['resolution'] = new_res_str
                self.file_table.item(row, self.COL_RESOLUTION).setText(new_res_str)
                self.update_preview_for_item(row, video)
        self.file_table.blockSignals(False)

        self.statusBar().showMessage("Resolutions updated and all previews refreshed.")
        if self.file_table.selectionModel().hasSelection():
            self.on_file_select_table()

    @Slot()
    def apply_bulk_edit(self):
        selected_indices = self.file_table.selectionModel().selectedRows()
        target_rows = [index.row() for index in selected_indices]

        if not target_rows:
            QMessageBox.information(self, "Info", "No files selected for bulk edit.")
            return

        movie = self.bulk_movie_edit.text().strip()
        year = self.bulk_year_edit.text().strip()
        source = self.bulk_source_edit.text().strip()
        heroines_str = self.bulk_heroines_edit.text().strip()
        scene_from_field = self.bulk_scene_edit.text().strip()
        use_original_scene_checked = self.bulk_use_original_for_scene_checkbox.isChecked()

        if not any([movie, year, source, heroines_str, scene_from_field]) and not use_original_scene_checked:
            QMessageBox.information(self, "Info", "Please enter values to apply in bulk.")
            return

        changed_count = 0
        self.file_table.blockSignals(True)
        for row in target_rows:
            video = self._get_video_for_row(row)
            if not video:
                continue

            item_changed_in_row = False
            if movie and video.movie_name != movie:
                video.movie_name = movie
                self.file_table.item(row, self.COL_MOVIE).setText(movie)
                item_changed_in_row = True
            if year and video.year != year:
                video.year = year
                self.file_table.item(row, self.COL_YEAR).setText(year)
                item_changed_in_row = True
            if source and video.source != source:
                video.source = source
                self.file_table.item(row, self.COL_SOURCE).setText(source)
                item_changed_in_row = True

            new_heroines_list = [h.strip() for h in heroines_str.split(',') if h.strip()]
            if heroines_str and video.heroines != new_heroines_list:
                video.heroines = new_heroines_list
                self.file_table.item(row, self.COL_HEROINES).setText(", ".join(video.heroines))
                item_changed_in_row = True

            if use_original_scene_checked:
                if video.scene_tag != video.original_basename_no_ext:
                    video.scene_tag = video.original_basename_no_ext
                    self.file_table.item(row, self.COL_SCENE).setText(video.scene_tag)
                    item_changed_in_row = True
            elif scene_from_field and video.scene_tag != scene_from_field:
                video.scene_tag = scene_from_field
                self.file_table.item(row, self.COL_SCENE).setText(scene_from_field)
                item_changed_in_row = True

            if item_changed_in_row:
                self.update_preview_for_item(row, video)
                changed_count += 1
        self.file_table.blockSignals(False)

        self.statusBar().showMessage(f"Bulk edit applied to {changed_count} files.")
        if changed_count > 0 and self.file_table.selectionModel().hasSelection():
            self.on_file_select_table()

    @Slot()
    def preview_all(self):
        if not self.video_files:
            self.statusBar().showMessage("No files loaded to preview.")
            return

        self.file_table.blockSignals(True)
        for row in range(self.file_table.rowCount()):
            video = self._get_video_for_row(row)
            if video:
                self.update_preview_for_item(row, video)
        self.file_table.blockSignals(False)

        self.statusBar().showMessage(f"Generated previews for {len(self.video_files)} files.")
        if self.file_table.selectionModel().hasSelection():
            self.update_preview_from_form()

    @Slot()
    def refresh_all_previews(self):
        self.preview_all()

    def update_preview_for_item(self, row: int, video: VideoFile):
        heroine_codes = self.match_heroines(video.heroines)
        new_filename = self.format_filename(
            video.movie_name,
            video.year,
            video.media_info.get('resolution', ''),
            video.source,
            heroine_codes,
            video.scene_tag,
            video.ext,
            video.media_info.get('media_format', ''),
        )
        video.new_filename = new_filename
        self.file_table.item(row, self.COL_NEW_NAME).setText(new_filename)

    def _get_video_for_row(self, row: int) -> Optional[VideoFile]:
        path_item = self.file_table.item(row, self.COL_ORIGINAL)
        if path_item:
            filepath_from_table = path_item.data(Qt.ItemDataRole.UserRole)
            if filepath_from_table:
                norm_target = os.path.normpath(str(filepath_from_table))
                for vf in self.video_files:
                    if os.path.normpath(vf.filepath) == norm_target:
                        return vf
        if 0 <= row < len(self.video_files):
            return self.video_files[row]
        return None

    def _play_clip_by_row(self, row: int):
        video = self._get_video_for_row(row)
        if not video:
            return
        filepath = video.filepath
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

    def _open_folder_by_row(self, row: int):
        video = self._get_video_for_row(row)
        if not video:
            return
        filepath = video.filepath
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

    def _inspect_clip_by_row(self, row: int):
        if hasattr(self, 'sidebar_widget') and self.sidebar_widget.isHidden():
            self.toggle_sidebar()
        self.file_table.selectRow(row)
        selected_rows = self.file_table.selectionModel().selectedRows() if self.file_table.selectionModel() else []
        if hasattr(self, 'sidebar_tabs'):
            self.sidebar_tabs.setCurrentIndex(0 if len(selected_rows) <= 1 else 1)
        self.movie_edit.setFocus()

    def _copy_table_items(self, rows: List[int], mode: str) -> str:
        lines: List[str] = []
        for r in rows:
            video = self._get_video_for_row(r)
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
        dialog = RenameHistoryDialog(self.rename_history, self.undo_history_entry, self)
        dialog.exec()

    def on_history_dialog_closed(self, result: int):
        pass

    @Slot(int)
    def undo_history_entry(self, history_index: int):
        if not (0 <= history_index < len(self.rename_history)):
            return

        undo_result = self.rename_engine.undo_batch(history_index, self.history_file)
        self.rename_history = self.load_history()

        if undo_result.issues:
            QMessageBox.warning(
                self,
                "Undo Report",
                f"Successfully undid {undo_result.success_count} renames.\nIssues:\n- "
                + "\n- ".join(undo_result.issues),
            )

        if undo_result.success_count > 0:
            self.statusBar().showMessage(f"Successfully undid {undo_result.success_count} files.")
            self.refresh_file_list()
        else:
            self.statusBar().showMessage("Undo failed for all files in batch.")

    def refresh_file_list(self):
        """Simple refresh by clearing and re-adding all files."""
        all_filepaths = [vf.filepath for vf in self.video_files]
        self.video_files.clear()
        self.file_table.setRowCount(0)
        self._update_empty_state()
        self.process_selected_files(all_filepaths)

    def closeEvent(self, event):
        if hasattr(self, "probe_queue"):
            self.probe_queue.cancel_all()
        if getattr(self, "tmdb_client", None):
            self.tmdb_client.close()
        super().closeEvent(event)


if __name__ == '__main__':
    if not os.path.exists('heroine_codes.json'):
        dummy_heroine_data = {
            "Sample Heroine A": {"code": "SHA", "aliases": ["SHA Alias 1", "HeroineA"]},
            "Another Heroine B": {"code": "AHB", "aliases": ["B Alias", "HeroineB"]},
        }
        try:
            with open('heroine_codes.json', 'w', encoding='utf-8') as f:
                json.dump(dummy_heroine_data, f, indent=2, ensure_ascii=False)
        except Exception as e:
            print(f"Could not create dummy heroine_codes.json: {e}")

    app = QApplication(sys.argv)
    app.setWindowIcon(get_app_icon())

    available_styles = QStyleFactory.keys()
    if "Fusion" in available_styles:
        app.setStyle(QStyleFactory.create("Fusion"))

    main_window = ClipRenamerApp()
    main_window.show()
    sys.exit(app.exec())
