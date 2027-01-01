"""Results, ratings, bans and admins."""
from __future__ import annotations

from pathlib import Path
from time import localtime, strftime

from PySide6.QtWidgets import (QComboBox, QFileDialog, QHBoxLayout, QInputDialog, QLabel, QLineEdit,
                               QMenu, QVBoxLayout, QWidget)

from ..engine import Engine
from ..protocol import short_name
from .widgets import Table, button, hint

STATUS = {"running": "In progress", "pending": "Needs a result", "rated": "Rated",
          "ignored": "Not counted"}


class ResultsPage(QWidget):
    def __init__(self, engine: Engine):
        super().__init__()
        self.engine = engine
        self.table = Table(["Started", "Map", "Length", "Teams", "Result"])
        for column, width in enumerate((130, 230, 70, 400)):
            self.table.setColumnWidth(column, width)
        self.table.itemSelectionChanged.connect(self._selected)
        self.winner = button("Set winner", lambda: None, primary=True)
        self.menu = QMenu(self.winner)
        self.winner.setMenu(self.menu)
        self.ignore = button("Do not count", self._ignore)
        row = QHBoxLayout()
        row.addWidget(self.winner)
        row.addWidget(self.ignore)
        row.addStretch()
        layout = QVBoxLayout(self)
        layout.addWidget(hint("Custom maps do not report results in one common way. When the game says "
                              "whether you won, the winner is suggested here; confirm or correct it to "
                              "update ratings. A result can be changed later."))
        layout.addWidget(self.table, 1)
        layout.addLayout(row)
        self.refresh()

    def refresh(self) -> None:
        rows = []
        for g in self.engine.store.games():
            teams = "  vs  ".join(", ".join(map(short_name, m)) for m in g.teams.values())
            result = STATUS[g.status]
            if g.status == "rated":
                result = f"{g.labels.get(g.winner)} won"
            elif g.status == "pending" and g.suggested is not None:
                result = f"{g.labels.get(g.suggested)} won? Confirm"
            length = f"{g.duration / 60:.0f} min" if g.duration is not None else ""
            rows.append((g.id, [strftime("%d %b %H:%M", localtime(g.started)), g.map, length,
                                teams, result]))
        self.table.fill(rows)

    def _selected(self) -> None:
        game_id = self.table.selected()
        game = self.engine.store.game(game_id) if game_id else None
        usable = game is not None and game.status != "running"
        self.winner.setEnabled(usable)
        self.ignore.setEnabled(usable and game.status != "ignored")
        self.menu.clear()
        if usable:
            for team, members in game.teams.items():
                names = ", ".join(map(short_name, members))
                mark = "  (suggested)" if team == game.suggested else ""
                self.menu.addAction(f"{game.labels.get(team)}: {names}{mark}",
                                    lambda t=team: self._rate(game.id, t))

    def _rate(self, game_id: int, team: int) -> None:
        self.engine.store.rate(game_id, team)
        self.engine.on_games()
        self.engine.on_ratings()

    def _ignore(self) -> None:
        self.engine.store.ignore(self.table.selected())
        self.engine.on_games()
        self.engine.on_ratings()


class RatingsPage(QWidget):
    def __init__(self, engine: Engine):
        super().__init__()
        self.engine = engine
        self.groups = QComboBox()
        self.groups.setMinimumWidth(260)
        self.groups.activated.connect(lambda _i: self.refresh())
        self.table = Table(["Rank", "Player", "Rating", "Games", "Wins", "Losses"])
        self.table.setColumnWidth(1, 260)
        self.table.itemDoubleClicked.connect(lambda _i: self._edit())
        row = QHBoxLayout()
        row.addWidget(QLabel("Rating group"))
        row.addWidget(self.groups)
        row.addStretch()
        row.addWidget(button("Set rating…", self._edit))
        layout = QVBoxLayout(self)
        layout.addLayout(row)
        layout.addWidget(self.table, 1)
        self.refresh()

    def refresh(self) -> None:
        names, current = self.engine.store.groups(), self.groups.currentText()
        self.groups.clear()
        self.groups.addItems(names)
        wanted = current if current in names else self.engine.group
        if wanted in names:
            self.groups.setCurrentText(wanted)
        self.table.fill([
            (r.name, [str(i), r.name, f"{r.elo:.0f}", str(r.games), str(r.wins), str(r.losses)])
            for i, r in enumerate(self.engine.store.leaderboard(self.groups.currentText()), 1)])

    def _edit(self) -> None:
        name, group = self.table.selected(), self.groups.currentText()
        if not name:
            return
        now = self.engine.store.rating(name, group).elo
        value, ok = QInputDialog.getInt(self, "Set rating", f"{name} on “{group}”", round(now), 0, 10000)
        if ok:
            self.engine.store.set_elo(name, group, value)
            self.engine.on_ratings()


class AccessPage(QWidget):
    def __init__(self, engine: Engine):
        super().__init__()
        self.engine = engine
        self.bans = Table(["Banned player", "Reason", "By", "Date"])
        self.bans.setColumnWidth(0, 200)
        self.bans.setColumnWidth(1, 220)
        self.ban_name = QLineEdit(placeholderText="Name#1234")
        self.ban_reason = QLineEdit(placeholderText="Reason (optional)")
        self.admins = Table(["Admin"])
        self.admin_name = QLineEdit(placeholderText="Name#1234")

        left, right = QVBoxLayout(), QVBoxLayout()
        left.addWidget(self.bans, 1)
        row = QHBoxLayout()
        for w in (self.ban_name, self.ban_reason, button("Ban", self._ban)):
            row.addWidget(w)
        left.addLayout(row)
        row = QHBoxLayout()
        row.addWidget(button("Remove ban", self._unban))
        row.addWidget(button("Import…", self._import, tip="A text file with one Name#1234 per line"))
        row.addWidget(button("Export…", self._export))
        row.addStretch()
        left.addLayout(row)
        right.addWidget(self.admins, 1)
        row = QHBoxLayout()
        row.addWidget(self.admin_name)
        row.addWidget(button("Add admin", self._add_admin))
        right.addLayout(row)
        row = QHBoxLayout()
        row.addWidget(button("Remove admin", self._remove_admin))
        row.addStretch()
        right.addLayout(row)
        layout = QHBoxLayout(self)
        layout.addLayout(left, 3)
        layout.addLayout(right, 1)
        self.refresh()

    def refresh(self) -> None:
        self.bans.fill([(b["name"], [b["name"], b["reason"], b["by"],
                                     strftime("%d %b %Y", localtime(b["at"]))])
                        for b in self.engine.store.bans()])
        self.admins.fill([(a["name"], [a["name"]]) for a in self.engine.store.admins()])

    def _ban(self) -> None:
        if self.ban_name.text().strip():
            self.engine.ban(self.ban_name.text().strip(), self.ban_reason.text(), "host")
            self.ban_name.clear()
            self.ban_reason.clear()

    def _unban(self) -> None:
        if self.bans.selected():
            self.engine.store.unban(self.bans.selected())
            self.refresh()

    def _import(self) -> None:
        path, _ = QFileDialog.getOpenFileName(self, "Import bans", "", "Text files (*.txt *.csv);;All files (*)")
        if path:
            count = self.engine.store.import_bans(Path(path).read_text("utf-8", errors="replace"))
            self.engine.on_log(f"Imported {count} bans")
            self.refresh()

    def _export(self) -> None:
        path, _ = QFileDialog.getSaveFileName(self, "Export bans", "bans.txt", "Text files (*.txt)")
        if path:
            lines = [f"{b['name']} {b['reason']}".strip() for b in self.engine.store.bans()]
            Path(path).write_text("\n".join(lines) + "\n", "utf-8")

    def _add_admin(self) -> None:
        name = self.admin_name.text().strip()
        if "#" in name:
            self.engine.store.add_admin(name)
            self.admin_name.clear()
            self.refresh()
        else:
            self.engine.on_log("Admins need their full BattleTag, for example Name#1234")
            self.admin_name.setFocus()

    def _remove_admin(self) -> None:
        if self.admins.selected():
            self.engine.store.remove_admin(self.admins.selected())
            self.refresh()
