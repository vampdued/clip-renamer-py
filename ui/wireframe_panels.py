"""ui.wireframe_panels — Presenter protocols and placeholder views for future drawer tools.

Provides:
- SideDrawerPresenter: Duck-typed protocol for drawer pages
- CoverArtWireframePanel: Placeholder presenter for TMDB poster browsing and keyframe extraction
- MkvPropertiesWireframePanel: Placeholder presenter for MKV stream tags and mkvpropedit operations
"""

from __future__ import annotations

from typing import Any, List, Optional, Protocol, Sequence, runtime_checkable

from PySide6.QtCore import Qt
from PySide6.QtWidgets import (
    QFrame,
    QHBoxLayout,
    QLabel,
    QScrollArea,
    QVBoxLayout,
    QWidget,
)

from design_system.icons import get_icon, register_icon_target
from design_system.tokens import active_tokens


@runtime_checkable
class SideDrawerPresenter(Protocol):
    """Protocol for widgets hosted as pages in RightDrawerContainer."""

    def bind(self, clips: Sequence[Any]) -> None:
        """Update presenter state with selected clips."""
        ...

    def clear(self) -> None:
        """Reset presenter state when selection is empty."""
        ...

    def refresh_theme(self, theme_name: str) -> None:
        """Update any cached icon tints or delegate colors."""
        ...


class BaseWireframePanel(QWidget):
    """Shared base widget for upcoming tool drawer wireframe presenters."""

    def __init__(
        self,
        title: str,
        subtitle: str,
        icon_name: str,
        phase_label: str,
        capabilities: Sequence[str],
        parent: Optional[QWidget] = None,
    ):
        super().__init__(parent)
        self._icon_name = icon_name
        self._phase_label = phase_label

        scroll = QScrollArea(self)
        scroll.setWidgetResizable(True)
        scroll.setFrameShape(QFrame.Shape.NoFrame)

        container = QWidget()
        layout = QVBoxLayout(container)
        layout.setContentsMargins(16, 20, 16, 20)
        layout.setSpacing(16)
        layout.setAlignment(Qt.AlignmentFlag.AlignTop)

        # Wireframe Hero Card
        card = QFrame()
        card.setProperty("class", "wireframe-card")
        card_layout = QVBoxLayout(card)
        card_layout.setContentsMargins(16, 16, 16, 16)
        card_layout.setSpacing(12)
        card_layout.setAlignment(Qt.AlignmentFlag.AlignHCenter)

        # Vector Icon
        self.icon_label = QLabel()
        self.icon_label.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self._update_icon()
        card_layout.addWidget(self.icon_label)

        # Title
        title_label = QLabel(title)
        title_label.setProperty("class", "wireframe-title")
        title_label.setAlignment(Qt.AlignmentFlag.AlignCenter)
        title_label.setWordWrap(True)
        card_layout.addWidget(title_label)

        # Subtitle
        sub_label = QLabel(subtitle)
        sub_label.setProperty("class", "wireframe-desc")
        sub_label.setAlignment(Qt.AlignmentFlag.AlignCenter)
        sub_label.setWordWrap(True)
        card_layout.addWidget(sub_label)

        # Phase Badge
        phase_badge = QLabel(phase_label)
        phase_badge.setProperty("class", "hint-label")
        phase_badge.setAlignment(Qt.AlignmentFlag.AlignCenter)
        card_layout.addWidget(phase_badge)

        layout.addWidget(card)

        # Capabilities List
        caps_card = QFrame()
        caps_card.setObjectName("CapabilitiesCard")
        caps_layout = QVBoxLayout(caps_card)
        caps_layout.setContentsMargins(8, 8, 8, 8)
        caps_layout.setSpacing(8)

        caps_title = QLabel("PLANNED CAPABILITIES")
        caps_title.setProperty("class", "field-label")
        caps_layout.addWidget(caps_title)

        self._bullet_labels: List[QLabel] = []
        for cap in capabilities:
            row = QHBoxLayout()
            row.setSpacing(6)
            bullet = QLabel()
            bullet.setFixedSize(14, 14)
            bullet.setProperty("class", "success-label")
            self._bullet_labels.append(bullet)
            text = QLabel(cap)
            text.setProperty("class", "hint-label")
            text.setWordWrap(True)
            row.addWidget(bullet)
            row.addWidget(text, 1)
            caps_layout.addLayout(row)

        self._update_icon()

        layout.addWidget(caps_card)

        # Selection Status Indicator
        self.status_label = QLabel("No clip selected")
        self.status_label.setProperty("class", "hint-label")
        self.status_label.setAlignment(Qt.AlignmentFlag.AlignCenter)
        layout.addWidget(self.status_label)

        layout.addStretch(1)

        scroll.setWidget(container)
        root_layout = QVBoxLayout(self)
        root_layout.setContentsMargins(0, 0, 0, 0)
        root_layout.addWidget(scroll)

        register_icon_target(self)

    def _update_icon(self) -> None:
        icon = get_icon(self._icon_name, size=36)
        pix = icon.pixmap(36, 36)
        self.icon_label.setPixmap(pix)
        bullet_icon = get_icon("check", color_override=active_tokens().ACCENT_SUCCESS, size=14)
        for bullet in getattr(self, "_bullet_labels", []):
            bullet.setPixmap(bullet_icon.pixmap(14, 14))

    def refresh_vector_icon(self) -> None:
        self._update_icon()

    def refresh_theme(self, theme_name: str) -> None:
        self._update_icon()

    def bind(self, clips: Sequence[Any]) -> None:
        count = len(clips)
        if count == 0:
            self.status_label.setText("No clip selected")
        elif count == 1:
            name = getattr(clips[0], "filename", "1 clip selected")
            self.status_label.setText(f"Active clip: {name}")
        else:
            self.status_label.setText(f"{count} clips selected in batch")

    def clear(self) -> None:
        self.status_label.setText("No clip selected")


class CoverArtWireframePanel(BaseWireframePanel):
    """Wireframe presenter for Cover Art, Poster selection, and Keyframe extraction."""

    def __init__(self, parent: Optional[QWidget] = None):
        super().__init__(
            title="Cover Art & Poster Browser",
            subtitle="Browse TMDB movie posters, drag & drop external images, or extract keyframe stills directly from the source video.",
            icon_name="image",
            phase_label="Preview — coming soon",
            capabilities=[
                "TMDB multi-poster carousel with high-res caching",
                "Drag-and-drop custom cover artwork assignment",
                "Lossless embedded thumbnail extraction via ffmpeg",
                "Automatic poster sidecar export (.jpg / .png)",
            ],
            parent=parent,
        )


class MkvPropertiesWireframePanel(BaseWireframePanel):
    """Wireframe presenter for MKV container tracks, language tagging, and flags."""

    def __init__(self, parent: Optional[QWidget] = None):
        super().__init__(
            title="MKV Stream Properties & Tags",
            subtitle="Deep container stream analysis and lightning-fast header tagging via mkvpropedit without remuxing.",
            icon_name="layers",
            phase_label="Preview — coming soon",
            capabilities=[
                "Video, audio, and subtitle track breakdown table",
                "ISO 639-2 language code assignment and naming",
                "Toggle default and forced track flags instantly",
                "Inspect and export embedded fonts and attachments",
            ],
            parent=parent,
        )
