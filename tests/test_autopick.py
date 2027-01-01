import sys

import pytest

from test_ui import window  # noqa: F401
from wc3host import autopick, system
from wc3host.config import Config
from wc3host.engine import Phase


def picture(width, height, golden=tuple(autopick.MODES.values()), background=(20, 20, 24)):
    """The mode screen, with striped golden 'text' on the given buttons."""
    def pixel(x, y):
        for centre in golden:
            cx, cy = autopick.place(width, height, centre)
            if abs(x - cx) < height * 0.03 and abs(y - cy) < height * 0.008 and (x - cx) // 2 % 4 == 0:
                return 255, 204, 0
        return background
    return pixel


@pytest.mark.parametrize("size", [(2560, 1440), (1920, 1080), (3440, 1440), (1280, 720), (1600, 1200)])
def test_recognises_the_three_buttons_at_any_size(size):
    assert autopick.buttons_shown(picture(*size), *size)


def test_nothing_else_counts_as_the_mode_screen():
    size = (1920, 1080)
    for other in (picture(*size, golden=()), picture(*size, golden=(0.19, 0.61)),
                  picture(*size, background=(120, 140, 90)), lambda x, y: (255, 204, 0),
                  lambda x, y: (0, 0, 0), picture(*size, golden=(0.19, 0.3, 0.405, 0.61))):
        assert not autopick.buttons_shown(other, *size)
    assert not autopick.buttons_shown(picture(300, 200), 300, 200)


def test_places_match_a_real_screenshot():
    # measured at 2560x1440
    assert [autopick.place(2560, 1440, x) for x in autopick.MODES.values()] == [
        (776, 792), (1292, 792), (1784, 792)]


class FakeScreen:
    def __init__(self, works=True):
        self.front, self.visible, self.works, self.clicks = True, False, works, []

    def window(self):
        return (100, 50, 2560, 1440) if self.front else None

    def shown(self, _window):
        return self.visible

    def click(self, x, y):
        self.clicks.append((x, y))
        self.visible = not self.works


def run(picker, now, seconds):
    for _ in range(int(seconds * 4)):
        now[0] += 0.25
        picker.tick()


def make(works=True):
    now, log, screen = [0.0], [], FakeScreen(works)
    return autopick.Picker(log.append, screen, lambda: now[0]), now, log, screen


def test_clicks_once_when_the_buttons_appear_in_front():
    picker, now, log, screen = make()
    picker.start("Mixed")
    run(picker, now, 20)
    assert not screen.clicks
    screen.visible, screen.front = True, False  # the host is in another program
    run(picker, now, 5)
    assert not screen.clicks
    screen.front = True
    run(picker, now, 5)
    assert screen.clicks == [(1884, 842)] and log == ["Chose the game mode Mixed"]
    screen.visible = True  # never again in the same game
    run(picker, now, 20)
    assert len(screen.clicks) == 1


def test_gives_up_after_a_few_clicks_or_minutes():
    picker, now, log, screen = make(works=False)
    picker.start("Draft")
    screen.visible = True
    run(picker, now, 30)
    assert len(screen.clicks) == autopick.TRIES and "yourself" in log[-1]
    picker, now, log, screen = make()
    picker.start("Draft")
    run(picker, now, autopick.GIVE_UP + 2)
    screen.visible = True
    run(picker, now, 5)
    assert not screen.clicks and not log
    picker.start("")
    picker.start("Unknown")
    assert not picker.mode


def test_only_starts_for_the_hosts_own_direct_strike_game(window):  # noqa: F811
    started, e = [], window.engine
    window.demo = False
    window._next_look = float("inf")
    window.picker.start = started.append

    e.connected()

    def game(path, host=True):
        e.handle({"messageType": "GameLobbySetup", "payload": {
            "isHost": host, "lobbyName": path + str(len(started)) + str(host), "mapData": {"mapPath": path},
            "players": [{"slot": 0, "slotStatus": 2, "slotType": 0, "team": 0, "name": "Me#1", "isSelf": True}]}})
        e.handle({"messageType": "SetGlueScreen", "payload": {"screen": "LOADING_SCREEN"}})
        assert e.phase is Phase.INGAME
        window._pick_mode()
        window._pick_mode()
        e.handle({"messageType": "GameClosed", "payload": {}})
        assert e.phase is not Phase.INGAME
        window._pick_mode()
    strike = "Maps\\Download\\Direct Strike 6.5.14.w3x"
    game(strike)
    assert not started  # off by default, nothing is ever started without a choice
    window.hosting.config.profile.pick_mode = "Mixed"
    game("Maps\\Legion TD 11.0.w3x")
    game(strike, host=False)
    assert not [m for m in started if m]
    game(strike)
    assert started == ["Mixed"]


def test_the_choice_is_only_offered_for_direct_strike(window, tmp_path):  # noqa: F811
    page = window.hosting
    assert page.config.profile.pick_mode == ""
    page._set_maps([str(tmp_path / "Legion TD 11.0.w3x")])
    assert not page.game_form.isRowVisible(page.pick)
    page._set_maps([str(tmp_path / "Direct Strike 6.5.14.w3x")])
    assert page.game_form.isRowVisible(page.pick) and not page.game_form.isRowVisible(page.pick_hint)
    page.pick.setCurrentIndex(page.pick.findData("Mixed"))
    assert page.game_form.isRowVisible(page.pick_hint)
    assert Config(tmp_path).profile.pick_mode == "Mixed"
    page._set_maps([str(tmp_path / "Legion TD 11.0.w3x")])
    assert page.config.profile.pick_mode == ""


@pytest.mark.skipif(sys.platform != "win32", reason="Windows only")
def test_windows_calls_answer():
    screen = autopick.Screen()
    assert len(screen.capture(0, 0, 30, 10)) == 30 * 10 * 4
    window = screen.window()
    assert window is None or len(window) == 4
    assert system.processes("no such program.exe") == set()
