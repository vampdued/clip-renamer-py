"""Shared keyboard focus ring.

Ported from QTDS ``src/design_system/focus.py`` (qt-design-system @
``5dab5b8``) by copy-and-adapt, never imported — CRDS is the system of
record. QSS cannot draw a ring that sits *outside* a control's edge
with a gap, so every DS widget paints it itself. A 2px ring drawn
directly on the edge disappears on a filled orange button (the colors
match), hence the offset.

Contract for DS widgets:
1. Inherit ``DSFocusMixin`` *before* the Qt base class.
2. Call ``self._ds_init_margins()`` in ``__init__`` to reserve
   ``ring width + offset`` (4px) of transparent margin.
3. In ``paintEvent``, after the normal painting, call
   ``self.ds_paint_focus_ring(painter, radius)``.

The ring only shows for keyboard focus (Tab/Backtab/Shortcut), never for
mouse clicks. ThemeManager sets ``ds_ring_width``/``ds_ring_color`` on
apply (see ``design_system/__init__.py``).

Adaptations from the QTDS source (recorded, not silent):
- The ring colour is read from ``self.ds_ring_color`` (instance-first),
  not ``type(self).ds_ring_color``: a widget may override the colour
  per variant/state — ``DSButton`` does this, ringing filled primary /
  commit buttons in their on-fill colour (``TEXT_ON_ACCENT`` /
  ``TEXT_ON_COMMIT``) instead of ``BORDER_FOCUS``, which would be
  invisible on a ``#ff6500`` fill. Width/offset stay class-level, as
  in QTDS.
- The default ring colour is ``BORDER_FOCUS`` from the active tokens
  (``#ff6500`` in both themes today), not QTDS's blue ``#3b82f6``.
"""

from __future__ import annotations

from PySide6.QtCore import Qt
from PySide6.QtGui import QColor, QPainter, QPen

from design_system.tokens import SpatialTokens, active_tokens

_KEYBOARD_REASONS = frozenset(
    {
        Qt.FocusReason.TabFocusReason,
        Qt.FocusReason.BacktabFocusReason,
        Qt.FocusReason.ShortcutFocusReason,
        Qt.FocusReason.MenuBarFocusReason,
    }
)


class DSFocusMixin:
    """Mixin that adds the shared offset focus ring to any widget."""

    # Set by ThemeManager.apply() from the active tokens; defaults match
    # the light theme (BORDER_FOCUS is #ff6500 in both themes today).
    ds_ring_width: int = SpatialTokens.FOCUS_RING_WIDTH
    ds_ring_offset: int = SpatialTokens.FOCUS_RING_OFFSET
    ds_ring_color: str = active_tokens().BORDER_FOCUS

    _ds_focus_reason = None

    def _ds_init_margins(self) -> None:
        margin = int(type(self).ds_ring_width) + int(type(self).ds_ring_offset)
        self.setContentsMargins(margin, margin, margin, margin)

    # -- focus tracking -------------------------------------------------
    def focusInEvent(self, event):  # noqa: N802 (Qt naming)
        self._ds_focus_reason = event.reason()
        super().focusInEvent(event)
        self.update()

    def focusOutEvent(self, event):  # noqa: N802 (Qt naming)
        self._ds_focus_reason = None
        super().focusOutEvent(event)
        self.update()

    def ds_shows_focus_ring(self) -> bool:
        return hasattr(self, "hasFocus") and self.hasFocus() and self._ds_focus_reason in _KEYBOARD_REASONS

    # -- painting --------------------------------------------------------
    def ds_paint_focus_ring(self, painter: QPainter, radius: int = 6, rect=None) -> None:
        """Draw the ring in the reserved margin. Call after normal painting.

        ``rect`` defaults to the widget's own rect; a scroll area passes
        its viewport rect, because a ``QPainter`` on the scroll area
        itself cannot begin inside its ``paintEvent`` (Qt quirk, verified
        on QTableWidget) — the ring is painted on the viewport instead.
        """
        if not self.ds_shows_focus_ring():
            return
        width = int(type(self).ds_ring_width)
        offset = int(type(self).ds_ring_offset)
        inset = offset + width / 2.0
        rect = (self.rect() if rect is None else rect).adjusted(inset, inset, -inset, -inset)
        # Instance-first lookup: a widget may override the colour per
        # variant (see the module docstring); otherwise the class default.
        pen = QPen(QColor(self.ds_ring_color))
        pen.setWidth(width)
        painter.save()
        painter.setRenderHint(QPainter.RenderHint.Antialiasing, True)
        painter.setPen(pen)
        painter.setBrush(Qt.BrushStyle.NoBrush)
        painter.drawRoundedRect(rect, radius + offset, radius + offset)
        painter.restore()
