"""Render the icon contact sheet committed at ``docs/design/icon-sheet.png``.

Run after touching any artwork under ``design_system/icons/lucide``:

    QT_QPA_PLATFORM=offscreen uv run python tools/render_icon_sheet.py

The sheet is a review artefact, not a runtime asset: it shows every glyph on the
four UI ladder steps in both themes so a wrong stroke, off-centre art or a
missing file is visible without launching the app.
"""

from __future__ import annotations

import argparse
import os
import sys

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6.QtGui import QColor, QFont, QImage, QPainter, QPixmap  # noqa: E402
from PySide6.QtWidgets import QApplication  # noqa: E402

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)

from design_system.icons import SVG_REGISTRY, _render_pixmap  # noqa: E402
from design_system.tokens import get_tokens  # noqa: E402
from design_system import apply_application_font, configure_font_engine  # noqa: E402

LADDER = (14, 16, 20, 24)
COLUMNS = 14
CELL_WIDTH = 104
CELL_HEIGHT = 86
MARGIN = 32
HEADER_HEIGHT = 64
THEME_HEADER_HEIGHT = 40
SECTION_GAP = 28
SUPERSAMPLE = 2.0


def _draw_theme_section(painter: QPainter, theme: str, top: int, width: int) -> int:
    tokens = get_tokens(theme)
    names = sorted(SVG_REGISTRY)
    rows = (len(names) + COLUMNS - 1) // COLUMNS
    section_height = THEME_HEADER_HEIGHT + rows * CELL_HEIGHT + 16

    painter.fillRect(0, top, width, section_height, QColor(tokens.BG_CANVAS))

    title_font = QFont()
    title_font.setPixelSize(15)
    title_font.setBold(True)
    painter.setFont(title_font)
    painter.setPen(QColor(tokens.TEXT_PRIMARY))
    painter.drawText(MARGIN, top + 28, f"{theme.capitalize()} theme — 14 / 16 / 20 / 24 px")

    label_font = QFont()
    label_font.setPixelSize(9)
    cell_top = top + THEME_HEADER_HEIGHT
    for index, name in enumerate(names):
        column = index % COLUMNS
        row = index // COLUMNS
        left = MARGIN + column * CELL_WIDTH
        y = cell_top + row * CELL_HEIGHT

        icon_x = left
        for step in LADDER:
            pixmap = _render_pixmap(name, SVG_REGISTRY[name], tokens.ICON_COLOR, step, SUPERSAMPLE)
            painter.drawPixmap(icon_x, y + 12, pixmap)
            icon_x += step + 6

        painter.setFont(label_font)
        painter.setPen(QColor(tokens.TEXT_MUTED))
        painter.drawText(left, y + CELL_HEIGHT - 8, name)

        painter.setPen(QColor(tokens.BORDER_SUBTLE))
        painter.drawLine(left, y + CELL_HEIGHT - 4, left + CELL_WIDTH - 16, y + CELL_HEIGHT - 4)

    return top + section_height + SECTION_GAP


def render_sheet(out_path: str) -> str:
    """Writes the two-theme contact sheet and returns the absolute path."""
    app = QApplication.instance() or QApplication([])  # noqa: F841
    configure_font_engine()
    apply_application_font(app)

    names = SVG_REGISTRY
    rows = (len(names) + COLUMNS - 1) // COLUMNS
    width = MARGIN * 2 + COLUMNS * CELL_WIDTH
    theme_height = THEME_HEADER_HEIGHT + rows * CELL_HEIGHT + 16
    height = HEADER_HEIGHT + 2 * (theme_height + SECTION_GAP) + 8

    sheet = QImage(width, height, QImage.Format.Format_ARGB32_Premultiplied)
    sheet.fill(QColor(get_tokens("dark").BG_CANVAS))

    painter = QPainter(sheet)
    painter.setRenderHint(QPainter.RenderHint.Antialiasing, True)
    painter.setRenderHint(QPainter.RenderHint.SmoothPixmapTransform, True)

    header_font = QFont()
    header_font.setPixelSize(22)
    header_font.setBold(True)
    painter.setFont(header_font)
    painter.setPen(QColor(get_tokens("dark").TEXT_PRIMARY))
    painter.drawText(MARGIN, 38, "Clip Renamer — icon set contact sheet")

    subtitle_font = QFont()
    subtitle_font.setPixelSize(11)
    painter.setFont(subtitle_font)
    painter.setPen(QColor(get_tokens("dark").TEXT_MUTED))
    painter.drawText(
        MARGIN,
        56,
        "Every vendored glyph at the four UI ladder steps. Regenerate with tools/render_icon_sheet.py.",
    )

    top = HEADER_HEIGHT
    for theme in ("dark", "light"):
        top = _draw_theme_section(painter, theme, top, width)

    painter.end()

    os.makedirs(os.path.dirname(os.path.abspath(out_path)), exist_ok=True)
    saved: QPixmap = QPixmap.fromImage(sheet)
    if not saved.save(out_path, "PNG"):
        raise SystemExit(f"could not write {out_path}")
    return os.path.abspath(out_path)


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--out",
        default=os.path.join(ROOT, "docs", "design", "icon-sheet.png"),
        help="output PNG path (default: docs/design/icon-sheet.png)",
    )
    args = parser.parse_args()
    print(render_sheet(args.out))


if __name__ == "__main__":
    main()
