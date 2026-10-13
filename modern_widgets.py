"""modern_widgets.py
Reusable widgets that provide a modern, compact, productivity-focused UI layer.

Provided components:
 - CollapsibleSection: A group of widgets that can collapse/expand with animation.
 - CommandToolBar: Horizontal bar for primary actions with consistent styling.
 - SearchLineEdit: Line edit with embedded clear + search icon.
"""
from __future__ import annotations

from typing import Optional, Callable
from PySide6.QtCore import Qt, QPropertyAnimation, QEasingCurve, QSize, Signal
from PySide6.QtGui import QIcon, QAction
from PySide6.QtWidgets import (
	QWidget, QVBoxLayout, QHBoxLayout, QLabel, QPushButton, QToolButton, QSizePolicy,
	QFrame, QLineEdit, QStyle, QSpacerItem
)


class CollapsibleSection(QWidget):
	toggled = Signal(bool)

	def __init__(self, title: str, content: QWidget, start_collapsed: bool = False, parent: Optional[QWidget] = None):
		super().__init__(parent)
		self._content = content
		self._is_collapsed = start_collapsed
		self._animation = QPropertyAnimation(content, b"maximumHeight", self)
		self._animation.setEasingCurve(QEasingCurve.Type.InOutCubic)
		self._animation.setDuration(160)

		root = QVBoxLayout(self)
		root.setContentsMargins(0, 0, 0, 0)
		root.setSpacing(2)

		header_btn = QToolButton()
		header_btn.setToolButtonStyle(Qt.ToolButtonStyle.ToolButtonTextBesideIcon)
		header_btn.setArrowType(Qt.ArrowType.RightArrow if start_collapsed else Qt.ArrowType.DownArrow)
		header_btn.setText(title)
		header_btn.setCheckable(True)
		header_btn.setChecked(not start_collapsed)
		header_btn.clicked.connect(self.toggle)
		header_btn.setProperty("class", "section-header")

		header_frame = QFrame()
		header_layout = QHBoxLayout(header_frame)
		header_layout.setContentsMargins(4, 2, 4, 2)
		header_layout.addWidget(header_btn)
		header_layout.addStretch(1)
		root.addWidget(header_frame)

		self._container = QFrame()
		self._container.setFrameShape(QFrame.Shape.NoFrame)
		cont_layout = QVBoxLayout(self._container)
		cont_layout.setContentsMargins(8, 4, 4, 4)
		cont_layout.addWidget(content)
		root.addWidget(self._container)

		if start_collapsed:
			self._container.setMaximumHeight(0)
		else:
			self._container.setMaximumHeight(content.sizeHint().height() + 20)

		self._header_btn = header_btn

	def toggle(self):
		self.set_collapsed(self._header_btn.isChecked() is False)

	def set_collapsed(self, collapse: bool):
		if collapse == self._is_collapsed:
			return
		self._is_collapsed = collapse
		self._header_btn.setArrowType(Qt.ArrowType.RightArrow if collapse else Qt.ArrowType.DownArrow)
		start_h = self._container.maximumHeight()
		end_h = 0 if collapse else self._content.sizeHint().height() + 20
		self._animation.stop()
		self._animation.setStartValue(start_h)
		self._animation.setEndValue(end_h)
		self._animation.start()
		self.toggled.emit(not collapse)


class CommandToolBar(QWidget):
	"""Minimal horizontal container for main actions (buttons or actions)."""
	def __init__(self, parent: Optional[QWidget] = None):
		super().__init__(parent)
		layout = QHBoxLayout(self)
		layout.setContentsMargins(0, 0, 0, 0)
		layout.setSpacing(4)
		self._layout = layout

	def add_spacer(self):
		self._layout.addItem(QSpacerItem(10, 10, QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Minimum))

	def add_button(self, text: str, icon: Optional[QIcon] = None, clicked: Optional[Callable] = None, primary: bool = False) -> QPushButton:
		btn = QPushButton(text)
		if icon:
			btn.setIcon(icon)
		if clicked:
			btn.clicked.connect(clicked)
		if primary:
			btn.setProperty("class", "primary-action")
		self._layout.addWidget(btn)
		return btn


class SearchLineEdit(QLineEdit):
	"""Line edit with built-in clear button and search icon padding."""
	textCleared = Signal()

	def __init__(self, parent: Optional[QWidget] = None):
		super().__init__(parent)
		self.setPlaceholderText("Search…")
		self._clear_action = QAction(self)
		style = self.style()
		self._clear_action.setIcon(style.standardIcon(QStyle.StandardPixmap.SP_DialogCloseButton))
		self.addAction(self._clear_action, QLineEdit.ActionPosition.TrailingPosition)
		self._clear_action.triggered.connect(self._on_clear)
		self.textChanged.connect(self._on_text_changed)
		self.setMinimumWidth(160)

	def _on_clear(self):
		if self.text():
			self.clear()
			self.textCleared.emit()

	def _on_text_changed(self, text: str):
		self._clear_action.setVisible(bool(text))
		# Consumers can connect textChanged directly for filtering

