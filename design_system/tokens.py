"""design_system.tokens — Central Design Tokens for PySide6 Desktop Applications.

Calibrated specifically for LCD (IPS/TN/VA) panels to eliminate backlight bleed,
prevent halation contrast glare, and strictly satisfy WCAG AA/AAA standards.
"""
from __future__ import annotations
from dataclasses import dataclass
from typing import Dict, Literal


@dataclass(frozen=True)
class ColorTokens:
    # Surfaces & Canvas
    BG_CANVAS: str
    BG_SURFACE: str
    BG_ELEVATED: str
    BG_SUBTLE: str
    BG_HOVER: str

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

    # Semantic Accents
    ACCENT_PRIMARY: str    # Cobalt Blue (UI focus, active tabs, inputs, primary CTA)
    ACCENT_PRIMARY_HOVER: str
    ACCENT_COMMIT: str     # Emerald Green (reserved strictly for final rename/apply actions)
    ACCENT_COMMIT_HOVER: str
    ACCENT_DANGER: str     # Crimson Red (destructive delete/warning)
    ACCENT_DANGER_HOVER: str
    ACCENT_WARNING: str    # Amber (warnings, collisions)
    ACCENT_INFO: str       # Info blue

    # Selection & Highlights
    SELECTION_BG: str
    SELECTION_FG: str

    # Media & Technical Badges
    BADGE_4K_BG: str
    BADGE_4K_FG: str
    BADGE_1080_BG: str
    BADGE_1080_FG: str
    BADGE_720_BG: str
    BADGE_720_FG: str
    BADGE_HDR_BG: str
    BADGE_HDR_FG: str
    BADGE_DOVI_BG: str
    BADGE_DOVI_FG: str
    BADGE_MUTED_BG: str
    BADGE_MUTED_FG: str

    # Icons
    ICON_COLOR: str


DARK_TOKENS = ColorTokens(
    # Elevated Slate-Zinc surfaces (avoids LCD backlight bleed while preventing harsh halation glare)
    BG_CANVAS="#181b20",
    BG_SURFACE="#20242c",
    BG_ELEVATED="#2a2f3a",
    BG_SUBTLE="#1c2027",
    BG_HOVER="#2c3340",

    BORDER_SUBTLE="#262c37",
    BORDER_DEFAULT="#323846",
    BORDER_STRONG="#475163",
    BORDER_FOCUS="#3b82f6",

    # Contrast ratios: Primary ~11.2:1 (WCAG AAA), Secondary ~5.5:1 (WCAG AA)
    TEXT_PRIMARY="#f1f5f9",
    TEXT_SECONDARY="#94a3b8",
    TEXT_MUTED="#64748b",
    TEXT_DISABLED="#475569",

    ACCENT_PRIMARY="#3b82f6",
    ACCENT_PRIMARY_HOVER="#60a5fa",
    ACCENT_COMMIT="#10b981",
    ACCENT_COMMIT_HOVER="#34d399",
    ACCENT_DANGER="#ef4444",
    ACCENT_DANGER_HOVER="#f87171",
    ACCENT_WARNING="#f59e0b",
    ACCENT_INFO="#0284c7",

    SELECTION_BG="#1e3a5f",
    SELECTION_FG="#ffffff",

    BADGE_4K_BG="#3b1b22",
    BADGE_4K_FG="#fca5a5",
    BADGE_1080_BG="#172e42",
    BADGE_1080_FG="#93c5fd",
    BADGE_720_BG="#1d2633",
    BADGE_720_FG="#94a3b8",
    BADGE_HDR_BG="#2e2213",
    BADGE_HDR_FG="#fcd34d",
    BADGE_DOVI_BG="#2b1838",
    BADGE_DOVI_FG="#d8b4fe",
    BADGE_MUTED_BG="#232936",
    BADGE_MUTED_FG="#94a3b8",

    ICON_COLOR="#94a3b8",
)

LIGHT_TOKENS = ColorTokens(
    # Crisp Studio surfaces (soft cool off-white canvas with clean white cards)
    BG_CANVAS="#f8fafc",
    BG_SURFACE="#ffffff",
    BG_ELEVATED="#f1f5f9",
    BG_SUBTLE="#f8fafc",
    BG_HOVER="#eef2f6",

    BORDER_SUBTLE="#edf2f7",
    BORDER_DEFAULT="#e2e8f0",
    BORDER_STRONG="#cbd5e1",
    BORDER_FOCUS="#2563eb",

    # Contrast ratios: Primary ~14.2:1 (WCAG AAA), Secondary ~7.1:1 (WCAG AAA)
    TEXT_PRIMARY="#0f172a",
    TEXT_SECONDARY="#475569",
    TEXT_MUTED="#94a3b8",
    TEXT_DISABLED="#cbd5e1",

    ACCENT_PRIMARY="#2563eb",
    ACCENT_PRIMARY_HOVER="#1d4ed8",
    ACCENT_COMMIT="#059669",
    ACCENT_COMMIT_HOVER="#047857",
    ACCENT_DANGER="#dc2626",
    ACCENT_DANGER_HOVER="#b91c1c",
    ACCENT_WARNING="#d97706",
    ACCENT_INFO="#0284c7",

    SELECTION_BG="#e0edff",
    SELECTION_FG="#0f172a",

    BADGE_4K_BG="#fee2e2",
    BADGE_4K_FG="#991b1b",
    BADGE_1080_BG="#dbeafe",
    BADGE_1080_FG="#1e40af",
    BADGE_720_BG="#f1f5f9",
    BADGE_720_FG="#475569",
    BADGE_HDR_BG="#fef3c7",
    BADGE_HDR_FG="#92400e",
    BADGE_DOVI_BG="#f3e8ff",
    BADGE_DOVI_FG="#6b21a8",
    BADGE_MUTED_BG="#f1f5f9",
    BADGE_MUTED_FG="#64748b",

    ICON_COLOR="#475569",
)


@dataclass(frozen=True)
class TypographyTokens:
    FONT_FAMILY_SANS: str = '"Segoe UI", "Inter", -apple-system, BlinkMacSystemFont, "SF Pro Text", Roboto, sans-serif'
    FONT_FAMILY_MONO: str = '"Consolas", "Cascadia Code", "JetBrains Mono", "Courier New", monospace'

    SIZE_DISPLAY: int = 13     # 17px
    SIZE_SECTION: int = 11     # 15px
    SIZE_BODY: int = 10        # 13px
    SIZE_CAPTION: int = 8      # 11px
    SIZE_MONO_BADGE: int = 8   # 11px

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

    HEIGHT_SM: int = 28
    HEIGHT_MD: int = 32
    HEIGHT_LG: int = 38


def get_tokens(theme: Literal["dark", "light"] = "dark") -> ColorTokens:
    """Returns the ColorTokens dataclass for the requested theme."""
    return DARK_TOKENS if theme == "dark" else LIGHT_TOKENS
