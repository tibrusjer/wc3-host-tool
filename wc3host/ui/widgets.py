"""Small shared pieces."""
from __future__ import annotations

from html import escape

from PySide6.QtCore import Qt
from PySide6.QtGui import QColor
from PySide6.QtWidgets import QAbstractItemView, QInputDialog, QLabel, QPushButton, QTableWidget, QTableWidgetItem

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
    label.setTextFormat(Qt.TextFormat.PlainText)
    label.setWordWrap(True)
    return label


def no_wheel(widget) -> None:
    """Scrolling a form must not accidentally change a field value."""
    def _ignore(event) -> None:
        event.ignore()
    widget.wheelEvent = _ignore


SORT_ROLE = Qt.ItemDataRole.UserRole + 2


class SortItem(QTableWidgetItem):
    """Table item that sorts by an optional numeric/timestamp key in SORT_ROLE."""

    def __lt__(self, other: QTableWidgetItem) -> bool:
        mine, theirs = self.data(SORT_ROLE), other.data(SORT_ROLE)
        if mine is not None and theirs is not None and type(mine) is type(theirs):
            return mine < theirs
        return self.text().casefold() < other.text().casefold()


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

    def fill(self, rows: list[tuple[object, list[str]]], colours: dict[int, str] | None = None,
             sort_keys: list[list[object]] | None = None) -> None:
        """Rows of (data, cells). A row with a single cell is a heading. `colours` are per row."""
        colours = colours or {}
        kept = self.selected()
        sorting = self.isSortingEnabled()
        self.setSortingEnabled(False)
        self.blockSignals(True)
        self.clearSelection()
        self.clearSpans()
        self.setRowCount(len(rows))
        for r, (data, cells) in enumerate(rows):
            if len(cells) == 1 < self.columnCount():
                self.heading(r, cells[0], colours.get(r, "#d9dee7"))
                continue
            keys = sort_keys[r] if sort_keys is not None else None
            for c, text in enumerate(cells):
                item = SortItem(text)
                if keys is not None and c < len(keys) and keys[c] is not None:
                    item.setData(SORT_ROLE, keys[c])
                if c == 0 and r in colours:
                    item.setForeground(QColor(colours[r]))
                if c == 0:
                    item.setData(Qt.ItemDataRole.UserRole, data)
                self.setItem(r, c, item)
            if data is not None and data == kept:
                self.selectRow(r)
        self.blockSignals(False)
        if sorting:
            self.setSortingEnabled(True)
        self.itemSelectionChanged.emit()

    def selected(self):
        rows = self.selectionModel().selectedRows()
        return self.item(rows[0].row(), 0).data(Qt.ItemDataRole.UserRole) if rows else None
