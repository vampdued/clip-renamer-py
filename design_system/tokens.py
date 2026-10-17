"""design_system.tokens — Central Design Tokens for Clip Renamer Pro.

The "Studio" visual language: calm LCD-calibrated surfaces, soft tinted
selections, and color-coded media badges. Studio Light is the default theme.

Accessibility contract: solid accent fills always pair with a dedicated
"on-fill" text token (``TEXT_ON_ACCENT`` / ``TEXT_ON_COMMIT``). Studio Dark
therefore flips solid fills to *dark* on-fill text so bright accents stay
WCAG AA-compliant; light themes use white on-fill text over deeper fills.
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
    ACCENT_WARNING: str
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


# === Studio Light — crisp cool-gray canvas, white cards, vivid cobalt accent ===
LIGHT_TOKENS = ColorTokens(
    BG_CANVAS="#f4f6f8",
    BG_SURFACE="#ffffff",
    BG_ELEVATED="#ffffff",
    BG_SUBTLE="#f8fafc",
    BG_HOVER="#eef2f6",
    BG_INSET="#eef1f5",
    BORDER_SUBTLE="#e8edf2",
    BORDER_DEFAULT="#d0d7de",
    BORDER_STRONG="#b8c2cc",
    BORDER_FOCUS="#1d6fdb",
    # Contrast vs surfaces: Primary ~15:1 (AAA), Secondary ~7:1 (AAA), Muted ~5:1 (AA)
    TEXT_PRIMARY="#1f2328",
    TEXT_SECONDARY="#57606a",
    TEXT_MUTED="#6e7781",
    TEXT_DISABLED="#a9b1ba",
    TEXT_ON_ACCENT="#ffffff",  # white on #1d6fdb ≈ 4.9:1 (AA)
    TEXT_ON_COMMIT="#ffffff",  # white on #047857 ≈ 5.4:1
    ACCENT_PRIMARY="#1d6fdb",
    ACCENT_PRIMARY_HOVER="#1b61bf",
    ACCENT_COMMIT="#047857",
    ACCENT_COMMIT_HOVER="#065f46",
    ACCENT_DANGER="#dc2626",
    ACCENT_DANGER_HOVER="#b91c1c",
    ACCENT_WARNING="#b45309",
    ACCENT_INFO="#1d6fdb",
    SELECTION_BG="#e3edfc",
    SELECTION_FG="#1b61bf",
    BADGE_4K_BG="#fef3c7",
    BADGE_4K_FG="#92400e",
    BADGE_4K_BORDER="#fcd34d",
    BADGE_1080_BG="#e3edfc",
    BADGE_1080_FG="#1b61bf",
    BADGE_1080_BORDER="#a9c8f5",
    BADGE_720_BG="#f0fdf4",
    BADGE_720_FG="#15803d",
    BADGE_720_BORDER="#86efac",
    BADGE_HDR_BG="#f3e8ff",
    BADGE_HDR_FG="#7e22ce",
    BADGE_HDR_BORDER="#d8b4fe",
    BADGE_DOVI_BG="#ffe4e6",
    BADGE_DOVI_FG="#be123c",
    BADGE_DOVI_BORDER="#fda4af",
    BADGE_SDR_BG="#f8fafc",
    BADGE_SDR_FG="#475569",
    BADGE_SDR_BORDER="#cbd5e1",
    BADGE_MUTED_BG="#f1f5f9",
    BADGE_MUTED_FG="#475569",
    BADGE_MUTED_BORDER="#cbd5e1",
    BADGE_DANGER_BG="#fee2e2",
    BADGE_DANGER_FG="#991b1b",
    BADGE_DANGER_BORDER="#fca5a5",
    ICON_COLOR="#57606a",
)

# === Studio Dark — near-black canvas, slate surfaces, vivid cobalt accent ===
DARK_TOKENS = ColorTokens(
    BG_CANVAS="#141618",
    BG_SURFACE="#1c1e22",
    BG_ELEVATED="#22252a",
    BG_SUBTLE="#181a1d",
    BG_HOVER="#24282e",
    BG_INSET="#22252a",
    BORDER_SUBTLE="#26292e",
    BORDER_DEFAULT="#30363d",
    BORDER_STRONG="#444c56",
    BORDER_FOCUS="#4c9ff5",
    TEXT_PRIMARY="#e6edf3",
    TEXT_SECONDARY="#a8b3bd",
    TEXT_MUTED="#8b949e",
    TEXT_DISABLED="#5c6670",
    TEXT_ON_ACCENT="#0b1220",  # dark ink on #4c9ff5 ≈ 7.1:1 (AAA)
    TEXT_ON_COMMIT="#04291b",  # dark ink on #34d399 ≈ 8.9:1 (AAA)
    ACCENT_PRIMARY="#4c9ff5",
    ACCENT_PRIMARY_HOVER="#7db8f8",
    ACCENT_COMMIT="#34d399",
    ACCENT_COMMIT_HOVER="#6ee7b7",
    ACCENT_DANGER="#ef4444",
    ACCENT_DANGER_HOVER="#dc2626",
    ACCENT_WARNING="#f59e0b",
    ACCENT_INFO="#4c9ff5",
    SELECTION_BG="#16283f",
    SELECTION_FG="#8ec4f9",
    BADGE_4K_BG="#3b2606",
    BADGE_4K_FG="#fcd34d",
    BADGE_4K_BORDER="#784b0f",
    BADGE_1080_BG="#0e2743",
    BADGE_1080_FG="#4c9ff5",
    BADGE_1080_BORDER="#1d4f86",
    BADGE_720_BG="#052e16",
    BADGE_720_FG="#4ade80",
    BADGE_720_BORDER="#166534",
    BADGE_HDR_BG="#2b143f",
    BADGE_HDR_FG="#c084fc",
    BADGE_HDR_BORDER="#581c87",
    BADGE_DOVI_BG="#3b121b",
    BADGE_DOVI_FG="#fb7185",
    BADGE_DOVI_BORDER="#881337",
    BADGE_SDR_BG="#21262d",
    BADGE_SDR_FG="#94a3b8",
    BADGE_SDR_BORDER="#334155",
    BADGE_MUTED_BG="#21262d",
    BADGE_MUTED_FG="#94a3b8",
    BADGE_MUTED_BORDER="#334155",
    BADGE_DANGER_BG="#3b1b1f",
    BADGE_DANGER_FG="#fca5a5",
    BADGE_DANGER_BORDER="#7f1d1d",
    ICON_COLOR="#c9d1d9",
)


@dataclass(frozen=True)
class TypographyTokens:
    FONT_FAMILY_SANS: str = (
        '"Segoe UI Variable", "Segoe UI", "Inter", -apple-system, "SF Pro Text", Roboto, sans-serif'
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


def get_tokens(theme: Literal["dark", "light"] = "light") -> ColorTokens:
    """Returns the ColorTokens dataclass for the requested theme."""
    return DARK_TOKENS if theme == "dark" else LIGHT_TOKENS


# === Active theme (lets components resolve theme-aware colors, e.g. icons) ===
_ACTIVE_THEME: Literal["dark", "light"] = "light"


def set_active_theme(theme: Literal["dark", "light"]):
    """Records which theme is currently applied application-wide."""
    global _ACTIVE_THEME
    _ACTIVE_THEME = theme


def active_theme() -> Literal["dark", "light"]:
    return _ACTIVE_THEME


def active_tokens() -> ColorTokens:
    return get_tokens(_ACTIVE_THEME)
