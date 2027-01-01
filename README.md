# <img src="assets/icon.png" width="40" alt=""> WC3 Host Tool

A Windows program that helps you host custom games in **Warcraft III: Reforged**, on any map.

It opens the lobby on Battle.net, starts the game when everyone is there, keeps out the players you
banned and remembers who you played with. You stay the host and play as usual.

**[Download the latest version](https://github.com/tibrusjer/wc3-host-tool/releases/latest)** (Windows, no installation)

![Choosing a map and the lobby settings](docs/host.png)

![A lobby with teams, notes and chat](docs/lobby.png)

*The pictures show made-up maps and players.*

## What it does

**Hosting**
- Opens the lobby and starts the game when it is full, at a number of players, or when you say so
- Numbers your lobbies (#1, #2, #3…) and, if you like, opens the next one after each game
- Sends welcome and repeated messages, and takes commands in the lobby chat
- Can list a quiet lobby again by closing and opening an empty slot (off by default)
- Notifies you with a sound when the lobby is full, and can post to your Discord channel
- Shrinks to a small window that stays on top

**Maps**
- Lists your maps with search and favourites, and shows players, teams and author from the map file
- Remembers your settings for each map
- Tells you when a newer version of a map is out and where its author publishes it
- Searches [Epic War](https://www.epicwar.com/maps/). You download in your browser and add the map with one click,
  also when it comes in a zip

**Players**
- Ban list, admins, and your own notes about players
- Shows how often you played together and who left early
- Asks after a game whether to ban players who left at least three minutes before the end
- Shows heroes, game mode and other statistics for maps that record them (W3MMD, such as Direct Strike)
- Saves everything to one backup file, for example when you change PC
- Optional Elo ratings and team balancing, off until you turn them on

## Getting started

1. Download `WC3HostTool.exe` and open it. It is not signed, so Windows may warn about an unknown
   publisher. If you would rather not trust a finished file, [run it from source](#run-from-source).
2. Click **Install link** once, then restart Warcraft III.
3. Sign in to Battle.net. The dot in the tool turns green when the game is connected.
4. Double-click a map under **Host** and press **Start hosting**.

You can also host a lobby in Warcraft III yourself, and the tool will help with that one. It shows
lobbies of other players but never changes them.

## Please know before you use it

- **Use it at your own risk.** This is an unofficial tool. Blizzard has not approved it, and its rules
  restrict programs that automate the game. I cannot promise that using it is safe for your account.
- It uses the connection of the game's own menus. It does not read or change the game's memory, and it
  does not play for you or click in the game.
- A game patch can break it, because Blizzard does not document that connection.
- This is a first version. Opening, filling and starting lobbies, noticing the end of a game and hosting
  the next one worked in real games. Kicking, banning, swapping and balancing have so far been tested
  mostly against a simulated game. Please report problems with the button
  in Settings or [on GitHub](https://github.com/tibrusjer/wc3-host-tool/issues).

## Chat commands

Type these in the lobby. Players can be named by part of their name or by slot number.

| Who | Commands |
|---|---|
| Everyone | `.help` `.stats [player]` `.status` |
| Admins | `.start [players]` `.stop` `.pubs` `.swap a b` `.kick player` `.ban player` `.unban player` `.open 5` `.close 5` |
| Host | `.addadmin player` `.deladmin player` |

With ratings on, there are also `.teams` for everyone, and `.balance`, `.pub` and `.elo player 1.8k` for
admins. The dot can be changed in **Settings**.

## Winners and ratings

Custom maps have no common way to say who won, so you confirm the winner under **Players**. The tool
suggests one when the game or the map reports it. Some maps report the wrong winner, so each report is
compared with the results you confirmed: after one wrong report, that map's reports are no longer used.

Ratings are off by default. Turn them on under **Settings > Results**.

## What goes over the internet

There is no account, tracking or advertising. Besides the game itself, the tool contacts:

| Site | When | What for |
|---|---|---|
| api.github.com | At start, can be turned off | Is there a new version of this tool? |
| api.wc3stats.com | Every 20 minutes, can be turned off | The public list of open lobbies, to spot newer map versions |
| epicwar.com | When you search for maps | Your search words |
| discord.com | Only if you set up a webhook | Lobby name, map and player count, never player names |

Settings, bans, notes and history stay on your PC in `%LOCALAPPDATA%\WC3HostTool`. `game.log` in that
folder helps to find problems. It leaves out chat and passwords but contains the names of players in your
lobbies. To share it, use **Save log without names** in Settings and look through the file first.

## How it connects

The menus of Warcraft III talk to the game over a local websocket. With the game's "Allow Local Files"
setting on, the game loads `_retail_\webui\index.html`. **Install link** turns that setting on and puts
this tool's page there, which tells the tool where the websocket is.

The game loads only one such page, so LGNbot, WC3 MultiTool and similar programs cannot connect at the
same time. Their page is set aside unchanged and comes back with **Remove link** in Settings.

## Run from source

You need Windows and Python 3.14. Older versions have not been tried.

```
git clone https://github.com/tibrusjer/wc3-host-tool
cd wc3-host-tool
python -m venv .venv
.venv\Scripts\python -m pip install -r requirements-dev.txt
.venv\Scripts\python main.py
```

| To | Run |
|---|---|
| Try it with a simulated game | `.venv\Scripts\python main.py --demo` |
| Run the tests | `.venv\Scripts\python -m pytest` |
| Build the .exe | `.venv\Scripts\pyinstaller --onefile --windowed --name WC3HostTool --icon assets/icon.ico main.py` |

## Credits and licence

The message format was learned from [wc3MultiTool](https://github.com/kgallimore/wc3MultiTool),
[GHost Reforged](https://github.com/shideneyu/ghost-reforged) and its fork
[w3-host-bot](https://github.com/Lilydales/w3-host-bot). Thank you!

The code is available under the [MIT licence](LICENSE). The .exe also contains Python and
[Qt for Python](https://doc.qt.io/qtforpython-6/) (LGPL), which have their own licences.

Warcraft III is a trademark of Blizzard Entertainment. This project is not affiliated with or endorsed by
Blizzard.
