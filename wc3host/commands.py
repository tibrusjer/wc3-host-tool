"""Lobby chat commands."""
from __future__ import annotations

from typing import TYPE_CHECKING, Callable

from .protocol import Slot, find_players, short_name

if TYPE_CHECKING:
    from .engine import Engine

PLAYER, ADMIN, HOST = 0, 1, 2
COMMANDS: dict[str, tuple[int, str, Callable]] = {}


RATED = {"teams", "pub", "balance", "elo"}  # only there while ratings are on


def command(level: int, usage: str, *names: str):
    def register(function):
        for name in names:
            COMMANDS[name] = (level, usage, function)
        return function
    return register


def level_of(engine: "Engine", slot: Slot) -> int:
    if slot.is_self:
        return HOST
    return ADMIN if engine.store.is_admin(slot.name) else PLAYER


def execute(engine: "Engine", sender: Slot, text: str) -> str | None:
    """Run a chat line if it is a command the sender may use. Returns the reply."""
    settings = engine.config.settings
    prefix = settings.command_prefix
    if not prefix or not text.startswith(prefix):
        return None
    word, _, rest = text[len(prefix):].partition(" ")
    entry = COMMANDS.get(word.casefold())
    if entry is None or (word.casefold() in RATED and not settings.ratings):
        return None
    required, _usage, function = entry
    level = level_of(engine, sender)
    if level < required or (level == PLAYER and not settings.player_commands):
        return None
    if level > PLAYER and required > PLAYER:
        engine.on_log(f"{sender.name}: {text}")
    return function(engine, sender, rest.strip())


def _pick(engine: "Engine", query: str) -> tuple[str | None, str]:
    """A lobby player from a typed name or slot number: (name, problem)."""
    if query.isdecimal():
        slot = next((s for s in engine.lobby.humans if s.index + 1 == int(query)), None)
        if slot:
            return slot.name, ""
    found = find_players([s.name for s in engine.lobby.humans if s.name], query)
    if len(found) == 1:
        return found[0], ""
    return None, f"Several players match '{query}'." if found else f"No player matches '{query}'."


def _parse_elo(text: str) -> float | None:
    """'1850' or '2.4k'."""
    text = text.casefold().replace(",", ".")
    factor = 1000 if text.endswith("k") else 1
    try:
        value = float(text.removesuffix("k")) * factor
    except ValueError:
        return None
    return value if 0 <= value <= 10000 else None


def _number(text: str) -> int | None:
    return int(text) if text.isdecimal() and 1 <= int(text) <= 24 else None


# Everyone ----------------------------------------------------------------
@command(PLAYER, "help", "help", "commands")
def _help(engine, sender, _args):
    level, prefix = level_of(engine, sender), engine.config.settings.command_prefix
    seen = []
    for name, (required, usage, _f) in COMMANDS.items():
        hidden = name in RATED and not engine.ratings
        if required <= level and usage not in seen and not hidden:
            seen.append(usage)
    return "Commands: " + ", ".join(prefix + usage for usage in seen)


@command(PLAYER, "stats [player]", "stats")
def _stats(engine, sender, args):
    name, problem = _pick(engine, args) if args else (sender.name, "")
    if name is None:
        return problem
    if not engine.ratings:
        games = engine.store.history(name).games
        return f"{short_name(name)}: {games} game{'' if games == 1 else 's'} played here"
    r = engine.store.rating(name, engine.group)
    return f"{short_name(name)}: rating {r.elo:.0f}, {r.wins} wins, {r.losses} losses"


@command(PLAYER, "status", "status")
def _status(engine, _sender, _args):
    return engine.status()


@command(PLAYER, "teams", "teams")
def _teams(engine, _sender, _args):
    return "Average rating: " + engine.team_summary()


# Admins ------------------------------------------------------------------
@command(ADMIN, "pubs", "pubs")
def _pubs(engine, _sender, _args):
    engine.auto_balance, engine.auto_start = engine.ratings, "full"
    if not engine.ratings:
        return "Auto mode: the game starts when the lobby is full."
    return "Auto mode: waiting for a full lobby, then balance and start."


@command(ADMIN, "pub", "pub")
def _pub(engine, _sender, _args):
    engine.cancel_auto()
    engine.auto_balance = True
    return "Teams are balanced when the lobby is full. The host starts the game."


@command(ADMIN, "start [players]", "start")
def _start(engine, _sender, args):
    if not args:
        return None if engine.start_now() else "Cannot start now."
    count = _number(args)
    if count is None:
        return "Use start with a number from 1 to 24."
    engine.auto_start = count
    return f"Starting when {count} players are here."


@command(ADMIN, "stop", "stop")
def _stop(engine, _sender, _args):
    engine.cancel_auto()
    return "Automatic start is off."


@command(ADMIN, "balance", "balance")
def _balance(engine, _sender, _args):
    return None if engine.balance_now() else "Teams are already as even as they can be."


@command(ADMIN, "swap a b", "swap")
def _swap(engine, _sender, args):
    parts = args.split()
    if len(parts) != 2:
        return "Use swap with two players or slot numbers."
    picked = [_pick(engine, p) for p in parts]
    for name, problem in picked:
        if name is None:
            return problem
    engine.swap(picked[0][0], picked[1][0])
    return None


@command(ADMIN, "kick player [reason]", "kick")
def _kick(engine, sender, args):
    return _remove(engine, sender, args, ban=False)


@command(ADMIN, "ban player [reason]", "ban")
def _ban(engine, sender, args):
    return _remove(engine, sender, args, ban=True)


def _remove(engine, sender, args, ban):
    query, _, reason = args.partition(" ")
    if not query:
        return "Name a player."
    name, problem = _pick(engine, query)
    if name is None:
        tag_name, sep, tag_num = query.partition("#")
        if ban and tag_name and sep and tag_num.isdecimal():  # not here, full BattleTag is unambiguous
            if engine.self_name and query.casefold() == engine.self_name.casefold():
                return "The host cannot be removed."
            if level_of(engine, sender) < HOST and engine.store.is_admin(query):
                return "Only the host can remove an admin."
            engine.ban(query, reason, sender.name)
            return f"Banned {query}."
        return problem
    target = engine.lobby.by_name(name)
    if target.is_self:
        return "The host cannot be removed."
    if level_of(engine, target) >= level_of(engine, sender):
        return "Only the host can remove an admin."
    if ban:
        engine.ban(name, reason, sender.name)
    else:
        engine.kick(name, reason or "kicked by an admin")
    return None


@command(ADMIN, "unban player", "unban")
def _unban(engine, _sender, args):
    found = find_players([b["name"] for b in engine.store.bans()], args)
    if len(found) != 1:
        return "Several bans match, use the full name." if found else "No such ban."
    engine.store.unban(found[0])
    engine.on_lists()
    return f"Unbanned {found[0]}."


@command(ADMIN, "elo player value", "elo")
def _elo(engine, sender, args):
    query, _, value = args.rpartition(" ")
    if not query:
        return _stats(engine, sender, args)
    elo = _parse_elo(value)
    if elo is None:
        return "Use a rating such as 1850 or 1.8k."
    name, problem = _pick(engine, query)
    if name is None:
        return problem
    engine.store.set_elo(name, engine.group, elo)
    engine.on_ratings()
    return f"{short_name(name)} is now rated {elo:.0f}."


def _slot_change(command_name):
    def run(engine, _sender, args):
        number = _number(args)
        if number is None or not engine.slot_command(command_name, number - 1):
            return "Use the number of a slot without a player."
        return None
    return run


command(ADMIN, "open slot", "open")(_slot_change("OpenSlot"))
command(ADMIN, "close slot", "close")(_slot_change("CloseSlot"))


# Host --------------------------------------------------------------------
@command(HOST, "addadmin player", "addadmin")
def _addadmin(engine, _sender, args):
    name, problem = _pick(engine, args)
    if name is None:
        return problem
    engine.store.add_admin(name)
    engine.on_lists()
    return f"{short_name(name)} is now an admin."


@command(HOST, "deladmin player", "deladmin")
def _deladmin(engine, _sender, args):
    found = find_players([a["name"] for a in engine.store.admins()], args)
    if len(found) != 1:
        return "Several admins match, use the full name." if found else "No such admin."
    engine.store.remove_admin(found[0])
    engine.on_lists()
    return f"{found[0]} is no longer an admin."
