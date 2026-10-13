"""modern_themes.py
Centralized theme + design tokens + density system for the Clip Renamer UI.

Goals:
 - Single source of truth for colors, spacing, radii, typography scale.
 - Light/Dark themes share semantic color keys (not raw hex scattered).
 - Density modes (comfortable / compact) adjust padding, row heights, font size scale.
 - Generate one cohesive QSS string that can be applied globally.

Usage:
	from modern_themes import ThemeManager
	tm = ThemeManager()
	qss = tm.apply(app, "dark", density="compact")
"""
from __future__ import annotations

from dataclasses import dataclass
from typing import Dict, Literal
from PySide6.QtGui import QPalette, QColor

DensityMode = Literal["comfortable", "compact"]


@dataclass(frozen=True)
class Theme:
	name: str
	colors: Dict[str, str]


BASE_SEMANTIC_COLORS = {
	# Required keys consumed by the existing app (keep names for backward compatibility)
	"WINDOW_BG": "#f0f0f0",
	"WIDGET_BG": "#ffffff",
	"TEXT_COLOR": "#111111",
	"TEXT_MUTED": "#666666",
	"BORDER_COLOR": "#c9c9c9",
	"PRIMARY_ACCENT": "#0078d7",
	"ICON_COLOR": "#222222",
	"SUCCESS_BG": "#218639",
	"SUCCESS_FG": "#ffffff",
	"TABLE_ALT_ROW": "#f7f7f9",
	"THUMBNAIL_BG": "#e2e2e2",
	# Additional semantic slots for future refinements
	"DANGER_BG": "#c62828",
	"WARNING_BG": "#f9a825",
	"INFO_BG": "#0288d1",
}

LIGHT_COLORS = {**BASE_SEMANTIC_COLORS}

DARK_COLORS = {
	**BASE_SEMANTIC_COLORS,
	"WINDOW_BG": "#232425",
	"WIDGET_BG": "#303233",
	"TEXT_COLOR": "#e3e6e8",
	"TEXT_MUTED": "#9aa2a8",
	"BORDER_COLOR": "#4a4f52",
	"PRIMARY_ACCENT": "#3b9eff",
	"ICON_COLOR": "#d0d5d9",
	"SUCCESS_BG": "#2f9e4d",
	"TABLE_ALT_ROW": "#2a2c2d",
	"THUMBNAIL_BG": "#2b2d2e",
}

THEMES: Dict[str, Theme] = {
	"light": Theme("light", LIGHT_COLORS),
	"dark": Theme("dark", DARK_COLORS),
}

DESIGN_TOKENS = {
	"radius": {"sm": 2, "md": 4, "lg": 6},
	# Density-dependent padding scale factors
	"density": {
		"comfortable": {
			"pad_xs": 2, "pad_sm": 4, "pad_md": 6, "pad_lg": 10,
			"font_scale": 1.0, "row_height": 28,
		},
		"compact": {
			"pad_xs": 1, "pad_sm": 2, "pad_md": 4, "pad_lg": 8,
			"font_scale": 0.92, "row_height": 22,
		},
	}
}


class ThemeManager:
	def __init__(self):
		self.current_theme: str = "light"
		self.current_density: DensityMode = "comfortable"

	def get_theme(self, name: str) -> Theme:
		return THEMES.get(name, THEMES["light"])

	def build_palette(self, theme: Theme) -> QPalette:
		p = QPalette()
		c = theme.colors
		p.setColor(QPalette.ColorRole.Window, QColor(c["WINDOW_BG"]))
		p.setColor(QPalette.ColorRole.WindowText, QColor(c["TEXT_COLOR"]))
		p.setColor(QPalette.ColorRole.Base, QColor(c["WIDGET_BG"]))
		p.setColor(QPalette.ColorRole.AlternateBase, QColor(c["TABLE_ALT_ROW"]))
		p.setColor(QPalette.ColorRole.Text, QColor(c["TEXT_COLOR"]))
		p.setColor(QPalette.ColorRole.ToolTipBase, QColor(c["WIDGET_BG"]))
		p.setColor(QPalette.ColorRole.ToolTipText, QColor(c["TEXT_COLOR"]))
		p.setColor(QPalette.ColorRole.Button, QColor(c["WIDGET_BG"]))
		p.setColor(QPalette.ColorRole.ButtonText, QColor(c["TEXT_COLOR"]))
		p.setColor(QPalette.ColorRole.BrightText, QColor(c["SUCCESS_FG"]))
		p.setColor(QPalette.ColorRole.Highlight, QColor(c["PRIMARY_ACCENT"]))
		p.setColor(QPalette.ColorRole.HighlightedText, QColor(c["SUCCESS_FG"]))
		return p

	def build_qss(self, theme: Theme, density: DensityMode) -> str:
		c = theme.colors
		d = DESIGN_TOKENS["density"][density]
		r_sm, r_md = DESIGN_TOKENS["radius"]["sm"], DESIGN_TOKENS["radius"]["md"]
		font_scale = d["font_scale"]
		row_height = d["row_height"]
		pad_sm, pad_md, pad_lg = d["pad_sm"], d["pad_md"], d["pad_lg"]

		return f"""
		/* === Global Reset & Base === */
		QWidget {{
			color: {c['TEXT_COLOR']};
			font-size: {int(10 * font_scale)}pt;
		}}
		QMainWindow, QDialog {{
			background: {c['WINDOW_BG']};
		}}
		QGroupBox {{
			border: 1px solid {c['BORDER_COLOR']};
			border-radius: {r_md}px;
			margin-top: {pad_lg}px;
			padding: {pad_md}px {pad_md}px {pad_md}px {pad_md}px;
			font-weight: bold;
		}}
		QGroupBox::title {{
			subcontrol-origin: margin;
			subcontrol-position: top left;
			padding: 2px {pad_md}px;
			background: transparent;
		}}
		QLabel {{
			background: transparent;
		}}
		QLineEdit, QTextEdit, QPlainTextEdit, QTableWidget, QComboBox, QProgressBar {{
			background: {c['WIDGET_BG']};
			border: 1px solid {c['BORDER_COLOR']};
			border-radius: {r_sm}px;
			padding: {pad_sm}px {pad_md}px;
		}}
		QLineEdit:focus, QTextEdit:focus, QPlainTextEdit:focus, QComboBox:focus {{
			border: 1px solid {c['PRIMARY_ACCENT']};
		}}
		QPushButton {{
			background: {c['WIDGET_BG']};
			border: 1px solid {c['BORDER_COLOR']};
			border-radius: {r_sm}px;
			padding: {pad_sm}px {pad_lg}px;
		}}
		QPushButton:hover {{
			background: {c['WINDOW_BG']};
		}}
		QPushButton:pressed {{
			background: {c['BORDER_COLOR']};
		}}
		QTableWidget {{
			gridline-color: {c['BORDER_COLOR']};
			alternate-background-color: {c['TABLE_ALT_ROW']};
		}}
		QTableWidget::item {{
			padding: 0 {pad_sm}px;
			height: {row_height - 2}px;
		}}
		QTableWidget::item:selected {{
			background: {c['PRIMARY_ACCENT']};
			color: {c['SUCCESS_FG']};
		}}
		QHeaderView::section {{
			background: {c['WINDOW_BG']};
			border: 1px solid {c['BORDER_COLOR']};
			padding: {pad_sm}px {pad_md}px;
		}}
		QMenu {{
			background: {c['WIDGET_BG']};
			border: 1px solid {c['BORDER_COLOR']};
		}}
		QMenu::item:selected {{
			background: {c['PRIMARY_ACCENT']};
			color: {c['SUCCESS_FG']};
		}}
		QSplitter::handle {{
			background: {c['WINDOW_BG']};
		}}
		QSplitter::handle:hover {{ background: {c['BORDER_COLOR']}; }}
		QSplitter::handle:pressed {{ background: {c['PRIMARY_ACCENT']}; }}
		QProgressBar::chunk {{
			background: {c['PRIMARY_ACCENT']};
			border-radius: {r_sm}px;
		}}
		/* Primary Action Button (accent) */
		QPushButton.primary-action {{
			background: {c['SUCCESS_BG']};
			color: {c['SUCCESS_FG']};
			border: 1px solid {c['SUCCESS_BG']};
			font-weight: bold;
		}}
		QPushButton.primary-action:hover {{
			background: {QColor(c['SUCCESS_BG']).lighter(115).name()};
		}}
		QLabel#ThumbnailLabel {{
			background: {c['THUMBNAIL_BG']};
			color: {c['TEXT_MUTED']};
			border: 1px solid {c['BORDER_COLOR']};
			border-radius: {r_sm}px;
		}}
		/* === QTabWidget & QTabBar === */
		QTabWidget::pane {{
			border: 1px solid {c['BORDER_COLOR']};
			border-radius: {r_md}px;
			background: {c['WIDGET_BG']};
		}}
		QTabBar::tab {{
			background: {c['WINDOW_BG']};
			color: {c['TEXT_MUTED']};
			border: 1px solid {c['BORDER_COLOR']};
			border-bottom: none;
			border-top-left-radius: {r_sm}px;
			border-top-right-radius: {r_sm}px;
			padding: {pad_sm}px {pad_lg}px;
			margin-right: 2px;
			font-weight: bold;
		}}
		QTabBar::tab:selected {{
			background: {c['WIDGET_BG']};
			color: {c['TEXT_COLOR']};
			border-bottom: 2px solid {c['PRIMARY_ACCENT']};
		}}
		QTabBar::tab:hover:!selected {{
			background: {QColor(c['WINDOW_BG']).lighter(108).name()};
		}}
		QScrollArea {{
			background: transparent;
			border: none;
		}}
		/* === QStatusBar & Unified Footer === */
		QStatusBar {{
			background: {c['WINDOW_BG']};
			border-top: 1px solid {c['BORDER_COLOR']};
			color: {c['TEXT_MUTED']};
		}}
		QStatusBar QLabel {{
			color: {c['TEXT_MUTED']};
			padding: 0 4px;
		}}
		QStatusBar QPushButton {{
			padding: {pad_sm - 1}px {pad_md}px;
			margin: 1px 2px;
		}}
		/* === Thumbnail & Inspector Cards === */
		QFrame#ThumbnailBox {{
			background: {c['WIDGET_BG']};
			border: 1px solid {c['BORDER_COLOR']};
			border-radius: {r_md}px;
		}}
		QFrame.meta-pill {{
			background: {c['WINDOW_BG']};
			border: 1px solid {c['BORDER_COLOR']};
			border-radius: {r_sm}px;
			padding: 2px 8px;
		}}
		QFrame#PreviewCard {{
			background: {c['WINDOW_BG']};
			border: 1px solid {c['BORDER_COLOR']};
			border-radius: {r_sm}px;
			padding: 6px 8px;
		}}
		QLabel#PreviewText {{
			font-family: 'Consolas', 'Courier New', monospace;
			font-size: 8.5pt;
			color: {c['PRIMARY_ACCENT']};
		}}
		"""

	def apply(self, app, theme_name: str, density: DensityMode = "comfortable") -> str:
		theme = self.get_theme(theme_name)
		self.current_theme = theme.name
		self.current_density = density
		palette = self.build_palette(theme)
		app.setPalette(palette)
		qss = self.build_qss(theme, density)
		app.setStyleSheet(qss)
		return qss

	def icon_color(self, theme_name: str | None = None) -> str:
		t = self.get_theme(theme_name or self.current_theme)
		return t.colors["ICON_COLOR"]

	def colors(self, theme_name: str | None = None) -> Dict[str, str]:
		return self.get_theme(theme_name or self.current_theme).colors

