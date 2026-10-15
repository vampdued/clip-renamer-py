"""ui.theme package — Vector icon registry and LCD-calibrated theme stylesheets."""

from ui.theme.modern_icons import (
    IconManager,
    SVG_REGISTRY,
    get_icon,
    get_icon_manager,
    get_qss_icon_path,
)
from ui.theme.modern_themes import (
    DARK_PALETTE,
    LIGHT_PALETTE,
    ThemeManager,
    get_qss,
)

__all__ = [
    "IconManager",
    "SVG_REGISTRY",
    "get_icon",
    "get_icon_manager",
    "get_qss_icon_path",
    "DARK_PALETTE",
    "LIGHT_PALETTE",
    "ThemeManager",
    "get_qss",
]
