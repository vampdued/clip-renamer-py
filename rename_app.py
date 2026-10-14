import sys
import os
import json
import copy
import tempfile
import subprocess
import re
import shutil
import hashlib
import logging
from logging.handlers import RotatingFileHandler
from typing import List, Dict, Any, Optional, Tuple
from datetime import datetime
from difflib import get_close_matches
import xml.etree.ElementTree as ET

from PySide6.QtCore import (
    Qt, QAbstractTableModel, QModelIndex, QSortFilterProxyModel,
    Signal, Slot, QTimer, QMimeData, QByteArray, QSettings, QRunnable, QThreadPool, QObject, qVersion,
    QEvent, QSize
)
from PySide6.QtGui import (
    QAction, QKeySequence, QStandardItemModel, QStandardItem, QIcon,
    QDragEnterEvent, QDropEvent, QPixmap, QFontMetrics, QPainter, QPalette, QColor, QActionGroup,
    QShortcut
)
from PySide6.QtSvg import QSvgRenderer
from PySide6.QtWidgets import (
    QApplication, QMainWindow, QWidget, QVBoxLayout, QHBoxLayout, QGridLayout, QFormLayout,
    QPushButton, QLabel, QLineEdit, QCheckBox, QTableWidget, QTableWidgetItem,
    QFileDialog, QMessageBox, QGroupBox, QHeaderView, QCompleter, QTextEdit, QDialog,
    QDialogButtonBox, QMenu, QStyleFactory, QSplitter, QComboBox, QProgressBar, QFrame,
    QScrollArea, QTabWidget, QTableWidgetSelectionRange, QSizePolicy
)

# New theming & modern widgets
from modern_themes import ThemeManager
from modern_widgets import (
    CollapsibleSection, CommandToolBar, SearchLineEdit, ResponsiveThumbnailLabel,
    BadgeItemDelegate, MonospaceItemDelegate, EmptyDropZoneOverlay
)
from design_system import DSTableWidget, DSButton, DSLineEdit, DSSearchInput, DSSegmentedTabs, DSCard, DSBadge, DSMenu
from version import __version__
import rename_logic
import tmdb
from tmdb_widgets import TmdbHeroineEdit

# Supported video extensions
VIDEO_EXTS = {'.mp4', '.mkv', '.avi', '.mov', '.webm'}
FFMPEG_PATH = 'ffmpeg' # Assume in PATH or set absolute path
FFPROBE_PATH = 'ffprobe' # Assume in PATH or set absolute path
SETTINGS_FILE = 'settings.json'
COLLISION_STRATEGIES = ["ask", "skip", "suffix", "overwrite"]
WINDOWS_RESERVED_NAMES = {"CON","PRN","AUX","NUL","COM1","COM2","COM3","COM4","COM5","COM6","COM7","COM8","COM9","LPT1","LPT2","LPT3","LPT4","LPT5","LPT6","LPT7","LPT8","LPT9"}
MAX_PATH_LEN = 240  # conservative limit (under 260 allowing directory)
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

## Legacy inline theme system replaced by ThemeManager (modern_themes.py)


# --- Centralized SVG Icon Manager ---
from modern_icons import IconManager, get_icon_manager

# --- NFO Generation Function ---
def save_nfo(video_data, output_path):
    movie = ET.Element("movie")
    title = ET.SubElement(movie, "title")
    title.text = video_data.get("title", "Untitled Clip")
    year = ET.SubElement(movie, "year")
    year.text = str(video_data.get("year", "2025"))
    plot = ET.SubElement(movie, "plot")
    plot.text = video_data.get("plot", "")
    for tag_text in video_data.get("tags", []):
        tag = ET.SubElement(movie, "tag")
        tag.text = tag_text
    for actress in video_data.get("actresses", []):
        actor = ET.SubElement(movie, "actor")
        name = ET.SubElement(actor, "name")
        name.text = actress
    tree = ET.ElementTree(movie)
    nfo_filename = os.path.splitext(output_path)[0] + ".nfo"
    tree.write(nfo_filename, encoding="utf-8", xml_declaration=True)

# --- VideoFile Class ---
class VideoFile:
    def __init__(self, filepath: str):
        self.filepath = filepath
        self.filename = os.path.basename(filepath)
        self.directory = os.path.dirname(filepath)
        self.ext = os.path.splitext(filepath)[1].lower()
        self.original_basename_no_ext = os.path.splitext(self.filename)[0]
        self.media_info: Dict[str, Any] = {}
        self.thumbnail_path: Optional[str] = None
        self.movie_name = ""
        self.year = ""
        self.source = ""
        self.heroines: List[str] = []
        self.scene_tag = ""
        self.new_filename = ""
        year_match = re.search(r'\b(19[5-9]\d|20\d{2})\b', self.filename)
        if year_match:
            self.year = year_match.group()
        base_name = os.path.splitext(self.filename)[0]
        name_no_year = re.sub(r'\b(19[5-9]\d|20\d{2})\b', '', base_name).strip()
        self.movie_name = ' '.join(re.sub(r'[._-]+', ' ', name_no_year).split()).strip()

    def __repr__(self):
        return f"<VideoFile: {self.filename}>"

# --- Custom AutocompleteLineEdit for Comma-Separated Values ---
class CommaSeparatedCompleterLineEdit(QLineEdit):
    completion_selected = Signal(str)
    def __init__(self, autocomplete_list: List[str], heroine_data: Dict = None, parent: Optional[QWidget] = None):
        super().__init__(parent)
        self.autocomplete_list = autocomplete_list
        self.heroine_data = heroine_data or {}
        self.completer = QCompleter(self)
        self.completer.setWidget(self)
        self.completer.setCompletionMode(QCompleter.CompletionMode.PopupCompletion)
        self.completer.setCaseSensitivity(Qt.CaseSensitivity.CaseInsensitive)
        self.completer.activated.connect(self.insert_completion)
        self.model = QStandardItemModel(self)
        self.completer.setModel(self.model)
        self.textChanged.connect(self.update_completion_model)

    def _get_text_to_complete(self) -> str:
        full_text = self.text()
        cursor_pos = self.cursorPosition()
        start_segment_idx = full_text.rfind(',', 0, cursor_pos)
        if start_segment_idx == -1:
            self.completion_prefix = ""
            current_segment_start_in_full = 0
        else:
            self.completion_prefix = full_text[:start_segment_idx + 1]
            current_segment_start_in_full = start_segment_idx + 1
        text_for_comp = full_text[current_segment_start_in_full:cursor_pos].lstrip()
        self.completion_suffix = full_text[cursor_pos:]
        self.text_being_completed = text_for_comp
        return self.text_being_completed

    @Slot(str)
    def update_completion_model(self, text: str):
        current_word_for_comp = self._get_text_to_complete()
        if not current_word_for_comp.strip():
            self.completer.popup().hide()
            return
        matches = self.get_matches(current_word_for_comp)
        self.model.clear()
        for match_text in matches:
            item = QStandardItem(match_text)
            self.model.appendRow(item)
        if self.model.rowCount() > 0:
            self.completer.setCompletionPrefix(current_word_for_comp)
            popup = self.completer.popup()
            if not popup.isVisible() and len(current_word_for_comp) > 0:
                point = self.mapToGlobal(self.rect().bottomLeft())
                popup.move(point)
                if self.model.rowCount() > 0 :
                    popup.setCurrentIndex(self.model.index(0,0))
            self.completer.complete()
        else:
            self.completer.popup().hide()

    def get_matches(self, current_word_to_match: str) -> List[str]:
        current_text_lower = current_word_to_match.lower().strip()
        if not current_text_lower:
            return []
        matches = set()
        if self.heroine_data:
            for full_name, data in self.heroine_data.items():
                if full_name.lower().startswith(current_text_lower):
                    matches.add(full_name)
                else:
                    for alias in data.get('aliases', []):
                        if alias.lower().startswith(current_text_lower):
                            matches.add(full_name)
                            break
        else:
            for item in self.autocomplete_list:
                if item.lower().startswith(current_text_lower):
                    matches.add(item)
        return sorted(list(matches))

    @Slot(str)
    def insert_completion(self, completion: str):
        text_to_insert = completion + ", "
        final_text = self.completion_prefix + text_to_insert + self.completion_suffix
        self.setText(final_text)
        self.setCursorPosition(len(self.completion_prefix) + len(text_to_insert))
        self.completer.popup().hide()
        self.completion_selected.emit(completion)

    def keyPressEvent(self, event):
        if self.completer.popup().isVisible():
            if event.key() in [Qt.Key.Key_Enter, Qt.Key.Key_Return, Qt.Key.Key_Tab]:
                if self.completer.popup().currentIndex().isValid():
                    self.completer.activated.emit(self.completer.popup().currentIndex().data(Qt.ItemDataRole.DisplayRole))
                    self.completer.popup().hide()
                    return
            elif event.key() == Qt.Key.Key_Escape:
                self.completer.popup().hide()
                return
        super().keyPressEvent(event)

# --- Progress Dialog Class ---
class ProcessingDialog(QDialog):
    cancelled = Signal()
    def __init__(self, parent=None):
        super().__init__(parent)
        self.setWindowTitle("Processing Files")
        self.setModal(True)
        self.setMinimumWidth(450)
        layout = QVBoxLayout(self)
        layout.setSpacing(10)
        self.count_label = QLabel("Preparing to process files...")
        self.filename_label = QLabel("...")
        # Muted color will be set by the global stylesheet
        self.progress_bar = QProgressBar()
        self.progress_bar.setTextVisible(True)
        # Ensure percentage is always visible; placeholder until first update
        self.progress_bar.setFormat("%p% (%v/%m)")
        # Center text & remove selectable highlight issues
        self.progress_bar.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.progress_bar.setFixedHeight(26)
        self.progress_bar.setFocusPolicy(Qt.FocusPolicy.NoFocus)
        # Scoped style (will inherit theme colors but refine layout). Using object name to avoid global override.
        self.progress_bar.setObjectName("FileLoadProgressBar")
        button_box = QDialogButtonBox()
        self.cancel_button = button_box.addButton(QDialogButtonBox.StandardButton.Cancel)
        layout.addWidget(self.count_label)
        layout.addWidget(self.filename_label)
        layout.addWidget(self.progress_bar)
        layout.addWidget(button_box)
        self.cancel_button.clicked.connect(self.reject)
        self.rejected.connect(self.cancelled.emit)

    def update_progress(self, value, total, filename):
        # value is current 1-based file index being processed. We want bar to represent completed files.
        total = max(total, 1)
        completed = max(0, min(value - 1, total))  # files fully processed
        if self.progress_bar.maximum() != total:
            self.progress_bar.setMaximum(total)
            self.progress_bar.setMinimum(0)
        if self.progress_bar.value() != completed:
            self.progress_bar.setValue(completed)
        percent = (completed / total) * 100 if total else 0
        self.progress_bar.setFormat(f"{percent:0.1f}% ({completed}/{total})")
        self.count_label.setText(f"<b>Processing file {min(value,total)} of {total}:</b>")
        font_metrics = self.filename_label.fontMetrics()
        elided_text = font_metrics.elidedText(filename, Qt.TextElideMode.ElideMiddle, self.filename_label.width() - 10)
        self.filename_label.setText(elided_text)
        self.filename_label.setToolTip(filename)

# --- Main Application Window ---
class ClipRenamerApp(QMainWindow):
    RE_STRUCTURED_FILENAME = re.compile(r"^(?P<movie_name_dotted>.+?)\.(?P<year>\d{4}|XXXX)\.(?P<resolution>[^.]+)\.(?P<source_format>[^.]+)\.(?P<heroines>[A-Z0-9]{3,}|HN0)((?:\.(?P<scene_tag_dotted>.+))?)\.(?P<ext>[^.]+)$", re.IGNORECASE)
    COL_ORIGINAL = 0; COL_MOVIE = 1; COL_YEAR = 2; COL_RESOLUTION = 3; COL_SOURCE = 4; COL_MEDIA_FORMAT = 5; COL_HEROINES = 6; COL_SCENE = 7; COL_DURATION = 8; COL_NEW_NAME = 9
    TOTAL_COLUMNS = 10

    def __init__(self):
        super().__init__()
        self.setWindowTitle("Video Clip Renamer Pro")
        self.setGeometry(100, 100, 1400, 900)
        self.setMinimumSize(1200, 750)
        self.current_theme = "light"
        self.theme_manager = ThemeManager()
        self.icon_manager = IconManager()
        self.history_file = 'rename_history.json'
        self.rename_history: List[Dict[str, Any]] = self.load_history()
        self.heroine_data: Dict[str, Dict[str, Any]] = self.load_heroine_codes()
        self.heroine_names: List[str] = sorted(list(self.heroine_data.keys()))
        # TMDB local cache (SQLite): identified actresses resolve offline.
        try:
            self.tmdb_cache = tmdb.TmdbCache()
        except Exception as e:
            print(f"Warning: TMDB cache unavailable: {e}")
            self.tmdb_cache = None
        self.video_files: List[VideoFile] = []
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

    def detect_backend_tools_once(self):
        """Detect availability of ffmpeg/ffprobe once at startup and inform user if missing."""
        def tool_exists(cmd: str) -> bool:
            try:
                # On Windows, 'where'; using subprocess to see if exit code success; fallback to invoking with -version
                proc = subprocess.run([cmd, '-version'], capture_output=True, text=True, encoding='utf-8', errors='replace', timeout=5)
                return proc.returncode == 0
            except Exception:
                return False
        self.ffmpeg_available = tool_exists(FFMPEG_PATH)
        self.ffprobe_available = tool_exists(FFPROBE_PATH)
        self.logger.info(f"Tool detect: ffmpeg_available={self.ffmpeg_available} ffprobe_available={self.ffprobe_available}")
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
        try:
            if os.path.exists(SETTINGS_FILE):
                with open(SETTINGS_FILE, 'r') as f:
                    settings = json.load(f)
                    self.current_theme = settings.get("theme", "light")
                    self.last_selected_dir = settings.get("last_dir", os.path.expanduser("~"))
                    self.collision_strategy = settings.get("collision_strategy", "ask") if settings.get("collision_strategy", "ask") in COLLISION_STRATEGIES else "ask"
                    self.generate_nfo = settings.get("generate_nfo", True)
                    self._saved_geometry_b64 = settings.get("win_geometry")
                    self._saved_state_b64 = settings.get("win_state")
                    self._saved_splitter_state_b64 = settings.get("horizontal_splitter_state")
                    self._saved_col_widths = settings.get("column_widths")
                    self._saved_sidebar_visible = settings.get("sidebar_visible", True)
        except (json.JSONDecodeError, IOError):
            self.current_theme = "light"
            self.last_selected_dir = os.path.expanduser("~")
            self.collision_strategy = "ask"
            self.generate_nfo = True
            self._saved_geometry_b64 = None
            self._saved_state_b64 = None
            self._saved_splitter_state_b64 = None
            self._saved_col_widths = None
            self._saved_sidebar_visible = True

    def save_settings(self):
        settings = {
            "theme": self.current_theme,
            "last_dir": self.last_selected_dir,
            "collision_strategy": getattr(self, 'collision_strategy', 'ask'),
            "generate_nfo": getattr(self, 'generate_nfo', True)
        }
        # Capture geometry/state safely (only if widgets created)
        try:
            from base64 import b64encode
            if self.isVisible():
                settings["win_geometry"] = b64encode(self.saveGeometry().data()).decode('ascii')
                settings["win_state"] = b64encode(self.saveState().data()).decode('ascii')
            if hasattr(self, 'main_splitter'):
                settings["horizontal_splitter_state"] = b64encode(self.main_splitter.saveState().data()).decode('ascii')
            if hasattr(self, 'sidebar_widget'):
                settings["sidebar_visible"] = not self.sidebar_widget.isHidden()
            if hasattr(self, 'file_table') and self.file_table.columnCount() > 0:
                settings["column_widths"] = [self.file_table.columnWidth(c) for c in range(self.file_table.columnCount())]
        except Exception as e:
            print(f"Warning: could not persist UI layout: {e}")
        try:
            with open(SETTINGS_FILE, 'w') as f:
                json.dump(settings, f, indent=2)
        except IOError:
            QMessageBox.warning(self, "Warning", "Could not save settings to 'settings.json'.")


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

        # Left zone: Add Files, Select dropdown, Remove
        left_box = QWidget()
        left_layout = QHBoxLayout(left_box)
        left_layout.setContentsMargins(0, 0, 0, 0)
        left_layout.setSpacing(6)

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

        # Main Table
        self.file_table = DSTableWidget()
        self.file_table.set_columns(
            ["Original", "Movie/Series", "Year", "Res", "Source", "Format", "Heroines", "Scene", "Duration", "New Name"],
            center_columns=[self.COL_YEAR, self.COL_RESOLUTION, self.COL_MEDIA_FORMAT, self.COL_DURATION]
        )
        self.file_table.editable_columns = {self.COL_MOVIE, self.COL_YEAR, self.COL_SOURCE, self.COL_HEROINES, self.COL_SCENE}
        self.file_table.itemPlayRequested.connect(self._play_clip_by_row)
        self.file_table.itemInspectRequested.connect(self._inspect_clip_by_row)
        self.file_table.itemOpenFolderRequested.connect(self._open_folder_by_row)
        self.file_table.itemsRemoveRequested.connect(lambda rows: self.remove_selected_files())
        self.file_table.itemsCopyRequested.connect(self._copy_table_items)
        self.file_table.addFilesRequested.connect(self.select_files)
        header = self.file_table.horizontalHeader()
        header.setMinimumSectionSize(55)
        for col in range(self.TOTAL_COLUMNS):
            header.setSectionResizeMode(col, QHeaderView.ResizeMode.Interactive)
        header.setStretchLastSection(True)

        # Default clean column widths if not restored from user settings
        default_widths = {
            self.COL_ORIGINAL: 200,
            self.COL_MOVIE: 160,
            self.COL_YEAR: 65,
            self.COL_RESOLUTION: 85,
            self.COL_SOURCE: 95,
            self.COL_MEDIA_FORMAT: 80,
            self.COL_HEROINES: 140,
            self.COL_SCENE: 110,
            self.COL_DURATION: 85,
            self.COL_NEW_NAME: 220,
        }
        for col, width in default_widths.items():
            self.file_table.setColumnWidth(col, width)


        # Rich Table Media Badges & Tabular Alignment
        self.file_table.setItemDelegateForColumn(self.COL_RESOLUTION, BadgeItemDelegate(self.file_table, self.theme_manager, "resolution"))
        self.file_table.setItemDelegateForColumn(self.COL_MEDIA_FORMAT, BadgeItemDelegate(self.file_table, self.theme_manager, "format"))
        self.file_table.setItemDelegateForColumn(self.COL_DURATION, MonospaceItemDelegate(self.file_table))

        # Empty Drop Zone Overlay
        self.empty_drop_zone = EmptyDropZoneOverlay(
            parent=self.file_table.viewport(),
            on_add_clicked=self.select_files
        )
        self.empty_drop_zone.filesDropped.connect(self.process_selected_files)
        self.file_table.viewport().installEventFilter(self)

        # Unified Inspector Controls
        self.movie_edit = DSLineEdit(placeholder="Movie or series title…", clearable=True)
        self.year_edit = DSLineEdit(placeholder="YYYY")
        self.year_edit.setFixedWidth(64)
        self.source_edit = DSLineEdit(placeholder="e.g. WEB-DL")
        self.heroines_edit = TmdbHeroineEdit(self.heroine_names, self.heroine_data, self.tmdb_cache, self)
        self.heroines_edit.person_chosen.connect(self._on_person_chosen)
        self.scene_tag_edit = DSLineEdit(placeholder="e.g. Song, Climax…", clearable=True)
        self.use_original_filename_as_scene_btn = DSButton("From Filename", variant="default", size="sm")
        self.use_original_filename_as_scene_btn.setToolTip("Set scene tag from original video filename")
        self.resolution_label = QLabel("N/A")
        self.media_format_label = QLabel("N/A")
        self.duration_label = QLabel("N/A")
        self.preview_label = QLabel()
        self.preview_label.setWordWrap(True)
        self.preview_label.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.MinimumExpanding)
        self.action_btn = DSButton("Update Selected Clip", variant="commit", size="md", icon_name="check")
        self.update_btn = self.action_btn
        self.bulk_apply_btn = self.action_btn

        # Compatibility aliases for bulk edit references
        self.bulk_movie_edit = self.movie_edit
        self.bulk_year_edit = self.year_edit
        self.bulk_source_edit = self.source_edit
        self.bulk_heroines_edit = self.heroines_edit
        self.bulk_scene_edit = self.scene_tag_edit

        # Compatibility container for tests expecting sidebar_tabs
        self.sidebar_tabs = QTabWidget()
        self.sidebar_tabs.setObjectName("SidebarTabs")
        self.sidebar_tabs.addTab(QWidget(), "Single Edit")
        self.sidebar_tabs.addTab(QWidget(), "Bulk Edit")
        self.sidebar_tabs.hide()

        # Thumbnail preview with hover play overlay & click-to-play
        self.thumbnail_label = ResponsiveThumbnailLabel()
        self.thumbnail_label.clicked.connect(self.play_selected_video)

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
                geom_bytes = QByteArray.fromHex(QByteArray(b64decode(self._saved_geometry_b64).hex().encode('ascii')))
                self.restoreGeometry(QByteArray(b64decode(self._saved_geometry_b64)))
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

        # 3. Right Sidebar Inspector Panel
        self.sidebar_widget = QWidget()
        self.sidebar_widget.setObjectName("SidebarWidget")
        self.sidebar_widget.setMinimumWidth(320)
        sidebar_layout = QVBoxLayout(self.sidebar_widget)
        sidebar_layout.setContentsMargins(0, 0, 0, 0)
        sidebar_layout.setSpacing(6)

        # Inspector Header bar with title and close button
        inspector_header = QFrame()
        inspector_header.setObjectName("InspectorHeader")
        header_hlayout = QHBoxLayout(inspector_header)
        header_hlayout.setContentsMargins(8, 4, 8, 4)
        header_hlayout.setSpacing(6)

        inspector_title = QLabel("CLIP INSPECTOR")
        inspector_title.setObjectName("InspectorTitle")
        header_hlayout.addWidget(inspector_title)
        header_hlayout.addStretch(1)

        self.sidebar_close_btn = QPushButton()
        self.sidebar_close_btn.setObjectName("InspectorCloseBtn")
        self.sidebar_close_btn.setToolTip("Close Inspector (Ctrl+B)")
        self.sidebar_close_btn.setFixedSize(22, 22)
        self.sidebar_close_btn.setIcon(self.icon_manager.get_icon("close"))
        self.sidebar_close_btn.setIconSize(QSize(13, 13))
        self.sidebar_close_btn.clicked.connect(self.toggle_sidebar)
        header_hlayout.addWidget(self.sidebar_close_btn)

        sidebar_layout.addWidget(inspector_header)

        # Pinned Thumbnail Preview & Media Info at top of sidebar
        preview_box = QFrame()
        preview_box.setObjectName("ThumbnailBox")
        preview_box_layout = QVBoxLayout(preview_box)
        preview_box_layout.setContentsMargins(8, 8, 8, 8)
        preview_box_layout.setSpacing(6)
        preview_box_layout.addWidget(self.thumbnail_label, 0)

        def make_pill(tag_text: str, val_label: QLabel) -> QFrame:
            pill = QFrame()
            pill.setProperty("class", "meta-pill")
            p_layout = QHBoxLayout(pill)
            p_layout.setContentsMargins(6, 2, 6, 2)
            p_layout.setSpacing(4)
            tag = QLabel(tag_text)
            tag.setStyleSheet("color: palette(mid); font-weight: bold; font-size: 8pt;")
            val_label.setStyleSheet("font-weight: bold; font-size: 8.5pt;")
            p_layout.addWidget(tag)
            p_layout.addWidget(val_label)
            return pill

        meta_info_layout = QHBoxLayout()
        meta_info_layout.setSpacing(6)
        meta_info_layout.addStretch(1)
        meta_info_layout.addWidget(make_pill("RES", self.resolution_label))
        meta_info_layout.addWidget(make_pill("FMT", self.media_format_label))
        meta_info_layout.addWidget(make_pill("DUR", self.duration_label))
        meta_info_layout.addStretch(1)

        preview_box_layout.addLayout(meta_info_layout)
        sidebar_layout.addWidget(preview_box)

        # Unified Inspector Form Scroll Area (Zero horizontal scrollbars)
        self.inspector_scroll = QScrollArea()
        self.inspector_scroll.setWidgetResizable(True)
        self.inspector_scroll.setFrameShape(QFrame.Shape.NoFrame)
        self.inspector_scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self.inspector_scroll.setObjectName("InspectorScrollArea")

        unified_form_widget = QWidget()
        unified_form_layout = QFormLayout(unified_form_widget)
        unified_form_layout.setContentsMargins(6, 8, 6, 8)
        unified_form_layout.setSpacing(8)
        unified_form_layout.addRow("Movie/Series:", self.movie_edit)

        yr_src_layout = QHBoxLayout()
        yr_src_layout.setSpacing(6)
        yr_src_layout.addWidget(self.year_edit)
        src_lbl = QLabel("Source:")
        src_lbl.setStyleSheet("color: palette(mid); font-weight: bold;")
        yr_src_layout.addSpacing(4)
        yr_src_layout.addWidget(src_lbl)
        yr_src_layout.addWidget(self.source_edit, 1)
        unified_form_layout.addRow("Year:", yr_src_layout)

        unified_form_layout.addRow("Heroines:", self.heroines_edit)

        scene_tag_layout = QHBoxLayout()
        scene_tag_layout.setSpacing(6)
        scene_tag_layout.addWidget(self.scene_tag_edit, 1)
        scene_tag_layout.addWidget(self.use_original_filename_as_scene_btn)
        scene_tag_layout.addWidget(self.bulk_use_original_for_scene_checkbox)
        unified_form_layout.addRow("Scene Tag:", scene_tag_layout)

        # Styled Preview Card with Quick Copy & Responsive Word-Wrap
        preview_card = QFrame()
        preview_card.setObjectName("PreviewCard")
        preview_card_layout = QVBoxLayout(preview_card)
        preview_card_layout.setContentsMargins(10, 8, 10, 8)
        preview_card_layout.setSpacing(6)

        preview_header = QHBoxLayout()
        preview_title = QLabel("NEW FILENAME PREVIEW")
        preview_title.setStyleSheet("font-weight: 700; font-size: 7.5pt; letter-spacing: 0.5px; color: palette(mid);")
        preview_header.addWidget(preview_title)
        preview_header.addStretch(1)

        self.copy_preview_btn = DSButton("Copy", variant="ghost", size="sm", icon_name="copy")
        self.copy_preview_btn.setObjectName("CopyPreviewBtn")
        self.copy_preview_btn.setToolTip("Copy new filename to clipboard")
        self.copy_preview_btn.clicked.connect(self.copy_preview_to_clipboard)
        preview_header.addWidget(self.copy_preview_btn)

        preview_card_layout.addLayout(preview_header)
        self.preview_label.setObjectName("PreviewText")
        self.preview_label.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
        preview_card_layout.addWidget(self.preview_label)

        unified_form_layout.addRow(preview_card)
        unified_form_layout.addRow(self.action_btn)
        self.inspector_scroll.setWidget(unified_form_widget)
        sidebar_layout.addWidget(self.inspector_scroll, 1)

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
        file_menu = menubar.addMenu("&File")
        file_menu.addAction(self.select_files_action)
        file_menu.addAction(self.history_action)
        file_menu.addAction(self.undo_last_batch_action)
        file_menu.addSeparator()
        file_menu.addAction(self.quit_action)
        
        view_menu = menubar.addMenu("&View")
        view_menu.addAction(self.toggle_sidebar_action)

        settings_menu = menubar.addMenu("&Settings")
        theme_menu = settings_menu.addMenu("&Theme")
        theme_menu.addAction(self.light_theme_action)
        theme_menu.addAction(self.dark_theme_action)
        settings_menu.addSeparator()
        collision_menu = settings_menu.addMenu("File Collision Strategy")
        for strat in COLLISION_STRATEGIES:
            collision_menu.addAction(self.collision_actions[strat])
        settings_menu.addSeparator()
        settings_menu.addAction(self.res_action)
        settings_menu.addAction(self.media_format_action)
        settings_menu.addAction(self.nfo_generation_action)
        settings_menu.addSeparator()
        manage_actresses_action = settings_menu.addAction("Manage Actresses")
        manage_actresses_action.triggered.connect(self.show_manage_actresses_dialog)
        tmdb_token_action = settings_menu.addAction("TMDB API Token\u2026")
        tmdb_token_action.triggered.connect(self.show_tmdb_token_dialog)

        tools_menu = menubar.addMenu("&Tools")
        tools_menu.addAction(self.preview_all_action)
        tools_menu.addAction(self.dry_run_action)
        tools_menu.addSeparator()
        tools_menu.addAction(self.open_log_action)
        help_menu = menubar.addMenu("&Help")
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
        self.media_format_action.triggered.connect(self.refresh_all_previews)
        # NOTE: Button signals for select/add/remove were already connected when creating
        # the buttons via CommandToolBar.add_button(..., clicked=callback). Keeping
        # additional connections here caused each slot to execute twice per click,
        # which manifested most visibly as the file dialog reopening immediately.
        # Duplicate connections removed.
        self.action_btn.clicked.connect(self.apply_unified_edits)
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
        
    def set_theme(self, theme_name: str):
        """Sets and applies the chosen theme, then saves it."""
        # Accept only known themes from ThemeManager
        if theme_name not in ("light", "dark"):
            return
        self.current_theme = theme_name
        self.apply_theme(theme_name)
        self.save_settings()

    def apply_theme(self, theme_name: str):
        colors = self.theme_manager.colors(theme_name)
        app = QApplication.instance()
        self.theme_manager.apply(app, theme_name)  # sets palette + stylesheet
        # update icon color
        self.icon_manager.set_theme_color(colors["ICON_COLOR"])
        self.update_all_icons(colors)
        self.preview_label.setStyleSheet("")
        self.thumbnail_label.setStyleSheet("")  # style via QSS object name
        # Add specific styling for progress dialog bar without polluting global QSS
        app.setStyleSheet(app.styleSheet() + f"\nQProgressBar#FileLoadProgressBar {{ padding: 2px; text-align: center; border: 1px solid {colors['BORDER_COLOR']}; border-radius: 4px; }} QProgressBar#FileLoadProgressBar::chunk {{ margin: 0px; border-radius: 3px; }}")

    def update_all_icons(self, theme_colors):
        """Regenerates all icons in the UI to match the new theme."""
        self.select_files_action.setIcon(self.icon_manager.get_icon("folder"))
        self.preview_all_action.setIcon(self.icon_manager.get_icon("preview"))
        self.history_action.setIcon(self.icon_manager.get_icon("history"))
        
        if hasattr(self, 'select_files_btn'):
            if isinstance(self.select_files_btn, DSButton):
                self.select_files_btn.set_vector_icon("plus", color_override="#ffffff")
            else:
                self.select_files_btn.setIcon(self.icon_manager.get_icon("plus", color_override="#ffffff"))
        if hasattr(self, 'select_btn'):
            if isinstance(self.select_btn, DSButton):
                self.select_btn.set_vector_icon("select_all", color_override=theme_colors["ICON_COLOR"])
            else:
                self.select_btn.setIcon(self.icon_manager.get_icon("select_all"))
        if hasattr(self, 'select_all_btn'):
            self.select_all_btn.setIcon(self.icon_manager.get_icon("select_all"))
        if hasattr(self, 'select_none_btn'):
            self.select_none_btn.setIcon(self.icon_manager.get_icon("clear"))
        if hasattr(self, 'remove_files_btn'):
            if isinstance(self.remove_files_btn, DSButton):
                self.remove_files_btn.set_vector_icon("trash", color_override=theme_colors.get("DANGER_BG", "#ef4444"))
            else:
                self.remove_files_btn.setIcon(self.icon_manager.get_icon("remove"))
        if hasattr(self, 'sidebar_toggle_btn'):
            if isinstance(self.sidebar_toggle_btn, DSButton):
                self.sidebar_toggle_btn.set_vector_icon("sidebar", color_override=theme_colors["ICON_COLOR"])
            else:
                self.sidebar_toggle_btn.setIcon(self.icon_manager.get_icon("sidebar"))
        if hasattr(self, 'copy_preview_btn'):
            self.copy_preview_btn.setIcon(self.icon_manager.get_icon("copy"))
        if hasattr(self, 'sidebar_close_btn'):
            self.sidebar_close_btn.setIcon(self.icon_manager.get_icon("close"))
        if hasattr(self, 'invert_action'):
            self.invert_action.setIcon(self.icon_manager.get_icon("invert"))
        if hasattr(self, 'search_edit'):
            if hasattr(self.search_edit, 'update_icons'):
                self.search_edit.update_icons(icon_color=theme_colors["ICON_COLOR"], clear_color=theme_colors["ICON_COLOR"])
            elif hasattr(self.search_edit, '_clear_action'):
                self.search_edit._clear_action.setIcon(self.icon_manager.get_icon("close", size=14))
        self.preview_all_btn.setIcon(self.icon_manager.get_icon("preview"))
        self.history_btn.setIcon(self.icon_manager.get_icon("history"))
        self.rename_btn.setIcon(self.icon_manager.get_icon("rename", color_override=theme_colors["SUCCESS_FG"]))
        if hasattr(self, 'empty_drop_zone'):
            self.empty_drop_zone.update_theme_colors(theme_colors)


    def copy_preview_to_clipboard(self):
        text = getattr(self, '_raw_preview_text', None)
        if not text:
            import re
            text = self.preview_label.text().strip()
            text = re.sub(r'<[^>]+>', '', text).strip()
        if text and text != "N/A" and "No preview" not in text:
            text = text.replace('\u200b', '').replace('&#8203;', '')
            QApplication.clipboard().setText(text)
            self.statusBar().showMessage("Copied new filename to clipboard.", 2500)
            if hasattr(self, 'copy_preview_btn'):
                self.copy_preview_btn.setText("Copied!")
                self.copy_preview_btn.setIcon(self.icon_manager.get_icon("check"))
                QTimer.singleShot(1500, self._reset_copy_btn)

    def _reset_copy_btn(self):
        if hasattr(self, 'copy_preview_btn'):
            self.copy_preview_btn.setText("Copy")
            self.copy_preview_btn.setIcon(self.icon_manager.get_icon("copy"))

    def play_selected_video(self):
        selected_rows = self.file_table.selected_row_indices() if hasattr(self.file_table, 'selected_row_indices') else [idx.row() for idx in self.file_table.selectionModel().selectedRows()]
        if selected_rows:
            self._play_clip_by_row(selected_rows[0])

    def invert_selection(self):
        selection_model = self.file_table.selectionModel()
        if not selection_model:
            return
        total = self.file_table.rowCount()
        cols = self.file_table.columnCount()
        for row in range(total):
            is_sel = selection_model.isRowSelected(row, self.file_table.rootIndex())
            self.file_table.setRangeSelected(
                QTableWidgetSelectionRange(row, 0, row, cols - 1),
                not is_sel
            )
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
        last_index = len(self.rename_history) - 1
        entry = self.rename_history[last_index]
        success = 0
        issues = []
        for op in reversed(entry.get('renames', [])):
            src = op.get('src')
            dst = op.get('dst')
            try:
                # We want to move dst back to src if dst exists and src not conflicting
                if dst and os.path.exists(dst):
                    if src and not os.path.exists(src):
                        shutil.move(dst, src)
                        success += 1
                    else:
                        issues.append(f"Original exists: {os.path.basename(src)}")
                else:
                    issues.append(f"Missing: {os.path.basename(dst) if dst else '?'}")
            except Exception as e:
                issues.append(f"Error: {e}")
        if success > 0:
            self.rename_history.pop(last_index)
            self.save_history()
            # Refresh table to reflect restored names
            self.refresh_file_list()
        msg = f"Undid {success} file(s)."
        if issues:
            msg += f" Issues: {len(issues)}"
        self.statusBar().showMessage(msg)
        if issues:
            # Optional detail message
            print("Undo issues:\n- " + "\n- ".join(issues))

    def filter_table(self, text: str):
        text_lower = text.lower().strip()
        for row in range(self.file_table.rowCount()):
            match_any = False
            if not text_lower:
                match_any = True
            else:
                for col in [self.COL_ORIGINAL, self.COL_MOVIE, self.COL_HEROINES, self.COL_SCENE, self.COL_NEW_NAME]:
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
        if not filepaths: return
        self.logger.info(f"Process request for {len(filepaths)} file(s)")

        current_paths_in_table = {vf.filepath for vf in self.video_files}
        files_to_process = sorted(list(set(
            os.path.normpath(fp) for fp in filepaths if os.path.normpath(fp) not in current_paths_in_table
        )))

        if not files_to_process:
            self.statusBar().showMessage("All selected files are already in the list.")
            return

        total_files = len(files_to_process)
        # If previous batch still has unsurfaced issues, surface before resetting
        if getattr(self, '_pending_probe_jobs', 0) > 0 and (self._batch_background_errors or self._batch_background_warnings):
            self._show_batch_background_summary()
        # Reset for new batch
        self._pending_probe_jobs = 0
        self._batch_background_errors = []
        self._batch_background_warnings = []
        self.last_selected_dir = os.path.dirname(files_to_process[0])
        # Settings are now saved on close or theme change

        # Add quickly with placeholder data, then schedule async workers
        new_videos_added_count = 0
        for filepath in files_to_process:
            if os.path.splitext(filepath)[1].lower() in VIDEO_EXTS:
                video = VideoFile(filepath)
                # Placeholder media info
                video.media_info = {
                    'width': 0, 'height': 0, 'video_codec': 'Loading', 'duration': '…', 'media_format': '…', 'resolution': '…'
                }
                self.video_files.append(video)
                self._add_video_to_table(video)
                new_videos_added_count += 1
                # Queue job
                # Skip scheduling metadata probe if ffprobe unavailable (still allow thumbnails if ffmpeg present)
                worker = _MediaProbeJob(self, video.filepath, self.res_action.isChecked(), self.media_format_action.isChecked(), probe_enabled=self.ffprobe_available, thumb_enabled=self.ffmpeg_available)
                worker.signals.result.connect(self._on_async_probe_complete)
                self.thread_pool.start(worker)
                self._pending_probe_jobs += 1

        self.statusBar().showMessage(f"Queued {new_videos_added_count} new files for analysis. Total: {len(self.video_files)}.")
        self.logger.info(f"Queued {new_videos_added_count} new files for analysis (total now {len(self.video_files)}).")
        self.update_selection_counter()
        if self.file_table.rowCount() > 0 and not self.file_table.selectedItems():
            self.file_table.selectRow(0)

    @Slot(dict)
    def _on_async_probe_complete(self, payload: Dict[str, Any]):
        """Handle completion of async media probe.
        payload keys: filepath, media_info, thumbnail_path
        """
        filepath = payload.get('filepath')
        # Collect issues (do not show dialog inside worker thread)
        if payload.get('errors'):
            self._batch_background_errors.extend(payload['errors'])
        if payload.get('warnings'):
            self._batch_background_warnings.extend(payload['warnings'])
        ffmpeg_missing = payload.get('ffmpeg_missing', False)
        ffprobe_missing = payload.get('ffprobe_missing', False)
        for row in range(self.file_table.rowCount()):
            item = self.file_table.item(row, self.COL_ORIGINAL)
            if not item:
                continue
            fp = item.data(Qt.ItemDataRole.UserRole)
            if fp == filepath:
                video = self._get_video_for_row(row)
                if not video:
                    return
                media_info = payload.get('media_info', {})
                thumb = payload.get('thumbnail_path')
                # Update video object
                video.media_info.update(media_info)
                if thumb:
                    video.thumbnail_path = thumb
                # Derive resolution if possible
                if media_info.get('width', 0) and media_info.get('height', 0):
                    if self.res_action.isChecked():
                        res_str = self.get_standard_resolution(media_info['width'], media_info['height'])
                    else:
                        res_str = f"{media_info['height']}p"
                    video.media_info['resolution'] = res_str
                    self.file_table.item(row, self.COL_RESOLUTION).setText(res_str)
                # Update duration
                if 'duration' in media_info:
                    self.file_table.item(row, self.COL_DURATION).setText(media_info.get('duration', 'Unknown'))
                # Update media format
                if 'media_format' in media_info:
                    self.file_table.item(row, self.COL_MEDIA_FORMAT).setText(media_info.get('media_format', 'UNK'))
                # Refresh preview filename if we have enough data
                self.update_preview_for_item(row, video)
                # Refresh thumbnail if visible selection
                if self.file_table.selectionModel().isRowSelected(row):
                    self.on_file_select_table()
                break
        # Decrement counter; on completion show aggregate summary & missing tool notice once
        self._pending_probe_jobs = max(0, self._pending_probe_jobs - 1)
        if ffmpeg_missing or ffprobe_missing:
            self.handle_backend_tool_availability(ffmpeg_missing, ffprobe_missing)
        if self._pending_probe_jobs == 0:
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
        self.file_table.selectAll()

    def select_no_files(self):
        self.file_table.clearSelection()

    def remove_selected_files(self):
        selected_rows = sorted(list(set(index.row() for index in self.file_table.selectionModel().selectedRows())), reverse=True)
        if not selected_rows:
            QMessageBox.information(self, "Info", "No files selected for removal.")
            return
        
        for row in selected_rows:
            del self.video_files[row]
            self.file_table.removeRow(row)
        
        self.update_selection_counter()
        self._update_empty_state()
        self.statusBar().showMessage(f"Removed {len(selected_rows)} files. {self.file_table.rowCount()} files remaining.")

    def _add_video_to_table(self, video: VideoFile):
        row = self.file_table.rowCount()
        self.file_table.insertRow(row)
        
        def create_item(text, editable=False, data_role_val=None, align=None):
            item = QTableWidgetItem(str(text))
            if not editable:
                item.setFlags(item.flags() & ~Qt.ItemFlag.ItemIsEditable)
            if data_role_val is not None:
                item.setData(Qt.ItemDataRole.UserRole, data_role_val)
            if align is not None:
                item.setTextAlignment(align)
            return item

        self.file_table.setItem(row, self.COL_ORIGINAL, create_item(video.filename, data_role_val=video.filepath))
        self.file_table.setItem(row, self.COL_MOVIE, create_item(video.movie_name, editable=True))
        self.file_table.setItem(row, self.COL_YEAR, create_item(video.year, editable=True, align=Qt.AlignmentFlag.AlignCenter))
        self.file_table.setItem(row, self.COL_RESOLUTION, create_item(video.media_info.get('resolution', ''), align=Qt.AlignmentFlag.AlignCenter))
        self.file_table.setItem(row, self.COL_SOURCE, create_item(video.source, editable=True))
        self.file_table.setItem(row, self.COL_MEDIA_FORMAT, create_item(video.media_info.get('media_format', 'UNK'), align=Qt.AlignmentFlag.AlignCenter))
        self.file_table.setItem(row, self.COL_HEROINES, create_item(", ".join(video.heroines), editable=True))
        self.file_table.setItem(row, self.COL_SCENE, create_item(video.scene_tag, editable=True))
        self.file_table.setItem(row, self.COL_DURATION, create_item(video.media_info.get('duration', 'Unknown'), align=Qt.AlignmentFlag.AlignCenter))
        self.file_table.setItem(row, self.COL_NEW_NAME, create_item(video.new_filename))
        self._update_empty_state()


    def load_heroine_codes(self, filename='heroine_codes.json') -> Dict[str, Dict[str, Any]]:
        try:
            with open(filename, 'r', encoding='utf-8') as f:
                data = json.load(f)
            return {k: v for k, v in data.items() if isinstance(v, dict) and 'code' in v}
        except (FileNotFoundError, json.JSONDecodeError):
            return {}

    def load_history(self) -> List[Dict[str, Any]]:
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
            self.heroine_data, self, tmdb_cache=getattr(self, "tmdb_cache", None))
        if dialog.exec() == QDialog.DialogCode.Accepted:
            # The dialog owns persistence.  Assign only after its atomic write
            # succeeded, so Cancel (and a failed Save) cannot touch the parent.
            self.heroine_data = copy.deepcopy(dialog.heroine_data)
            self.heroine_names = sorted(list(self.heroine_data.keys()))
            for row in range(self.file_table.rowCount()):
                heroine_cell = self.file_table.cellWidget(row, self.COL_HEROINES)
                if isinstance(heroine_cell, CommaSeparatedCompleterLineEdit):
                    heroine_cell.autocomplete_list = self.heroine_names
                    heroine_cell.heroine_data = self.heroine_data
            for _w in (getattr(self, "heroines_edit", None),
                       getattr(self, "bulk_heroines_edit", None)):
                if _w is not None:
                    _w.heroine_data = self.heroine_data
                    _w.heroine_names = self.heroine_names
            # A selected TMDB person is deliberately not enriched until Save:
            # cancelling management must not mutate the offline cache either.
            for name, data in self.heroine_data.items():
                tid = data.get("tmdb_id")
                if tid:
                    self._enrich_tmdb_cache(name, int(tid), "")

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
        self.heroine_names = sorted(self.heroine_data.keys())
        for _w in (getattr(self, "heroines_edit", None),
                   getattr(self, "bulk_heroines_edit", None)):
            if _w is not None:
                _w.heroine_data = self.heroine_data
                _w.heroine_names = self.heroine_names
        # Fetch the full record + photo into the local cache (background).
        if person.get("source") != "cache":
            self._enrich_tmdb_cache(name, tid, person.get("known_for") or "")

    def _enrich_tmdb_cache(self, name: str, tid: int, known_for: str):
        if not tmdb.has_token() or getattr(self, "tmdb_cache", None) is None:
            return
        # Skip if already cached locally
        try:
            if self.tmdb_cache.find_by_id(int(tid)) is not None:
                return
        except Exception:
            pass
        token = tmdb.get_token()
        import threading
        def work():
            try:
                details = tmdb.get_person_details(tid, token)
                photo = tmdb.download_photo(details.get("profile_path"),
                                            tmdb.PHOTO_DIR, tmdb_id=tid)
                rec = tmdb.person_from_details(details, known_for=known_for,
                                               local_photo=photo)
                self.tmdb_cache.save(rec)
            except Exception as e:
                print(f"TMDB cache enrich failed for {name}: {e}")
        threading.Thread(target=work, daemon=True).start()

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
                self, "Select Video Files", self.last_selected_dir,
                f"Video Files ({' '.join(['*' + ext for ext in VIDEO_EXTS])});;All Files (*.*)"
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
        try:
            path_hash = hashlib.sha256(video.filepath.encode('utf-8')).hexdigest()
            thumbnail_filename = f"{path_hash}.jpg"
            thumbnail_filepath = os.path.join(self.thumbnail_cache_dir, thumbnail_filename)

            if os.path.exists(thumbnail_filepath):
                return thumbnail_filepath

            cmd = [
                FFMPEG_PATH, '-v', 'error', '-ss', '00:00:05', '-i', video.filepath,
                '-vframes', '1', '-q:v', '3', '-vf', 'scale=320:-1', thumbnail_filepath
            ]
            
            startupinfo = None
            if os.name == 'nt':
                startupinfo = subprocess.STARTUPINFO()
                startupinfo.dwFlags |= subprocess.STARTF_USESHOWWINDOW
                startupinfo.wShowWindow = subprocess.SW_HIDE

            subprocess.run(cmd, check=True, startupinfo=startupinfo, timeout=20)
            
            return thumbnail_filepath if os.path.exists(thumbnail_filepath) else None

        except (subprocess.CalledProcessError, subprocess.TimeoutExpired, FileNotFoundError) as e:
            # Suppress UI in background; central summary will inform user.
            self.logger.warning(f"Thumbnail generation failed for {video.filename}: {e}")
            return None
        except Exception as e:
            self.logger.exception(f"Unexpected thumbnail error for {video.filename}: {e}")
            return None

    def get_media_info(self, filepath: str) -> Dict[str, Any]:
        # Request full stream data to get side_data properly populated for Dolby Vision detection
        cmd = [
            FFPROBE_PATH, '-v', 'error', '-select_streams', 'v:0',
            '-show_entries', 'stream',
            '-show_entries', 'format=duration', '-of', 'json', filepath
        ]
        default_error_info = {'width': 0, 'height': 0, 'video_codec': 'N/A', 'duration': 'N/A', 'media_format': 'UNK'}
        
        startupinfo = None
        if os.name == 'nt':
            startupinfo = subprocess.STARTUPINFO()
            startupinfo.dwFlags |= subprocess.STARTF_USESHOWWINDOW
            startupinfo.wShowWindow = subprocess.SW_HIDE

        try:
            result = subprocess.run(cmd, capture_output=True, text=True, encoding='utf-8', errors='replace', check=True, startupinfo=startupinfo, timeout=15)
            if not result or not result.stdout:
                return default_error_info
            data = json.loads(result.stdout)
            if 'streams' in data and data['streams']:
                stream = data['streams'][0]
                info = {
                    'width': int(stream.get('width', 0)),
                    'height': int(stream.get('height', 0)),
                    'video_codec': stream.get('codec_name', 'N/A'),
                    'media_format': self.determine_media_format(stream.get('color_space'), stream.get('color_transfer'), stream.get('color_primaries'), stream.get('side_data_list', []), filepath)
                }
                duration_str = data.get('format', {}).get('duration')
                if duration_str:
                    try:
                        secs = float(duration_str)
                        if secs < 3600:
                            m, s = divmod(secs, 60)
                            info['duration'] = f"{int(m):02d}:{int(s):02d}"
                        else:
                            h, r = divmod(secs, 3600)
                            m, s = divmod(r, 60)
                            info['duration'] = f"{int(h):01d}:{int(m):02d}:{int(s):02d}"
                    except (ValueError, TypeError):
                        info['duration'] = "Unknown"
                else:
                    info['duration'] = "Unknown"
                return info
            return default_error_info
        except FileNotFoundError:
            # Suppress UI here; will be reported once via aggregation.
            return default_error_info
        except (subprocess.CalledProcessError, subprocess.TimeoutExpired, json.JSONDecodeError) as e:
            self.logger.warning(f"ffprobe failed for {os.path.basename(filepath)}: {e}")
            return default_error_info

    def determine_media_format(self, color_space: str, color_transfer: str, color_primaries: str, side_data_list: List[Dict], filepath: str) -> str:
        """Helper method to determine HDR format from ffprobe data."""
        # Check side_data_list for Dolby Vision metadata (most reliable)
        if side_data_list:
            for side_data in side_data_list:
                side_type = side_data.get('side_data_type', '')
                # Check for DOVI configuration record or other Dolby Vision indicators
                if 'DOVI' in side_type or 'dovi' in side_type.lower() or \
                   'Dolby' in side_type or 'dolby' in side_type.lower() or \
                   side_data.get('dv_profile') is not None:
                    return "DoVi"
        
        # Check filename for Dolby Vision indicators
        if re.search(r'\b(DoVi|DV|Dolby\.?Vision)\b', os.path.basename(filepath), re.IGNORECASE):
            return "DoVi"
        
        # Check color_transfer for HDR10/HLG
        if color_transfer and color_transfer.lower() in ['smpte2084', 'smpte-st-2084', 'pq', 'smpt2084']:
            if re.search(r'\bHDR10\+\b', os.path.basename(filepath), re.IGNORECASE): 
                return "HDR10+"
            return "HDR10"
        elif color_transfer and color_transfer.lower() in ['arib-std-b67', 'hlg']:
            return "HLG"
        
        # Fallback: check filename for generic HDR
        if re.search(r'\bHDR\b', os.path.basename(filepath), re.IGNORECASE):
            return "HDR"
        
        return "SDR"

    def get_standard_resolution(self, width: int, height: int) -> str:
        standard_resolutions: List[Tuple[int, int, str]] = [
            (7680, 4320, "4320p"), (3840, 2160, "2160p"), (2560, 1440, "1440p"),
            (1920, 1080, "1080p"), (1280, 720, "720p"),   (854, 480, "480p"),
            (640, 360, "360p"),
        ]
        if width == 0 or height == 0: return "Unknown"
        for std_w, std_h, lbl in standard_resolutions:
            if width == std_w and height == std_h: return lbl
        for std_w, std_h, lbl in standard_resolutions:
            if abs(width - std_w) <= 40:
                if (height <= std_h + 20 and height >= std_h * 0.70) or \
                   (height >= std_h - 20 and height <= std_h * 1.30) :
                    return lbl
        
        if height >= 3800: return "4320p"
        if height >= 1800: return "2160p"
        if height >= 1200: return "1440p"
        if height >= 1000: return "1080p"
        if height >= 680:  return "720p"
        if height >= 440:  return "480p"
        if height >= 320:  return "360p"
        return f"{height}p"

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
            return

        for editor in [self.movie_edit, self.year_edit, self.source_edit, self.heroines_edit, self.scene_tag_edit, self.action_btn]:
            editor.setEnabled(True)

        if selected_count == 1:
            # Single clip mode
            self.use_original_filename_as_scene_btn.setVisible(True)
            self.use_original_filename_as_scene_btn.setEnabled(True)
            self.bulk_use_original_for_scene_checkbox.setVisible(False)
            self.action_btn.setText("Update Selected Clip")
            self.action_btn.set_variant("commit")
            self.action_btn.set_vector_icon("check")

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
                self.update_preview_from_form()
        else:
            # Multi-clip bulk mode (2+ clips)
            self.use_original_filename_as_scene_btn.setVisible(False)
            self.bulk_use_original_for_scene_checkbox.setVisible(True)
            self.action_btn.setText(f"Apply to All {selected_count} Selected Clips")
            self.action_btn.set_variant("primary")
            self.action_btn.set_vector_icon("pencil")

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
                self.movie_edit.setText(list(movies)[0])
                self.movie_edit.setPlaceholderText("Movie or series title…")
            else:
                self.movie_edit.clear()
                self.movie_edit.setPlaceholderText("(Mixed — leave blank to keep)")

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
        if not video: return
        
        item = self.file_table.item(row, column)
        if not item: return
        new_value = item.text()

        changed = False
        if column == self.COL_MOVIE and video.movie_name != new_value:
            video.movie_name = new_value; changed = True
        elif column == self.COL_YEAR and video.year != new_value:
            if re.match(r'^(19[5-9]\d|20\d{2})?$', new_value) or not new_value:
                video.year = new_value; changed = True
            else:
                QMessageBox.warning(self, "Invalid Year", "Year must be 1950-2099 or empty.")
                self.file_table.blockSignals(True); item.setText(video.year); self.file_table.blockSignals(False)
        elif column == self.COL_SOURCE and video.source != new_value:
            video.source = new_value; changed = True
        elif column == self.COL_HEROINES:
            new_heroines = [h.strip() for h in new_value.split(',') if h.strip()]
            if video.heroines != new_heroines: video.heroines = new_heroines; changed = True
        elif column == self.COL_SCENE and video.scene_tag != new_value:
            video.scene_tag = new_value; changed = True
        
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

        heroine_list = [h.strip() for h in self.heroines_edit.text().split(',') if h.strip()]
        heroine_codes = self.match_heroines(heroine_list)
        
        new_filename = self.format_filename(
            self.movie_edit.text(), self.year_edit.text(),
            video.media_info.get('resolution', ''), self.source_edit.text(),
            heroine_codes, self.scene_tag_edit.text(), video.ext,
            video.media_info.get('media_format', '')
        )
        self._raw_preview_text = new_filename
        self.preview_label.setText(self._highlight_filename_syntax(new_filename))

    def _highlight_filename_syntax(self, filename: str) -> str:
        if not filename:
            return '<span style="color: palette(mid); font-style: italic;">No preview available</span>'
        
        is_dark = getattr(self, 'current_theme', 'light') == "dark"
        
        c_year = "#94a3b8" if is_dark else "#475569"
        c_spec = "#f59e0b" if is_dark else "#b45309"
        c_heroine = "#c084fc" if is_dark else "#7c3aed"
        c_ext = "#64748b" if is_dark else "#94a3b8"
        c_badge_bg = "rgba(245, 158, 11, 0.14)" if is_dark else "rgba(180, 83, 9, 0.10)"

        import html, re
        escaped = html.escape(filename)

        # 1. Bracketed technical specs: [2160p HDR WEB-DL]
        escaped = re.sub(
            r'\[(.*?)\]',
            rf'<span style="background-color: {c_badge_bg}; color: {c_spec}; font-weight: 600; padding: 1px 5px; border-radius: 4px;">[\1]</span>',
            escaped
        )

        # 2. Year tags: (2024) or .2024.
        escaped = re.sub(r'\((\d{4})\)', rf'(<span style="color: {c_year}; font-weight: 600;">\1</span>)', escaped)
        escaped = re.sub(r'\.(\d{4})\.', rf'.<span style="color: {c_year}; font-weight: 600;">\1</span>.', escaped)

        # 3. TMDB and heroine tags: TMDB12345 or code identifiers
        escaped = re.sub(r'(TMDB\d+)', rf'<span style="color: {c_heroine}; font-weight: 600;">\1</span>', escaped, flags=re.IGNORECASE)

        # 4. Extension: .mp4, .mkv
        escaped = re.sub(r'(\.[a-zA-Z0-9]{3,4})$', rf'<span style="color: {c_ext};">\1</span>', escaped)

        # 5. Insert zero-width break opportunities (&#8203;) after delimiters outside HTML tags
        # so Qt's rich text layout engine can wrap filenames with dots/hyphens across multiple lines
        parts = re.split(r'(<[^>]+>)', escaped)
        for i in range(len(parts)):
            if not parts[i].startswith('<'):
                parts[i] = re.sub(r'([.\-_\]\)])', r'\1&#8203;', parts[i])
                def break_long(m):
                    chk = m.group(0)
                    return '&#8203;'.join(chk[j:j+12] for j in range(0, len(chk), 12))
                parts[i] = re.sub(r'[a-zA-Z0-9]{14,}', break_long, parts[i])
        escaped = ''.join(parts)

        return f'<div style="font-family: Consolas, monospace; font-size: 8.5pt; line-height: 1.45; word-break: break-all; overflow-wrap: anywhere; word-wrap: break-word;">{escaped}</div>'

    @Slot()
    def apply_unified_edits(self):
        selected_rows = self.file_table.selectionModel().selectedRows() if self.file_table.selectionModel() else []
        if not selected_rows:
            QMessageBox.information(self, "Info", "No file selected to update.")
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
        if not video: return

        video.movie_name = self.movie_edit.text()
        video.year = self.year_edit.text()
        video.source = self.source_edit.text()
        video.heroines = [h.strip() for h in self.heroines_edit.text().split(',') if h.strip()]
        video.scene_tag = self.scene_tag_edit.text()
        
        heroine_codes = self.match_heroines(video.heroines)
        video.new_filename = self.format_filename(
            video.movie_name, video.year, video.media_info.get('resolution', ''), video.source,
            heroine_codes, video.scene_tag, video.ext, video.media_info.get('media_format', '')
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
        if not video: return

        self.scene_tag_edit.setText(video.original_basename_no_ext)

    def match_heroines(self, input_names: List[str]) -> List[str]:
        # Single source of truth lives in rename_logic; the TMDB cache
        # is consulted first so identified actresses resolve offline.
        return rename_logic.match_heroines(
            input_names, self.heroine_data, getattr(self, "tmdb_cache", None))


    def format_filename(self, movie: str, year: Any, resolution: str, source: str, 
                        heroine_codes: List[str], scene_tag: str, ext: str, media_format: str = "") -> str:
        def sanitize(text: Any, default_val: str = "UNK", is_movie_title: bool = False, allow_space=False, max_len: Optional[int] = None) -> str:
            text_str = str(text) if text is not None else ""
            if not text_str.strip():
                return default_val if not (is_movie_title and not text_str) else ""

            text_str = re.sub(r'[<>:"/\\|?*]', '', text_str)
            text_str = text_str.replace('&', 'and')

            if is_movie_title:
                text_str = re.sub(r'\s+', '.', text_str.strip())
            elif allow_space:
                text_str = text_str.strip()
            else:
                text_str = re.sub(r'\s+', '', text_str.strip())

            if max_len and len(text_str) > max_len:
                text_str = text_str[:max_len]

            return text_str if text_str else default_val

        movie_clean = sanitize(movie, "MovieName", is_movie_title=True)
        year_clean = sanitize(year if year else "XXXX", "Year", max_len=4)
        res_clean = sanitize(resolution if resolution and resolution.strip() else "Res", "Res", max_len=10)
        source_clean = sanitize(source.upper() if source and source.strip() else "SRC", "SRC", max_len=10)
        
        heroine_part = "".join(sorted(list(set(h.strip().upper() for h in heroine_codes if h.strip()))))
        if not heroine_part: heroine_part = "HN0"
        
        scene_clean = sanitize(scene_tag, "", allow_space=True)
        scene_part = ""
        if scene_clean:
            scene_part = "." + re.sub(r'[\s.]+', '.', scene_clean).strip('.')
        
        media_format_part = ""
        if self.media_format_action.isChecked() and media_format and media_format.upper() not in ["UNK", "SDR", ""]:
            media_format_part = "." + sanitize(media_format.upper(), max_len=10)

        ext_lower = (ext if ext.startswith('.') else '.' + ext).lower()
        
        parts = [part for part in [movie_clean, year_clean, res_clean, source_clean + media_format_part, heroine_part] if part]
        filename_base = ".".join(parts)
        
        filename_final = filename_base + scene_part + ext_lower
        
        filename_final = re.sub(r'\.+', '.', filename_final).strip('.')
        if not filename_final.endswith(ext_lower):
            base, _ = os.path.splitext(filename_final)
            filename_final = base + ext_lower

        # Reserved device name protection (windows) – operate on base (without extension)
        base_no_ext, ext_part = os.path.splitext(filename_final)
        if base_no_ext.upper() in WINDOWS_RESERVED_NAMES:
            filename_final = base_no_ext + "_FILE" + ext_part
        # Avoid trailing dot/space (Windows invalid)
        filename_final = filename_final.rstrip(' .')
        if not filename_final:
            filename_final = "RENAMED" + ext_lower
        return filename_final

    @Slot()
    def rename_files(self):
        files_to_rename_data = []
        selected_indices = self.file_table.selectionModel().selectedRows()
        selected_rows = [index.row() for index in selected_indices]

        if not selected_rows:
            QMessageBox.information(self, "Info", "No files selected for renaming.")
            return
        
        for row_idx in selected_rows:
            if row_idx < 0 or row_idx >= len(self.video_files):
                continue
            
            video = self.video_files[row_idx]
            video.movie_name = self.file_table.item(row_idx, self.COL_MOVIE).text()
            video.year = self.file_table.item(row_idx, self.COL_YEAR).text()
            video.source = self.file_table.item(row_idx, self.COL_SOURCE).text()
            video.heroines = [h.strip() for h in self.file_table.item(row_idx, self.COL_HEROINES).text().split(',') if h.strip()]
            video.scene_tag = self.file_table.item(row_idx, self.COL_SCENE).text()
                    
            heroine_codes = self.match_heroines(video.heroines)
            new_filename = self.format_filename(
                video.movie_name, video.year, video.media_info.get('resolution', ''),
                video.source, heroine_codes, video.scene_tag, video.ext,
                video.media_info.get('media_format', '')
            )
            
            dst_path = os.path.join(video.directory, new_filename)
            if os.path.normpath(video.filepath) != os.path.normpath(dst_path):
                files_to_rename_data.append({
                    'video': video, 'dst_path': dst_path, 'row': row_idx
                })

        if not files_to_rename_data:
            QMessageBox.information(self, "Info", "No files checked or no changes needed.")
            return

        # Optional: if invoked from plan dialog with prepared list, skip confirmation handled upstream
        if not getattr(self, '_skip_rename_confirmation_once', False):
            reply = QMessageBox.question(self, "Confirm Rename", 
                                       f"Are you sure you want to rename {len(files_to_rename_data)} files?",
                                       QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No)
            if reply == QMessageBox.StandardButton.No:
                return
        else:
            # consume flag
            self._skip_rename_confirmation_once = False
        successful_renames = 0
        safety_adjustments = 0
        path_too_long_skips = 0
        current_rename_batch_ops = []
        self.file_table.blockSignals(True)

        for data in files_to_rename_data:
            video, dst_path, row = data['video'], data['dst_path'], data['row']
            src_path = video.filepath
            try:
                final_dst_path = dst_path
                if os.path.exists(dst_path):
                    strategy = getattr(self, 'collision_strategy', 'ask')
                    if strategy == 'ask':
                        overwrite_reply = QMessageBox.warning(
                            self, "File Exists", f"File '{os.path.basename(dst_path)}' already exists.\nOverwrite?",
                            QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No | QMessageBox.StandardButton.Cancel,
                            QMessageBox.StandardButton.No
                        )
                        if overwrite_reply == QMessageBox.StandardButton.No:
                            continue
                        elif overwrite_reply == QMessageBox.StandardButton.Cancel:
                            self.file_table.blockSignals(False)
                            return
                    elif strategy == 'skip':
                        continue
                    elif strategy == 'suffix':
                        base, ext = os.path.splitext(dst_path)
                        counter = 1
                        while os.path.exists(final_dst_path):
                            final_dst_path = f"{base} ({counter}){ext}"
                            counter += 1
                        if final_dst_path != dst_path:
                            # Count as collision resolved
                            pass
                    elif strategy == 'overwrite':
                        pass  # proceed without prompt

                # Path length guard (Windows typical MAX_PATH 260; allow margin). If exceeded, truncate base safely.
                if len(final_dst_path) > MAX_PATH_LEN:
                    base_dir = os.path.dirname(final_dst_path)
                    base_name = os.path.basename(final_dst_path)
                    name_no_ext, extn = os.path.splitext(base_name)
                    allowed_len = MAX_PATH_LEN - len(base_dir) - len(extn) - 1
                    if allowed_len < 10:
                        path_too_long_skips += 1
                        raise OSError("Destination path exceeds length limit and cannot be truncated safely.")
                    truncated = name_no_ext[:allowed_len]
                    candidate = os.path.join(base_dir, truncated + extn)
                    final_dst_path = candidate
                    safety_adjustments += 1
                shutil.move(src_path, final_dst_path)
                self.logger.info(f"Renamed: {os.path.basename(src_path)} -> {os.path.basename(final_dst_path)}")

                current_rename_batch_ops.append({
                    'src': src_path, 'dst': final_dst_path,
                    'original_name': os.path.basename(src_path), 'new_name': os.path.basename(final_dst_path)
                })

                video.filepath = final_dst_path
                video.filename = os.path.basename(final_dst_path)

                # Generate NFO file if enabled in settings
                if self.generate_nfo:
                    try:
                        video_data_for_nfo = {
                            "title": f"{video.movie_name} - {video.scene_tag}", "year": video.year,
                            "plot": f"{video.scene_tag} scene featuring {', '.join(video.heroines)}",
                            "tags": [tag for tag in [video.scene_tag, video.source, video.media_info.get('resolution', '')] if tag],
                            "actresses": video.heroines,
                        }
                        save_nfo(video_data_for_nfo, video.filepath)
                    except Exception as nfo_e:
                        QMessageBox.warning(self, "NFO Error", f"Could not generate .nfo for {video.filename}:\n{nfo_e}")

                video.original_basename_no_ext = os.path.splitext(video.filename)[0]

                self.file_table.item(row, self.COL_ORIGINAL).setText(video.filename)
                self.file_table.item(row, self.COL_ORIGINAL).setData(Qt.ItemDataRole.UserRole, video.filepath)
                self.file_table.item(row, self.COL_NEW_NAME).setText("")

                successful_renames += 1

            except Exception as e:
                QMessageBox.critical(self, "Rename Error", f"Failed to rename {os.path.basename(src_path)}:\n{str(e)}")
                self.logger.error(f"Rename failed for {src_path}: {e}")
                current_rename_batch_ops.append({
                    'src': src_path, 'dst': '', 'original_name': os.path.basename(src_path), 'new_name': '', 'error': str(e)
                })

        self.file_table.blockSignals(False)

        if successful_renames > 0:
            self.rename_history.append({
                'timestamp': datetime.now().isoformat(), 'renames': current_rename_batch_ops,
                'safety_adjustments': safety_adjustments,
                'path_too_long_skips': path_too_long_skips
            })
            self.save_history()
            msg = f"Renamed {successful_renames}/{len(files_to_rename_data)}"
            if safety_adjustments:
                msg += f" (adjusted {safety_adjustments})"
            if path_too_long_skips:
                msg += f" (skipped {path_too_long_skips} too-long)"
            self.statusBar().showMessage(msg)
            if self.file_table.selectionModel().hasSelection():
                self.on_file_select_table()
        else:
            self.statusBar().showMessage("No files were renamed.")
        self.logger.info(f"Batch rename complete: success={successful_renames}, total={len(files_to_rename_data)}, adjustments={safety_adjustments}, too_long_skips={path_too_long_skips}")

        # Build & show summary dialog (always show if action attempted)
        summary_ops = []
        collisions_resolved = 0
        errors = []
        original_name_set = {os.path.basename(op['src']) for op in current_rename_batch_ops if op.get('src')}
        renamed_name_set = {os.path.basename(op['dst']) for op in current_rename_batch_ops if op.get('dst')}
        for op in current_rename_batch_ops:
            status_tokens = []
            if op.get('error'):
                status_tokens.append('error')
                errors.append(f"{op.get('original_name')}: {op.get('error')}")
            else:
                status_tokens.append('renamed')
            summary_ops.append({
                'src': op.get('src'),
                'dst': op.get('dst'),
                'original_name': op.get('original_name'),
                'new_name': op.get('new_name'),
                'status': ",".join(status_tokens)
            })
        summary_payload = {
            'total_considered': len(files_to_rename_data),
            'renamed': successful_renames,
            'skipped': len(files_to_rename_data) - successful_renames,
            'collisions': collisions_resolved,
            'safety_adjustments': safety_adjustments,
            'path_too_long_skips': path_too_long_skips,
            'errors_count': len(errors),
            'errors': errors,
            'operations': summary_ops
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
        rows = []
        target_rows: List[int]
        if only_selected and self.file_table.selectionModel().hasSelection():
            target_rows = [idx.row() for idx in self.file_table.selectionModel().selectedRows()]
        else:
            target_rows = list(range(self.file_table.rowCount()))
        seen_new_names = set()
        plan: List[Dict[str, Any]] = []
        for row in target_rows:
            video = self._get_video_for_row(row)
            if not video:
                continue
            # Recompute heroine codes & proposed name (mirrors rename_files logic)
            heroine_codes = self.match_heroines(video.heroines)
            proposed = self.format_filename(
                video.movie_name, video.year, video.media_info.get('resolution', ''), video.source,
                heroine_codes, video.scene_tag, video.ext, video.media_info.get('media_format', '')
            )
            current_path = video.filepath
            dst_path = os.path.join(video.directory, proposed)
            status = "unchanged" if os.path.normpath(current_path) == os.path.normpath(dst_path) else "will-rename"
            if status == "will-rename" and os.path.exists(dst_path):
                status = "exists"
            if proposed in seen_new_names and status != "unchanged":
                status = status + ", duplicate-name"
            seen_new_names.add(proposed)
            plan.append({
                'row': row,
                'original_name': os.path.basename(current_path),
                'proposed_name': proposed,
                'status': status,
                'src_path': current_path,
                'dst_path': dst_path,
                'video': video
            })
        return plan

    @Slot()
    def show_dry_run_dialog(self):
        plan = self.build_rename_plan(True)
        if not plan:
            QMessageBox.information(self, "Dry Run", "No files available to plan.")
            return
        dialog = RenamePlanDialog(plan, self)
        if dialog.exec() == QDialog.DialogCode.Accepted and dialog.execute_plan:
            # Prepare a filtered list of plan entries that should rename
            selected_plan = [p for p in plan if p['status'].startswith('will-rename') or 'exists' in p['status'] or 'duplicate-name' in p['status']]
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
        if not self.video_files: return
        
        self.file_table.blockSignals(True)
        for row in range(self.file_table.rowCount()):
            video = self._get_video_for_row(row)
            if video and 'width' in video.media_info and 'height' in video.media_info and \
               video.media_info['width'] > 0 and video.media_info['height'] > 0:
                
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
            if not video: continue

            item_changed_in_row = False
            if movie and video.movie_name != movie: video.movie_name = movie; self.file_table.item(row, self.COL_MOVIE).setText(movie); item_changed_in_row = True
            if year and video.year != year: video.year = year; self.file_table.item(row, self.COL_YEAR).setText(year); item_changed_in_row = True
            if source and video.source != source: video.source = source; self.file_table.item(row, self.COL_SOURCE).setText(source); item_changed_in_row = True
            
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
            self.statusBar().showMessage("No files loaded to preview."); return
        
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
            video.movie_name, video.year, video.media_info.get('resolution', ''), video.source,
            heroine_codes, video.scene_tag, video.ext, video.media_info.get('media_format', '')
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
        if not (0 <= history_index < len(self.rename_history)): return

        entry = self.rename_history[history_index]
        success_count = 0
        failed_details = []
        
        for rename_op in reversed(entry['renames']):
            src, dst = rename_op['src'], rename_op['dst']
            try:
                if os.path.exists(dst):
                    if not os.path.exists(src):
                        shutil.move(dst, src)
                        success_count += 1
                    else:
                        failed_details.append(f"Original path '{os.path.basename(src)}' exists.")
                else:
                    failed_details.append(f"File '{os.path.basename(dst)}' not found.")
            except Exception as e:
                failed_details.append(f"Error undoing '{os.path.basename(dst)}': {e}")
        
        if failed_details:
            QMessageBox.warning(self, "Undo Report", f"Successfully undid {success_count} renames.\nIssues:\n- " + "\n- ".join(failed_details))

        if success_count > 0:
            self.rename_history.pop(history_index)
            self.save_history()
            self.statusBar().showMessage(f"Successfully undid {success_count} files.")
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


# --- Manage Actresses Dialog ---
from actress_manager_dialog import ManageActressesDialog


# --- Rename History Dialog ---
class RenameHistoryDialog(QDialog):
    def __init__(self, history_data: List[Dict[str, Any]], undo_callback, parent: Optional[QWidget] = None):
        super().__init__(parent)
        self.setWindowTitle("Rename History & Undo")
        self.setMinimumSize(750, 550)
        self.history_data = history_data
        self.undo_callback = undo_callback

        main_layout = QVBoxLayout(self)
        splitter = QSplitter(Qt.Orientation.Horizontal)
        main_layout.addWidget(splitter, 1)

        summary_container = QWidget()
        summary_layout = QVBoxLayout(summary_container)
        summary_layout.setContentsMargins(0,0,0,0)
        summary_layout.addWidget(QLabel("<b>Rename Batches:</b>"))
        self.summary_table = QTableWidget()
        self.summary_table.setColumnCount(2)
        self.summary_table.setHorizontalHeaderLabels(["Date & Time", "# Files"])
        self.summary_table.setSelectionBehavior(QTableWidget.SelectionBehavior.SelectRows)
        self.summary_table.setSelectionMode(QTableWidget.SelectionMode.SingleSelection)
        self.summary_table.setEditTriggers(QTableWidget.EditTrigger.NoEditTriggers)
        self.summary_table.horizontalHeader().setSectionResizeMode(0, QHeaderView.ResizeMode.Stretch)
        self.summary_table.horizontalHeader().setSectionResizeMode(1, QHeaderView.ResizeMode.ResizeToContents)
        self.summary_table.verticalHeader().setVisible(False)
        summary_layout.addWidget(self.summary_table)
        splitter.addWidget(summary_container)

        details_container = QWidget()
        details_layout = QVBoxLayout(details_container)
        details_layout.setContentsMargins(0,0,0,0)
        details_layout.addWidget(QLabel("<b>Batch Details:</b>"))
        self.details_text = QTextEdit()
        self.details_text.setReadOnly(True)
        self.details_text.setLineWrapMode(QTextEdit.LineWrapMode.WidgetWidth)
        details_layout.addWidget(self.details_text)
        splitter.addWidget(details_container)
        splitter.setSizes([250, 500])

        self.button_box = QDialogButtonBox()
        self.undo_button = self.button_box.addButton("Undo Selected Batch", QDialogButtonBox.ButtonRole.ActionRole)
        # Icon will be inherited or can be set thematically if needed
        self.undo_button.setEnabled(False)
        self.button_box.addButton(QDialogButtonBox.StandardButton.Close)
        main_layout.addWidget(self.button_box)

        self.button_box.rejected.connect(self.reject)
        self.undo_button.clicked.connect(self.on_undo_clicked)
        self.summary_table.itemSelectionChanged.connect(self.on_history_select)
        
        self.populate_summary_table()
        if self.summary_table.rowCount() > 0:
            self.summary_table.selectRow(0)

    def populate_summary_table(self):
        self.summary_table.setRowCount(0)
        for idx, entry in enumerate(reversed(self.history_data)): 
            original_index = len(self.history_data) - 1 - idx
            try:
                ts_obj = datetime.fromisoformat(entry['timestamp'])
                ts_str = ts_obj.strftime('%Y-%m-%d %H:%M:%S')
            except (ValueError, TypeError):
                ts_str = entry.get('timestamp', "Invalid Date")
            
            num_files = len(entry.get('renames', []))
            
            row_pos = self.summary_table.rowCount()
            self.summary_table.insertRow(row_pos)
            
            ts_item = QTableWidgetItem(ts_str)
            ts_item.setData(Qt.ItemDataRole.UserRole, original_index)
            self.summary_table.setItem(row_pos, 0, ts_item)
            self.summary_table.setItem(row_pos, 1, QTableWidgetItem(str(num_files)))

    @Slot()
    def on_history_select(self):
        selected_items = self.summary_table.selectedItems()
        if not selected_items:
            self.details_text.clear()
            self.undo_button.setEnabled(False)
            return

        history_index_item = self.summary_table.item(self.summary_table.currentRow(), 0)
        if not history_index_item: return

        history_index = history_index_item.data(Qt.ItemDataRole.UserRole)
        if not isinstance(history_index, int) or not (0 <= history_index < len(self.history_data)):
             self.details_text.setHtml("<font color='red'>Error: Invalid index.</font>")
             self.undo_button.setEnabled(False)
             return
        
        entry = self.history_data[history_index]
        details_lines = [f"<b>Timestamp:</b> {entry.get('timestamp', 'N/A')}<br>"]
        for op in entry.get('renames', []):
            details_lines.append(f"<code>{os.path.basename(op.get('src','?'))}</code> → <code>{os.path.basename(op.get('dst','?'))}</code><br>")
        
        self.details_text.setHtml("".join(details_lines))
        self.undo_button.setEnabled(True)

    @Slot()
    def on_undo_clicked(self):
        selected_items = self.summary_table.selectedItems()
        if not selected_items: return
        
        history_index_item = self.summary_table.item(self.summary_table.currentRow(), 0)
        history_index = history_index_item.data(Qt.ItemDataRole.UserRole)
        
        reply = QMessageBox.question(self, "Confirm Undo", "Are you sure you want to undo this batch?",
                                     QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
                                     QMessageBox.StandardButton.No)
        if reply == QMessageBox.StandardButton.Yes:
            self.undo_callback(history_index)
            self.accept()

# --- Dry-Run Rename Plan Dialog ---
class RenamePlanDialog(QDialog):
    def __init__(self, plan: List[Dict[str, Any]], parent: Optional[QWidget] = None):
        super().__init__(parent)
        self.setWindowTitle("Dry-Run Rename Plan")
        self.setMinimumSize(900, 500)
        self.plan = plan
        self.execute_plan = False

        layout = QVBoxLayout(self)
        summary_label = QLabel(self._build_summary_html())
        summary_label.setTextFormat(Qt.TextFormat.RichText)
        layout.addWidget(summary_label)

        self.table = QTableWidget()
        self.table.setColumnCount(4)
        self.table.setHorizontalHeaderLabels(["Original", "Proposed", "Status", "Destination Path"])
        self.table.verticalHeader().setVisible(False)
        self.table.setSelectionBehavior(QTableWidget.SelectionBehavior.SelectRows)
        self.table.setEditTriggers(QTableWidget.EditTrigger.NoEditTriggers)
        header = self.table.horizontalHeader()
        header.setSectionResizeMode(0, QHeaderView.ResizeMode.Stretch)
        header.setSectionResizeMode(1, QHeaderView.ResizeMode.Stretch)
        header.setSectionResizeMode(2, QHeaderView.ResizeMode.ResizeToContents)
        header.setSectionResizeMode(3, QHeaderView.ResizeMode.Stretch)
        layout.addWidget(self.table, 1)
        self.populate_table()

        button_box = QDialogButtonBox()
        self.export_btn = button_box.addButton("Export Plan", QDialogButtonBox.ButtonRole.ActionRole)
        self.rename_now_btn = button_box.addButton("Rename Now", QDialogButtonBox.ButtonRole.AcceptRole)
        button_box.addButton(QDialogButtonBox.StandardButton.Close)
        layout.addWidget(button_box)

        self.export_btn.clicked.connect(self.export_plan)
        self.rename_now_btn.clicked.connect(self._accept_and_execute)
        button_box.rejected.connect(self.reject)

    def _build_summary_html(self) -> str:
        total = len(self.plan)
        will = sum(1 for p in self.plan if p['status'].startswith('will-rename'))
        unchanged = sum(1 for p in self.plan if p['status'] == 'unchanged')
        exists = sum(1 for p in self.plan if 'exists' in p['status'])
        dup = sum(1 for p in self.plan if 'duplicate-name' in p['status'])
        return (f"<b>Total:</b> {total} &nbsp; | &nbsp; <b>Will Rename:</b> {will} &nbsp; | &nbsp; "
                f"<b>Unchanged:</b> {unchanged} &nbsp; | &nbsp; <b>Exists:</b> {exists} &nbsp; | &nbsp; "
                f"<b>Duplicates:</b> {dup}")

    def populate_table(self):
        self.table.setRowCount(0)
        for entry in self.plan:
            row = self.table.rowCount()
            self.table.insertRow(row)
            self.table.setItem(row, 0, QTableWidgetItem(entry['original_name']))
            self.table.setItem(row, 1, QTableWidgetItem(entry['proposed_name']))
            status_item = QTableWidgetItem(entry['status'])
            if entry['status'] == 'unchanged':
                status_item.setForeground(QColor('#888888'))
            elif 'exists' in entry['status'] or 'duplicate' in entry['status']:
                status_item.setForeground(QColor('#c0392b'))
            else:
                status_item.setForeground(QColor('#27ae60'))
            self.table.setItem(row, 2, status_item)
            self.table.setItem(row, 3, QTableWidgetItem(entry['dst_path']))

    def export_plan(self):
        path, _ = QFileDialog.getSaveFileName(self, "Export Rename Plan", "rename_plan.csv", "CSV Files (*.csv);;All Files (*.*)")
        if not path:
            return
        try:
            import csv
            with open(path, 'w', newline='', encoding='utf-8') as f:
                writer = csv.writer(f)
                writer.writerow(["row", "original", "proposed", "status", "src_path", "dst_path"])
                for p in self.plan:
                    writer.writerow([p['row'], p['original_name'], p['proposed_name'], p['status'], p['src_path'], p['dst_path']])
            QMessageBox.information(self, "Export", "Plan exported successfully.")
        except Exception as e:
            QMessageBox.warning(self, "Export Error", f"Could not export plan: {e}")

    def _accept_and_execute(self):
        self.execute_plan = True
        self.accept()
# --- Async Worker Infrastructure ---
class _MediaProbeSignals(QObject):
    result = Signal(dict)  # { filepath, media_info, thumbnail_path }

class _MediaProbeJob(QRunnable):
    def __init__(self, app_ref: ClipRenamerApp, filepath: str, use_standard_res: bool, include_media_format: bool, probe_enabled: bool = True, thumb_enabled: bool = True):
        super().__init__()
        self.app_ref = app_ref
        self.filepath = filepath
        self.use_standard_res = use_standard_res
        self.include_media_format = include_media_format
        self.probe_enabled = probe_enabled
        self.thumb_enabled = thumb_enabled
        self.signals = _MediaProbeSignals()

    def run(self):
        errors: List[str] = []
        warnings: List[str] = []
        ffmpeg_missing = False
        ffprobe_missing = False
        # Media info
        if self.probe_enabled:
            media_info = self.app_ref.get_media_info(self.filepath)
            if media_info.get('width', 0) == 0 and media_info.get('height', 0) == 0 and media_info.get('video_codec') == 'N/A':
                ffprobe_missing = not self.app_ref.ffprobe_available
                if ffprobe_missing:
                    warnings.append(f"Probe failed for {os.path.basename(self.filepath)}")
        else:
            media_info = {'width': 0, 'height': 0, 'video_codec': 'N/A', 'duration': 'N/A', 'media_format': 'UNK'}
        # Thumbnail
        thumb = None
        if self.thumb_enabled:
            thumb = self.app_ref.generate_thumbnail_for_video(VideoFile(self.filepath))
            if not thumb and self.app_ref.ffmpeg_available:
                warnings.append(f"Thumbnail generation failed for {os.path.basename(self.filepath)}")
            if not self.app_ref.ffmpeg_available:
                ffmpeg_missing = True
        else:
            ffmpeg_missing = not self.app_ref.ffmpeg_available
        payload = {
            'filepath': self.filepath,
            'media_info': media_info,
            'thumbnail_path': thumb,
            'errors': errors,
            'warnings': warnings,
            'ffmpeg_missing': ffmpeg_missing,
            'ffprobe_missing': ffprobe_missing
        }
        self.signals.result.emit(payload)

# --- Batch Rename Summary Dialog ---
class RenameSummaryDialog(QDialog):
    def __init__(self, summary: Dict[str, Any], parent: Optional[QWidget] = None):
        super().__init__(parent)
        self.setWindowTitle("Batch Rename Summary")
        self.setMinimumSize(650, 450)
        layout = QVBoxLayout(self)
        header = QLabel("<b>Batch Results</b>")
        layout.addWidget(header)

        # Summary metrics
        metrics_html_parts: List[str] = []
        def row(label, value):
            metrics_html_parts.append(f"<tr><td style='padding:2px 8px'><b>{label}</b></td><td style='padding:2px 8px'>{value}</td></tr>")
        row("Total Considered", summary.get('total_considered', 0))
        row("Renamed", summary.get('renamed', 0))
        row("Skipped (unchanged)", summary.get('skipped', 0))
        row("Collisions Resolved", summary.get('collisions', 0))
        row("Safety Adjustments", summary.get('safety_adjustments', 0))
        row("Path Too Long Skips", summary.get('path_too_long_skips', 0))
        row("Errors", summary.get('errors_count', 0))
        metrics_table_html = "<table>" + "".join(metrics_html_parts) + "</table>"
        metrics_label = QLabel(metrics_table_html)
        metrics_label.setTextFormat(Qt.TextFormat.RichText)
        layout.addWidget(metrics_label)

        # Detailed list
        details_label = QLabel("<b>Details</b>")
        layout.addWidget(details_label)
        self.details_text = QTextEdit()
        self.details_text.setReadOnly(True)
        layout.addWidget(self.details_text, 1)

        lines: List[str] = []
        for op in summary.get('operations', []):
            status = op.get('status', '')
            src = op.get('original_name', '?')
            dst = op.get('new_name', '')
            if dst:
                lines.append(f"{src} -> {dst} [{status}]")
            else:
                lines.append(f"{src} [{status}]")
        if summary.get('errors'):
            lines.append("\nErrors:")
            for err in summary['errors']:
                lines.append(f"  * {err}")
        self.details_text.setPlainText("\n".join(lines))

        # Buttons
        button_box = QDialogButtonBox()
        self.copy_btn = button_box.addButton("Copy Summary", QDialogButtonBox.ButtonRole.ActionRole)
        self.export_btn = button_box.addButton("Export CSV", QDialogButtonBox.ButtonRole.ActionRole)
        button_box.addButton(QDialogButtonBox.StandardButton.Close)
        layout.addWidget(button_box)
        self.copy_btn.clicked.connect(lambda: self._copy_summary(summary))
        self.export_btn.clicked.connect(lambda: self._export_csv(summary))
        button_box.rejected.connect(self.reject)

    def _copy_summary(self, summary: Dict[str, Any]):
        cb = QApplication.clipboard()
        cb.setText(self.details_text.toPlainText())
        self.copy_btn.setText("Copied!")
        QTimer.singleShot(1500, lambda: self.copy_btn.setText("Copy Summary"))

    def _export_csv(self, summary: Dict[str, Any]):
        path, _ = QFileDialog.getSaveFileName(self, "Export Rename Results", "rename_results.csv", "CSV Files (*.csv);;All Files (*.*)")
        if not path:
            return
        try:
            import csv
            with open(path, 'w', newline='', encoding='utf-8') as f:
                writer = csv.writer(f)
                writer.writerow(["original_name", "new_name", "status", "src_path", "dst_path"])
                for op in summary.get('operations', []):
                    writer.writerow([op.get('original_name',''), op.get('new_name',''), op.get('status',''), op.get('src',''), op.get('dst','')])
            QMessageBox.information(self, "Export", "Results exported.")
        except Exception as e:
            QMessageBox.warning(self, "Export Error", f"Could not export results: {e}")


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
    
    available_styles = QStyleFactory.keys()
    if "Fusion" in available_styles:
        app.setStyle(QStyleFactory.create("Fusion"))
    
    main_window = ClipRenamerApp()
    main_window.show()
    sys.exit(app.exec())
