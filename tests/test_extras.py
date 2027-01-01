"""Replays, history, notes, alerts and Discord."""
import os
import struct
import zlib

import pytest

from test_engine import ME, rig  # noqa: F401
from wc3host import discord, replay
from wc3host.balance import plan
from wc3host.engine import Phase
from wc3host.protocol import Lobby
from wc3host.store import Store


def w3g(game="L", leaves=(), messages=(), length=1200, names=("A#1", "B#1", "C#1", "D#1")):
    """A small but complete replay. leaves: (player number, second, result)."""
    def player(n, name):
        return bytes([0 if n == 1 else 0x16, n]) + name.encode() + b"\0\x01\0"
    data = b"\x10\x01\0\0" + player(1, names[0]) + game.encode() + b"\0\0settings\0" + bytes(12)
    for n, name in enumerate(names[1:], 2):
        data += player(n, name) + bytes(4)
    data += b"\x39\x02" + struct.pack("<I", 3) + b"abc"
    slots = b"".join(bytes([n, 100, 2, 0, (n - 1) // 2, 0, 0, 0, 100]) for n in range(1, len(names) + 1))
    table = bytes([len(names)]) + slots + bytes(6)
    data += b"\x19" + struct.pack("<H", len(table)) + table
    for i, text in enumerate(messages):
        action = b"\x6bMMD.Dat\0" + f"val:{i}".encode() + b"\0" + text.encode() + b"\0" + bytes(4)
        data += b"\x1f" + struct.pack("<HH", len(action) + 2, 0) + action
    clock = 0
    for n, second, result in [*leaves, (None, length, 0)]:
        while clock < second * 1000:
            step = min(60000, second * 1000 - clock)
            clock += step
            data += b"\x1f" + struct.pack("<HH", 2, step)
        if n:
            data += b"\x17" + struct.pack("<IBII", 1, n, result, 0)
    packer = zlib.compressobj()
    block = packer.compress(data) + packer.flush(zlib.Z_SYNC_FLUSH)
    head = replay.MAGIC + struct.pack("<5I", 0x44, 0, 1, len(data), 1) + b"PX3W" + struct.pack("<I", 10200)
    return head.ljust(0x44, b"\0") + struct.pack("<III", len(block), len(data), 0) + block


def test_replay_leavers():
    r = replay.parse(w3g(leaves=[(2, 300, 0xD), (3, 400, 0xD), (1, 1200, 7), (4, 1200, 7)]))
    assert r.players == {"A#1": 0, "B#1": 0, "C#1": 1, "D#1": 1} and r.length == 1200
    assert [(l.name, l.at) for l in r.early_leavers()] == [("B#1", 300), ("C#1", 400)]
    assert replay.parse(w3g(leaves=[(1, 1021, 7)])).early_leavers() == []
    assert len(replay.parse(w3g(leaves=[(1, 1020, 7)])).early_leavers()) == 1  # exactly 3 minutes
    assert r.winners() == set()


INIT = [f"init pid {i} {n}" for i, n in enumerate(("A#1", "B#1", "C#1", "D#1"))]


@pytest.mark.parametrize("extra,winners", [
    ({"messages": [*INIT, "FlagP 2 winner", "FlagP 0 loser"]}, {"C#1"}),
    ({"leaves": [(1, 1200, 8), (2, 1200, 8)]}, {"C#1", "D#1"}),
    ({"leaves": [(4, 1200, 9)]}, {"D#1"}),
    ({"messages": [*INIT, *(f"VarP {i} score = {v}" for i, v in enumerate((1, 1, 0, 0)))]}, {"A#1", "B#1"}),
    ({"messages": [*INIT, *(f"VarP {i} score = {v}" for i, v in enumerate((5, 1, 3, 2)))]}, set()),
    ({"messages": [*INIT, "VarP 0 score = 1"]}, set()),
])
def test_replay_winners(extra, winners):
    assert replay.parse(w3g(**extra)).winners() == winners


def test_broken_replays_raise_only_value_errors():
    good = w3g(leaves=[(1, 1200, 9)])
    for raw in (b"", b"x" * 99, good[:60], good[:90], good[:0x50] + b"zz" + good[0x52:]):
        with pytest.raises(ValueError):
            replay.parse(raw)


def test_only_the_replay_of_this_game_is_used(tmp_path):
    folder = tmp_path / "123" / "Replays"
    folder.mkdir(parents=True)
    path = folder / "LastReplay.w3g"
    path.write_bytes(w3g("Mine"))
    os.utime(path, (1000, 1000))
    assert replay.find_for(tmp_path, "Mine", {"a#1"}, since=900)
    assert replay.find_for(tmp_path, "Mine", {"a#1"}, since=1100) is None
    assert replay.find_for(tmp_path, "Other", {"a#1"}, since=900) is None
    assert replay.find_for(tmp_path, "Mine", {"zz#1"}, since=900) is None


def test_replay_suggests_the_winner_and_marks_the_leaver(rig):
    r = rig(rehost=False)
    r.open(ME, "a#1", "b#1", "c#1")
    over = []
    asked = []
    r.engine.on_game_over = over.append
    r.engine.on_early_leavers = lambda leaves, _length: asked.append([l.name for l in leaves])
    r.event("UpdateUserInfo", user={"battleTag": ME})
    r.wait(11)
    r.screen("LOADING_SCREEN")
    r.now += 1200
    r.screen("SCORE_SCREEN")
    names = (ME, "a#1", "b#1", "c#1")
    r.engine.replay_read(over[0], replay.parse(w3g(leaves=[(1, 50, 0xD), (2, 60, 0xD), (4, 1200, 9)], names=names)))
    game = r.store.games()[0]
    assert (game.status, game.suggested) == ("pending", 1)
    assert r.store.history("A#1").left_early == 1 and r.store.history("b#1").left_early == 0
    assert asked == [["a#1"]] and not r.store.ban_for("a#1")  # never the host, never by itself


def test_history_notes_and_older_databases(tmp_path):
    store = Store(tmp_path / "a.db")
    store.start_game("l", "m", "g", {0: ["A#1"], 1: ["B#1"]}, {})
    store.db.execute("DROP TABLE seats")
    store.db.commit()
    store.close()
    store = Store(tmp_path / "a.db")
    assert store.history("a#1").games == 1
    store.set_note("New#5", "good teammate")
    assert store.history("new#5").note == "good teammate"
    people = {p["name"]: p["history"] for p in store.people("g")}
    assert people["B#1"].games == 1 and people["New#5"].note == "good teammate"
    store.set_note("New#5", " ")
    assert store.history("New#5").note == ""


def test_joining_shows_what_is_known(rig):
    r = rig()
    r.store.start_game("l", "m", "g", {0: ["a#1"], 1: ["x#1"]}, {})
    r.store.set_note("a#1", "friendly")
    r.open()
    r.roster(ME, "a#1", "new#1", None)
    lines = [line for line in r.log if "joined" in line]
    assert "played 1x" in lines[0] and "friendly" in lines[0] and lines[1] == "new#1 joined"


def test_alerts_and_milestones_fire_once(rig):
    r, alerts, steps = rig(), [], []
    r.engine.on_alert = lambda title, _text: alerts.append(title)
    r.engine.on_milestone = steps.append
    r.open()
    r.roster(ME, "a#1", "b#1", None)
    r.roster(ME, "a#1", "b#1", "c#1")
    r.roster(ME, "a#1", "b#1", "c#1")
    assert alerts == ["Lobby full"] and steps == ["open", "nearly"]
    r.roster(ME, "a#1", "b#1", None)
    r.roster(ME, "a#1", "b#1", "d#1")
    assert alerts == ["Lobby full"] * 2 and steps == ["open", "nearly"]
    r.wait(11)
    assert alerts[-1] == "Game starting"


def test_list_updates_prove_we_are_online(rig):
    r = rig()
    r.engine.connected()
    r.event("GameListUpdate", game={"id": 1})
    r.engine.start_hosting()
    r.wait(0.5)
    r.event("GameList", games=[])
    assert r.sent("CreateLobby")
    assert r.engine.phase is Phase.CREATING


def test_locked_players_are_swapped_but_not_moved():
    def lobby(locked):
        return Lobby.parse({"players": [
            {"slot": i, "slotStatus": 2 if n else 0, "slotType": 0, "team": i // 3, "name": n,
             "isSelf": i == 0, "teamChangeEnabled": i == 0 or not locked}
            for i, n in enumerate(("me", "a", "b", "c", "", ""))]})
    elo = {"me": 1500, "a": 1500, "b": 1500, "c": 1500}
    assert list(plan(lobby(False), elo).values()).count(0) == 2
    assert list(plan(lobby(True), elo).values()).count(0) == 3


def test_discord_address_and_text():
    assert discord.valid("https://discord.com/api/webhooks/123/abc_D-1")
    for url in ("", "http://discord.com/api/webhooks/1/a", "https://discord.com.evil.io/api/webhooks/1/a",
                "https://evil.io/?https://discord.com/api/webhooks/1/a"):
        assert not discord.valid(url)
    lob = Lobby.parse({"lobbyName": "|cffff0000Fun|r", "mapData": {"mapName": "|cff00ff00DS"}, "players": [
        {"slot": 0, "slotStatus": 2, "team": 0, "name": "Secret#1"}, {"slot": 1, "slotStatus": 0, "team": 1}]})
    text = discord.lobby_message("open", lob)
    assert "Fun" in text and "1/2" in text and "Secret" not in text and "|c" not in text
