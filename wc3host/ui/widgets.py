"""Small shared pieces."""
from __future__ import annotations

from html import escape

from PySide6.QtCore import Qt
from PySide6.QtWidgets import QAbstractItemView, QLabel, QPushButton, QTableWidget, QTableWidgetItem

from ..protocol import coloured


def rich(text: str) -> str:
    """HTML for a text with Warcraft colour codes. Everything else is escaped."""
    return "".join(f'<span style="color:#{colour}">{escape(piece)}</span>' if colour
                   else escape(piece) for colour, piece in coloured(text))


def button(text: str, slot, primary: bool = False, tip: str = "") -> QPushButton:
    b = QPushButton(text)
    b.clicked.connect(lambda: slot())
    if primary:
        b.setObjectName("primary")
    if tip:
        b.setToolTip(tip)
    return b


def hint(text: str) -> QLabel:
    label = QLabel(text)
    label.setObjectName("hint")
    label.setWordWrap(True)
    return label


class Table(QTableWidget):
    """Read-only rows; the first cell of a row carries its data."""

    def __init__(self, headers: list[str]):
        super().__init__(0, len(headers))
        self.setHorizontalHeaderLabels(headers)
        self.verticalHeader().hide()
        self.setShowGrid(False)
        self.setAlternatingRowColors(True)
        self.setEditTriggers(QAbstractItemView.EditTrigger.NoEditTriggers)
        self.setSelectionBehavior(QAbstractItemView.SelectionBehavior.SelectRows)
        self.setSelectionMode(QAbstractItemView.SelectionMode.SingleSelection)
        self.horizontalHeader().setStretchLastSection(True)
        self.horizontalHeader().setDefaultAlignment(
            Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter)
        self.horizontalHeader().setHighlightSections(False)

    def fill(self, rows: list[tuple[object, list[str]]]) -> None:
        kept = self.selected()
        self.blockSignals(True)
        self.clearSelection()
        self.setRowCount(len(rows))
        for r, (data, cells) in enumerate(rows):
            for c, text in enumerate(cells):
                item = QTableWidgetItem(text)
                if c == 0:
                    item.setData(Qt.ItemDataRole.UserRole, data)
                self.setItem(r, c, item)
            if data is not None and data == kept:
                self.selectRow(r)
        self.blockSignals(False)
        self.itemSelectionChanged.emit()

    def selected(self):
        rows = self.selectionModel().selectedRows()
        return self.item(rows[0].row(), 0).data(Qt.ItemDataRole.UserRole) if rows else None
