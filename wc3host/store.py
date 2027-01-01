"""SQLite storage: bans, admins, ratings and games."""
from __future__ import annotations

import json
import sqlite3
import time
from dataclasses import dataclass
from pathlib import Path

from . import ratings

MODE = " · "  # between map and game mode in a rating group
PROVEN_REPORTS = 3  # right reports before the game's word is applied unasked
SAME_RESULTS = 6  # confirmed games before a statistic may suggest a winner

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
    base: str = ""  # rating group without the game mode
    mode: str = ""
    stats: dict[str, dict] | None = None  # None: no replay was read


class Store:
    def __init__(self, path: Path | str):
        self.db = sqlite3.connect(path, timeout=10.0)
        self.db.row_factory = sqlite3.Row
        self.db.executescript(SCHEMA)
        have = {r["name"] for r in self.db.execute("PRAGMA table_info(games)")}
        for column in ("base", "mode", "stats"):
            if column not in have:
                self.db.execute(f"ALTER TABLE games ADD COLUMN {column} TEXT")
        if "reported" not in have:
            with self.db:  # until now every suggestion came from the game's report
                self.db.execute("ALTER TABLE games ADD COLUMN reported INTEGER")
                self.db.execute("UPDATE games SET reported=suggested")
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

    def exact_ban(self, name: str) -> sqlite3.Row | None:
        return self.db.execute("SELECT * FROM bans WHERE key=?", (name.strip().casefold(),)).fetchone()

    def import_bans(self, text: str) -> int:
        """One player per line: 'Name#1234 optional reason'. '//' starts a comment."""
        rows = []
        now = time.time()
        for line in text.splitlines():
            line = line.strip().lstrip("\ufeff")
            if not line or line.startswith("//"):
                continue
            name, _, reason = line.replace("\t", " ").partition(" ")
            name = name.strip()
            if "#" not in name or not name:
                continue  # free text; a bare word would ban everybody of that name
            rows.append((name.casefold(), name, reason.strip(), "import", now))
        if rows:
            with self.db:
                self.db.executemany("INSERT OR REPLACE INTO bans VALUES(?,?,?,?,?)", rows)
        return len(rows)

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
        if row:
            return Rating(*row)
        base, mode, _ = group.rpartition(MODE)
        # New in this mode: begin with the rating for the map as a whole.
        return Rating(name, self.rating(name, base).elo) if mode else Rating(name)

    def set_elo(self, name: str, group: str, elo: float) -> None:
        with self.db:
            self._change(name, group, elo=elo)

    def _change(self, name, group, elo, games=0, wins=0, losses=0) -> None:
        self.db.execute(
            "INSERT INTO ratings VALUES(?,?,?,?,?,?,?) ON CONFLICT(key,grp) DO UPDATE SET "
            "name=excluded.name, elo=excluded.elo, games=MAX(0,games+excluded.games), "
            "wins=MAX(0,wins+excluded.wins), losses=MAX(0,losses+excluded.losses)",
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
                   teams: dict[int, list[str]], labels: dict[int, str],
                   base: str = "") -> int:
        with self.db:
            game_id = self.db.execute(
                "INSERT INTO games(started,lobby,map,grp,teams,labels,base,status,deltas) "
                "VALUES(?,?,?,?,?,?,?,'running','{}')",
                (time.time(), lobby, map_name, group, json.dumps(teams), json.dumps(labels),
                 base or group),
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
                    r["status"], json.loads(r["deltas"] or "{}"), r["base"] or r["grp"],
                    r["mode"] or "", json.loads(r["stats"]) if r["stats"] else None)

    def set_details(self, game_id: int, mode: str, stats: dict, group: str) -> None:
        """Statistics from the replay. A result already rated moves along to the group."""
        game = self.game(game_id)
        if game is None:
            return
        with self.db:
            if group == game.group:
                self.db.execute("UPDATE games SET mode=?, stats=? WHERE id=?",
                                (mode, json.dumps(stats), game_id))
                return
            self._undo(game)
            self.db.execute("UPDATE games SET mode=?, stats=?, grp=?, deltas='{}' WHERE id=?",
                            (mode, json.dumps(stats), group, game_id))
            if game.status == "rated":
                moved = self.game(game_id)
                self._rate_tx(moved, game.winner, count=bool(game.deltas))

    def report(self, game_id: int, winner: int) -> tuple[bool, bool]:
        """Keep the winner the game reports. Returns (worth suggesting, proven).

        Some maps end every game the same way for the host whoever won, so the report
        is held against the results confirmed for the same map.
        """
        with self.db:
            self.db.execute("UPDATE games SET reported=? WHERE id=?", (winner, game_id))
        right, wrong = self.db.execute(
            "SELECT total(reported=winner), total(reported<>winner) FROM games "
            "WHERE status='rated' AND reported IS NOT NULL AND id<>? "
            "AND coalesce(base,grp)=(SELECT coalesce(base,grp) FROM games WHERE id=?)",
            (game_id, game_id)).fetchone()
        return not wrong, not wrong and right >= PROVEN_REPORTS

    def last_mode(self, base: str) -> str:
        row = self.db.execute("SELECT mode FROM games WHERE coalesce(base,grp)=? AND mode<>'' "
                              "ORDER BY id DESC LIMIT 1", (base,)).fetchone()
        return row["mode"] if row else ""

    @staticmethod
    def _markers(game: Game) -> dict[str, int]:
        """Statistics that only one of two teams has."""
        seen: dict[str, set[int]] = {}
        for team, members in game.teams.items():
            for name in members:
                for key, value in (game.stats or {}).get(name, {}).items():
                    if value:
                        seen.setdefault(key, set()).add(team)
        return {k: next(iter(t)) for k, t in seen.items() if len(t) == 1}

    def learned_winner(self, game_id: int) -> tuple[int, str] | None:
        """A winner, and the statistic that pointed the right way in every confirmed game."""
        game = self.game(game_id)
        if game is None or not game.stats or len(game.teams) != 2:
            return None
        rows = self.db.execute(
            "SELECT * FROM games WHERE status='rated' AND coalesce(base,grp)=? "
            "AND stats IS NOT NULL AND id<>? ORDER BY id DESC LIMIT 1000",
            (game.base, game_id)).fetchall()
        known = [g for g in (self._game(r) for r in rows) if g.stats and len(g.teams) == 2]
        marks = [(self._markers(g), g.winner) for g in known]
        found: dict[int, str] = {}
        for key, team in self._markers(game).items():
            votes = [(m[key] == winner, winner) for m, winner in marks if key in m]
            agree = {v for v, _w in votes}
            if len(votes) >= SAME_RESULTS and len(agree) == 1 and len({w for _v, w in votes}) == 2:
                other = next(t for t in game.teams if t != team)
                found.setdefault(team if agree.pop() else other, key)
        return next(iter(found.items())) if len(found) == 1 else None

    def _rate_tx(self, game: Game, winner: int, count: bool = True) -> dict[str, float]:
        """Apply a result inside an active transaction (caller already undid if needed)."""
        if not count:
            self.db.execute("UPDATE games SET status='rated',winner=?,deltas='{}' WHERE id=?",
                            (winner, game.id))
            return {}
        members = [p for team in game.teams.values() for p in team]
        current = {p: self.rating(p, game.group) for p in members}
        change = ratings.deltas(game.teams, winner, {p: r.elo for p, r in current.items()},
                                {p: r.games for p, r in current.items()})
        if not change:
            self.db.execute("UPDATE games SET status='pending',winner=NULL,deltas='{}' "
                            "WHERE id=?", (game.id,))
            return {}
        for name, delta in change.items():
            won = name in game.teams[winner]
            self._change(name, game.group, current[name].elo + delta, 1, int(won), int(not won))
        self.db.execute("UPDATE games SET status='rated',winner=?,deltas=? WHERE id=?",
                        (winner, json.dumps(change), game.id))
        return change

    def rate(self, game_id: int, winner: int, count: bool = True) -> dict[str, float]:
        """Apply a result. A game already rated is undone first, so it never counts twice.

        Without `count` only the winner is kept and no rating changes.
        """
        game = self.game(game_id)
        if game is None or game.status == "running":
            return {}
        with self.db:
            self._undo(game)
            return self._rate_tx(game, winner, count=count)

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
