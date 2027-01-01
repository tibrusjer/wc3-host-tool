"""SQLite storage: bans, admins, ratings and games."""
from __future__ import annotations

import json
import sqlite3
import time
from dataclasses import dataclass
from pathlib import Path

from . import ratings

SCHEMA = """
CREATE TABLE IF NOT EXISTS bans(key TEXT PRIMARY KEY, name TEXT, reason TEXT, by TEXT, at REAL);
CREATE TABLE IF NOT EXISTS admins(key TEXT PRIMARY KEY, name TEXT, at REAL);
CREATE TABLE IF NOT EXISTS ratings(
  key TEXT, grp TEXT, name TEXT, elo REAL, games INTEGER DEFAULT 0,
  wins INTEGER DEFAULT 0, losses INTEGER DEFAULT 0, PRIMARY KEY(key, grp));
CREATE TABLE IF NOT EXISTS games(
  id INTEGER PRIMARY KEY, started REAL, duration REAL, lobby TEXT, map TEXT, grp TEXT,
  teams TEXT, labels TEXT, suggested INTEGER, winner INTEGER, status TEXT, deltas TEXT);
CREATE TABLE IF NOT EXISTS seats(
  game INTEGER, key TEXT, name TEXT, left_early INTEGER DEFAULT 0, PRIMARY KEY(game, key));
CREATE INDEX IF NOT EXISTS seats_key ON seats(key);
CREATE TABLE IF NOT EXISTS notes(key TEXT PRIMARY KEY, name TEXT, text TEXT);
"""


@dataclass
class Rating:
    name: str
    elo: float = ratings.START
    games: int = 0
    wins: int = 0
    losses: int = 0


@dataclass
class History:
    games: int = 0
    last: float | None = None
    left_early: int = 0
    note: str = ""


@dataclass
class Game:
    id: int
    started: float
    duration: float | None
    lobby: str
    map: str
    group: str
    teams: dict[int, list[str]]
    labels: dict[int, str]
    suggested: int | None
    winner: int | None
    status: str  # running | pending | rated | ignored
    deltas: dict[str, float]


class Store:
    def __init__(self, path: Path | str):
        self.db = sqlite3.connect(path)
        self.db.row_factory = sqlite3.Row
        self.db.executescript(SCHEMA)
        with self.db:  # games recorded before player history existed
            for row in self.db.execute(
                    "SELECT id, teams FROM games WHERE id NOT IN (SELECT game FROM seats)").fetchall():
                self._seat(row["id"], json.loads(row["teams"] or "{}"))

    def close(self) -> None:
        self.db.close()

    # Bans ----------------------------------------------------------------
    def ban(self, name: str, reason: str = "", by: str = "") -> None:
        name = name.strip()
        if name:
            with self.db:
                self.db.execute("INSERT OR REPLACE INTO bans VALUES(?,?,?,?,?)",
                                (name.casefold(), name, reason.strip(), by, time.time()))

    def unban(self, name: str) -> bool:
        with self.db:
            return self.db.execute("DELETE FROM bans WHERE key=?",
                                   (name.strip().casefold(),)).rowcount > 0

    def bans(self) -> list[sqlite3.Row]:
        return self.db.execute("SELECT * FROM bans ORDER BY key").fetchall()

    def ban_for(self, name: str) -> sqlite3.Row | None:
        """A ban on the full BattleTag, or on a bare name written without #1234."""
        key = name.casefold()
        return self.db.execute("SELECT * FROM bans WHERE key IN (?,?)",
                               (key, key.split("#", 1)[0])).fetchone()

    def import_bans(self, text: str) -> int:
        """One player per line: 'Name#1234 optional reason'. '//' starts a comment."""
        count = 0
        for line in text.splitlines():
            line = line.strip().lstrip("\ufeff")
            if not line or line.startswith("//"):
                continue
            name, _, reason = line.replace("\t", " ").partition(" ")
            if "#" not in name:
                continue  # free text; a bare word would ban everybody of that name
            self.ban(name, reason, "import")
            count += 1
        return count

    # Admins --------------------------------------------------------------
    def add_admin(self, name: str) -> None:
        name = name.strip()
        if name:
            with self.db:
                self.db.execute("INSERT OR REPLACE INTO admins VALUES(?,?,?)",
                                (name.casefold(), name, time.time()))

    def remove_admin(self, name: str) -> bool:
        with self.db:
            return self.db.execute("DELETE FROM admins WHERE key=?",
                                   (name.strip().casefold(),)).rowcount > 0

    def admins(self) -> list[sqlite3.Row]:
        return self.db.execute("SELECT * FROM admins ORDER BY key").fetchall()

    def is_admin(self, name: str) -> bool:
        return self.db.execute("SELECT 1 FROM admins WHERE key=?",
                               (name.casefold(),)).fetchone() is not None

    # History and notes ---------------------------------------------------
    def _seat(self, game_id: int, teams: dict) -> None:
        self.db.executemany("INSERT OR IGNORE INTO seats(game,key,name) VALUES(?,?,?)",
                            [(game_id, n.casefold(), n) for team in teams.values() for n in team])

    def mark_early(self, game_id: int, name: str) -> None:
        with self.db:
            self.db.execute("UPDATE seats SET left_early=1 WHERE game=? AND key=?",
                            (game_id, name.casefold()))

    def set_note(self, name: str, text: str) -> None:
        with self.db:
            if text.strip():
                self.db.execute("INSERT OR REPLACE INTO notes VALUES(?,?,?)",
                                (name.casefold(), name, text.strip()))
            else:
                self.db.execute("DELETE FROM notes WHERE key=?", (name.casefold(),))

    _HISTORY = ("SELECT s.key, max(s.name) name, count(*) games, max(g.started) last, "
                "sum(s.left_early) early FROM seats s JOIN games g ON g.id=s.game ")

    def history(self, name: str) -> History:
        key = name.casefold()
        row = self.db.execute(self._HISTORY + "WHERE s.key=? GROUP BY s.key", (key,)).fetchone()
        note = self.db.execute("SELECT text FROM notes WHERE key=?", (key,)).fetchone()
        history = History(row["games"], row["last"], row["early"]) if row else History()
        history.note = note["text"] if note else ""
        return history

    # Ratings -------------------------------------------------------------
    def rating(self, name: str, group: str) -> Rating:
        row = self.db.execute("SELECT name,elo,games,wins,losses FROM ratings WHERE key=? AND grp=?",
                              (name.casefold(), group)).fetchone()
        return Rating(*row) if row else Rating(name)

    def set_elo(self, name: str, group: str, elo: float) -> None:
        with self.db:
            self._change(name, group, elo=elo)

    def _change(self, name, group, elo, games=0, wins=0, losses=0) -> None:
        self.db.execute(
            "INSERT INTO ratings VALUES(?,?,?,?,?,?,?) ON CONFLICT(key,grp) DO UPDATE SET "
            "name=excluded.name, elo=excluded.elo, games=games+excluded.games, "
            "wins=wins+excluded.wins, losses=losses+excluded.losses",
            (name.casefold(), group, name, elo, games, wins, losses))

    def groups(self) -> list[str]:
        return [r[0] for r in self.db.execute("SELECT DISTINCT grp FROM ratings ORDER BY grp")]

    def leaderboard(self, group: str) -> list[Rating]:
        return [Rating(*r) for r in self.db.execute(
            "SELECT name,elo,games,wins,losses FROM ratings WHERE grp=? ORDER BY elo DESC", (group,))]

    def people(self, group: str) -> list[dict]:
        """Everyone rated in a group, banned or admin, best rating first."""
        found = {r.name.casefold(): {"name": r.name, "rating": r, "ban": None, "admin": False,
                                     "history": History()}
                 for r in self.leaderboard(group)}

        def entry(row):
            return found.setdefault(row["key"], {"name": row["name"], "rating": None, "ban": None,
                                                 "admin": False, "history": History()})
        for row in self.bans():
            entry(row)["ban"] = row["reason"]
        for row in self.admins():
            entry(row)["admin"] = True
        for row in self.db.execute(self._HISTORY + "GROUP BY s.key"):
            entry(row)["history"] = History(row["games"], row["last"], row["early"])
        for row in self.db.execute("SELECT * FROM notes"):
            entry(row)["history"].note = row["text"]
        return list(found.values())

    # Games ---------------------------------------------------------------
    def start_game(self, lobby: str, map_name: str, group: str,
                   teams: dict[int, list[str]], labels: dict[int, str]) -> int:
        with self.db:
            game_id = self.db.execute(
                "INSERT INTO games(started,lobby,map,grp,teams,labels,status,deltas) "
                "VALUES(?,?,?,?,?,?,'running','{}')",
                (time.time(), lobby, map_name, group, json.dumps(teams), json.dumps(labels)),
            ).lastrowid
            self._seat(game_id, teams)
        return game_id

    def end_game(self, game_id: int, duration: float | None, ignored: bool) -> None:
        with self.db:
            self.db.execute("UPDATE games SET duration=?, status=? WHERE id=? AND status='running'",
                            (duration, "ignored" if ignored else "pending", game_id))

    def suggest(self, game_id: int, winner: int | None) -> None:
        with self.db:
            self.db.execute("UPDATE games SET suggested=? WHERE id=?", (winner, game_id))

    def close_unfinished(self) -> None:
        """Games still marked running belong to an earlier session of the tool."""
        with self.db:
            self.db.execute("UPDATE games SET status='pending' WHERE status='running'")

    def game(self, game_id: int) -> Game | None:
        row = self.db.execute("SELECT * FROM games WHERE id=?", (game_id,)).fetchone()
        return self._game(row) if row else None

    def games(self, limit: int = 300) -> list[Game]:
        return [self._game(r) for r in
                self.db.execute("SELECT * FROM games ORDER BY id DESC LIMIT ?", (limit,))]

    @staticmethod
    def _game(r) -> Game:
        def by_team(text):
            return {int(k): v for k, v in json.loads(text or "{}").items()}
        return Game(r["id"], r["started"], r["duration"], r["lobby"], r["map"], r["grp"],
                    by_team(r["teams"]), by_team(r["labels"]), r["suggested"], r["winner"],
                    r["status"], json.loads(r["deltas"] or "{}"))

    def rate(self, game_id: int, winner: int) -> dict[str, float]:
        """Apply a result. A game already rated is undone first, so it never counts twice."""
        game = self.game(game_id)
        if game is None or game.status == "running":
            return {}
        with self.db:
            self._undo(game)
            members = [p for team in game.teams.values() for p in team]
            current = {p: self.rating(p, game.group) for p in members}
            change = ratings.deltas(game.teams, winner, {p: r.elo for p, r in current.items()},
                                    {p: r.games for p, r in current.items()})
            if not change:
                self.db.execute("UPDATE games SET status='pending',winner=NULL,deltas='{}' "
                                "WHERE id=?", (game_id,))
                return {}
            for name, delta in change.items():
                won = name in game.teams[winner]
                self._change(name, game.group, current[name].elo + delta, 1, int(won), int(not won))
            self.db.execute("UPDATE games SET status='rated',winner=?,deltas=? WHERE id=?",
                            (winner, json.dumps(change), game_id))
        return change

    def ignore(self, game_id: int) -> None:
        game = self.game(game_id)
        if game and game.status != "running":
            with self.db:
                self._undo(game)
                self.db.execute("UPDATE games SET status='ignored',winner=NULL,deltas='{}' "
                                "WHERE id=?", (game_id,))

    def _undo(self, game: Game) -> None:
        if game.status != "rated":
            return
        for name, delta in game.deltas.items():
            won = name in game.teams.get(game.winner, [])
            self._change(name, game.group, self.rating(name, game.group).elo - delta,
                         -1, -int(won), -int(not won))
