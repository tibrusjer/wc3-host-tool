from __future__ import annotations

from PySide6.QtCore import Qt, Signal
from PySide6.QtWidgets import QCheckBox, QDialog, QHBoxLayout, QLabel, QVBoxLayout

from ..replay import Leave, clock_text
from .widgets import button


class LeaverDialog(QDialog):
    """Asks whether players who left early should be banned."""
    banned = Signal(str, str)  # name, reason

    def __init__(self, leaves: list[Leave], length: float, parent=None):
        super().__init__(parent)
        self.setAttribute(Qt.WidgetAttribute.WA_DeleteOnClose)
        self.setWindowTitle("Left early")
        layout = QVBoxLayout(self)
        layout.addWidget(QLabel(f"These players left before the end of the {clock_text(length)} game.\n"
                                "Who should be banned from your lobbies?"))
        self.boxes: list[QCheckBox] = []
        self._reasons = []
        for i, leave in enumerate(leaves):
            box = QCheckBox(f"{leave.name}   left at {clock_text(leave.at)}, "
                            f"{(length - leave.at) / 60:.0f} min before the end")
            box.setChecked(i == 0)  # later players often leave because the first one did
            box.toggled.connect(lambda _on: self._update())
            self.boxes.append(box)
            self._reasons.append((leave.name,
                                  f"left early at {clock_text(leave.at)} of {clock_text(length)}"))
            layout.addWidget(box)
        self.ban = button("Ban", self._ban)
        self.ban.setAutoDefault(False)
        keep = button("Do not ban", self.reject, primary=True)
        keep.setDefault(True)
        row = QHBoxLayout()
        row.addStretch()
        row.addWidget(self.ban)
        row.addWidget(keep)
        layout.addLayout(row)
        self._update()

    def _update(self) -> None:
        self.ban.setEnabled(any(b.isChecked() for b in self.boxes))

    def _ban(self) -> None:
        for box, (name, reason) in zip(self.boxes, self._reasons):
            if box.isChecked():
                self.banned.emit(name, reason)
        self.accept()
