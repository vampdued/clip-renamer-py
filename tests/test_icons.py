"""Gates for the vendored SVG icon set and the icon renderer.

The artwork lives on disk (``design_system/icons/lucide/*.svg``) rather than in
Python string literals, so these tests are what guarantee the shipped files are
complete, loadable, and reachable from the registry the UI actually uses. They
also enforce the two rules that cannot be seen in a diff: every glyph keeps the
1.5 px effective stroke (AGENTS-DESIGN §7) and no shipped code reintroduces a
Unicode text glyph or emoji.
"""

import os
import re
import sys

import pytest
from PySide6.QtCore import QByteArray, QRectF
from PySide6.QtGui import QColor, QPainter, QPixmap
from PySide6.QtSvg import QSvgRenderer
from PySide6.QtWidgets import QApplication

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))

from design_system import icons  # noqa: E402

app = QApplication.instance() or QApplication([])

_REPO_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
_SCAN_DIRS = ("ui", "design_system", "cli", "clip_mcp")
_SCAN_FILES = ("rename_app.py",)
_SKIP_PARTS = {".venv", "build", "dist", "tests", "__pycache__"}

#: The four UI steps plus the three illustration steps (AGENTS-DESIGN §7).
ICON_SIZE_LADDER = (14, 16, 20, 24, 36, 48, 72)

#: Every literal way shipped code names a glyph. Variables are skipped: this is
#: a typo gate, not a data-flow analysis.
_NAME_PATTERNS = (
    re.compile(r"""get_icon\(\s*["']([a-z0-9_]+)["']"""),
    re.compile(r"""get_qss_icon_path\(\s*["']([a-z0-9_]+)["']"""),
    re.compile(r"""set_vector_icon\(\s*["']([a-z0-9_]+)["']"""),
    re.compile(r"""set_tab_icon\(\s*\d+\s*,\s*["']([a-z0-9_]+)["']"""),
    re.compile(r"""_tinted_icon_label\(\s*["']([a-z0-9_]+)["']"""),
    re.compile(r"""icon_name\s*=\s*["']([a-z0-9_]+)["']"""),
    re.compile(r"""badge_icon\(\s*[^,]+,\s*["']([a-z0-9_]+)["']"""),
)

_SIZE_PATTERNS = (
    re.compile(r"""(?:get_icon|get_qss_icon_path|set_tab_icon|badge_icon)\([^)]*?\bsize\s*=\s*(\d+)"""),
    re.compile(r"""_tinted_icon_label\(\s*["'][a-z0-9_]+["']\s*,\s*(\d+)"""),
)

#: Characters the icon set replaced. `•` and `·` are typography, not glyphs.
_TEXT_GLYPHS = re.compile(
    r"[\u2605\u2606\u2713\u2714\u2715\u2716\u2717\u2718\u25cf\u25cb\u21bb\u26a0"
    r"\u2726\u2795\u2796\u2b50\U0001F300-\U0001FAFF]"
)


def _iter_source_files():
    """Yields every shipped Python file that can name an icon."""
    for filename in _SCAN_FILES:
        yield os.path.join(_REPO_ROOT, filename)
    for folder in _SCAN_DIRS:
        for root, dirnames, filenames in os.walk(os.path.join(_REPO_ROOT, folder)):
            dirnames[:] = [name for name in dirnames if name not in _SKIP_PARTS]
            for filename in filenames:
                if filename.endswith(".py"):
                    yield os.path.join(root, filename)


def _read(path: str) -> str:
    with open(path, encoding="utf-8") as handle:
        return handle.read()


def test_icon_directory_resolves():
    """The vendored artwork must be findable from the source tree."""
    root = icons._resolve_icon_dir()
    assert root is not None
    assert os.path.isdir(root)
    assert os.path.basename(root) == "lucide"


def test_every_registry_file_loads():
    """Each registry entry came from a real file, and no file failed to parse."""
    root = icons._resolve_icon_dir()
    assert root is not None
    on_disk = {name[: -len(".svg")] for name in os.listdir(root) if name.endswith(".svg")}
    assert on_disk == set(icons.SVG_REGISTRY)
    assert len(on_disk) > 40

    for name, svg in icons.SVG_REGISTRY.items():
        assert svg.startswith("<svg"), f"{name}.svg does not start with <svg"
        assert svg.rstrip().endswith("</svg>"), f"{name}.svg is not closed"
        assert "currentColor" in svg, f"{name}.svg is not theme-tintable"
        if "stroke-width" in svg:
            assert 'stroke-width="2"' in svg, f"{name}.svg is not on the 2-unit reference weight"


def test_every_registry_file_is_on_the_24_unit_grid():
    """Art from a different grid would render off-centre at every ladder step."""
    for name, svg in icons.SVG_REGISTRY.items():
        assert 'viewBox="0 0 24 24"' in svg, f"{name}.svg is not on the 24-unit grid"
        assert 'width="24"' in svg and 'height="24"' in svg, f"{name}.svg declares a different artboard"


def _artboard_overflow(name: str, svg: str) -> float:
    """How far, in 24-unit art units, the glyph's ink escapes its own artboard.

    The renderer maps the viewBox exactly onto the pixmap, so anything drawn
    past 24 is cut off at paint time. Rendering into a canvas with a margin
    makes that lost ink visible instead of clipped.
    """
    inner, margin = 240, 24  # 10 device px per art unit
    canvas = QPixmap(inner + 2 * margin, inner + 2 * margin)
    canvas.fill(QColor(0, 0, 0, 0))
    prepared = icons._prepare_svg(name, svg, "#ffffff", 32)
    renderer = QSvgRenderer(QByteArray(prepared.encode("utf-8")))
    painter = QPainter(canvas)
    painter.setRenderHint(QPainter.RenderHint.Antialiasing, True)
    painter.translate(margin, margin)
    renderer.render(painter, QRectF(0.0, 0.0, float(inner), float(inner)))
    painter.end()

    image = canvas.toImage()
    high = margin + inner - 1
    worst = 0
    for y in range(image.height()):
        for x in range(image.width()):
            if x >= margin and x <= high and y >= margin and y <= high:
                continue
            if image.pixelColor(x, y).alpha() <= 16:
                continue
            worst = max(worst, max(margin - x, x - high, margin - y, y - high))
    return worst / (inner / icons._GRID)


def test_every_glyph_stays_inside_its_artboard():
    """Ink past the 24-unit canvas is silently clipped wherever the glyph is used.

    refresh.svg once carried an old orbit that reached x=27, so the arrow head
    was cut off in every button that asked for it; rename.svg's sheet ran one
    unit past the bottom edge.
    """
    overflow = {}
    for name, svg in icons.SVG_REGISTRY.items():
        worst = _artboard_overflow(name, svg)
        if worst > 0.3:
            overflow[name] = round(worst, 2)
    assert overflow == {}


def test_aliases_resolve_to_registered_glyphs():
    """Every alias must point at a glyph that exists, or the fallback is dead."""
    missing = {alias: target for alias, target in icons.ICON_ALIASES.items() if target not in icons.SVG_REGISTRY}
    assert missing == {}


def test_every_icon_reference_resolves():
    """Any literal glyph name in shipped code must exist (or alias to one).

    ``get_icon`` renders a loud placeholder for unknown names, so a typo ships as
    a red dashed box instead of a crash. This gate makes the typo fail here first.
    """
    missing = {}
    for path in _iter_source_files():
        text = _read(path)
        for pattern in _NAME_PATTERNS:
            for name in pattern.findall(text):
                if name not in icons.SVG_REGISTRY and name not in icons.ICON_ALIASES:
                    missing.setdefault(name, []).append(os.path.relpath(path, _REPO_ROOT))
    assert missing == {}


def test_icon_sizes_stay_on_the_ladder():
    """Literal sizes must be one of 14/16/20/24 (UI) or 36/48/72 (illustration)."""
    off_ladder = {}
    for path in _iter_source_files():
        text = _read(path)
        for pattern in _SIZE_PATTERNS:
            for size in pattern.findall(text):
                if int(size) not in ICON_SIZE_LADDER:
                    off_ladder.setdefault(int(size), []).append(os.path.relpath(path, _REPO_ROOT))
    assert off_ladder == {}


@pytest.mark.parametrize("name", sorted(icons.SVG_REGISTRY))
@pytest.mark.parametrize("size", (14, 16, 20, 24))
def test_effective_stroke_is_1_5px(name, size):
    """The outline must *measure* 1.5 px at every UI render size."""
    prepared = icons._prepare_svg(name, icons.SVG_REGISTRY[name], "#ffffff", size)
    match = re.search(r'stroke-width="([0-9.]+)"', prepared)
    if match is None:
        assert 'stroke="none"' in prepared, f"{name}.svg is neither stroked nor filled-only"
        return

    scale = icons._OPTICAL_SCALE.get(name, 1.0)
    effective = float(match.group(1)) * size * scale / icons._GRID
    assert effective == pytest.approx(icons._STROKE_PX, abs=0.01)


def test_illustrations_keep_the_arts_own_weight():
    """At 32 px and above the glyph is an illustration, not a 1.5 px UI icon."""
    assert icons._stroke_width_for(32) == 2.0
    assert icons._stroke_width_for(72) == 2.0
    assert icons._stroke_width_for(24) == pytest.approx(1.5 * 24 / 24)


@pytest.mark.parametrize("size", ICON_SIZE_LADDER)
def test_every_glyph_draws_visible_ink(size):
    """A glyph that renders nothing is a silently blank button."""
    for name, svg in icons.SVG_REGISTRY.items():
        pixmap = icons._render_pixmap(name, svg, "#ffffff", size, 1.0)
        image = pixmap.toImage()
        ink = sum(1 for y in range(image.height()) for x in range(image.width()) if image.pixelColor(x, y).alpha() > 16)
        assert ink / (size * size) >= 0.04, f"{name}.svg is nearly invisible at {size}px"


def test_badge_icon_composites_over_the_base_tile():
    """The favourite badge must change the tile instead of replacing it."""
    plain = QPixmap(64, 64)
    plain.fill(QColor("#123456"))

    marked = icons.badge_icon(
        plain,
        "star_filled",
        size=64,
        badge_size=16,
        color="#e8b931",
        background="#202124",
    )
    assert not marked.isNull()
    assert marked.pixmap(64, 64).toImage() != plain.toImage()

    bare = icons.badge_icon(None, "star_filled", size=16, badge_size=16)
    assert not bare.pixmap(16, 16).isNull()


def test_unknown_name_renders_a_visible_placeholder():
    """The fallback must be visible in review, never a silently blank icon."""
    placeholder = icons.get_icon("definitely_not_a_real_icon")
    assert not placeholder.isNull()
    assert not placeholder.pixmap(16, 16).isNull()


def test_no_text_glyphs_or_emoji_in_shipped_code():
    """Stars, checks, dots and emoji must come from the vector set, not strings."""
    offenders = {}
    for path in _iter_source_files():
        for lineno, line in enumerate(_read(path).splitlines(), 1):
            if _TEXT_GLYPHS.search(line):
                offenders[f"{os.path.relpath(path, _REPO_ROOT)}:{lineno}"] = line.strip()
    assert offenders == {}
