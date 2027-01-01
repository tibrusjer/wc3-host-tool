from __future__ import annotations

from html import escape
from time import strftime

from PySide6.QtCore import Qt
from PySide6.QtWidgets import (QHBoxLayout, QInputDialog, QLabel, QLineEdit, QMenu, QSplitter,
                               QTextEdit, QVBoxLayout, QWidget)

from ..engine import Engine, Phase
from ..protocol import OBSERVER_TEAM, SLOT_CLOSED, SLOT_OPEN
from .widgets import Table, button


class LobbyPage(QWidget):
    def __init__(self, engine: Engine):
        super().__init__()
        self.engine = engine
        self._shown = None
        self.title = QLabel("No lobby")
        self.title.setObjectName("title")
        self.detail = QLabel("")
        self.detail.setObjectName("hint")
        self.table = Table(["#", "Player", "Team", "Rating", "Games", "Region"])
        self.table.setColumnWidth(0, 40)
        self.table.setColumnWidth(1, 210)
        for column, width in ((2, 120), (3, 75), (4, 70)):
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
        self.input = QLineEdit(placeholderText="Chat, or a command such as .balance")
        self.input.setMaxLength(480)
        self.input.returnPressed.connect(self._say)
        right = QWidget()
        box = QVBoxLayout(right)
        box.setContentsMargins(8, 0, 0, 0)
        box.addWidget(QLabel("Chat and activity"))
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
        self.cancel.setEnabled(bool(e.auto_start or e.auto_balance) or e.phase is Phase.STARTING)
        self.close_lobby.setEnabled(bool(lobby and lobby.is_host) and
                                    e.phase in (Phase.LOBBY, Phase.STARTING))
        self.input.setEnabled(e.phase in (Phase.LOBBY, Phase.STARTING))
        if lobby is self._shown and not force:
            return
        self._shown = lobby
        if lobby is None:
            self.title.setText("No lobby")
            self.detail.setText("Open the Hosting tab to choose a map, or host a game in Warcraft III "
                                "and it will show up here.")
            self.table.fill([])
            return
        self.title.setText(lobby.name)
        self.detail.setText(f"{lobby.map_name}   ·   {len(lobby.players)}/{lobby.capacity} players"
                            f"   ·   {e.team_summary()}")
        group, rows = e.group, []
        for s in sorted(lobby.slots, key=lambda s: (s.team, s.index)):
            if s.is_observer and not s.human:
                continue
            cells = [str(s.index + 1), "", lobby.team_label(s.team), "", "", ""]
            if s.status == SLOT_OPEN:
                cells[1] = "Open"
            elif s.status == SLOT_CLOSED:
                cells[1] = "Closed"
            elif s.computer:
                cells[1] = s.name or "Computer"
            else:
                r = e.store.rating(s.name, group)
                cells[1] = s.name + ("  (you)" if s.is_self else "")
                cells[3:] = [f"{r.elo:.0f}", str(r.games), s.region.upper()]
            rows.append((s.index, cells))
        self.table.fill(rows)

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
            menu.addAction("Set rating…", lambda: self._set_rating(name))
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
                move.addAction(e.lobby.team_label(team), lambda t=team: self._move(index, t))
            move.setEnabled(not move.isEmpty())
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

    def _set_rating(self, name: str) -> None:
        group = self.engine.group
        now = self.engine.store.rating(name, group).elo
        value, ok = QInputDialog.getInt(self, "Set rating", f"{name} on “{group}”", round(now), 0, 10000)
        if ok:
            self.engine.store.set_elo(name, group, value)
            self.engine.on_ratings()

    def _ban(self, name: str) -> None:
        reason, ok = QInputDialog.getText(self, "Ban player", f"Reason for banning {name} (optional)")
        if ok:
            self.engine.ban(name, reason, "host")

    def _admin(self, name: str, add: bool) -> None:
        (self.engine.store.add_admin if add else self.engine.store.remove_admin)(name)
        self.engine.on_lists()
