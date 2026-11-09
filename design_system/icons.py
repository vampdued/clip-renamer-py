"""design_system.icons — Centralized Vector SVG Icon Registry for PySide6.

Renders crisp, theme-aware Feather/Lucide vector icons directly via QSvgRenderer.
Artwork is vendored as SVG files under ``design_system/icons/lucide`` (see the
bundled licenses there); strokes are normalised to 1.5 px at the rendered size,
and every icon is cached as a multi-DPR ``QIcon``.
"""

from __future__ import annotations
import os
import re
import sys
import tempfile
import weakref
from typing import Dict, List, Optional
from PySide6.QtCore import QByteArray, QRectF, Qt
from PySide6.QtGui import QColor, QIcon, QPainter, QPixmap
from PySide6.QtSvg import QSvgRenderer

from design_system.tokens import LIGHT_TOKENS

# --- Rendering constants -------------------------------------------------------
#: Design-spec stroke (AGENTS-DESIGN §7): the outline must *measure* 1.5 px at
#: the size it is drawn, not carry a fixed stroke-width attribute. The art lives
#: on a 24-unit grid, so the SVG attribute is 1.5 * 24 / size.
_STROKE_PX = 1.5
_GRID = 24.0
#: At this size and above the glyph is an illustration, not a UI icon: keep the
#: art's own relative stroke so it scales with the drawing instead of vanishing.
_ILLUSTRATION_MIN = 32
#: Windows display scalings the icon is pre-rendered for. QIcon picks the best
#: variant per screen, which is what makes mixed-DPI multi-monitor setups crisp.
_DPR_VARIANTS = (1.0, 1.25, 1.5, 1.75, 2.0)

#: Rendered in place of an unknown icon name so a typo is visible, not blank.
_MISSING_ICON_SVG = (
    '<svg xmlns="http://www.w3.org/2000/svg" width="24" height="24" viewBox="0 0 24 24" '
    'fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" '
    'stroke-linejoin="round"><rect x="3" y="3" width="18" height="18" rx="3" '
    'stroke-dasharray="3 2"/><path d="M9.5 9a2.5 2.5 0 1 1 3.4 2.34c-.55.23-.9.77-.9 1.37v.29"/>'
    '<line x1="12" y1="16.8" x2="12.01" y2="16.8"/></svg>'
)
_MISSING_ICON_COLOR = "#e5484d"

#: Directory that holds the vendored Lucide-derived artwork (one file per
#: icon name). Kept as files, not Python literals, so an icon is reviewable in
#: a diff and replaceable by dropping in upstream art.
_ICON_DIR_NAME = os.path.join("design_system", "icons", "lucide")


def _resolve_icon_dir() -> Optional[str]:
    """Finds the icon directory in the source tree or a PyInstaller bundle."""
    candidates = []
    meipass = getattr(sys, "_MEIPASS", None)
    if meipass:
        candidates.append(os.path.join(meipass, _ICON_DIR_NAME))
        candidates.append(os.path.join(meipass, "icons", "lucide"))
    candidates.append(os.path.join(os.path.dirname(__file__), "icons", "lucide"))
    for candidate in candidates:
        if candidate and os.path.isdir(candidate):
            return candidate
    return None


def _load_svg_registry() -> Dict[str, str]:
    """Reads every ``<name>.svg`` in the icon directory into the registry."""
    root = _resolve_icon_dir()
    if root is None:
        return {}
    registry: Dict[str, str] = {}
    for filename in sorted(os.listdir(root)):
        if not filename.endswith(".svg"):
            continue
        try:
            with open(os.path.join(root, filename), encoding="utf-8") as handle:
                registry[filename[: -len(".svg")]] = handle.read().strip()
        except OSError:
            continue
    return registry


#: name -> SVG source. Populated from disk at import time.
SVG_REGISTRY: Dict[str, str] = _load_svg_registry()

#: Glyphs whose art reaches the 24-unit box edge are scaled about the centre so
#: they sit on Lucide's 2-unit inset like their neighbours instead of reading
#: ~8% larger at the same nominal size.
_OPTICAL_SCALE = {
    "preview": 0.8333,
    "settings": 0.8333,
    "sliders": 0.8333,
    "sun": 0.8333,
    "users": 0.8333,
}


def _stroke_width_for(size: int) -> float:
    """Stroke-width attribute that renders as 1.5 px at ``size``."""
    if size >= _ILLUSTRATION_MIN:
        return 2.0
    return round(_STROKE_PX * _GRID / max(1, size), 2)


def _prepare_svg(name: str, svg: str, color: str, size: int) -> str:
    """Tints, rescales and optically normalises one registry SVG."""
    scale = _OPTICAL_SCALE.get(name, 1.0)
    stroke = _stroke_width_for(size) / scale
    prepared = re.sub(r'stroke-width="[0-9.]+"', f'stroke-width="{stroke:g}"', svg)
    prepared = prepared.replace('stroke="currentColor"', f'stroke="{color}"')
    prepared = prepared.replace('fill="currentColor"', f'fill="{color}"')
    return _apply_optical_scale(prepared, scale) if scale != 1.0 else prepared


def _apply_optical_scale(svg: str, scale: float) -> str:
    """Scales a glyph about the grid centre (12,12) by wrapping it in a ``<g>``."""
    split = svg.index(">") + 1
    head, body = svg[:split], svg[split:]
    body = body[: body.rindex("</svg>")]
    offset = 12.0 * (1.0 - scale)
    return f'{head}<g transform="translate({offset:.4g} {offset:.4g}) scale({scale:.4g})">{body}</g></svg>'


def _render_pixmap(name: str, svg: str, color: str, size: int, dpr: float, right_inset: int = 0) -> QPixmap:
    """Rasterises one tinted SVG at a physical resolution for ``dpr``.

    ``right_inset`` widens the logical pixmap, leaving transparent space to the
    right of the glyph — the icon/label gap Qt's stylesheet engine cannot set.
    """
    logical_width = size + right_inset
    physical_w = max(1, round(logical_width * dpr))
    physical_h = max(1, round(size * dpr))
    pixmap = QPixmap(physical_w, physical_h)
    pixmap.setDevicePixelRatio(dpr)
    pixmap.fill(Qt.GlobalColor.transparent)

    renderer = QSvgRenderer(QByteArray(_prepare_svg(name, svg, color, size).encode("utf-8")))
    painter = QPainter(pixmap)
    painter.setRenderHint(QPainter.RenderHint.Antialiasing, True)
    painter.setRenderHint(QPainter.RenderHint.SmoothPixmapTransform, True)
    # Explicit logical target rect: with devicePixelRatio set, Qt scales the
    # painter by the DPR, and an unscaled render() call would overflow the
    # pixmap and clip the glyph's right/bottom edges.
    renderer.render(painter, QRectF(0.0, 0.0, float(size), float(size)))
    painter.end()
    return pixmap


# The single icon-alias vocabulary (F-129): fallback names for icons that
# exist in SVG_REGISTRY under a different key. Shared by get_icon() and
# get_qss_icon_path() so the two can never drift apart.
ICON_ALIASES = {
    "edit": "pencil",
    "delete": "trash",
    "remove": "trash",
    "add": "plus",
    "dismiss": "close",
    "inspector": "sidebar",
    "panel": "sidebar",
    "log": "file_text",
    "catalogue": "book_open",
    "library": "book_open",
    "actresses": "users",
    "performers": "users",
    "clock": "history",
    "eye": "preview",
    "new": "file_plus",
    "open": "folder",
    "quit": "log_out",
    "collapse_right": "panel_right_close",
    "panel_close": "panel_right_close",
    "cover_art": "image",
    "poster": "image",
    "mkv_props": "layers",
    "streams": "layers",
}


class IconRegistry:
    """Manages creation, tinting, and caching of QIcons from raw SVG vectors."""

    def __init__(self, default_color: str = LIGHT_TOKENS.ICON_COLOR):
        self.theme_icon_color = default_color
        self._cache: Dict[str, QIcon] = {}

    def set_theme_color(self, color: str):
        if color != self.theme_icon_color:
            self.theme_icon_color = color
            self._cache.clear()

    def get_icon(
        self,
        name: str,
        color_override: Optional[str] = None,
        size: int = 16,
        right_inset: int = 0,
    ) -> QIcon:
        color = color_override or self.theme_icon_color
        cache_key = f"{name}:{color}:{size}:{right_inset}"
        cached = self._cache.get(cache_key)
        if cached is not None:
            return cached

        svg = self._svg_for(name)

        if not svg:
            # Loud fallback: a missing glyph must be visible in review, never a
            # silently blank button. tests/test_icons.py keeps this unreachable
            # by failing on any unknown name in the source tree.
            svg = _MISSING_ICON_SVG
            color = _MISSING_ICON_COLOR

        icon = QIcon()
        for dpr in _DPR_VARIANTS:
            icon.addPixmap(_render_pixmap(name, svg, color, size, dpr, right_inset))

        self._cache[cache_key] = icon
        return icon

    @staticmethod
    def _svg_for(name: str) -> Optional[str]:
        """Registry lookup with alias fallback (``None`` when unknown)."""
        svg = SVG_REGISTRY.get(name)
        if not svg:
            # Fallback aliases (shared ICON_ALIASES table, F-129).
            svg = SVG_REGISTRY.get(ICON_ALIASES.get(name, ""))
        return svg


_GLOBAL_ICON_REGISTRY = IconRegistry()


def get_icon(
    name: str,
    color_override: Optional[str] = None,
    size: int = 16,
    right_inset: int = 0,
) -> QIcon:
    """Convenience helper to retrieve a cached tinted QIcon (16 px by default).

    ``right_inset`` widens the pixmap with transparent space on the right, which
    is how labelled buttons get their icon/label gap without a pixmap hack.
    """
    return _GLOBAL_ICON_REGISTRY.get_icon(name, color_override=color_override, size=size, right_inset=right_inset)


def set_global_icon_color(color: str):
    """Sets the default tint color for all global icons."""
    _GLOBAL_ICON_REGISTRY.set_theme_color(color)


def badge_icon(
    base: Optional[QPixmap],
    badge_name: str,
    *,
    size: int = 64,
    badge_size: int = 16,
    color: Optional[str] = None,
    background: Optional[str] = None,
) -> QIcon:
    """Returns a multi-DPR icon of ``base`` with ``badge_name`` in the top-right corner.

    ``base`` is scaled to fill a ``size`` × ``size`` tile; pass ``None`` for a bare
    badge centred on an empty tile. ``background`` paints a disc behind the badge
    so it stays legible over artwork or a photo of any brightness.
    """
    color = color or _GLOBAL_ICON_REGISTRY.theme_icon_color
    svg = _GLOBAL_ICON_REGISTRY._svg_for(badge_name) or _MISSING_ICON_SVG
    icon = QIcon()
    margin = 2

    for dpr in _DPR_VARIANTS:
        physical = max(1, round(size * dpr))
        tile = QPixmap(physical, physical)
        tile.fill(Qt.GlobalColor.transparent)

        painter = QPainter(tile)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing, True)
        painter.setRenderHint(QPainter.RenderHint.SmoothPixmapTransform, True)

        has_base = base is not None and not base.isNull()
        if has_base:
            painter.drawPixmap(
                0,
                0,
                base.scaled(
                    physical,
                    physical,
                    Qt.AspectRatioMode.KeepAspectRatioByExpanding,
                    Qt.TransformationMode.SmoothTransformation,
                ),
            )

        badge_physical = max(1, round(badge_size * dpr))
        if has_base:
            badge_x = physical - badge_physical - round(margin * dpr)
            badge_y = round(margin * dpr)
        else:
            badge_x = badge_y = (physical - badge_physical) // 2

        if background:
            diameter = badge_physical + round(4 * dpr)
            painter.setBrush(QColor(background))
            painter.setPen(Qt.PenStyle.NoPen)
            painter.drawEllipse(
                QRectF(
                    badge_x + badge_physical / 2 - diameter / 2,
                    badge_y + badge_physical / 2 - diameter / 2,
                    diameter,
                    diameter,
                )
            )

        # Render the badge straight into the physical tile: the stroke is prepared
        # for the logical size, so the target rect scales it with the tile (1.5 px).
        renderer = QSvgRenderer(QByteArray(_prepare_svg(badge_name, svg, color, badge_size).encode("utf-8")))
        renderer.render(painter, QRectF(badge_x, badge_y, badge_physical, badge_physical))
        painter.end()

        tile.setDevicePixelRatio(dpr)
        icon.addPixmap(tile)

    return icon


# === Icon refresh registry ===
# Components that carry vector icons register themselves here; a global theme
# switch re-tints every live icon bearer so no widget is left with a stale tint.
_ICON_REFRESH_TARGETS: "List[weakref.ReferenceType]" = []


def register_icon_target(obj) -> None:
    """Registers an object exposing ``refresh_vector_icon()`` for global re-tinting."""
    for ref in _ICON_REFRESH_TARGETS:
        if ref() is obj:
            return
    try:
        _ICON_REFRESH_TARGETS.append(weakref.ref(obj))
    except TypeError:
        pass  # non-weakreferencable object: skip silently


def refresh_registered_icons() -> None:
    """Re-tints every registered icon bearer; call after applying a new theme."""
    alive: "List[weakref.ReferenceType]" = []
    for ref in _ICON_REFRESH_TARGETS:
        obj = ref()
        if obj is None:
            continue
        alive.append(ref)
        try:
            obj.refresh_vector_icon()
        except RuntimeError:
            pass  # underlying C++ object already deleted
    _ICON_REFRESH_TARGETS[:] = alive


_QSS_ICON_DIR = os.path.join(tempfile.gettempdir(), "clip_renamer_qss_icons")


def get_qss_icon_path(name: str, color: str = LIGHT_TOKENS.ICON_COLOR, size: int = 16) -> str:
    """Writes a standalone tinted SVG for use in QSS ``url()`` rules; returns a forward-slash path.

    ``size`` is the size the stylesheet draws the file at, so the 1.5 px
    stroke target survives the round-trip through the file.
    """
    os.makedirs(_QSS_ICON_DIR, exist_ok=True)
    clean_color = color.replace("#", "").replace(" ", "").replace("(", "").replace(")", "").replace(",", "_").lower()
    filename = f"{name}_{clean_color}_{size}.svg"
    filepath = os.path.join(_QSS_ICON_DIR, filename)

    svg = _GLOBAL_ICON_REGISTRY._svg_for(name)
    if svg:
        with open(filepath, "w", encoding="utf-8") as f:
            f.write(_prepare_svg(name, svg, color, size))

    return filepath.replace("\\", "/")
