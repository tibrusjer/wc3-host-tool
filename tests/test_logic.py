import sys
from pathlib import Path

import pytest

from wc3host import balance, maps, protocol, ratings, system, webui
from wc3host.config import Config, Profile, expand_lobby_name
from wc3host.protocol import Lobby
from wc3host.store import Store
from wc3host.trace import Trace
from wc3host.ui.widgets import rich
from wc3host.ui.window import offline_status


def lobby(teams, open_per_team=0, capacity=None):
    """Lobby from lists of names; capacity pads every team with open slots."""
    players, index = [], 0
    for team, names in enumerate(teams):
        pads = open_per_team if capacity is None else capacity[team] - len(names)
        for name in [*names, *[None] * pads]:
            players.append({"slot": index, "slotStatus": 2 if name else 0, "slotType": 0,
                            "team": team, "name": name or "", "id": index, "isSelf": index == 0})
            index += 1
    return Lobby.parse({"isHost": True, "lobbyName": "x", "players": players})


def play_out(lob, target):
    """Apply steps the way the game would; fails if they never finish."""
    teams = {p.name: p.team for p in lob.players}
    size = max(s.team for s in lob.slots) + 1
    caps = [sum(s.team == t for s in lob.slots) for t in range(size)]
    for _ in range(50):
        step = balance.next_step(lob, target)
        if step is None:
            return teams
        if step[0] == "swap":
            teams[step[1]], teams[step[2]] = teams[step[2]], teams[step[1]]
        else:
            teams[step[1]] = step[2]
        lob = lobby([[n for n, t in teams.items() if t == i] for i in range(size)], capacity=caps)
    pytest.fail("balance never finished")


def test_balance_two_teams_is_optimal_and_reachable():
    lob = lobby([["a", "b"], ["c", "d"]])
    elo = {"a": 2000, "b": 1900, "c": 1100, "d": 1000}
    teams = play_out(lob, balance.plan(lob, elo))
    assert teams["a"] == teams["d"] != teams["b"] == teams["c"]


def test_balance_evens_out_team_sizes():
    lob = lobby([["a", "b", "c", "d"], []], capacity=[4, 4])
    teams = play_out(lob, balance.plan(lob, dict.fromkeys("abcd", 1500)))
    assert sorted(teams.values()) == [0, 0, 1, 1]


def test_balance_keeps_sizes_on_asymmetric_maps():
    lob = lobby([["a"], ["b", "c", "d"]], capacity=[2, 8])
    target = balance.plan(lob, {"a": 1500, "b": 1400, "c": 1300, "d": 1200})
    assert list(target.values()).count(0) == 1


def test_balance_leaves_even_teams_and_ffa_alone():
    lob = lobby([["a", "b"], ["c", "d"]])
    assert balance.next_step(lob, balance.plan(lob, dict.fromkeys("abcd", 1500))) is None
    assert balance.plan(lobby([["a"], ["b"], ["c"]]), dict.fromkeys("abc", 1500)) == {}


def test_balance_many_teams_and_24_players_finishes():
    names = [f"p{i}" for i in range(24)]
    elo = {n: 1000 + 40 * i for i, n in enumerate(names)}
    for count in (2, 3, 4, 6):
        size = 24 // count
        lob = lobby([names[i * size:(i + 1) * size] for i in range(count)])
        teams = play_out(lob, balance.plan(lob, elo))
        means = [sum(elo[n] for n in names if teams[n] == t) / size for t in range(count)]
        assert max(means) - min(means) < 60


def test_elo_is_zero_sum_for_any_team_count():
    for count in (2, 3, 5):
        teams = {i: [f"{i}a", f"{i}b"] for i in range(count)}
        people = [p for t in teams.values() for p in t]
        change = ratings.deltas(teams, 0, dict.fromkeys(people, 1500), dict.fromkeys(people, 0))
        assert change["0a"] == 16 and abs(sum(change.values())) < 0.5
    assert ratings.deltas({0: ["a"]}, 0, {"a": 1500}, {"a": 0}) == {}


def test_results_can_be_corrected_without_counting_twice():
    store = Store(":memory:")
    game = store.start_game("l", "m", "g", {0: ["A#1"], 1: ["B#1"]}, {0: "W", 1: "E"})
    assert store.rate(game, 0) == {}  # still running
    store.end_game(game, 900, ignored=False)
    store.rate(game, 0)
    store.rate(game, 1)
    a, b = store.rating("a#1", "g"), store.rating("B#1", "g")
    assert (a.elo, a.games, a.wins, a.losses) == (1484, 1, 0, 1)
    assert (b.elo, b.games, b.wins, b.losses) == (1516, 1, 1, 0)
    store.ignore(game)
    assert store.rating("A#1", "g").elo == 1500 and store.rating("A#1", "g").games == 0


def test_bans_match_case_and_import_skips_text():
    store = Store(":memory:")
    assert store.import_bans("My ban list\n-\nBad#12 left early\n//x#1\n\nWorse#3\n") == 2
    assert store.ban_for("bAD#12")["reason"] == "left early"
    assert store.ban_for("Bad#99") is None
    store.ban("Toxic")
    assert store.ban_for("toxic#5")


@pytest.mark.parametrize("a,b", [
    ("Legion_TD_11.3a_TeamOZE.w3x", "Legion_TD_11.4_TeamOZE.w3x"),
    ("AngelArenaAllstars2.2.1b~1.w3x", "AngelArenaAllstars2.2.1b.w3x"),
    ("Burbenog TD 5.2 BETA.w3x", "Burbenog TD v4.0.w3x"),
    ("TowerSurvivorsv1.69.w3x", "TowerSurvivors v1.7.w3x"),
    ("KingsAndCursesTD-V1.198FF.w3x", "KingsAndCursesTD-V1.2.w3x"),
    ("Battle Ships Pro V1.488 Protected.w3m", "Battle Ships Pro V1.5.w3x"),
])
def test_versions_share_a_rating_group(a, b):
    assert maps.rating_group(a) == maps.rating_group(b)


def test_rating_group_is_never_empty():
    assert maps.rating_group("..w3x") and maps.rating_group("1.0.w3x")


def test_lobby_name_fits_the_game_limit():
    name = expand_lobby_name("{map} #{n}", 12, "Ünïcode_" * 10)
    assert len(name.encode()) <= 31 and name.endswith("#12")
    assert expand_lobby_name("DS {n}", 3, "x") == "DS 3"


def test_colour_codes_are_removed():
    assert protocol.plain("|cff03adfcDirect Strike 6.5.14") == "Direct Strike 6.5.14"
    assert protocol.plain("|CFFFF0000Red|r|nTeam") == "Red Team"
    assert protocol.plain("A|B |cool") == "A|B |cool" and protocol.plain(None) == ""


def test_colour_codes_are_shown_as_colours():
    assert rich("|cff03adfcDirect|r <b>6.5") == '<span style="color:#03adfc">Direct</span> &lt;b&gt;6.5'
    assert rich("|CFFFF0000A|cff00ff00B") == (
        '<span style="color:#ff0000">A</span><span style="color:#00ff00">B</span>')
    assert rich("plain") == "plain"


def test_chat_split_keeps_every_word():
    text = "ünï wörd " * 80
    parts = protocol.split_utf8(text, 240)
    assert all(len(p.encode()) <= 240 for p in parts)
    assert " ".join(parts).split() == text.split()


def test_config_round_trip_and_broken_file(tmp_path):
    config = Config(tmp_path)
    config.profiles["TD"] = Profile(maps=["a.w3x"], start_players=6)
    config.settings.active_profile = "TD"
    config.save()
    assert Config(tmp_path).profile.start_players == 6
    config.path.write_text('{"profiles": {"X": {"speed": "fast", "new": 1}}}')
    assert Config(tmp_path).profile.speed == 2
    config.path.write_text("{oops")
    assert Config(tmp_path).profile == Profile()
    assert (tmp_path / "config.broken.json").exists()


def test_finds_running_programs():
    assert system.is_running(Path(sys._base_executable).name)
    assert not system.is_running("no such program.exe")


def test_offline_status_tells_what_to_do():
    assert "not running" in offline_status(None, True)
    assert "Install" in offline_status(99, False)
    assert "connecting" in offline_status(5, True)
    assert "Restart" in offline_status(99, True)


OTHER = b"<html>\r\n<body>\xff other bot <script src='index.js'></script></body>\n</html>"


@pytest.fixture
def web(tmp_path):
    folder = tmp_path / "_retail_" / "webui"
    folder.mkdir(parents=True)
    return folder


def test_link_uses_its_own_page_and_restores_the_other(tmp_path, web):
    (web / "index.html").write_bytes(OTHER)
    (web / "index.js").write_bytes(b"bot")
    assert webui.other_page(tmp_path)
    webui.install(tmp_path)
    webui.install(tmp_path)  # twice must not lose the page that was set aside
    assert webui.is_installed(tmp_path) and not webui.other_page(tmp_path)
    page = (web / "index.html").read_bytes()
    assert b"index.js" not in page and b"wc3host.js" in page
    webui.uninstall(tmp_path)
    assert {f.name: f.read_bytes() for f in web.iterdir()} == {"index.html": OTHER, "index.js": b"bot"}


def test_link_keeps_a_page_rewritten_by_another_tool(tmp_path, web):
    (web / "index.html").write_bytes(OTHER)
    webui.install(tmp_path)
    (web / "index.html").write_bytes(OTHER + b"new")
    assert not webui.is_installed(tmp_path)
    webui.uninstall(tmp_path)
    assert (web / "index.html").read_bytes() == OTHER + b"new"


def test_link_without_another_page_leaves_nothing_behind(tmp_path, web):
    webui.install(tmp_path)
    assert webui.is_installed(tmp_path)
    webui.uninstall(tmp_path)
    assert list(web.iterdir()) == []


def test_trace_keeps_secrets_and_other_people_out(tmp_path):
    trace = Trace(tmp_path / "game.log")
    trace.sent("CreateLobby", {"gameName": "x", "password": "hunter2"})
    trace.received({"messageType": "FriendsFriendData", "payload": {"name": "Friend#1"}})
    trace.received({"messageType": "MultiplayerGameCreateResult", "payload": {"details": {"success": False}}})
    trace.received({"messageType": "GameList", "payload": {"games": [{"id": i} for i in range(99)]}})
    trace.close()
    text = (tmp_path / "game.log").read_text("utf-8")
    assert "hunter2" not in text and "Friend#1" not in text
    assert "FriendsFriendData" in text and '"success": false' in text and "99 games" in text


def test_hosting_again_is_opt_in():
    assert Profile().rehost is False


def test_a_long_name_keeps_its_number():
    from wc3host.config import expand_lobby_name, numbered
    name = expand_lobby_name(numbered("♡" * 60, True), 123, "x")
    assert name.endswith("♡ #123") and len(name.encode()) <= protocol.MAX_LOBBY_NAME_BYTES
    assert expand_lobby_name("{map} #{n}", 2, "Some_Map") == "Some Map #2"
    assert numbered("A #{n}", True) == "A #{n}" and numbered("{n}. A", False).strip(". ") == "A"
