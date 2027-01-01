# WC3 Host Tool

Hosts Warcraft III: Reforged custom games on Battle.net, for any map. It creates the lobby,
fills in the routine work (welcome, bans, balance, start) and opens the next lobby after the game.

## Start

```
.venv\Scripts\python -m pip install -r requirements.txt
.venv\Scripts\python main.py
```

1. Click **Install link** once, then restart Warcraft III.
2. Sign in to Battle.net and wait until the status says *Connected*.
3. In **Host**, double-click a map and press **Start hosting**.

The tool and the game can be started in any order. If Warcraft III was already running when the link
was installed, the tool asks you to restart the game.

You can also host a game in Warcraft III yourself. The tool picks up any lobby you host, and the
commands, bans and balancing work there too. Lobbies of other players are shown but never changed.

`python main.py --demo` runs everything against a simulated game with separate, temporary data.

To build a single `.exe`: `pip install -r requirements-dev.txt`, then
`pyinstaller --onefile --windowed --name WC3HostTool main.py`.

## Features

- Automatic start when full or at a number of players, with a countdown that stops if someone leaves
- Optional player ratings (Elo), off until you turn them on in **Settings**
- Team balancing by rating for any number of teams, keeping team sizes on asymmetric maps
- Ratings per map family, so all versions of a map share them
- Ban list with import and export, admins, minimum rating or minimum games
- Map rotation, optional rehosting, numbered lobby names (#1, #2…), welcome and repeated messages
- A profile per kind of game
- Reads players, teams and author from the map file, and remembers your settings per map
- Search for maps on Epic War. They are downloaded in your browser, then added with one click
- Favourite maps, kept at the top of the list
- Tells you about newer versions of your maps, in your maps folder and in open lobbies online,
  and opens the page where the author publishes the map, if the map names one
- Game mode, heroes and other statistics for maps that record them (W3MMD, such as Direct Strike),
  and separate ratings per game mode
- Player history: how often you played together, who left early, and your own notes
- After a game, asks whether to ban players who left three minutes or more before the end
- Sound and Windows notifications, optional Discord messages, and a compact window that stays on top

## Chat commands

| Who | Commands |
|---|---|
| Everyone | `.help` `.stats [player]` `.status` `.teams` |
| Admins | `.pubs` (wait until full, balance, start) `.pub` (balance when full) `.start [players]` `.stop` `.balance` `.swap a b` `.kick` `.ban` `.unban` `.elo player 1.8k` `.open 5` `.close 5` |
| Host | `.addadmin` `.deladmin` |

Players can be named by part of their name or by slot number. Admin rights use the full BattleTag.

## Ratings

Ratings are off by default. Turn on **Settings > Results > Rate players** to show them, balance teams
by them and set a minimum rating. `.teams`, `.pub`, `.balance` and `.elo` only work while they are on.
A winner set while ratings are off does not change any rating.

Custom maps have no common way to report a winner. The tool records who played on which team, and
suggests the winner when the game reports whether *you* won, or when the map writes the
result to the replay (W3MMD statistics or win and loss codes). Confirm or correct it in the **Players** tab.

Some maps report the wrong winner. Direct Strike told a host who had lost that they won. So the
tool compares the game's report with the winners you confirm: one wrong report and it is no longer
used for that map, and it is never applied without asking before three were right.

## How it connects

Warcraft III's menus talk to the game over a local websocket. With the game's "Allow Local Files"
setting on, it loads `_retail_\webui\index.html`. **Install link** puts this tool's own page there,
which reports the websocket's address. It does not read game memory. Blizzard does not document this
interface, so a patch can break it.

The game loads only one such page. The page of LGNbot or WC3 Multi-Tool is set aside unchanged as
`index.html.before-wc3host`, and those tools (including LGNbot's game recorder) cannot connect until
you press **Remove link** and restart the game. If one of them writes its page again, this tool shows
the link as not installed.

Data is stored in `%LOCALAPPDATA%\WC3HostTool`. `game.log` there holds the last session's exchange
with the game, for finding problems. Chat, friends and passwords are left out.

## Credits

The message format was learned from [wc3MultiTool](https://github.com/kgallimore/wc3MultiTool),
[GHost Reforged](https://github.com/shideneyu/ghost-reforged) and its fork
[w3-host-bot](https://github.com/Lilydales/w3-host-bot). Not affiliated with Blizzard Entertainment.
