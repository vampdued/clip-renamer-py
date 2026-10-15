"""design_system.showcase — Interactive visual gallery of the PySide6 Design System."""

from __future__ import annotations
import sys
import os

# Ensure package root is importable
sys.path.insert(0, os.path.abspath(os.path.join(os.path.dirname(__file__), "..")))

from PySide6.QtWidgets import (
    QApplication,
    QMainWindow,
    QWidget,
    QVBoxLayout,
    QHBoxLayout,
    QGridLayout,
    QLabel,
    QScrollArea,
    QTableWidgetItem,
)

from design_system import (
    ThemeManager,
    DSButton,
    DSLineEdit,
    DSSearchInput,
    DSBadge,
    DSCard,
    DSSegmentedTabs,
    DSTableWidget,
    DSProgressBar,
    DSDialog,
)


class DesignSystemShowcase(QMainWindow):
    """Visual gallery showcasing all design system components, tokens, and themes."""

    def __init__(self):
        super().__init__()
        self.setWindowTitle("PySide6 Design System — Component & Token Showcase")
        self.resize(1100, 850)

        self.theme_manager = ThemeManager()
        self.current_theme = "dark"

        # Root scroll area
        scroll = QScrollArea()
        scroll.setWidgetResizable(True)
        scroll.setFrameShape(QScrollArea.Shape.NoFrame)
        self.setCentralWidget(scroll)

        self.root = QWidget()
        self.root.setObjectName("ShowcaseRoot")
        root_layout = QVBoxLayout(self.root)
        root_layout.setContentsMargins(32, 28, 32, 32)
        root_layout.setSpacing(24)
        scroll.setWidget(self.root)

        # 1. Top Header with Theme Switcher
        header_layout = QHBoxLayout()
        header_title_layout = QVBoxLayout()
        header_title_layout.setSpacing(4)

        title = QLabel("PySide6 Pro Studio Design System")
        title.setStyleSheet("font-size: 15pt; font-weight: 700; letter-spacing: -0.3px;")
        sub = QLabel("Calibrated for LCD anti-glare, zero backlight bleed, and WCAG AA/AAA compliance.")
        sub.setStyleSheet("font-size: 9pt; color: palette(mid);")
        header_title_layout.addWidget(title)
        header_title_layout.addWidget(sub)
        header_layout.addLayout(header_title_layout, 1)

        self.theme_btn = DSButton(
            text="Switch to Light Mode",
            variant="secondary",
            icon_name="sun",
            callback=self.toggle_theme if hasattr(self, 'toggle_theme') else None,
        )
        self.theme_btn.clicked.connect(self.toggle_theme)
        header_layout.addWidget(self.theme_btn)
        root_layout.addLayout(header_layout)

        # 2. Section: Button Variants & Sizes
        btn_card = DSCard(
            title="BUTTON PRIMITIVES (DSButton)", subtitle="Typed variants, sizing scale, and vector SVG icons"
        )
        btn_grid = QGridLayout()
        btn_grid.setSpacing(10)

        # Rows: Sizes (sm, md, lg); Columns: Variants
        variants = ["default", "primary", "commit", "danger", "ghost"]
        labels = ["Secondary", "Primary Focus", "Commit Action", "Destructive", "Ghost"]
        icons = ["folder", "search", "rename", "trash", "close"]

        for col, (var, lbl, ic) in enumerate(zip(variants, labels, icons)):
            # Size: sm
            b_sm = DSButton(lbl, variant=var, size="sm", icon_name=ic)
            btn_grid.addWidget(b_sm, 0, col)

            # Size: md (standard)
            b_md = DSButton(lbl, variant=var, size="md", icon_name=ic)
            btn_grid.addWidget(b_md, 1, col)

            # Size: lg
            b_lg = DSButton(lbl, variant=var, size="lg", icon_name=ic)
            btn_grid.addWidget(b_lg, 2, col)

        # Disabled example
        b_dis = DSButton("Disabled Button", variant="primary", size="md", icon_name="check")
        b_dis.setEnabled(False)
        btn_grid.addWidget(b_dis, 3, 0, 1, 2)

        btn_card.add_layout(btn_grid)
        root_layout.addWidget(btn_card)

        # 3. Section: Inputs & Search
        input_card = DSCard(
            title="TEXT INPUTS & SEARCH (DSLineEdit & DSSearchInput)",
            subtitle="Leading vector icons, clear button, and 2px focus ring",
        )
        input_layout = QHBoxLayout()
        input_layout.setSpacing(14)

        edit_plain = DSLineEdit(placeholder="Standard input field…")
        edit_icon = DSLineEdit(placeholder="Movie/Series title…", leading_icon="film")
        search_edit = DSSearchInput(placeholder="Search clips or actresses… (Ctrl+F)")
        edit_disabled = DSLineEdit(placeholder="Disabled field…")
        edit_disabled.setEnabled(False)

        input_layout.addWidget(edit_plain)
        input_layout.addWidget(edit_icon)
        input_layout.addWidget(search_edit)
        input_layout.addWidget(edit_disabled)
        input_card.add_layout(input_layout)
        root_layout.addWidget(input_card)

        # 4. Section: Segmented Tabs & Badges
        tabs_badge_card = DSCard(
            title="SEGMENTED TABS & STATUS BADGES", subtitle="Pill tab switcher and technical metadata chips"
        )
        tabs_row = QHBoxLayout()
        tabs_row.setSpacing(20)

        self.seg_tabs = DSSegmentedTabs(["Single Edit", "Bulk Edit", "Batch History", "Settings"])
        tabs_row.addWidget(self.seg_tabs)
        tabs_row.addStretch(1)

        # Badges Row
        badge_box = QHBoxLayout()
        badge_box.setSpacing(6)
        self._badges = []
        for var in ["4k", "1080p", "720p", "hdr", "dovi", "accent", "success", "warning", "danger", "neutral"]:
            b = DSBadge(var.upper(), variant=var, theme=self.current_theme)
            self._badges.append(b)
            badge_box.addWidget(b)
        tabs_row.addLayout(badge_box)

        tabs_badge_card.add_layout(tabs_row)
        root_layout.addWidget(tabs_badge_card)

        # 5. Section: Tables & Progress Bars
        table_card = DSCard(
            title="DATA TABLE & PROGRESS (DSTableWidget & DSProgressBar)",
            subtitle="Standard 32px rows, alternating LCD contrast, and smooth progress tracking",
            header_action=DSButton(
                "Open Test Dialog", variant="primary", size="sm", icon_name="sparkles", callback=self.open_sample_dialog
            ),
        )

        table = DSTableWidget(rows=3, columns=5)
        table.set_columns(["Original Filename", "Resolution", "Format", "Heroines", "New Filename"])
        table.setFixedHeight(140)

        rows_data = [
            ("Sita_Ramam_Clip01.mp4", "4k", "HDR", "Mrunal Thakur", "Sita.Ramam.2022.2160p.HDR.HN0.mp4"),
            ("Animal_Teaser.mkv", "1080p", "SDR", "Rashmika Mandanna", "Animal.2023.1080p.WEBDL.HN0.mkv"),
            ("Guntur_Kaaram_Song.mp4", "1080p", "DoVi", "Sreeleela", "Guntur.Kaaram.2024.1080p.DoVi.HN0.mp4"),
        ]
        for r_idx, (fn, res, fmt, her, nfn) in enumerate(rows_data):
            table.setItem(r_idx, 0, QTableWidgetItem(fn))
            table.setItem(r_idx, 1, QTableWidgetItem(res.upper()))
            table.setItem(r_idx, 2, QTableWidgetItem(fmt.upper()))
            table.setItem(r_idx, 3, QTableWidgetItem(her))
            table.setItem(r_idx, 4, QTableWidgetItem(nfn))

        table_card.add_widget(table)

        progress = DSProgressBar()
        progress.setValue(68)
        progress.setFixedHeight(12)
        table_card.add_widget(progress)

        root_layout.addWidget(table_card)

        # Apply initial theme
        self.apply_theme("dark")

    def toggle_theme(self):
        new_theme = "light" if self.current_theme == "dark" else "dark"
        self.apply_theme(new_theme)

    def apply_theme(self, theme_name: str):
        self.current_theme = theme_name
        self.theme_manager.apply(QApplication.instance(), theme_name)
        for b in getattr(self, "_badges", []):
            b.apply_variant(b._variant, theme=theme_name)
        if theme_name == "dark":
            self.theme_btn.setText("Switch to Light Mode")
            self.theme_btn.set_vector_icon("sun")
        else:
            self.theme_btn.setText("Switch to Dark Mode")
            self.theme_btn.set_vector_icon("moon")

    def open_sample_dialog(self):
        dlg = DSDialog(
            title="Standard Modal Window",
            subtitle="Reusable modal dialog with header, content area, and action footer.",
            icon_name="sparkles",
            parent=self,
        )
        msg = QLabel(
            "This dialog conforms to the design system with standardized paddings, typography, and action button hierarchy."
        )
        msg.setWordWrap(True)
        dlg.content_layout.addWidget(msg)

        dlg.add_action_button("Cancel", variant="ghost", callback=dlg.reject)
        dlg.add_action_button("Confirm Action", variant="primary", callback=dlg.accept)
        dlg.exec()


if __name__ == "__main__":
    app = QApplication.instance() or QApplication(sys.argv)
    showcase = DesignSystemShowcase()
    showcase.show()
    sys.exit(app.exec())
