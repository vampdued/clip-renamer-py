"""design_system.components.badge — Reusable DSBadge status and metadata chips."""
from __future__ import annotations
from typing import Optional, Literal
from PySide6.QtCore import Qt
from PySide6.QtWidgets import QLabel, QWidget
from design_system.tokens import ColorTokens, get_tokens, TypographyTokens

BadgeVariant = Literal[
    "accent", "success", "warning", "danger", "neutral",
    "4k", "1080p", "720p", "hdr", "dovi"
]


class DSBadge(QLabel):
    """Pill badge for technical attributes (resolution, format), counts, and semantic states."""

    def __init__(
        self,
        text: str = "",
        variant: BadgeVariant = "neutral",
        monospace: bool = True,
        theme: str = "dark",
        parent: Optional[QWidget] = None,
    ):
        super().__init__(text, parent)
        self._variant = variant
        self._monospace = monospace
        self._theme = theme

        self.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.apply_variant(variant, theme=theme)

    def apply_variant(self, variant: BadgeVariant, theme: Optional[str] = None):
        self._variant = variant
        if theme:
            self._theme = theme

        tokens = get_tokens(self._theme)
        font_family = TypographyTokens.FONT_FAMILY_MONO if self._monospace else TypographyTokens.FONT_FAMILY_SANS

        color_map = {
            "accent": (tokens.ACCENT_PRIMARY, "#ffffff"),
            "success": (tokens.ACCENT_COMMIT, "#ffffff"),
            "warning": (tokens.BADGE_HDR_BG, tokens.BADGE_HDR_FG),
            "danger": (tokens.BADGE_4K_BG, tokens.BADGE_4K_FG),
            "neutral": (tokens.BADGE_MUTED_BG, tokens.BADGE_MUTED_FG),
            "4k": (tokens.BADGE_4K_BG, tokens.BADGE_4K_FG),
            "1080p": (tokens.BADGE_1080_BG, tokens.BADGE_1080_FG),
            "720p": (tokens.BADGE_720_BG, tokens.BADGE_720_FG),
            "hdr": (tokens.BADGE_HDR_BG, tokens.BADGE_HDR_FG),
            "dovi": (tokens.BADGE_DOVI_BG, tokens.BADGE_DOVI_FG),
        }

        bg, fg = color_map.get(variant, (tokens.BADGE_MUTED_BG, tokens.BADGE_MUTED_FG))

        self.setStyleSheet(f"""
            QLabel {{
                background-color: {bg};
                color: {fg};
                font-family: {font_family};
                font-size: 8pt;
                font-weight: 600;
                border-radius: 4px;
                padding: 2px 7px;
            }}
        """)
