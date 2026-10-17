"""design_system.gallery — Studio 2.0 Style Gallery (UI sign-off artifact).

A standalone visual catalog of the design system: tokens, components, and a
faithful application-shell mock, rendered in both Studio themes. The UI
redesign stages are reviewed against this gallery before screens are touched.

Run:  uv run python design_system/gallery.py
Toggle themes with the button in the top-right corner.
"""

from __future__ import annotations
import os
import sys

sys.path.insert(0, os.path.abspath(os.path.join(os.path.dirname(__file__), "..")))

from PySide6.QtCore import Qt
from PySide6.QtWidgets import (
    QApplication,
    QMainWindow,
    QWidget,
    QVBoxLayout,
    QHBoxLayout,
    QGridLayout,
    QLabel,
    QScrollArea,
    QFrame,
    QComboBox,
    QCheckBox,
    QStatusBar,
    QSizePolicy,
    QHeaderView,
    QTableWidgetItem,
    QLayout,
)

from design_system import (
    DSCard,
    DSBadge,
    DSButton,
    DSLineEdit,
    DSSearchInput,
    DSSegmentedTabs,
    DSTableWidget,
    DSProgressBar,
    DSMenu,
    ThemeManager,
    get_icon,
    get_tokens,
)
from design_system.tokens import SpatialTokens


# === Application shell mock data =============================================
COLUMNS = ["Original Filename", "Movie", "Year", "Heroines", "Scene", "Resolution", "Format", "New Filename"]
STRETCH_COLUMNS = (0, 1, 3, 4, 7)
FIXED_COLUMNS = {2: 58, 5: 80, 6: 74}

CLIP_ROWS = [
    (
        "Sita_Ramam_Scene01.mp4",
        "Sita Ramam",
        "2022",
        "Mrunal Thakur",
        "Kalyanam",
        "1080p",
        "SDR",
        "Sita Ramam (2022) - Mrunal Thakur - Kalyanam [1080p].mp4",
    ),
    (
        "animal_trailer_4k.mkv",
        "Animal",
        "2023",
        "Rashmika Mandanna",
        "Trailer",
        "4K",
        "HDR10",
        "Animal (2023) - Rashmika Mandanna - Trailer [4K HDR10].mkv",
    ),
    (
        "Guntur_Kaaram_Song.mp4",
        "Guntur Kaaram",
        "2024",
        "Sreeleela",
        "Song",
        "1080p",
        "DoVi",
        "Guntur Kaaram (2024) - Sreeleela - Song [1080p DoVi].mp4",
    ),
    (
        "leo_interval_scene.mkv",
        "Leo",
        "2023",
        "Trisha Krishnan",
        "Interval",
        "1080p",
        "SDR",
        "Leo (2023) - Trisha Krishnan - Interval [1080p].mkv",
    ),
    (
        "RRR_NaatuNaatu_HDR.mp4",
        "RRR",
        "2022",
        "Alia Bhatt",
        "Naatu Naatu",
        "4K",
        "HDR10",
        "RRR (2022) - Alia Bhatt - Naatu Naatu [4K HDR10].mp4",
    ),
    (
        "jawan_bekaboo.mp4",
        "Jawan",
        "2023",
        "Deepika Padukone",
        "Bekaboo",
        "720p",
        "SDR",
        "Jawan (2023) - Deepika Padukone - Bekaboo [720p].mp4",
    ),
    (
        "kabir_singh_teri_ban_jaunga.mkv",
        "Kabir Singh",
        "2019",
        "Kiara Advani",
        "Teri Ban Jaunga",
        "1080p",
        "SDR",
        "Kabir Singh (2019) - Kiara Advani - Teri Ban Jaunga [1080p].mkv",
    ),
    (
        "pushpa_mass_edit.mp4",
        "Pushpa",
        "2021",
        "Rashmika Mandanna",
        "Mass",
        "4K",
        "SDR",
        "Pushpa (2021) - Rashmika Mandanna - Mass [4K].mp4",
    ),
    (
        "kalki_bhairava_intro.mkv",
        "Kalki 2898 AD",
        "2024",
        "Deepika Padukone",
        "Bhairava",
        "4K",
        "HDR10",
        "Kalki 2898 AD (2024) - Deepika Padukone - Bhairava [4K HDR10].mkv",
    ),
    (
        "devara_daavudi_song.mp4",
        "Devara",
        "2024",
        "Janhvi Kapoor",
        "Daavudi",
        "1080p",
        "SDR",
        "Devara (2024) - Janhvi Kapoor - Daavudi [1080p].mp4",
    ),
    (
        "salaar_climax_scene.mkv",
        "Salaar",
        "2023",
        "Shruti Haasan",
        "Climax",
        "4K",
        "DoVi",
        "Salaar (2023) - Shruti Haasan - Climax [4K DoVi].mkv",
    ),
    (
        "hanuman_interval_block.mp4",
        "HanuMan",
        "2024",
        "Surabhi",
        "Interval",
        "1080p",
        "HDR10",
        "HanuMan (2024) - Surabhi - Interval [1080p HDR10].mp4",
    ),
]

RESOLUTION_VARIANT = {"4K": "4k", "1080p": "1080p", "720p": "720p"}
FORMAT_VARIANT = {"HDR10": "hdr", "DoVi": "dovi", "SDR": "neutral"}

SWATCH_SECTIONS = [
    (
        "Surfaces",
        [
            ("Canvas", "BG_CANVAS"),
            ("Surface", "BG_SURFACE"),
            ("Elevated", "BG_ELEVATED"),
            ("Subtle", "BG_SUBTLE"),
            ("Hover", "BG_HOVER"),
            ("Inset", "BG_INSET"),
        ],
    ),
    (
        "Borders",
        [
            ("Subtle", "BORDER_SUBTLE"),
            ("Default", "BORDER_DEFAULT"),
            ("Strong", "BORDER_STRONG"),
            ("Focus", "BORDER_FOCUS"),
        ],
    ),
    (
        "Text",
        [
            ("Primary", "TEXT_PRIMARY"),
            ("Secondary", "TEXT_SECONDARY"),
            ("Muted", "TEXT_MUTED"),
            ("Disabled", "TEXT_DISABLED"),
            ("On accent", "TEXT_ON_ACCENT"),
            ("On commit", "TEXT_ON_COMMIT"),
        ],
    ),
    (
        "Accents",
        [
            ("Primary", "ACCENT_PRIMARY"),
            ("Primary hover", "ACCENT_PRIMARY_HOVER"),
            ("Commit", "ACCENT_COMMIT"),
            ("Commit hover", "ACCENT_COMMIT_HOVER"),
            ("Danger", "ACCENT_DANGER"),
            ("Warning", "ACCENT_WARNING"),
        ],
    ),
    ("Selection", [("Selection bg", "SELECTION_BG"), ("Selection fg", "SELECTION_FG")]),
    (
        "Media badges",
        [
            ("4K", "BADGE_4K_BG"),
            ("4K fg", "BADGE_4K_FG"),
            ("1080p", "BADGE_1080_BG"),
            ("1080p fg", "BADGE_1080_FG"),
            ("HDR", "BADGE_HDR_BG"),
            ("HDR fg", "BADGE_HDR_FG"),
            ("DoVi", "BADGE_DOVI_BG"),
            ("DoVi fg", "BADGE_DOVI_FG"),
            ("SDR", "BADGE_SDR_BG"),
            ("SDR fg", "BADGE_SDR_FG"),
        ],
    ),
]


class StyleGallery(QMainWindow):
    """Visual sign-off gallery for the Studio 2.0 design system."""

    def __init__(self):
        super().__init__()
        self.setWindowTitle("Clip Renamer Pro — Studio 2.0 Style Gallery")

        screen = QApplication.primaryScreen()
        if screen:
            avail = screen.availableGeometry()
            self.resize(min(1440, avail.width() - 40), min(1000, avail.height() - 40))
        else:
            self.resize(1420, 1000)

        self.theme_manager = ThemeManager()
        self.current_theme = "light"
        self._icon_buttons: list = []  # (DSButton, icon_name)
        self._badges: list = []  # (DSBadge, variant)
        self._searches: list = []  # DSSearchInput
        self._tinted_labels: list = []  # (QLabel, icon_name, size)

        scroll = QScrollArea()
        scroll.setWidgetResizable(True)
        scroll.setFrameShape(QFrame.Shape.NoFrame)
        self.setCentralWidget(scroll)

        self.root = QWidget()
        self.root.setObjectName("GalleryRoot")
        self.root_layout = QVBoxLayout(self.root)
        self.root_layout.setContentsMargins(24, 20, 24, 24)
        self.root_layout.setSpacing(16)
        # Keep cards at their natural heights; the scroll area scrolls instead of squashing.
        self.root_layout.setSizeConstraint(QLayout.SizeConstraint.SetMinimumSize)
        scroll.setWidget(self.root)

        self._build_header()
        self._build_shell_section()
        self._build_components_section()
        self._build_badges_section()
        self._build_empty_state_section()
        self._build_tokens_section()
        self._build_footer()

        self.apply_theme("light")

    # ------------------------------------------------------------------ helpers
    def _register_button(self, btn: DSButton, icon_name: str) -> DSButton:
        self._icon_buttons.append((btn, icon_name))
        return btn

    def _field_label(self, text: str) -> QLabel:
        lbl = QLabel(text)
        lbl.setProperty("class", "field-label")
        return lbl

    def _tinted_icon_label(self, icon_name: str, size: int) -> QLabel:
        lbl = QLabel()
        lbl.setPixmap(get_icon(icon_name, size=size).pixmap(size, size))
        self._tinted_labels.append((lbl, icon_name, size))
        return lbl

    def _pill(self, text: str, css_class: str) -> QLabel:
        lbl = QLabel(text)
        lbl.setProperty("class", css_class)
        return lbl

    def _cell_badge(self, text: str, variant: str) -> QWidget:
        holder = QWidget()
        h = QHBoxLayout(holder)
        h.setContentsMargins(6, 0, 6, 0)
        badge = DSBadge(text, variant=variant, theme=self.current_theme)
        self._badges.append((badge, variant))
        h.addWidget(badge, 0, Qt.AlignmentFlag.AlignCenter)
        return holder

    # ------------------------------------------------------------------ sections
    def _build_header(self):
        row = QHBoxLayout()
        titles = QVBoxLayout()
        titles.setSpacing(2)
        title = QLabel("Clip Renamer Pro — Studio 2.0")
        title.setStyleSheet("font-size: 16pt; font-weight: 700;")
        sub = QLabel("Style gallery sign-off — tokens, components, and the application shell in both Studio themes.")
        sub.setStyleSheet("font-size: 9pt; color: palette(mid);")
        sub.setWordWrap(True)
        sub.setMaximumWidth(880)
        titles.addWidget(title)
        titles.addWidget(sub)
        row.addLayout(titles, 1)

        self.theme_btn = DSButton("Switch to Dark Mode", variant="default", size="md", icon_name="moon")
        self.theme_btn.clicked.connect(self.toggle_theme)
        row.addWidget(self.theme_btn, 0, Qt.AlignmentFlag.AlignVCenter)
        self.root_layout.addLayout(row)

    def _build_shell_section(self):
        card = DSCard(
            title="APPLICATION SHELL MOCK",
            subtitle="Stage 1–2 target: command bar, dense clip table, inspector panel, and status bar.",
        )

        # --- Command bar ---
        cmd = QFrame()
        cmd.setObjectName("CommandBar")
        cmd_layout = QHBoxLayout(cmd)
        cmd_layout.setContentsMargins(10, 6, 10, 6)
        cmd_layout.setSpacing(8)

        brand = QLabel("CLIP RENAMER PRO")
        brand.setStyleSheet("font-size: 10pt; font-weight: 700;")
        cmd_layout.addWidget(brand)

        add_btn = DSButton("Add Files…", variant="primary", size="sm", icon_name="plus")
        select_btn = DSButton("Select", variant="default", size="sm", icon_name="check_square")
        remove_btn = DSButton("Remove", variant="danger", size="sm", icon_name="trash")
        for btn, icon in ((add_btn, "plus"), (select_btn, "check_square"), (remove_btn, "trash")):
            self._register_button(btn, icon)

        select_menu = DSMenu(self)
        select_menu.add_vector_action("Select All", icon_name="check_square", shortcut="Ctrl+A")
        select_menu.add_vector_action("Invert Selection", icon_name="invert")
        select_menu.add_vector_action("Clear Selection", icon_name="clear")
        select_btn.setMenu(select_menu)

        cmd_layout.addWidget(add_btn)
        cmd_layout.addWidget(select_btn)
        cmd_layout.addWidget(remove_btn)
        cmd_layout.addStretch(1)

        count_pill = QLabel("1 selected")
        count_pill.setObjectName("SelectionCountPill")
        cmd_layout.addWidget(count_pill)

        search = DSSearchInput(placeholder="Search clips… (Ctrl+F)")
        search.setText("sita")
        search.setMinimumWidth(200)
        search.setMaximumWidth(280)
        self._searches.append(search)
        cmd_layout.addWidget(search)

        preset_combo = QComboBox()
        preset_combo.addItems(["Canonical (Default)", "Clean Space", "Plex Movie Library", "Jellyfin Scene Collection"])
        preset_combo.setCurrentText("Clean Space")
        preset_combo.setFixedWidth(150)
        cmd_layout.addWidget(preset_combo)

        template_btn = DSButton("", variant="ghost", size="sm", icon_name="template")
        template_btn.setToolTip("Template settings")
        self._register_button(template_btn, "template")
        cmd_layout.addWidget(template_btn)

        inspector_btn = DSButton("Inspector", variant="default", size="sm", icon_name="sidebar")
        inspector_btn.setObjectName("InspectorToggleBtn")
        inspector_btn.setCheckable(True)
        inspector_btn.setChecked(True)
        self._register_button(inspector_btn, "sidebar")
        cmd_layout.addWidget(inspector_btn)

        card.add_widget(cmd)

        # --- Table + inspector ---
        body = QHBoxLayout()
        body.setSpacing(0)
        body.addWidget(self._build_clip_table(), 1)
        body.addWidget(self._build_inspector_panel(), 0)
        card.add_layout(body)

        # --- Status bar ---
        status = QStatusBar()
        status.setSizeGripEnabled(False)
        status.addWidget(QLabel("12 clips loaded • 1 selected"))
        status.addPermanentWidget(QLabel("Ready"))
        card.add_widget(status)

        self.root_layout.addWidget(card)

    def _build_clip_table(self) -> DSTableWidget:
        table = DSTableWidget(rows=len(CLIP_ROWS), columns=len(COLUMNS))
        table.set_columns(COLUMNS)
        table.verticalHeader().setDefaultSectionSize(SpatialTokens.ROW_HEIGHT)
        table.setMinimumWidth(560)

        header = table.horizontalHeader()
        for col in STRETCH_COLUMNS:
            header.setSectionResizeMode(col, QHeaderView.ResizeMode.Stretch)
        for col, width in FIXED_COLUMNS.items():
            header.setSectionResizeMode(col, QHeaderView.ResizeMode.Fixed)
            table.setColumnWidth(col, width)

        for r, row in enumerate(CLIP_ROWS):
            filename, movie, year, heroines, scene, res, fmt, new_name = row
            values = [filename, movie, year, heroines, scene, None, None, new_name]
            for c, value in enumerate(values):
                if value is not None:
                    table.setItem(r, c, QTableWidgetItem(value))
            table.setCellWidget(r, 5, self._cell_badge(res, RESOLUTION_VARIANT[res]))
            table.setCellWidget(r, 6, self._cell_badge(fmt, FORMAT_VARIANT[fmt]))

        table.setMinimumHeight(6 * SpatialTokens.ROW_HEIGHT + 34)
        table.selectRow(1)
        return table

    def _build_inspector_panel(self) -> QFrame:
        panel = QFrame()
        panel.setObjectName("SidebarWidget")
        panel.setFixedWidth(330)
        layout = QVBoxLayout(panel)
        layout.setContentsMargins(12, 10, 12, 12)
        layout.setSpacing(10)

        header_row = QHBoxLayout()
        header_row.setSpacing(6)
        header_label = QLabel("CLIP INSPECTOR")
        header_label.setObjectName("InspectorTitle")
        header_row.addWidget(header_label)
        header_row.addStretch(1)
        close_btn = DSButton("", variant="ghost", size="sm", icon_name="close")
        close_btn.setObjectName("InspectorCloseBtn")
        self._register_button(close_btn, "close")
        header_row.addWidget(close_btn)
        layout.addLayout(header_row)

        thumb = QFrame()
        thumb.setObjectName("ThumbnailBox")
        thumb.setFixedHeight(116)
        thumb_layout = QVBoxLayout(thumb)
        thumb_layout.setContentsMargins(0, 10, 0, 10)
        thumb_layout.setSpacing(4)
        thumb_layout.addStretch(1)
        thumb_layout.addWidget(self._tinted_icon_label("play", 26), 0, Qt.AlignmentFlag.AlignHCenter)
        thumb_caption = QLabel("Double-click to preview")
        thumb_caption.setObjectName("ThumbnailLabel")
        thumb_layout.addWidget(thumb_caption, 0, Qt.AlignmentFlag.AlignHCenter)
        thumb_layout.addStretch(1)
        layout.addWidget(thumb)

        layout.addWidget(self._field_label("MOVIE"))
        movie_edit = DSLineEdit(placeholder="Movie or series title…")
        movie_edit.setText("Sita Ramam")
        layout.addWidget(movie_edit)

        year_source = QHBoxLayout()
        year_source.setSpacing(8)
        year_col = QVBoxLayout()
        year_col.setSpacing(4)
        year_col.addWidget(self._field_label("YEAR"))
        year_edit = DSLineEdit(placeholder="YYYY")
        year_edit.setText("2022")
        year_edit.setFixedWidth(74)
        year_col.addWidget(year_edit)
        source_col = QVBoxLayout()
        source_col.setSpacing(4)
        source_col.addWidget(self._field_label("SOURCE"))
        source_edit = DSLineEdit(placeholder="e.g. WEB-DL")
        source_edit.setText("WEB-DL")
        source_col.addWidget(source_edit)
        year_source.addLayout(year_col)
        year_source.addLayout(source_col, 1)
        layout.addLayout(year_source)

        layout.addWidget(self._field_label("HEROINES"))
        heroines_edit = DSLineEdit(placeholder="Type or pick from cast…")
        heroines_edit.setText("Mrunal Thakur")
        layout.addWidget(heroines_edit)
        chips = QHBoxLayout()
        chips.setSpacing(6)
        chip_active = self._pill("Mrunal Thakur", "cast-chip")
        chip_active.setProperty("selected", "true")
        chips.addWidget(chip_active)
        chips.addWidget(self._pill("+ Add…", "cast-chip"))
        chips.addStretch(1)
        layout.addLayout(chips)

        layout.addWidget(self._field_label("SCENE"))
        scene_edit = DSLineEdit(placeholder="e.g. Song, Climax…")
        scene_edit.setText("Kalyanam")
        layout.addWidget(scene_edit)

        layout.addWidget(self._field_label("OUTPUT PREVIEW"))
        preview_card = QFrame()
        preview_card.setObjectName("PreviewCard")
        preview_layout = QVBoxLayout(preview_card)
        preview_layout.setContentsMargins(10, 8, 10, 8)
        preview_layout.setSpacing(6)
        preview_text = QLabel("Sita Ramam (2022) - Mrunal Thakur - Kalyanam [1080p].mp4")
        preview_text.setObjectName("PreviewText")
        preview_text.setWordWrap(True)
        preview_layout.addWidget(preview_text)
        preview_actions = QHBoxLayout()
        preview_actions.addStretch(1)
        copy_btn = DSButton("Copy", variant="ghost", size="sm", icon_name="copy")
        copy_btn.setObjectName("CopyPreviewBtn")
        self._register_button(copy_btn, "copy")
        preview_actions.addWidget(copy_btn)
        preview_layout.addLayout(preview_actions)
        layout.addWidget(preview_card)

        layout.addStretch(1)
        commit_btn = DSButton("Update Selected Clip", variant="commit", size="md", icon_name="check")
        commit_btn.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Fixed)
        self._register_button(commit_btn, "check")
        layout.addWidget(commit_btn)
        return panel

    def _build_components_section(self):
        row = QHBoxLayout()
        row.setSpacing(16)

        # Buttons card
        buttons_card = DSCard(
            title="BUTTONS", subtitle="Five variants, three sizes — icons tint from the active theme."
        )
        grid = QGridLayout()
        grid.setSpacing(8)
        variants = [
            ("default", "Secondary", "folder"),
            ("primary", "Primary", "plus"),
            ("commit", "Commit", "check"),
            ("danger", "Danger", "trash"),
            ("ghost", "Ghost", "close"),
        ]
        for c, size in enumerate(("sm", "md", "lg")):
            size_caption = self._field_label(size.upper())
            size_caption.setAlignment(Qt.AlignmentFlag.AlignHCenter)
            grid.addWidget(size_caption, 0, c + 1)
        for r, (variant, label, icon) in enumerate(variants):
            grid.addWidget(self._field_label(label.upper()), r + 1, 0)
            for c, size in enumerate(("sm", "md", "lg")):
                btn = DSButton(label, variant=variant, size=size, icon_name=icon)
                self._register_button(btn, icon)
                grid.addWidget(btn, r + 1, c + 1)
        grid.addWidget(self._field_label("DISABLED"), 6, 0)
        disabled_btn = DSButton("Rename", variant="commit", size="md", icon_name="check")
        disabled_btn.setEnabled(False)
        grid.addWidget(disabled_btn, 6, 1, 1, 2)
        buttons_card.add_layout(grid)
        row.addWidget(buttons_card, 3)

        # Inputs card
        inputs_card = DSCard(title="INPUTS & CONTROLS", subtitle="Inputs, segmented tabs, and checkboxes.")
        inputs_layout = QVBoxLayout()
        inputs_layout.setSpacing(10)

        movie_input = DSLineEdit(placeholder="Movie or series title…", leading_icon="film", clearable=True)
        movie_input.setText("Sita Ramam")
        inputs_layout.addWidget(movie_input)

        width_row = QHBoxLayout()
        width_row.setSpacing(8)
        year_input = DSLineEdit(placeholder="YYYY")
        year_input.setText("2022")
        year_input.setFixedWidth(80)
        disabled_input = DSLineEdit(placeholder="Locked field (disabled)")
        disabled_input.setEnabled(False)
        width_row.addWidget(year_input)
        width_row.addWidget(disabled_input, 1)
        inputs_layout.addLayout(width_row)

        search = DSSearchInput(placeholder="Search clips… (Ctrl+F)")
        search.setText("rashmika")
        self._searches.append(search)
        inputs_layout.addWidget(search)

        tabs = DSSegmentedTabs(["Single Edit", "Bulk Edit", "Batch History"])
        inputs_layout.addWidget(tabs)

        checks = QHBoxLayout()
        checks.setSpacing(16)
        check_on = QCheckBox("From Filename for all")
        check_on.setChecked(True)
        checks.addWidget(check_on)
        checks.addWidget(QCheckBox("Notify when done"))
        check_off = QCheckBox("Disabled")
        check_off.setEnabled(False)
        checks.addWidget(check_off)
        checks.addStretch(1)
        inputs_layout.addLayout(checks)
        inputs_layout.addStretch(1)

        inputs_card.add_layout(inputs_layout)
        row.addWidget(inputs_card, 2)
        self.root_layout.addLayout(row)

    def _build_badges_section(self):
        card = DSCard(
            title="BADGES, PILLS & PROGRESS",
            subtitle="Media chips, semantic states, pills, and progress tracking.",
        )
        layout = QVBoxLayout()
        layout.setSpacing(12)

        badge_row = QHBoxLayout()
        badge_row.setSpacing(6)
        for variant, text in (
            ("4k", "4K"),
            ("1080p", "1080p"),
            ("720p", "720p"),
            ("hdr", "HDR10"),
            ("dovi", "DoVi"),
            ("neutral", "SDR"),
            ("accent", "NEW"),
            ("success", "RENAMED"),
            ("warning", "COLLISION"),
            ("danger", "ERROR"),
        ):
            badge = DSBadge(text, variant=variant, theme=self.current_theme)
            self._badges.append((badge, variant))
            badge_row.addWidget(badge)
        badge_row.addStretch(1)
        layout.addWidget(self._field_label("MEDIA & STATE BADGES (DSBadge)"))
        layout.addLayout(badge_row)

        layout.addWidget(self._field_label("STYLESHEET CHIP CLASSES (badge-*)"))
        class_row = QHBoxLayout()
        class_row.setSpacing(6)
        class_row.addWidget(self._pill("4K", "badge-pill badge-4k"))
        class_row.addWidget(self._pill("1080p", "badge-pill badge-1080p"))
        class_row.addWidget(self._pill("HDR10", "badge-pill badge-hdr"))
        class_row.addWidget(self._pill("DoVi", "badge-pill badge-dovi"))
        class_row.addWidget(self._pill("SDR", "badge-pill badge-sdr"))
        class_row.addStretch(1)
        layout.addLayout(class_row)

        layout.addWidget(self._field_label("META PILLS & SELECTION COUNT"))
        meta_row = QHBoxLayout()
        meta_row.setSpacing(6)
        meta_row.addWidget(self._pill("WEB-DL", "meta-pill"))
        meta_row.addWidget(self._pill("09:41", "meta-pill"))
        meta_row.addWidget(self._pill("3840×2160", "meta-pill"))
        count_pill = QLabel("3 of 6 selected")
        count_pill.setObjectName("SelectionCountPill")
        meta_row.addWidget(count_pill)
        meta_row.addStretch(1)
        layout.addLayout(meta_row)

        layout.addWidget(self._field_label("SHORTCUT PILLS"))
        misc_row = QHBoxLayout()
        misc_row.setSpacing(8)
        misc_row.addWidget(self._pill("Ctrl+O  Add Files", "shortcut-pill"))
        misc_row.addWidget(self._pill("Ctrl+F  Search", "shortcut-pill"))
        misc_row.addWidget(self._pill("Del  Remove", "shortcut-pill"))
        misc_row.addStretch(1)
        layout.addLayout(misc_row)

        progress_row = QHBoxLayout()
        progress_row.setSpacing(16)
        p1 = DSProgressBar()
        p1.setValue(68)
        p1.setFixedWidth(280)
        p2 = DSProgressBar()
        p2.setValue(100)
        p2.setFixedWidth(280)
        progress_row.addWidget(p1)
        progress_row.addWidget(p2)
        progress_row.addStretch(1)
        layout.addWidget(self._field_label("PROGRESS"))
        layout.addLayout(progress_row)

        card.add_layout(layout)
        self.root_layout.addWidget(card)

    def _build_empty_state_section(self):
        card = DSCard(title="EMPTY STATE", subtitle="Drop zone shown before clips are loaded.")
        drop = QFrame()
        drop.setObjectName("DropZoneCard")
        drop_layout = QVBoxLayout(drop)
        drop_layout.setContentsMargins(28, 24, 28, 24)
        drop_layout.setSpacing(10)
        drop_layout.setAlignment(Qt.AlignmentFlag.AlignHCenter)

        icon = self._tinted_icon_label("plus_circle", 34)
        drop_layout.addWidget(icon, 0, Qt.AlignmentFlag.AlignHCenter)
        title = QLabel("Drop video files here")
        title.setObjectName("DropZoneTitle")
        drop_layout.addWidget(title, 0, Qt.AlignmentFlag.AlignHCenter)
        sub = QLabel("or click Add Files… to browse — MP4, MKV, AVI, MOV")
        sub.setObjectName("DropZoneSub")
        drop_layout.addWidget(sub, 0, Qt.AlignmentFlag.AlignHCenter)

        pills = QHBoxLayout()
        pills.setSpacing(6)
        pills.addWidget(self._pill("Ctrl+O  Add Files", "shortcut-pill"))
        pills.addWidget(self._pill("Ctrl+F  Search", "shortcut-pill"))
        pills.addWidget(self._pill("Del  Remove", "shortcut-pill"))
        drop_layout.addLayout(pills)

        card.body_layout.addWidget(drop, 0, Qt.AlignmentFlag.AlignHCenter)
        self.root_layout.addWidget(card)

    def _build_tokens_section(self):
        card = DSCard(
            title="DESIGN TOKENS",
            subtitle="Live values from tokens.py for the active theme.",
        )
        self.swatch_layout = QVBoxLayout()
        self.swatch_layout.setSpacing(10)
        card.add_layout(self.swatch_layout)
        self.root_layout.addWidget(card)

    def _build_footer(self):
        footer = QLabel(
            "Studio 2.0 pre-redesign sign-off build • solid fills pair with AA on-fill text "
            "(dark ink on bright fills in Studio Dark) • screens migrate stage-by-stage after sign-off."
        )
        footer.setWordWrap(True)
        footer.setStyleSheet("font-size: 8pt; color: palette(mid);")
        self.root_layout.addWidget(footer)

    # ------------------------------------------------------------------ theme
    def toggle_theme(self):
        self.apply_theme("dark" if self.current_theme == "light" else "light")

    def apply_theme(self, theme_name: str):
        self.current_theme = theme_name
        self.theme_manager.apply(QApplication.instance(), theme_name)
        tokens = get_tokens(theme_name)

        for btn, icon in self._icon_buttons:
            btn.set_vector_icon(icon)
        for badge, variant in self._badges:
            badge.apply_variant(variant, theme=theme_name)
        for search in self._searches:
            search.update_icons(icon_color=tokens.ICON_COLOR, clear_color=tokens.TEXT_MUTED)
        for lbl, icon, size in self._tinted_labels:
            lbl.setPixmap(get_icon(icon, size=size).pixmap(size, size))

        if theme_name == "dark":
            self.theme_btn.setText("Switch to Light Mode")
            self.theme_btn.set_vector_icon("sun")
        else:
            self.theme_btn.setText("Switch to Dark Mode")
            self.theme_btn.set_vector_icon("moon")

        self._rebuild_swatches(tokens)

    def _rebuild_swatches(self, tokens):
        self._clear_layout(self.swatch_layout)
        for section, entries in SWATCH_SECTIONS:
            header = self._field_label(section.upper())
            self.swatch_layout.addWidget(header)
            for start in range(0, len(entries), 5):
                row = QHBoxLayout()
                row.setSpacing(18)
                for label, attr in entries[start : start + 5]:
                    row.addWidget(self._swatch_widget(label, getattr(tokens, attr)))
                row.addStretch(1)
                self.swatch_layout.addLayout(row)

    def _swatch_widget(self, label: str, hexval: str) -> QWidget:
        widget = QWidget()
        layout = QHBoxLayout(widget)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(6)
        chip = QFrame()
        chip.setFixedSize(18, 18)
        chip.setStyleSheet(
            f"background-color: {hexval}; border: 1px solid rgba(128, 128, 128, 0.45); border-radius: {SpatialTokens.RADIUS_MD}px;"
        )
        text_col = QVBoxLayout()
        text_col.setSpacing(0)
        name = QLabel(label)
        name.setStyleSheet("font-size: 8pt; font-weight: 600;")
        code = QLabel(hexval)
        code.setStyleSheet("font-family: Consolas; font-size: 7.5pt; color: palette(mid);")
        text_col.addWidget(name)
        text_col.addWidget(code)
        layout.addWidget(chip)
        layout.addLayout(text_col)
        return widget

    @staticmethod
    def _clear_layout(layout):
        while layout.count():
            item = layout.takeAt(0)
            widget = item.widget()
            if widget is not None:
                widget.deleteLater()
                continue
            sub = item.layout()
            if sub is not None:
                StyleGallery._clear_layout(sub)


if __name__ == "__main__":
    app = QApplication.instance() or QApplication(sys.argv)
    gallery = StyleGallery()
    gallery.show()
    sys.exit(app.exec())
