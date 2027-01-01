import pytest

from test_ui import window  # noqa: F401
from wc3host import __version__, updates
from wc3host.ui.settings import SettingsPage


def answer(tag):
    return b'{"tag_name": "%s", "html_url": "https://evil.example"}' % tag.encode()


@pytest.mark.parametrize("current,tag,expected", [
    ("1.0.0", "v1.0.1", "1.0.1"), ("1.9.0", "v1.10.0", "1.10.0"), ("1.0.0", "2.0", "2.0"),
    ("1.0.0", "v1.0.0", None), ("1.0.0", "v1.0", None), ("1.1.0", "v1.0.9", None)])
def test_only_newer_versions_count(current, tag, expected):
    assert updates.newer(answer(tag), current) == expected


def test_other_answers_are_refused():
    for raw in (b"", b"[]", b"{}", b'{"tag_name": 3}', answer("latest"), answer("v1.0-beta"), b"\xff"):
        with pytest.raises(ValueError):
            updates.newer(raw)
    assert updates.numbers(__version__)


def test_a_new_version_shows_a_banner_with_our_own_page(window):  # noqa: F811
    opened = []
    window.browse.open = opened.append
    assert window.update_banner.isHidden()
    window.app_updates.available.emit("9.1")
    assert not window.update_banner.isHidden() and "9.1" in window.update_text.text()
    window._open_download()
    assert opened == ["https://github.com/tibrusjer/wc3-host-tool/releases/latest"]
    window.app_updates.failed.emit()
    assert "could not be reached" in window.settings.version.text()
    assert isinstance(window.settings, SettingsPage)
