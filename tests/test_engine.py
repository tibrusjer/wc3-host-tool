import json

import pytest

from wc3host.config import Config
from wc3host.engine import Engine, Phase
from wc3host.protocol import OBSERVER_TEAM
from wc3host.store import Store

ME = "Host#1"


class Rig:
    def __init__(self, tmp_path, **profile):
        self.now = 100.0
        self.out = []
        self.config = Config(tmp_path)
        self.map = tmp_path / "Test_TD_1.0.w3x"
        self.map.write_bytes(b"")
        self.config.settings.ratings = True
        p = self.config.profile
        p.maps, p.welcome, p.lobby_name = [str(self.map)], "", "TD #{n}"
        p.rehost = True
        for key, value in profile.items():
            setattr(p, key, value)
        self.store = Store(":memory:")
        self.engine = Engine(self.config, self.store,
                             lambda m, d: self.out.append((m, d)), lambda: self.now)
        self.log = []
        self.engine.on_log = self.log.append
        self.slots = [None] * 4

    def event(self, kind, **payload):
        self.engine.handle({"messageType": kind, "payload": payload})

    def screen(self, name):
        self.event("SetGlueScreen", screen=name)

    def roster(self, *names, host=True, name="TD #1"):
        self.slots = list(names)
        self.event("GameLobbySetup", isHost=host, lobbyName=name,
                   mapData={"mapPath": str(self.map)}, players=[
            {"slot": i, "slotStatus": 2 if n else 0, "slotType": 0, "team": i // 2,
             "name": n or "", "id": i, "isSelf": n == ME} for i, n in enumerate(names)])

    def wait(self, seconds):
        for _ in range(int(seconds * 4)):
            self.now += 0.25
            self.engine.tick()

    def sent(self, name):
        return [d for m, d in self.out if m == name]

    def chat(self, sender, text):
        self.event("ChatMessage", message={"source": "gameChat", "sender": sender, "content": text})

    def said(self):
        return [d["content"] for d in self.sent("SendGameChatMessage")]

    def open(self, *names):
        self.engine.connected()
        assert self.engine.start_hosting() is None
        self.wait(0.5)
        self.event("GameList", games=[{"region": "eu"}])
        self.event("MultiplayerGameCreateResult", details={"success": True})
        self.roster(*(names or (ME, None, None, None)))


@pytest.fixture
def rig(tmp_path):
    return lambda **profile: Rig(tmp_path, **profile)


def test_full_cycle_rehosts_with_next_number(rig):
    r = rig()
    r.open()
    created = r.sent("CreateLobby")[0]
    assert created["gameName"] == "TD #1" and "\\" not in created["filename"]
    r.wait(20)
    assert not r.sent("LobbyStart")
    r.roster(ME, "a#1", "b#1", "c#1")
    r.wait(12)
    assert len(r.sent("LobbyStart")) == 1
    r.screen("LOADING_SCREEN")
    assert r.engine.phase is Phase.INGAME
    r.now += 600
    r.event("UpdateUserInfo", user={"battleTag": ME})
    r.event("GameClosed")
    r.screen("SCORE_SCREEN")
    r.event("UpdateScoreInfo", scoreInfo={"localPlayerWon": False})
    game = r.store.games()[0]
    assert (game.status, game.suggested) == ("pending", 1)
    r.roster(ME, "a#1", "b#1", "c#1")  # stale roster must not reopen the lobby
    assert r.engine.phase is Phase.COOLDOWN
    r.wait(16)
    assert r.sent("ScoreScreenClose")
    r.event("GameList", games=[{"region": "eu"}])
    assert r.sent("CreateLobby")[1]["gameName"] == "TD #2"


def test_goes_online_when_the_list_is_empty(rig):
    r = rig()
    r.engine.connected()
    r.engine.start_hosting()
    r.wait(0.5)
    r.event("GameList", games=[])
    assert not r.sent("CreateLobby") and r.sent("InitializeNetProvider")
    r.event("OnNetProviderInitialized", message={"isOnline": False})
    assert not r.sent("CreateLobby")
    r.event("OnNetProviderInitialized", message={"isOnline": True})
    assert r.sent("CreateLobby")


def test_remembers_going_online_before_hosting(rig):
    r = rig()
    r.engine.connected()
    r.event("OnNetProviderInitialized", message={"isOnline": True})
    r.wait(30)
    r.engine.start_hosting()
    r.wait(0.5)
    r.event("GameList", games=[])
    assert r.sent("CreateLobby")


def test_creates_the_lobby_even_if_the_game_answers_nothing(rig):
    r = rig()
    r.engine.connected()
    r.engine.start_hosting()
    r.wait(7)
    assert len(r.sent("CreateLobby")) == 1
    r.wait(200)
    assert len(r.sent("CreateLobby")) == 3 and not r.engine.hosting


def test_gives_up_after_three_refusals(rig):
    r = rig()
    r.engine.connected()
    r.engine.start_hosting()
    for _ in range(3):
        r.wait(6)
        r.event("GameList", games=[{"region": "eu"}])
        r.event("MultiplayerGameCreateResult", details={"success": False})
    r.wait(60)
    assert len(r.sent("CreateLobby")) == 3 and not r.engine.hosting


def test_leaver_cancels_automatic_start(rig):
    r = rig()
    r.open(ME, "a#1", "b#1", "c#1")
    r.wait(11)
    assert r.engine.phase is Phase.STARTING
    r.roster(ME, "a#1", "b#1", None)
    assert r.sent("LobbyCancel")
    r.event("LobbyCountdown", details={"countdownActive": False})
    assert r.engine.phase is Phase.LOBBY


def test_banned_player_is_kicked_from_the_slot_of_the_fresh_roster(rig):
    r = rig()
    r.store.ban("Bad#9", "leaver")
    r.open()
    r.roster(ME, None, "Bad#9", None)
    assert r.sent("BanPlayerFromGameLobby") == [{"slot": 2}]
    r.roster(ME, "Bad#9", "nice#1", None)
    r.wait(5)
    assert r.sent("BanPlayerFromGameLobby")[-1] == {"slot": 1}
    r.roster(ME, None, "nice#1", None)
    count = len(r.sent("BanPlayerFromGameLobby"))
    r.wait(10)
    assert len(r.sent("BanPlayerFromGameLobby")) == count


def test_entry_rules_spare_admins(rig):
    r = rig(min_games=5)
    r.store.add_admin("Boss#1")
    r.open()
    r.roster(ME, "Boss#1", "new#1", None)
    assert r.sent("KickPlayerFromGameLobby") == [{"slot": 2}]


def test_players_cannot_use_admin_commands(rig):
    r = rig(start_mode="manual")
    r.open(ME, "a#1", "b#1", None)
    for text in (".kick b", ".ban b", ".start", ".addadmin a", ".elo a 3k", ".pubs"):
        r.chat("a#1", text)
    assert not r.sent("KickPlayerFromGameLobby") and not r.sent("LobbyStart")
    assert not r.store.bans() and not r.store.admins() and r.engine.auto_start is None
    r.chat("a#1", ".stats")
    r.wait(1)
    assert "1500" in r.said()[-1]


def test_admin_rights_need_the_full_battletag(rig):
    r = rig(start_mode="manual")
    r.store.add_admin("Boss#1")
    r.open(ME, "Boss#1", "Boss#2", "x#1")
    r.chat("Boss#2", ".kick x")
    r.chat("Boss", ".kick x")  # ambiguous short name
    assert not r.sent("SendGameLobbySetup")[2:] and not r.engine._kicks
    r.chat("Boss#1", ".kick host")
    assert not r.engine._kicks
    r.chat("Boss#1", ".kick x afk")
    r.roster(*r.slots)
    assert r.sent("KickPlayerFromGameLobby") == [{"slot": 3}]


def test_host_commands(rig):
    r = rig(start_mode="manual")
    r.open(ME, "Alpha#1", "Beta#1", None)
    r.chat(ME, ".addadmin alp")
    assert r.store.is_admin("Alpha#1")
    r.chat(ME, ".elo beta 2.4k")
    assert r.store.rating("Beta#1", "test td").elo == 2400
    r.chat(ME, ".start 3")
    r.wait(12)
    assert r.sent("LobbyStart")
    r.chat(ME, ".stop")  # during the countdown
    assert r.sent("LobbyCancel") and r.engine.auto_start is None


def test_own_replies_are_not_commands(rig):
    r = rig(start_mode="manual")
    r.open(ME, "a#1", None, None)
    r.engine.say(".start")
    r.wait(1)
    r.chat(ME, ".start")  # the echo
    assert not r.sent("LobbyStart")
    r.chat(ME, ".start")  # typed in the game
    assert r.sent("LobbyStart")


def test_balances_before_starting(rig):
    r = rig(auto_balance=True)
    for name, elo in ((ME, 2000), ("a#1", 1900), ("b#1", 1100), ("c#1", 1000)):
        r.store.set_elo(name, "test td", elo)
    r.open(ME, "a#1", "b#1", "c#1")
    r.wait(6)
    swaps = [t for t in r.said() if t.startswith("!swap")]
    assert len(swaps) == 1 and not r.sent("LobbyStart")
    _, x, y = swaps[0].split()
    names = [{x: y, y: x}.get(n, n) for n in r.slots]
    r.roster(*names)
    assert len(r.sent("LobbyStart")) == 1


def test_starts_anyway_when_the_map_refuses_swaps(rig):
    r = rig(auto_balance=True)
    r.store.set_elo(ME, "test td", 2000)
    r.store.set_elo("a#1", "test td", 2000)
    r.open(ME, "a#1", "b#1", "c#1")
    r.wait(30)
    assert r.sent("LobbyStart")


def test_observer_host_leaves_when_the_game_loads(rig):
    r = rig(host_seat="observe", leave_on_load=True, observers=2)
    r.open()
    r.wait(1)
    assert r.sent("SetTeam")[0] == {"slot": 0, "team": OBSERVER_TEAM}
    r.event("GameLobbySetup", isHost=True, lobbyName="TD #1", mapData={"mapPath": str(r.map)},
            players=[{"slot": i, "slotStatus": 2, "slotType": 0, "team": t, "name": n, "id": i,
                      "isSelf": n == ME} for i, (n, t) in
                     enumerate((("a#1", 0), ("b#1", 1), (ME, OBSERVER_TEAM)))])
    r.wait(11)
    r.screen("LOADING_SCREEN")
    assert r.sent("LeaveGame")
    r.screen("MAIN_MENU")
    assert r.engine.phase is Phase.COOLDOWN and r.store.games()[0].status == "pending"


def test_other_peoples_lobbies_are_never_touched(rig):
    r = rig(auto_balance=True)
    r.store.ban("Bad#9")
    r.engine.connected()
    r.out.clear()
    r.roster("Bad#9", ME, "a#1", "b#1", host=False)
    assert r.engine.start_hosting()
    r.chat(ME, ".start")
    r.wait(30)
    assert r.out == []


def test_short_games_are_ignored_and_reconnect_keeps_the_game(rig):
    r = rig(rehost=False)
    r.open(ME, "a#1", "b#1", "c#1")
    r.wait(11)
    r.screen("LOADING_SCREEN")
    r.engine.disconnected()
    r.engine.connected()
    assert r.engine.phase is Phase.INGAME
    r.screen("SCORE_SCREEN")
    assert r.store.games()[0].status == "ignored"
    assert r.engine.phase is Phase.IDLE and not r.engine.hosting


def test_welcome_and_bad_payloads(rig):
    r = rig(welcome="Hi {name}, {elo} {players}/{slots}", start_mode="manual")
    r.open()
    r.roster(ME, "Ann#1", None, None)
    r.wait(3)
    assert r.said() == ["Hi Ann, 1500 2/4"]
    for payload in (None, [], {"players": [{}]}, {"message": "x"}, {"details": None, "user": 3}):
        for kind in ("GameLobbySetup", "ChatMessage", "UpdateUserInfo", "LobbyCountdown",
                     "GameList", "UpdateScoreInfo", "SetGlueScreen", "Nope"):
            r.engine.handle({"messageType": kind, "payload": payload})
    assert r.engine.phase is Phase.LOBBY


def play(r, won):
    """One hosted game, up to the game's own report. Returns its id."""
    r.roster(ME, "a#1", "b#1", "c#1", name=f"G{r.now}")
    r.event("UpdateUserInfo", user={"battleTag": ME})
    r.screen("LOADING_SCREEN")
    r.now += 900
    r.screen("SCORE_SCREEN")
    r.event("UpdateScoreInfo", scoreInfo={"localPlayerWon": won})
    return r.store.games()[0].id


def test_a_map_that_reports_wrong_winners_is_not_believed_again(rig):
    r = rig(rehost=False)
    r.engine.connected()
    r.config.settings.auto_apply_results = True
    first = play(r, True)
    assert (r.store.game(first).status, r.store.game(first).suggested) == ("pending", 0)
    r.store.rate(first, 1)  # the host says the others won
    assert r.store.game(play(r, True)).suggested is None


def test_reports_are_applied_unasked_only_once_proven(rig):
    r = rig(rehost=False)
    r.engine.connected()
    r.config.settings.auto_apply_results = True
    for won in (True, False, True):
        game = play(r, won)
        assert r.store.game(game).status == "pending"
        r.store.rate(game, 0 if won else 1)
    game = r.store.game(play(r, False))
    assert (game.status, game.winner) == ("rated", 1)


def test_without_ratings_nothing_is_rated_or_refused(rig):
    r = rig(auto_balance=True, min_elo=3000, min_games=9, welcome="Hi {name} {elo} {games}")
    r.config.settings.ratings = False
    r.store.set_elo(ME, "test td", 2000)
    r.store.set_elo("a#1", "test td", 2000)
    r.open(ME, "a#1", "b#1", "c#1")
    for text in (".balance", ".elo a 1.9k", ".teams", ".pub"):
        r.chat(ME, text)
    r.chat(ME, ".stats a")
    r.chat(ME, ".help")
    r.wait(14)
    said = " ".join(r.said())
    assert "a: 0 games played here" in said and "balance" not in said and "elo" not in said
    assert "2000" not in said and "!swap" not in said
    assert not r.sent("KickPlayerFromGameLobby") and not r.sent("SetTeam")
    assert len(r.sent("LobbyStart")) == 1  # still starts by itself
    r.screen("LOADING_SCREEN")
    r.now += 900
    r.screen("SCORE_SCREEN")
    game = r.store.games()[0]
    r.engine.set_winner(game.id, 1)
    game = r.store.game(game.id)
    assert (game.status, game.winner, game.deltas) == ("rated", 1, {})
    assert r.store.rating("a#1", "test td").elo == 2000
    r.store.set_details(game.id, "Mixed", {}, "test td · mixed")  # stays uncounted
    assert r.store.game(game.id).deltas == {} and r.store.game(game.id).winner == 1


@pytest.mark.parametrize("delay,wait", [(10, 5), (5, 0), (3, 0), (30, 25)])
def test_the_announced_time_includes_the_games_own_countdown(rig, delay, wait):
    r = rig(start_delay=delay)
    r.open()
    r.roster(ME, "a#1", "b#1", "c#1")
    r.wait(0.25)
    total = max(delay, 5)  # the game always counts down from 5
    assert r.engine.status() == f"Starting in {total} s"
    if wait:
        r.wait(wait - 0.25)
        assert not r.sent("LobbyStart")
    r.wait(0.5)
    assert len(r.sent("LobbyStart")) == 1
    r.wait(1)
    assert f"Starting in {total} seconds." in r.said()
