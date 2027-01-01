import pytest

from test_engine import ME, rig  # noqa: F401
from wc3host.engine import Phase


@pytest.fixture
def quiet(rig):  # noqa: F811
    """A lobby whose game answers every request for the roster."""
    def make(**profile):
        r = rig(**{"relist_minutes": 5, **profile})
        r.status, r.names, r.deaf = [2, 0, 0, 0], [ME, None, None, None], set()
        r.milestones = []
        r.engine.on_milestone = r.milestones.append

        def send(message, payload):
            r.out.append((message, payload))
            if message in r.deaf:
                return
            if message in ("CloseSlot", "OpenSlot"):
                r.names[payload["slot"]] = None  # throws out who is there, like the game
                r.status[payload["slot"]] = int(message == "CloseSlot")
        r.engine._send = send

        def answer():
            """What the game sends a moment after it was asked."""
            r.event("GameLobbySetup", isHost=True, lobbyName="TD #1", mapData={"mapPath": str(r.map)}, players=[
                {"slot": i, "slotStatus": s, "slotType": 0, "team": i // 2, "name": n or "", "id": i,
                 "isSelf": n == ME} for i, (s, n) in enumerate(zip(r.status, r.names))])

        def join(name):
            at = r.status.index(0)
            r.status[at], r.names[at] = 2, name

        def run(seconds):
            for _ in range(int(seconds * 4)):
                seen = len(r.out)
                r.wait(0.25)
                if any(m == "SendGameLobbySetup" for m, _p in r.out[seen:]):
                    answer()
                    while r.status.count(1) and "OpenSlot" not in r.deaf:
                        answer()
                    answer()
        r.answer, r.join, r.run = answer, join, run
        r.open()
        answer()
        r.out.clear()
        return r
    return make


def test_a_quiet_lobby_is_listed_again(quiet):
    r = quiet()
    r.run(290)
    assert not r.sent("CloseSlot")
    r.run(20)
    assert r.sent("CloseSlot") == r.sent("OpenSlot") == [{"slot": 3}]  # the last one: players take the first
    assert r.status == [2, 0, 0, 0] and not r.engine._slot_held
    r.run(310)
    assert len(r.sent("CloseSlot")) == 2
    assert sum("listed again" in line for line in r.log) == 1


def test_a_new_player_starts_the_wait_again(quiet):
    r = quiet()
    r.run(200)
    r.join("a#1")
    r.answer()
    r.run(200)
    assert not r.sent("CloseSlot")
    r.run(110)
    assert len(r.sent("CloseSlot")) == 1 and r.names[1] == "a#1"


@pytest.mark.parametrize("profile", [{"relist_minutes": 0}, {"private": True}])
def test_off_and_private_lobbies_are_left_alone(quiet, profile):
    r = quiet(**profile)
    r.run(900)
    assert not r.sent("CloseSlot")


def test_not_with_one_open_slot_or_after_hosting_stopped(quiet):
    r = quiet()
    r.join("a#1")
    r.join("b#1")
    r.answer()
    r.run(900)
    assert not r.sent("CloseSlot")
    r = quiet()
    r.engine.stop_hosting()
    r.run(900)
    assert not r.sent("CloseSlot")


def test_nobody_who_has_just_joined_is_thrown_out(quiet):
    r = quiet()
    r.wait(300)  # the roster was asked for, and before it arrives a slot is taken
    assert r.engine._relist and not r.sent("CloseSlot")
    r.join("a#1")
    r.status[3], r.names[3] = 2, "late#1"
    r.answer()
    assert not r.sent("CloseSlot") and r.engine._relist is None


def test_a_closed_slot_is_not_a_full_lobby(quiet):
    r = quiet()
    r.join("a#1")
    r.answer()
    r.wait(300)
    r.answer()  # closes the last slot
    assert r.status == [2, 2, 0, 1]
    r.join("b#1")
    r.deaf.add("OpenSlot")
    r.answer()
    r.wait(2)
    assert r.engine.start_at is None and not r.said() and r.milestones == ["open"]
    r.deaf.clear()
    r.wait(4)
    r.answer()
    r.answer()
    assert r.status == [2, 2, 2, 0] and r.milestones == ["open", "nearly"]
    r.join("c#1")
    r.answer()
    r.wait(12)
    assert r.engine.phase is Phase.STARTING


def test_a_slot_that_stays_closed_is_reported_once(quiet):
    r = quiet()
    r.deaf.add("OpenSlot")
    r.run(1200)
    assert r.status[3] == 1 and len(r.sent("CloseSlot")) == 1
    assert 3 <= len(r.sent("OpenSlot")) <= 10
    assert sum("Slot 4 could not be opened" in line for line in r.log) == 1
    assert not r.engine._slot_held  # hosting goes on


def test_a_game_that_refuses_is_not_asked_forever(quiet):
    r = quiet()
    r.deaf.add("CloseSlot")
    r.run(1200)
    assert len(r.sent("CloseSlot")) == 1 and any("could not be listed" in line for line in r.log)
    assert not r.sent("OpenSlot")


def test_a_game_without_answers_is_not_asked_forever(quiet):
    r = quiet()
    r.wait(1200)
    assert not r.sent("CloseSlot") and len(r.sent("SendGameLobbySetup")) < 12
