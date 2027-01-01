import pytest
from PySide6.QtCore import Qt

from conftest import w3i, w3x
from wc3host import downloads, epicwar
from wc3host.ui.browse import BrowsePage


def entry(number, title, file, by="Someone"):
    return (f'<div class="p-1"><a class="float-left" href="/maps/{number}/"><div class="x" title="6 player slots">'
            f'</div></a><a class="a font-bold" href="/maps/{number}/">{title}</a><div>by <span class="b">{by}</span>'
            f'</div><div><a rel="nofollow" href="https://www.epicwar.com/maps/{number}/download/?token=1&amp;time=2">'
            f'{file}</a> <!-- -->(<!-- -->13.86 MB<!-- -->)</div></div><div><span>Date: </span>25 Sep 2023</div>'
            f'<div><span>Downloads: </span>1,602</div>')


def test_reads_a_search_page():
    html = "<html>" + entry(7, "Tom &amp; Jerry 1.0", "Tom_1.0.w3x") + entry(8, "<b>", "x.w3x")
    found, more = epicwar.parse(html)
    assert found == [epicwar.Found(7, "Tom & Jerry 1.0", "Someone", "6", "Tom_1.0.w3x", "13.86 MB",
                                   "25 Sep 2023", "1,602")] and not more
    assert found[0].page == "https://www.epicwar.com/maps/7/"
    full = "".join(entry(n, f"M{n}", "m.w3x") for n in range(20))
    assert epicwar.parse(full + '<a href="/maps/?n=M&amp;page=2">')[1]
    assert epicwar.parse("<p>No maps found</p>") == ([], False)
    with pytest.raises(ValueError):
        epicwar.parse("<h1>Service unavailable</h1>")


def test_search_address():
    url = epicwar.address("a&b=c #1", "time", 3).toString(epicwar.QUrl.ComponentFormattingOption.FullyEncoded)
    assert url == "https://www.epicwar.com/maps/?n=a%26b%3Dc%20%231&sort=time&order=desc&page=3"


@pytest.fixture
def folders(tmp_path):
    got, mine = tmp_path / "got", tmp_path / "Maps"
    got.mkdir()
    mine.mkdir()
    return got, mine


def test_only_new_and_complete_maps_are_noticed(folders):
    got, _mine = folders
    good = w3x({"war3map.w3i": w3i(31)})
    (got / "old.w3x").write_bytes(good)
    watcher = downloads.Watcher(got)
    assert watcher.look() == []
    watcher.start()
    (got / "new.w3x").write_bytes(good[:600])
    (got / "page.w3x").write_bytes(b"<html>" * 200)
    (got / "other.zip").write_bytes(good)
    assert watcher.look() == []
    (got / "new.w3x").write_bytes(good)  # still growing
    assert watcher.look() == []
    assert watcher.look() == [got / "new.w3x"]
    assert watcher.look() == []


def test_adding_never_replaces_a_map(folders):
    got, mine = folders
    (got / "a.w3x").write_bytes(b"new")
    target = downloads.add(got / "a.w3x", mine)
    assert target == mine / "Download" / "a.w3x" and target.read_bytes() == b"new"
    assert (got / "a.w3x").exists()
    (got / "a.w3x").write_bytes(b"newer")
    with pytest.raises(FileExistsError):
        downloads.add(got / "a.w3x", mine)
    assert target.read_bytes() == b"new" and len(list(target.parent.iterdir())) == 1
    assert downloads.target_folder(target.parent) == target.parent


def test_from_search_to_hosting(window, folders):  # noqa: F811
    got, mine = folders
    window.hosting.config.settings.maps_dir = str(mine)
    page, opened = window.browse, []
    page.watcher, page.open = downloads.Watcher(got), opened.append
    def _record_search(*a):
        opened.append(a)
    page.search.start = _record_search
    page.look_for("fun")
    assert opened.pop() == ("fun", "time", 1)
    page.search.found.emit([epicwar.Found(5, "Fun", "Me", "4", "Fun 1.0.w3x", "1 MB", "", "3")], True)
    assert page.next.isEnabled() and not page.previous.isEnabled() and not page.download.isEnabled()
    page.table.selectRow(0)
    page.download.click()
    assert opened.pop() == "https://www.epicwar.com/maps/5/" and page.timer.isActive()
    (got / "Fun 1.0.w3x").write_bytes(w3x({"war3map.w3i": w3i(39)}))
    page._look()
    page._look()
    assert not page.news.isHidden() and page.use.isHidden()
    page.add.click()
    window.hosting.finish()
    from PySide6.QtWidgets import QApplication
    QApplication.processEvents()
    assert page.table.item(0, 6).text() == "You have it"
    window.tabs.setCurrentWidget(page)
    page.use.click()
    assert window.hosting.config.profile.maps == [str(mine / "Download" / "Fun 1.0.w3x")]
    assert window.tabs.currentWidget() is window.stage and page.news.isHidden()
    page._ready = got / "Fun 1.0.w3x"  # the same map again
    page._add()
    assert "already" in page.news_text.text() and page.use.isHidden()


def test_downloaded_names_are_shown_as_plain_text(window):  # noqa: F811
    assert window.browse.news_text.textFormat() == Qt.TextFormat.PlainText
    assert isinstance(window.browse, BrowsePage)


@pytest.mark.parametrize("text,page", [
    ("Ladder on w3champions.com!\nHive page:\nhiveworkshop.com/threads/direct-strike.328159\ndiscord.gg/YXR",
     ("Hive Workshop", "https://www.hiveworkshop.com/threads/direct-strike.328159")),
    ("Join http://discord.gg/ab-C1. Thanks", ("Discord", "https://discord.gg/ab-C1")),
    ("https://www.epicwar.com/maps/348386/", ("Epic War", "https://www.epicwar.com/maps/348386")),
    ("evilhiveworkshop.com/threads/x.1 hiveworkshop.com.evil.io/threads/x.1", None),
    ("evil.io/hiveworkshop.com/threads/x.1 user@discord.gg/x www.free-maps.ru/get.exe", None),
    ("", None)])
def test_only_known_sites_are_offered(text, page):
    from wc3host.mapinfo import find_page
    assert find_page(text) == page


def test_a_new_version_leads_to_the_authors_page(window, folders):  # noqa: F811
    got, mine = folders
    window.hosting.config.settings.maps_dir = str(mine)
    described = w3i(39).replace(b"\0Some|cffff0000one|r\0\0", b"\0Me\0|cffffcc00hiveworkshop.com/threads/fun.12|r\0")
    path = mine / "Fun 1.0.w3x"
    path.write_bytes(w3x({"war3map.w3i": described}))
    page, browse, opened = window.hosting, window.browse, []
    browse.open, browse.watcher = opened.append, downloads.Watcher(got)
    page._set_maps([str(path)])
    page.online_maps(["Fun 1.1.w3x"])
    assert page.page.text() == "Open Hive Workshop" and not page.page.isHidden() and page.switch.isHidden()
    assert page.find.isHidden() and "Fun 1.1" in page.newer.text()
    page.page.click()
    assert opened == ["https://www.hiveworkshop.com/threads/fun.12"]
    assert window.tabs.currentWidget() is browse and browse.timer.isActive()
    (got / "Fun 1.1.w3x").write_bytes(w3x({"war3map.w3i": w3i(39)}))
    browse._look()
    browse._look()
    assert "Fun 1.1" in window.latest.text()
    browse.add.click()
    page.finish()
    from PySide6.QtWidgets import QApplication
    QApplication.processEvents()
    assert not page.switch.isHidden() and page.page.isHidden() and page.find.isHidden()


def test_without_a_page_the_search_is_offered(window, folders):  # noqa: F811
    _got, mine = folders
    path = mine / "Fun 1.0.w3x"
    path.write_bytes(w3x({"war3map.w3i": w3i(31)}))
    asked = []
    def _record_search(*a):
        asked.append(a)
    window.browse.search.start = _record_search
    window.hosting._set_maps([str(path)])
    window.hosting.online_maps(["Fun 1.1.w3x"])
    assert window.hosting.page.isHidden() and not window.hosting.find.isHidden()
    window.hosting.find.click()
    assert asked == [("fun", "time", 1)] and window.tabs.currentWidget() is window.browse
