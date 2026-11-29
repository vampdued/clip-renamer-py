"""design_system.tokens — Central Design Tokens for Clip Renamer.

The "Blue" visual language (brand kit v2.0): clean, minimal, calm, precise.
Deep Charcoal (#202124) surfaces with Brand Blue (#4C8DFF) as the single
accent, used on a 90/9/1 budget — about 1% of pixels. Light is the default
theme; dark is kept at equal quality.

Accessibility contract: solid accent fills always pair with a dedicated
"on-fill" text token (``TEXT_ON_ACCENT`` / ``TEXT_ON_COMMIT``). For Brand Blue
(#4C8DFF), dark Deep Charcoal (#202124) text is enforced to guarantee WCAG AA
5.03:1 compliance (whereas white text on blue achieves only 3.2:1). Blue as
text uses ``ACCENT_TEXT`` (#2B5FD9 light, #4C8DFF dark), never raw #4C8DFF
on white (3.2:1).
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Literal


@dataclass(frozen=True)
class ColorTokens:
    # Surfaces & Canvas
    BG_CANVAS: str
    BG_SURFACE: str
    BG_ELEVATED: str
    BG_SUBTLE: str
    BG_HOVER: str
    BG_INSET: str  # media wells (thumbnail boxes)

    # Borders & Dividers
    BORDER_SUBTLE: str
    BORDER_DEFAULT: str
    BORDER_STRONG: str
    BORDER_FOCUS: str

    # Typography & Content
    TEXT_PRIMARY: str
    TEXT_SECONDARY: str
    TEXT_MUTED: str
    TEXT_DISABLED: str
    TEXT_ON_ACCENT: str  # text/icons painted on solid accent fills
    TEXT_ON_COMMIT: str  # text/icons painted on solid commit (rename) fills
    TEXT_ON_DANGER: str  # text/icons painted on solid danger fills (#ffffff)

    # Semantic Accents
    ACCENT_PRIMARY: str  # primary UI accent: focus, active tabs, primary CTA
    ACCENT_PRIMARY_HOVER: str
    ACCENT_PRESS: str  # pressed state for primary/commit fills (kit: #4888F8)
    ACCENT_COMMIT: str  # reserved strictly for final rename/apply actions
    ACCENT_COMMIT_HOVER: str
    ACCENT_DANGER: str
    ACCENT_DANGER_FILL: str  # AA-compliant solid fill for destructive confirmations
    ACCENT_DANGER_HOVER: str
    ACCENT_WARNING: str  # no _HOVER variant: warning states are static (F-134)
    ACCENT_SUCCESS: str  # kit status green, never blue, for success states
    ACCENT_TEXT: str  # AA-compliant blue as text/link (#2B5FD9 light, #4C8DFF dark)

    # Selection & Highlights
    SELECTION_BG: str  # soft tinted row/tab selection (never a solid fill)
    SELECTION_FG: str

    # Media & Technical Badge Chips
    BADGE_4K_BG: str
    BADGE_4K_FG: str
    BADGE_4K_BORDER: str
    BADGE_1080_BG: str
    BADGE_1080_FG: str
    BADGE_1080_BORDER: str
    BADGE_720_BG: str
    BADGE_720_FG: str
    BADGE_720_BORDER: str
    BADGE_HDR_BG: str
    BADGE_HDR_FG: str
    BADGE_HDR_BORDER: str
    BADGE_DOVI_BG: str
    BADGE_DOVI_FG: str
    BADGE_DOVI_BORDER: str
    BADGE_SDR_BG: str
    BADGE_SDR_FG: str
    BADGE_SDR_BORDER: str
    BADGE_MUTED_BG: str  # generic neutral chip
    BADGE_MUTED_FG: str
    BADGE_MUTED_BORDER: str
    BADGE_DANGER_BG: str  # semantic red chip (errors, collisions)
    BADGE_DANGER_FG: str
    BADGE_DANGER_BORDER: str

    # Icons
    ICON_COLOR: str


# === Blue Light — kit tokens: bg #F6F7F8, surface #FFFFFF, accent #4C8DFF ===
# Chips are neutral by default (raised fill); only the danger chip carries a
# status tint (12% of danger on the surface, 30% for its border).
LIGHT_TOKENS = ColorTokens(
    BG_CANVAS="#f6f7f8",
    BG_SURFACE="#ffffff",
    BG_ELEVATED="#f1f3f5",
    BG_SUBTLE="#f6f7f8",
    BG_HOVER="#e9ecef",
    BG_INSET="#e9ecef",
    BORDER_SUBTLE="#edeff1",
    BORDER_DEFAULT="#e6e8eb",
    BORDER_STRONG="#8a8f96",
    BORDER_FOCUS="#4c8dff",
    TEXT_PRIMARY="#202124",
    TEXT_SECONDARY="#5f6368",
    TEXT_MUTED="#62676e",
    TEXT_DISABLED="#a0a5aa",
    TEXT_ON_ACCENT="#202124",  # charcoal on #4c8dff ≈ 5.03:1 (WCAG AA)
    TEXT_ON_COMMIT="#202124",
    TEXT_ON_DANGER="#ffffff",  # white on #c2381a = 5.42:1, on #a82e14 = 6.85:1
    ACCENT_PRIMARY="#4c8dff",
    ACCENT_PRIMARY_HOVER="#6aa0ff",
    ACCENT_PRESS="#4888f8",
    ACCENT_COMMIT="#4c8dff",
    ACCENT_COMMIT_HOVER="#6aa0ff",
    ACCENT_DANGER="#c2381a",
    ACCENT_DANGER_FILL="#c2381a",
    ACCENT_DANGER_HOVER="#a82e14",
    ACCENT_WARNING="#8a6500",
    ACCENT_SUCCESS="#1e7a45",
    ACCENT_TEXT="#2b5fd9",  # 5.61:1 on white; raw #4c8dff is only 3.2:1
    SELECTION_BG="#e8f0fe",
    SELECTION_FG="#202124",
    BADGE_4K_BG="#f1f3f5",
    BADGE_4K_FG="#202124",
    BADGE_4K_BORDER="#e6e8eb",
    BADGE_1080_BG="#f1f3f5",
    BADGE_1080_FG="#202124",
    BADGE_1080_BORDER="#e6e8eb",
    BADGE_720_BG="#f1f3f5",
    BADGE_720_FG="#5f6368",
    BADGE_720_BORDER="#e6e8eb",
    BADGE_HDR_BG="#f1f3f5",
    BADGE_HDR_FG="#202124",
    BADGE_HDR_BORDER="#e6e8eb",
    BADGE_DOVI_BG="#f1f3f5",
    BADGE_DOVI_FG="#202124",
    BADGE_DOVI_BORDER="#e6e8eb",
    BADGE_SDR_BG="#f1f3f5",
    BADGE_SDR_FG="#5f6368",
    BADGE_SDR_BORDER="#e6e8eb",
    BADGE_MUTED_BG="#f1f3f5",
    BADGE_MUTED_FG="#5f6368",
    BADGE_MUTED_BORDER="#e6e8eb",
    BADGE_DANGER_BG="#f8e7e4",  # 12% of #c2381a on white
    BADGE_DANGER_FG="#c2381a",
    BADGE_DANGER_BORDER="#edc3ba",  # 30% of #c2381a on white
    ICON_COLOR="#5f6368",
)

# === Blue Dark — kit tokens: bg #1B1C1F, surface #202124, accent #4C8DFF ===
# Chips are neutral by default (raised fill); only the danger chip carries a
# status tint (12% of danger on the surface, 30% for its border).
DARK_TOKENS = ColorTokens(
    BG_CANVAS="#1b1c1f",
    BG_SURFACE="#202124",
    BG_ELEVATED="#26272b",
    BG_SUBTLE="#1b1c1f",
    BG_HOVER="#2e3035",
    BG_INSET="#1b1c1f",
    BORDER_SUBTLE="#26272b",
    BORDER_DEFAULT="#34363a",
    BORDER_STRONG="#676b73",
    BORDER_FOCUS="#4c8dff",
    TEXT_PRIMARY="#f1f3f4",
    TEXT_SECONDARY="#b4b7bc",
    TEXT_MUTED="#93979e",
    TEXT_DISABLED="#5f6368",
    TEXT_ON_ACCENT="#202124",  # charcoal on #4c8dff ≈ 5.03:1 (WCAG AA)
    TEXT_ON_COMMIT="#202124",
    TEXT_ON_DANGER="#ffffff",  # white on #c93b1c = 5.09:1, on #b23216 = 6.25:1
    ACCENT_PRIMARY="#4c8dff",
    ACCENT_PRIMARY_HOVER="#6aa0ff",
    ACCENT_PRESS="#4888f8",
    ACCENT_COMMIT="#4c8dff",
    ACCENT_COMMIT_HOVER="#6aa0ff",
    ACCENT_DANGER="#ff6a45",
    ACCENT_DANGER_FILL="#c93b1c",
    ACCENT_DANGER_HOVER="#b23216",
    ACCENT_WARNING="#e8b931",
    ACCENT_SUCCESS="#3fb27f",
    ACCENT_TEXT="#4c8dff",  # 5.03:1 on charcoal
    SELECTION_BG="#28354a",
    SELECTION_FG="#f1f3f4",
    BADGE_4K_BG="#26272b",
    BADGE_4K_FG="#f1f3f4",
    BADGE_4K_BORDER="#34363a",
    BADGE_1080_BG="#26272b",
    BADGE_1080_FG="#f1f3f4",
    BADGE_1080_BORDER="#34363a",
    BADGE_720_BG="#26272b",
    BADGE_720_FG="#b4b7bc",
    BADGE_720_BORDER="#34363a",
    BADGE_HDR_BG="#26272b",
    BADGE_HDR_FG="#f1f3f4",
    BADGE_HDR_BORDER="#34363a",
    BADGE_DOVI_BG="#26272b",
    BADGE_DOVI_FG="#f1f3f4",
    BADGE_DOVI_BORDER="#34363a",
    BADGE_SDR_BG="#26272b",
    BADGE_SDR_FG="#b4b7bc",
    BADGE_SDR_BORDER="#34363a",
    BADGE_MUTED_BG="#26272b",
    BADGE_MUTED_FG="#b4b7bc",
    BADGE_MUTED_BORDER="#34363a",
    BADGE_DANGER_BG="#3b2a28",  # 12% of #ff6a45 on #202124
    BADGE_DANGER_FG="#ff6a45",
    BADGE_DANGER_BORDER="#63372e",  # 30% of #ff6a45 on #202124
    ICON_COLOR="#b4b7bc",
)


@dataclass(frozen=True)
class TypographyTokens:
    FONT_FAMILY_SANS: str = (
        '"Inter", "Segoe UI Variable", "Segoe UI", "Nirmala UI", -apple-system, "SF Pro Text", Roboto, sans-serif'
    )
    FONT_FAMILY_MONO: str = '"JetBrains Mono", "Cascadia Code", "Consolas", "Courier New", monospace'

    SIZE_DISPLAY: int = 18
    SIZE_SECTION: int = 15
    SIZE_BODY: int = 13
    SIZE_CAPTION: int = 12
    SIZE_MONO: int = 13
    SIZE_MONO_BADGE: int = 12

    WEIGHT_REGULAR: int = 400
    WEIGHT_MEDIUM: int = 500
    WEIGHT_SEMIBOLD: int = 600
    WEIGHT_BOLD: int = 700


@dataclass(frozen=True)
class SpatialTokens:
    SPACE_1: int = 4
    SPACE_2: int = 8
    SPACE_3: int = 12
    SPACE_4: int = 16
    SPACE_6: int = 24
    SPACE_8: int = 32

    RADIUS_SM: int = 4
    RADIUS_MD: int = 6
    RADIUS_LG: int = 10
    RADIUS_XL: int = 12
    RADIUS_PILL: int = 14

    HEIGHT_SM: int = 24
    HEIGHT_MD: int = 32  # kit: buttons 32px (compact 28px)
    HEIGHT_LG: int = 34

    ROW_HEIGHT: int = 36  # kit: 36px table rows, no zebra striping
    CONTROL_HEIGHT: int = 32  # kit: 32px interactive controls
    LABEL_COL_WIDTH: int = 96  # fixed-width metadata label column (12 * 8px)


def get_tokens(theme: Literal["dark", "light"] = "light") -> ColorTokens:
    """Returns the ColorTokens dataclass for the requested theme."""
    return DARK_TOKENS if theme == "dark" else LIGHT_TOKENS


# === Active theme (lets components resolve theme-aware colors, e.g. icons) ===
_ACTIVE_THEME: Literal["dark", "light"] = "light"


def set_active_theme(theme: Literal["dark", "light"]):
    """Records which theme is currently applied application-wide."""
    global _ACTIVE_THEME
    _ACTIVE_THEME = theme


def get_active_theme() -> Literal["dark", "light"]:
    """Returns the currently active application theme name."""
    return _ACTIVE_THEME


def active_tokens() -> ColorTokens:
    return get_tokens(_ACTIVE_THEME)
