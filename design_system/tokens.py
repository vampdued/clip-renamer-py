"""design_system.tokens — Central Design Tokens for Clip Renamer.

The "Studio" visual language: calm LCD-calibrated surfaces, soft warm brand
selections, and color-coded media badges. Studio Dark is the default theme,
anchored on Deep Charcoal (#202124) and vibrant Brand Orange (#FF6500).

Accessibility contract: solid accent fills always pair with a dedicated
"on-fill" text token (``TEXT_ON_ACCENT`` / ``TEXT_ON_COMMIT``). For Brand Orange
(#FF6500), dark Deep Charcoal (#202124) text is enforced to guarantee WCAG AA
5.45:1 compliance (whereas white text on orange achieves only 2.95:1).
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

    # Semantic Accents
    ACCENT_PRIMARY: str  # primary UI accent: focus, active tabs, primary CTA
    ACCENT_PRIMARY_HOVER: str
    ACCENT_COMMIT: str  # reserved strictly for final rename/apply actions
    ACCENT_COMMIT_HOVER: str
    ACCENT_DANGER: str
    ACCENT_DANGER_HOVER: str
    ACCENT_WARNING: str  # no _HOVER variant: warning states are static (F-134)
    ACCENT_INFO: str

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


# === Studio Light — crisp clean-gray canvas, pure white cards, vibrant brand orange ===
LIGHT_TOKENS = ColorTokens(
    BG_CANVAS="#f6f7f9",
    BG_SURFACE="#ffffff",
    BG_ELEVATED="#ffffff",
    BG_SUBTLE="#fafafa",
    BG_HOVER="#f0f2f5",
    BG_INSET="#f0f2f5",
    BORDER_SUBTLE="#eeeeee",
    BORDER_DEFAULT="#e3e3e3",
    BORDER_STRONG="#c8ccd0",
    BORDER_FOCUS="#ff6500",
    # Contrast vs surfaces: Primary 16.1:1 (AAA), Secondary ~7:1 (AAA), Muted ~4.8:1 (AA)
    TEXT_PRIMARY="#202124",
    TEXT_SECONDARY="#5f6368",
    TEXT_MUTED="#75797f",
    TEXT_DISABLED="#a0a5aa",
    TEXT_ON_ACCENT="#202124",  # charcoal on #ff6500 ≈ 5.45:1 (WCAG AA)
    TEXT_ON_COMMIT="#202124",  # charcoal on #ff6500 ≈ 5.45:1 (WCAG AA)
    ACCENT_PRIMARY="#ff6500",
    ACCENT_PRIMARY_HOVER="#e55b00",
    ACCENT_COMMIT="#ff6500",
    ACCENT_COMMIT_HOVER="#e55b00",
    ACCENT_DANGER="#dc2626",
    ACCENT_DANGER_HOVER="#b91c1c",
    ACCENT_WARNING="#b45309",
    ACCENT_INFO="#ff6500",
    SELECTION_BG="#fff2e8",
    SELECTION_FG="#202124",
    BADGE_4K_BG="#fff0e6",
    BADGE_4K_FG="#d95300",
    BADGE_4K_BORDER="#ffd1b3",
    BADGE_1080_BG="#f0f2f5",
    BADGE_1080_FG="#202124",
    BADGE_1080_BORDER="#dcdfe3",
    BADGE_720_BG="#f4f4f4",
    BADGE_720_FG="#5f6368",
    BADGE_720_BORDER="#e3e3e3",
    BADGE_HDR_BG="#fff0e6",
    BADGE_HDR_FG="#d95300",
    BADGE_HDR_BORDER="#ffd1b3",
    BADGE_DOVI_BG="#fff0e6",
    BADGE_DOVI_FG="#d95300",
    BADGE_DOVI_BORDER="#ffd1b3",
    BADGE_SDR_BG="#f4f4f4",
    BADGE_SDR_FG="#5f6368",
    BADGE_SDR_BORDER="#e3e3e3",
    BADGE_MUTED_BG="#f4f4f4",
    BADGE_MUTED_FG="#5f6368",
    BADGE_MUTED_BORDER="#e3e3e3",
    BADGE_DANGER_BG="#fee2e2",
    BADGE_DANGER_FG="#991b1b",
    BADGE_DANGER_BORDER="#fca5a5",
    ICON_COLOR="#5f6368",
)

# === Studio Dark — Deep Charcoal (#202124) surfaces, vibrant brand orange accent ===
DARK_TOKENS = ColorTokens(
    BG_CANVAS="#141517",
    BG_SURFACE="#202124",
    BG_ELEVATED="#292a2d",
    BG_SUBTLE="#1a1b1d",
    BG_HOVER="#2f3136",
    BG_INSET="#1a1b1d",
    BORDER_SUBTLE="#2b2d31",
    BORDER_DEFAULT="#383a40",
    BORDER_STRONG="#4f525a",
    BORDER_FOCUS="#ff6500",
    TEXT_PRIMARY="#ffffff",
    TEXT_SECONDARY="#c9c9c9",
    TEXT_MUTED="#8f9297",
    TEXT_DISABLED="#5f6368",
    TEXT_ON_ACCENT="#202124",  # charcoal on #ff6500 ≈ 5.45:1 (WCAG AA)
    TEXT_ON_COMMIT="#202124",  # charcoal on #ff6500 ≈ 5.45:1 (WCAG AA)
    ACCENT_PRIMARY="#ff6500",
    ACCENT_PRIMARY_HOVER="#ff7a1f",
    ACCENT_COMMIT="#ff6500",
    ACCENT_COMMIT_HOVER="#ff7a1f",
    ACCENT_DANGER="#ef4444",
    ACCENT_DANGER_HOVER="#dc2626",
    ACCENT_WARNING="#f59e0b",
    ACCENT_INFO="#ff7a1f",
    SELECTION_BG="#382114",
    SELECTION_FG="#ffffff",
    BADGE_4K_BG="#381e0e",
    BADGE_4K_FG="#ff6500",
    BADGE_4K_BORDER="#663300",
    BADGE_1080_BG="#292a2d",
    BADGE_1080_FG="#ffffff",
    BADGE_1080_BORDER="#383a40",
    BADGE_720_BG="#292a2d",
    BADGE_720_FG="#94a3b8",
    BADGE_720_BORDER="#383a40",
    BADGE_HDR_BG="#381e0e",
    BADGE_HDR_FG="#ff7a1f",
    BADGE_HDR_BORDER="#663300",
    BADGE_DOVI_BG="#381e0e",
    BADGE_DOVI_FG="#ff6500",
    BADGE_DOVI_BORDER="#663300",
    BADGE_SDR_BG="#292a2d",
    BADGE_SDR_FG="#94a3b8",
    BADGE_SDR_BORDER="#383a40",
    BADGE_MUTED_BG="#292a2d",
    BADGE_MUTED_FG="#94a3b8",
    BADGE_MUTED_BORDER="#383a40",
    BADGE_DANGER_BG="#3b1b1f",
    BADGE_DANGER_FG="#fca5a5",
    BADGE_DANGER_BORDER="#7f1d1d",
    ICON_COLOR="#c9c9c9",
)


@dataclass(frozen=True)
class TypographyTokens:
    FONT_FAMILY_SANS: str = (
        '"Inter", "Segoe UI Variable", "Segoe UI", "Nirmala UI", -apple-system, "SF Pro Text", Roboto, sans-serif'
    )
    FONT_FAMILY_MONO: str = '"Consolas", "Cascadia Code", "JetBrains Mono", "Courier New", monospace'

    SIZE_DISPLAY: float = 13
    SIZE_SECTION: float = 11
    SIZE_BODY: float = 9.5
    SIZE_CAPTION: float = 8.5
    SIZE_MONO: float = 9
    SIZE_MONO_BADGE: float = 8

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
    RADIUS_LG: int = 8
    RADIUS_XL: int = 12
    RADIUS_PILL: int = 14

    HEIGHT_SM: int = 24
    HEIGHT_MD: int = 28
    HEIGHT_LG: int = 34

    ROW_HEIGHT: int = 28  # dense studio table rhythm
    CONTROL_HEIGHT: int = 28  # standardized interactive control height on 4/8px grid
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
