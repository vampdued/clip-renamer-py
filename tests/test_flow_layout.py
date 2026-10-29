"""test_flow_layout.py — Unit tests for DSFlowLayout."""

from __future__ import annotations

from PySide6.QtCore import QRect, Qt
from PySide6.QtWidgets import QApplication, QPushButton, QWidget

app = QApplication.instance() or QApplication([])

from design_system.components.flow_layout import DSFlowLayout


def test_flow_layout_empty():
    container = QWidget()
    layout = DSFlowLayout(container, margin=0, h_spacing=4, v_spacing=4)
    assert layout.count() == 0
    assert layout.itemAt(0) is None
    assert layout.takeAt(0) is None
    assert layout.hasHeightForWidth() is True
    assert layout.expandingDirections() == Qt.Orientation(0)
    assert layout.heightForWidth(300) == 0


def test_flow_layout_spacing_properties():
    layout = DSFlowLayout(margin=0, h_spacing=6, v_spacing=8)
    assert layout.horizontalSpacing() == 6
    assert layout.verticalSpacing() == 8

    layout.setHorizontalSpacing(10)
    layout.setVerticalSpacing(12)
    assert layout.horizontalSpacing() == 10
    assert layout.verticalSpacing() == 12


def test_flow_layout_add_and_take():
    container = QWidget()
    layout = DSFlowLayout(container)

    btn1 = QPushButton("Btn 1")
    btn2 = QPushButton("Btn 2")
    btn3 = QPushButton("Btn 3")

    layout.addWidget(btn1)
    layout.addWidget(btn2)
    layout.addWidget(btn3)

    assert layout.count() == 3
    assert layout.itemAt(0).widget() == btn1
    assert layout.itemAt(1).widget() == btn2
    assert layout.itemAt(2).widget() == btn3
    assert layout.itemAt(3) is None

    taken = layout.takeAt(1)
    assert taken is not None
    assert taken.widget() == btn2
    assert layout.count() == 2
    assert layout.itemAt(0).widget() == btn1
    assert layout.itemAt(1).widget() == btn3


def test_flow_layout_height_for_width_wrapping():
    container = QWidget()
    layout = DSFlowLayout(container, margin=0, h_spacing=4, v_spacing=4)

    # 4 widgets of fixed size 100x30
    for i in range(4):
        btn = QPushButton(f"Chip {i}")
        btn.setFixedSize(100, 30)
        layout.addWidget(btn)

    # Wide width (500px): all 4 fit on one line (100*4 + 4*3 = 412 <= 500)
    assert layout.heightForWidth(500) == 30

    # Narrower width (250px): 2 fit per line (100*2 + 4 = 204 <= 250), wraps to 2 lines
    # Height = 30 + 4 + 30 = 64
    assert layout.heightForWidth(250) == 64

    # Very narrow width (150px): 1 fits per line, wraps to 4 lines
    # Height = 30*4 + 4*3 = 132
    assert layout.heightForWidth(150) == 132


def test_flow_layout_set_geometry():
    container = QWidget()
    layout = DSFlowLayout(container, margin=0, h_spacing=4, v_spacing=4)

    buttons = []
    for i in range(4):
        btn = QPushButton(f"Chip {i}")
        btn.setFixedSize(100, 30)
        layout.addWidget(btn)
        buttons.append(btn)

    # Lay out inside a 250px wide area -> 2x2 grid
    rect = QRect(0, 0, 250, 100)
    layout.setGeometry(rect)

    # First row: items 0 and 1
    assert buttons[0].geometry() == QRect(0, 0, 100, 30)
    assert buttons[1].geometry() == QRect(104, 0, 100, 30)

    # Second row: items 2 and 3
    assert buttons[2].geometry() == QRect(0, 34, 100, 30)
    assert buttons[3].geometry() == QRect(104, 34, 100, 30)


def test_flow_layout_skips_hidden_widgets():
    container = QWidget()
    layout = DSFlowLayout(container, margin=0, h_spacing=4, v_spacing=4)

    buttons = []
    for i in range(3):
        btn = QPushButton(f"Chip {i}")
        btn.setFixedSize(100, 30)
        layout.addWidget(btn)
        buttons.append(btn)

    # Hide the second button
    buttons[1].setVisible(False)

    # At 250px, with button 1 hidden, only buttons 0 and 2 are laid out (100 + 4 + 100 = 204 <= 250)
    # So they fit in 1 line
    assert layout.heightForWidth(250) == 30

    layout.setGeometry(QRect(0, 0, 250, 100))
    assert buttons[0].geometry() == QRect(0, 0, 100, 30)
    assert buttons[2].geometry() == QRect(104, 0, 100, 30)
