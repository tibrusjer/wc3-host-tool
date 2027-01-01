"""Everyone the tool knows, and the games they played."""
from __future__ import annotations

from pathlib import Path
from time import localtime, strftime

from PySide6.QtCore import Qt
from PySide6.QtWidgets import (QComboBox, QFileDialog, QHBoxLayout, QInputDialog, QLabel, QLineEdit,
                               QMenu, QMessageBox, QPushButton, QSplitter, QVBoxLayout, QWidget)

from ..engine import Engine
from ..protocol import plain, short_name
from .details import GameDialog
from .widgets import Table, button, edit_note, hint, notes_text

STATUS = {"running": "In progress", "pending": "Needs a result", "rated": "Rated",
          "ignored": "Not counted"}


class PlayersPage(QWidget):
    def __init__(self, engine: Engine):
        super().__init__()
        self.engine = engine
        split = QSplitter(Qt.Orientation.Vertical)
        split.addWidget(self._people_part())
        split.addWidget(self._games_part())
        split.setSizes([420, 240])
        layout = QVBoxLayout(self)
        layout.addWidget(split)
        self.refresh()

    # Players
    def _people_part(self) -> QWidget:
        self.search = QLineEdit(clearButtonEnabled=True,
                                placeholderText="Search, or type a new Name#1234 to ban or make admin")
        self.search.textChanged.connect(lambda _t: self._show_people())
        self.groups = QComboBox()
        self.groups.setMinimumWidth(200)
        self.groups.activated.connect(lambda _i: self._show_people())
        top = QHBoxLayout()
        top.addWidget(self.search, 1)
        self.groups_label = QLabel("Ratings for")
        top.addWidget(self.groups_label)
        top.addWidget(self.groups)

        self.people = Table(["Player", "Rating", "Wins", "Losses", "Played", "Last game", "Notes"])
        self.people.setSortingEnabled(True)
        self.people.horizontalHeader().setSortIndicatorShown(True)
        self.people.horizontalHeader().setSortIndicator(-1, Qt.SortOrder.AscendingOrder)
        for column, width in enumerate((240, 70, 60, 65, 65, 100)):
            self.people.setColumnWidth(column, width)
        self.people.itemSelectionChanged.connect(self._person_selected)
        self.people.itemDoubleClicked.connect(
            lambda _i: self._set_rating() if self.engine.ratings else self._edit_note())
        self.rating = button("Set rating…", self._set_rating)
        self.ban = button("Ban…", self._toggle_ban)
        self.admin = button("Make admin", self._toggle_admin)
        self.note = button("Note…", self._edit_note)
        ban_list = QPushButton("Ban list")
        menu = QMenu(ban_list)
        menu.addAction("Import…", self._import)
        menu.addAction("Export…", self._export)
        ban_list.setMenu(menu)
        row = QHBoxLayout()
        for b in (self.rating, self.note, self.ban, self.admin):
            row.addWidget(b)
        row.addStretch()
        row.addWidget(ban_list)

        part = QWidget()
        layout = QVBoxLayout(part)
        layout.setContentsMargins(0, 0, 0, 6)
        layout.addLayout(top)
        layout.addWidget(self.people, 1)
        layout.addLayout(row)
        return part

    def refresh(self) -> None:
        on = self.engine.ratings
        for w in (self.groups, self.groups_label, self.rating):
            w.setVisible(on)
        for column in (1, 2, 3):
            self.people.setColumnHidden(column, not on)
        self.winner_hint.setText("Ratings change when you confirm who won." if on else
                                 "Setting the winner teaches the tool which results to trust.")
        names, current = self.engine.store.groups(), self.groups.currentText()
        self.groups.clear()
        self.groups.addItems(names)
        wanted = current if current in names else self.engine.group
        if wanted in names:
            self.groups.setCurrentText(wanted)
        self._show_people()
        self._show_games()

    def _group(self) -> str:
        return self.groups.currentText() or self.engine.group

    def _show_people(self) -> None:
        query, rows, sort_keys = self.search.text().strip().casefold(), [], []
        for p in self.engine.store.people(self._group()):
            notes = ["Admin"] if p["admin"] else []
            if p["ban"] is not None:
                notes.append("Banned" + (f": {p['ban']}" if p["ban"] else ""))
            r, h = p["rating"], p["history"]
            if notes_text(h):
                notes.append(notes_text(h))
            note_col = ", ".join(notes)
            if query and query not in p["name"].casefold() and query not in note_col.casefold():
                continue
            last = strftime("%d %b %Y", localtime(h.last)) if h.last else ""
            numbers = [f"{r.elo:.0f}", str(r.wins), str(r.losses)] if r else ["", "", ""]
            rows.append((p["name"], [p["name"], *numbers, str(h.games or ""), last, note_col]))
            sort_keys.append([
                p["name"].casefold(),
                r.elo if r else -1.0,
                r.wins if r else -1,
                r.losses if r else -1,
                h.games or 0,
                h.last or 0.0,
                note_col.casefold(),
            ])
        self.people.fill(rows, sort_keys=sort_keys)

    def _person(self) -> str | None:
        """The selected player, or a full BattleTag typed in the search field."""
        typed = self.search.text().strip()
        name, _, number = typed.partition("#")
        return self.people.selected() or (typed if name and number.isdecimal() else None)

    def _person_selected(self) -> None:
        name, store = self._person(), self.engine.store
        banned = bool(name) and store.exact_ban(name) is not None
        admin = bool(name) and store.is_admin(name)
        self.rating.setEnabled(bool(name and self._group()))
        self.ban.setEnabled(bool(name))
        self.note.setEnabled(bool(name))
        self.ban.setText("Remove ban" if banned else "Ban…")
        # Admin rights need the full BattleTag
        self.admin.setEnabled(bool(name) and (admin or "#" in name))
        self.admin.setText("Remove admin" if admin else "Make admin")

    def _set_rating(self) -> None:
        name, group = self._person(), self._group()
        if not name or not group:
            return
        now = self.engine.store.rating(name, group).elo
        value, ok = QInputDialog.getInt(self, "Set rating", f"{name} on “{group}”", round(now), 0, 10000)
        if ok:
            self.engine.store.set_elo(name, group, value)
            self.engine.on_ratings()

    def _edit_note(self) -> None:
        name = self._person()
        if name and edit_note(self, self.engine, name):
            self.engine.on_lists()

    def _toggle_ban(self) -> None:
        name = self._person()
        if not name:
            return
        if self.engine.store.unban(name):
            self.engine.on_log(f"Unbanned {name}")
            self.engine.on_lists()
            return
        reason, ok = QInputDialog.getText(self, "Ban player", f"Reason for banning {name} (optional)")
        if ok:
            self.engine.ban(name, reason, "host")

    def _toggle_admin(self) -> None:
        name, store = self._person(), self.engine.store
        if name:
            if not store.remove_admin(name):
                store.add_admin(name)
            self.engine.on_lists()

    def _import(self) -> None:
        path, _ = QFileDialog.getOpenFileName(self, "Import bans, one Name#1234 per line", "",
                                              "Text files (*.txt *.csv);;All files (*)")
        if not path:
            return
        try:
            count = self.engine.store.import_bans(Path(path).read_text("utf-8", errors="replace"))
        except OSError as error:
            QMessageBox.warning(self, "Import bans", f"The ban list could not be read.\n\n{error}")
            return
        self.engine.on_log(f"Imported {count} bans")
        self.engine.on_lists()

    def _export(self) -> None:
        path, _ = QFileDialog.getSaveFileName(self, "Export bans", "bans.txt", "Text files (*.txt)")
        if not path:
            return
        try:
            lines = [f"{b['name']} {b['reason']}".strip() for b in self.engine.store.bans()]
            Path(path).write_text("\n".join(lines) + "\n", "utf-8")
        except OSError as error:
            QMessageBox.warning(self, "Export bans", f"The ban list could not be saved.\n\n{error}")

    # Games
    def _games_part(self) -> QWidget:
        self.games = Table(["Recent games", "Map", "Mode", "Length", "Teams", "Result"])
        for column, width in enumerate((120, 180, 90, 65, 420)):
            self.games.setColumnWidth(column, width)
        self.games.itemSelectionChanged.connect(self._game_selected)
        self.games.itemDoubleClicked.connect(lambda _i: self._details())
        self.winner = QPushButton("Set winner")
        self.menu = QMenu(self.winner)
        self.winner.setMenu(self.menu)
        self.ignore = button("Do not count", self._ignore)
        self.details = button("Details…", self._details, tip="Statistics the map recorded")
        row = QHBoxLayout()
        row.addWidget(self.details)
        row.addWidget(self.winner)
        row.addWidget(self.ignore)
        self.winner_hint = hint("")
        row.addWidget(self.winner_hint, 1)
        part = QWidget()
        layout = QVBoxLayout(part)
        layout.setContentsMargins(0, 6, 0, 0)
        layout.addWidget(self.games, 1)
        layout.addLayout(row)
        return part

    def _show_games(self) -> None:
        rows = []
        for g in self.engine.store.games():
            teams = "  vs  ".join(", ".join(map(short_name, m)) for m in g.teams.values())
            result = STATUS[g.status]
            if g.status == "rated":
                result = f"{g.labels.get(g.winner)} won"
            elif g.status == "pending" and g.suggested is not None:
                result = f"{g.labels.get(g.suggested)} won? Confirm"
            length = f"{g.duration / 60:.0f} min" if g.duration is not None else ""
            rows.append((g.id, [strftime("%d %b %H:%M", localtime(g.started)), plain(g.map), g.mode, length,
                                teams, result]))
        self.games.fill(rows)

    def _game_selected(self) -> None:
        game_id = self.games.selected()
        game = self.engine.store.game(game_id) if game_id else None
        usable = game is not None and game.status != "running"
        self.winner.setEnabled(usable)
        self.details.setEnabled(game is not None)
        self.ignore.setEnabled(usable and game.status != "ignored")
        self.menu.clear()
        if usable:
            for team, members in game.teams.items():
                names = ", ".join(map(short_name, members))
                mark = "  (suggested)" if team == game.suggested else ""
                self.menu.addAction(f"{game.labels.get(team)}: {names}{mark}",
                                    lambda t=team: self._rate(game.id, t))

    def _details(self) -> None:
        game_id = self.games.selected()
        game = self.engine.store.game(game_id) if game_id else None
        if game:
            GameDialog(game, self).show()

    def _rate(self, game_id: int, team: int) -> None:
        self.engine.set_winner(game_id, team)

    def _ignore(self) -> None:
        self.engine.store.ignore(self.games.selected())
        self.engine.on_ratings()
