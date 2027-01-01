from __future__ import annotations

import re

from PySide6.QtCore import Qt
from PySide6.QtWidgets import QDialog, QVBoxLayout

from ..store import Game
from .lobby import TEAM_COLOURS
from .widgets import Table, hint


def stat_table(stats: dict[str, dict]) -> tuple[list[str], dict[str, list[str]]]:
    """Columns and each player's cells. 'Hero 1', 'Hero 1 Level', 'Hero 2' share one column."""
    columns: list[str] = []
    cells: dict[str, dict[str, dict[int, list[str]]]] = {}
    for name, values in stats.items():
        for key, value in values.items():
            if "mode" in key.casefold().split():
                continue
            part = re.fullmatch(r"(.+?) (\d+)( Level)?", key)
            column, number = (part[1], int(part[2])) if part else (key, 0)
            if column not in columns:
                columns.append(column)
            pieces = cells.setdefault(name, {}).setdefault(column, {}).setdefault(number, ["", ""])
            pieces[bool(part and part[3])] = f"{value:g}" if isinstance(value, float) else str(value)
    return columns, {
        name: [", ".join(" ".join(filter(None, mine[c][n])) for n in sorted(mine[c])) if c in mine else ""
               for c in columns] for name, mine in cells.items()}


class GameDialog(QDialog):
    """What the map itself recorded about one game."""

    def __init__(self, game: Game, parent=None):
        super().__init__(parent)
        self.setAttribute(Qt.WidgetAttribute.WA_DeleteOnClose)
        self.setWindowTitle("Game details")
        self.resize(820, 380)
        columns, cells = stat_table(game.stats or {})
        layout = QVBoxLayout(self)
        layout.addWidget(hint(" · ".join(filter(None, (game.lobby, game.map, game.mode)))))
        self.table = Table(["Player", *columns])
        self.table.setColumnWidth(0, 200)
        rows, colours = [], {}
        for team, members in game.teams.items():
            colours[len(rows)] = TEAM_COLOURS[team % len(TEAM_COLOURS)]
            won = "   won" if team == game.winner else ""
            rows.append((None, [str(game.labels.get(team)) + won]))
            if not columns:
                rows += [(None, [m]) for m in members]
                continue
            rows += [(m, [m, *cells.get(m, [""] * len(columns))]) for m in members]
        self.table.fill(rows, colours)
        for column in range(1, len(columns) + 1):
            self.table.resizeColumnToContents(column)
        layout.addWidget(self.table, 1)
        layout.addWidget(hint("Recorded by the map itself." if columns else
                              "No statistics for this game: the map records none, or its replay "
                              "was not found."))
