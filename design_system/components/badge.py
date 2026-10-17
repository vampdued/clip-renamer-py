"""design_system.components.badge — Reusable DSBadge status and metadata chips."""

from __future__ import annotations
from typing import Optional, Literal
from PySide6.QtCore import Qt
from PySide6.QtWidgets import QLabel, QWidget
from design_system.tokens import get_tokens, TypographyTokens, SpatialTokens

BadgeVariant = Literal["accent", "success", "warning", "danger", "neutral", "4k", "1080p", "720p", "hdr", "dovi"]


class DSBadge(QLabel):
    """Pill badge for technical attributes (resolution, format), counts, and semantic states."""

    def __init__(
        self,
        text: str = "",
        variant: BadgeVariant = "neutral",
        monospace: bool = True,
        theme: str = "light",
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
        spatial = SpatialTokens()
        font_family = TypographyTokens.FONT_FAMILY_MONO if self._monospace else TypographyTokens.FONT_FAMILY_SANS

        # (bg, fg, border) — semantic variants resolve to media-chip token pairs
        color_map = {
            "accent": (tokens.ACCENT_PRIMARY, tokens.TEXT_ON_ACCENT, tokens.ACCENT_PRIMARY),
            "success": (tokens.ACCENT_COMMIT, tokens.TEXT_ON_COMMIT, tokens.ACCENT_COMMIT),
            "warning": (tokens.BADGE_4K_BG, tokens.BADGE_4K_FG, tokens.BADGE_4K_BORDER),
            "danger": (tokens.BADGE_DANGER_BG, tokens.BADGE_DANGER_FG, tokens.BADGE_DANGER_BORDER),
            "neutral": (tokens.BADGE_MUTED_BG, tokens.BADGE_MUTED_FG, tokens.BADGE_MUTED_BORDER),
            "4k": (tokens.BADGE_4K_BG, tokens.BADGE_4K_FG, tokens.BADGE_4K_BORDER),
            "1080p": (tokens.BADGE_1080_BG, tokens.BADGE_1080_FG, tokens.BADGE_1080_BORDER),
            "720p": (tokens.BADGE_720_BG, tokens.BADGE_720_FG, tokens.BADGE_720_BORDER),
            "hdr": (tokens.BADGE_HDR_BG, tokens.BADGE_HDR_FG, tokens.BADGE_HDR_BORDER),
            "dovi": (tokens.BADGE_DOVI_BG, tokens.BADGE_DOVI_FG, tokens.BADGE_DOVI_BORDER),
        }

        bg, fg, border = color_map.get(
            variant, (tokens.BADGE_MUTED_BG, tokens.BADGE_MUTED_FG, tokens.BADGE_MUTED_BORDER)
        )

        self.setStyleSheet(f"""
            QLabel {{
                background-color: {bg};
                color: {fg};
                border: 1px solid {border};
                font-family: {font_family};
                font-size: {TypographyTokens.SIZE_MONO_BADGE}pt;
                font-weight: 700;
                border-radius: {spatial.RADIUS_MD}px;
                padding: 1px 7px;
            }}
        """)
