"""Small shared pieces."""
from __future__ import annotations

from html import escape

from PySide6.QtCore import Qt
from PySide6.QtGui import QColor, QIcon, QPainter, QPen, QPixmap
from PySide6.QtWidgets import QAbstractItemView, QInputDialog, QLabel, QPushButton, QTableWidget, QTableWidgetItem

from ..protocol import coloured


def rich(text: str) -> str:
    """HTML for a text with Warcraft colour codes. Everything else is escaped."""
    return "".join(f'<span style="color:#{colour}">{escape(piece)}</span>' if colour
                   else escape(piece) for colour, piece in coloured(text))


def app_icon() -> QIcon:
    """A gold shield-like badge, drawn so that no image file is needed."""
    pixmap = QPixmap(64, 64)
    pixmap.fill(Qt.GlobalColor.transparent)
    painter = QPainter(pixmap)
    painter.setRenderHint(QPainter.RenderHint.Antialiasing)
    painter.setBrush(QColor("#14181f"))
    painter.setPen(QPen(QColor("#d3a542"), 5))
    painter.drawRoundedRect(5, 5, 54, 54, 12, 12)
    font = painter.font()
    font.setPixelSize(36)
    font.setBold(True)
    painter.setFont(font)
    painter.drawText(pixmap.rect(), Qt.AlignmentFlag.AlignCenter, "H")
    painter.end()
    return QIcon(pixmap)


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


def notes_text(history) -> str:
    early = f"left early {history.left_early}x" if history.left_early else ""
    return ", ".join(filter(None, (history.note, early)))


def edit_note(parent, engine, name: str) -> bool:
    text, ok = QInputDialog.getText(parent, "Note", f"Note about {name} (only you see it)",
                                    text=engine.store.history(name).note)
    if ok:
        engine.store.set_note(name, text)
    return ok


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

    def heading(self, row: int, text: str, colour: str) -> None:
        """A full-width line that starts a group and cannot be selected."""
        item = QTableWidgetItem(text)
        item.setFlags(Qt.ItemFlag.ItemIsEnabled)
        item.setForeground(QColor(colour))
        font = self.font()
        font.setBold(True)
        item.setFont(font)
        self.setItem(row, 0, item)
        self.setSpan(row, 0, 1, self.columnCount())

    def fill(self, rows: list[tuple[object, list[str]]], colours: dict[int, str] | None = None) -> None:
        """Rows of (data, cells). A row with a single cell is a heading. `colours` are per row."""
        colours = colours or {}
        kept = self.selected()
        self.blockSignals(True)
        self.clearSelection()
        self.clearSpans()
        self.setRowCount(len(rows))
        for r, (data, cells) in enumerate(rows):
            if len(cells) == 1 < self.columnCount():
                self.heading(r, cells[0], colours.get(r, "#d9dee7"))
                continue
            for c, text in enumerate(cells):
                item = QTableWidgetItem(text)
                if c == 0 and r in colours:
                    item.setForeground(QColor(colours[r]))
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
