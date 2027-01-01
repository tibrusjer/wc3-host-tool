from __future__ import annotations

from html import escape
from time import strftime

from PySide6.QtCore import Qt
from PySide6.QtWidgets import (QHBoxLayout, QInputDialog, QLabel, QLineEdit, QMenu, QSplitter,
                               QTextEdit, QVBoxLayout, QWidget)

from ..engine import Engine, Phase
from ..protocol import OBSERVER_TEAM, SLOT_CLOSED, SLOT_OPEN
from .widgets import Table, button, edit_note, notes_text, rich


# Readable on the dark background and far apart for neighbouring teams.
TEAM_COLOURS = ["#5aa9ff", "#ff7b72", "#5fd08a", "#f2b84b", "#c792ea", "#4fd1d9",
                "#ff9ac1", "#b5cc5a", "#ffa657", "#9fb4ff", "#7ee0b8", "#d6b38c"]
OBSERVER_COLOUR = "#93a0b4"


def team_colour(team: int) -> str:
    return OBSERVER_COLOUR if team == OBSERVER_TEAM else TEAM_COLOURS[team % len(TEAM_COLOURS)]


class LobbyPage(QWidget):
    def __init__(self, engine: Engine):
        super().__init__()
        self.engine = engine
        self._shown = None
        self._compact = False
        self.title = QLabel("No lobby", textFormat=Qt.TextFormat.RichText)
        self.title.setObjectName("title")
        self.detail = QLabel("", textFormat=Qt.TextFormat.RichText)
        self.detail.setObjectName("hint")
        self.table = Table(["#", "Player", "Rating", "Played", "Region", "Notes"])
        self.table.setColumnWidth(0, 40)
        self.table.setColumnWidth(1, 220)
        for column, width in ((2, 65), (3, 65), (4, 65)):
            self.table.setColumnWidth(column, width)
        self.table.setContextMenuPolicy(Qt.ContextMenuPolicy.CustomContextMenu)
        self.table.customContextMenuRequested.connect(self._menu)

        self.start = button("Start now", engine.start_now, primary=True)
        self.balance = button("Balance teams", self._balance)
        self.cancel = button("Cancel auto start", engine.cancel_auto,
                             tip="Stops the countdown and switches this lobby to manual start")
        self.close_lobby = button("Close lobby", lambda: engine.stop_hosting(close_lobby=True),
                                  tip="Leaves the lobby and stops hosting")
        actions = QHBoxLayout()
        for b in (self.start, self.balance, self.cancel):
            actions.addWidget(b)
        actions.addStretch()
        actions.addWidget(self.close_lobby)

        left = QWidget()
        box = QVBoxLayout(left)
        box.setContentsMargins(0, 0, 8, 0)
        box.addWidget(self.title)
        box.addWidget(self.detail)
        box.addWidget(self.table, 1)
        box.addLayout(actions)

        self.feed = QTextEdit(readOnly=True)
        self.feed.document().setMaximumBlockCount(1000)
        self.input = QLineEdit(placeholderText="Chat, or a command such as .help")
        self.input.setMaxLength(480)
        self.input.returnPressed.connect(self._say)
        right = self.side = QWidget()
        box = QVBoxLayout(right)
        box.setContentsMargins(8, 0, 0, 0)
        box.addWidget(QLabel("Chat"))
        box.addWidget(self.feed, 1)
        box.addWidget(self.input)

        split = QSplitter()
        split.addWidget(left)
        split.addWidget(right)
        split.setSizes([650, 420])
        layout = QVBoxLayout(self)
        layout.addWidget(split)
        self.refresh()

    def log(self, text: str) -> None:
        self.feed.append(f'<span style="color:#7f8ba0">{strftime("%H:%M")} {escape(text)}</span>')

    def chat(self, sender: str, text: str) -> None:
        self.feed.append(f'<span style="color:#7f8ba0">{strftime("%H:%M")}</span> '
                         f'<b style="color:#f0c869">{escape(sender)}</b> {escape(text)}')

    def _say(self) -> None:
        text = self.input.text().strip()
        if text:
            self.engine.type_line(text)
            self.input.clear()

    def _balance(self) -> None:
        if not self.engine.balance_now():
            self.log("Teams are already as even as they can be")

    def refresh(self, force: bool = False) -> None:
        e, lobby = self.engine, self.engine.lobby
        managing = e.managing
        self.start.setEnabled(managing and bool(lobby.players))
        self.balance.setEnabled(managing and len(lobby.players) > 1)
        self.cancel.setEnabled(bool(lobby and lobby.is_host) and (
            bool(e.auto_start or e.auto_balance) or e.phase is Phase.STARTING))
        self.close_lobby.setEnabled(bool(lobby and lobby.is_host) and
                                    e.phase in (Phase.LOBBY, Phase.STARTING))
        self.input.setEnabled(e.phase in (Phase.LOBBY, Phase.STARTING))
        prefix = e.config.settings.command_prefix
        tip = f"Chat, or a command such as {prefix}help" if prefix else "Chat"
        if self.input.placeholderText() != tip:
            self.input.setPlaceholderText(tip)
        if lobby is self._shown and not force:
            return
        self._shown = lobby
        self.table.setColumnHidden(2, not e.ratings)
        self.balance.setVisible(e.ratings and not self._compact)
        if lobby is None:
            self.title.setText("No lobby")
            self.detail.setText("")
            self.table.fill([])
            return
        self.title.setText(rich(lobby.name))
        self.detail.setText(f"{rich(lobby.map_title)}&nbsp;&nbsp; · &nbsp;&nbsp;"
                            f"{len(lobby.players)}/{lobby.capacity} players")
        group, rows, colours = e.group, [], {}
        teams: dict[int, list] = {}
        for s in lobby.slots:
            if s.human or not s.is_observer:
                teams.setdefault(OBSERVER_TEAM if s.is_observer else s.team, []).append(s)
        for team, slots in sorted(teams.items()):
            elo = [e.store.rating(s.name, group).elo for s in slots if s.human]
            heading = lobby.team_label(team)
            if team != OBSERVER_TEAM:
                taken = sum(s.human or s.computer for s in slots)
                size = taken + sum(s.status == SLOT_OPEN for s in slots)
                heading += f"   {taken}/{size}"
                if elo and e.ratings:
                    heading += f"   average rating {sum(elo) / len(elo):.0f}"
            colours[len(rows)] = team_colour(team)
            rows.append((None, [heading]))
            for s in sorted(slots, key=lambda s: s.index):
                colours[len(rows)] = team_colour(team)
                rows.append((s.index, self._cells(s, group)))
        self.table.fill(rows, colours)

    def _cells(self, s, group: str) -> list[str]:
        number = str(s.index + 1)
        if s.status == SLOT_OPEN:
            return [number, "Open", "", "", "", ""]
        if s.status == SLOT_CLOSED:
            return [number, "Closed", "", "", "", ""]
        if s.computer:
            return [number, s.name or "Computer", "", "", "", ""]
        r = self.engine.store.rating(s.name, group)
        h = self.engine.store.history(s.name)
        played = "" if s.is_self else f"{h.games}x" if h.games else "new"
        return [number, s.name + ("  (you)" if s.is_self else ""), f"{r.elo:.0f}", played,
                s.region.upper(), notes_text(h)]

    def set_compact(self, on: bool) -> None:
        self._compact = on
        self.side.setVisible(not on)
        self.balance.setVisible(self.engine.ratings and not on)
        self.close_lobby.setVisible(not on)
        for column in (3, 4):
            self.table.setColumnHidden(column, on)

    def _menu(self, point) -> None:
        item = self.table.itemAt(point)
        e = self.engine
        if item is None or not e.managing:
            return
        index = self.table.item(item.row(), 0).data(Qt.ItemDataRole.UserRole)
        slot = next((s for s in e.lobby.slots if s.index == index), None)
        if slot is None:
            return
        menu = QMenu(self)
        if slot.human:
            name = slot.name
            if e.ratings:
                menu.addAction("Set rating…", lambda: self._set_rating(name))
            menu.addAction("Note…", lambda: self._note(name))
            if not slot.is_self:
                menu.addSeparator()
                menu.addAction("Kick", lambda: e.kick(name, "kicked by the host"))
                menu.addAction("Ban…", lambda: self._ban(name))
                if e.store.is_admin(name):
                    menu.addAction("Remove admin", lambda: self._admin(name, False))
                else:
                    menu.addAction("Make admin", lambda: self._admin(name, True))
            swap = menu.addMenu("Swap with")
            for other in e.lobby.humans:
                if other.name and other.name != name:
                    swap.addAction(other.name, lambda o=other.name: e.swap(name, o))
            swap.setEnabled(not swap.isEmpty())
            move = menu.addMenu("Move to")
            for team in sorted({s.team for s in e.lobby.slots
                                if s.status == SLOT_OPEN and s.team != slot.team}):
                move.addAction(e.lobby.team_label(team),
                               lambda n=name, t=team: self._move_player(n, t))
            move.setEnabled(not move.isEmpty() and not slot.team_locked)
        else:
            menu.addAction("Open slot", lambda: e.slot_command("OpenSlot", index))
            menu.addAction("Close slot", lambda: e.slot_command("CloseSlot", index))
            if slot.team != OBSERVER_TEAM:
                add = menu.addMenu("Add computer")
                for level, label in enumerate(("Easy", "Normal", "Insane")):
                    add.addAction(label, lambda d=level: e.slot_command(
                        "SetComputerSlot", index, difficulty=d))
        menu.exec(self.table.viewport().mapToGlobal(point))

    def _move(self, index: int, team: int) -> None:
        self.engine.slot_command("SetTeam", index, team=team)

    def _move_player(self, name: str, team: int) -> None:
        lobby = self.engine.lobby
        slot = lobby.by_name(name) if lobby else None
        if slot is not None:
            self.engine.slot_command("SetTeam", slot.index, team=team)

    def _set_rating(self, name: str) -> None:
        group = self.engine.group
        now = self.engine.store.rating(name, group).elo
        value, ok = QInputDialog.getInt(self, "Set rating", f"{name} on “{group}”", round(now), 0, 10000)
        if ok:
            self.engine.store.set_elo(name, group, value)
            self.engine.on_ratings()

    def _note(self, name: str) -> None:
        if edit_note(self, self.engine, name):
            self.engine.on_lists()

    def _ban(self, name: str) -> None:
        reason, ok = QInputDialog.getText(self, "Ban player", f"Reason for banning {name} (optional)")
        if ok:
            self.engine.ban(name, reason, "host")

    def _admin(self, name: str, add: bool) -> None:
        (self.engine.store.add_admin if add else self.engine.store.remove_admin)(name)
        self.engine.on_lists()
