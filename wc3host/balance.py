"""Split players over the teams of any map so average ratings are close."""
from __future__ import annotations

import random
from itertools import combinations
from math import comb

from .protocol import SLOT_OPEN, Lobby

EXHAUSTIVE_LIMIT = 13_000  # 8v8 is 12 870 combinations


def target_sizes(current: list[int], capacity: list[int]) -> list[int]:
    """Players per team. Even on symmetric maps, unchanged on asymmetric ones."""
    if len(set(capacity)) != 1:
        return list(current)
    total, teams = sum(current), len(current)
    base, extra = divmod(total, teams)
    # Teams that already have more players keep the odd one, to move fewer people.
    order = sorted(range(teams), key=lambda i: -current[i])
    sizes = [base] * teams
    for i in order[:extra]:
        sizes[i] += 1
    return sizes


def _spread(groups: list[list[str]], elo: dict[str, float]) -> float:
    means = [sum(elo[p] for p in g) / len(g) for g in groups if g]
    return max(means) - min(means) if len(means) > 1 else 0.0


def _moves(groups: list[list[str]], before: dict[str, int]) -> int:
    return sum(before[p] != i for i, g in enumerate(groups) for p in g)


def split(before: dict[str, int], sizes: list[int], elo: dict[str, float],
          rng: random.Random | None = None) -> dict[str, int]:
    """Return {player: team position}. Ties go to the split that moves fewer players."""
    players = list(before)

    def score(groups: list[list[str]]) -> tuple[float, int]:
        return round(_spread(groups, elo), 3), _moves(groups, before)

    if len(sizes) == 2 and comb(len(players), sizes[0]) <= EXHAUSTIVE_LIMIT:
        def both():
            for combo in combinations(players, sizes[0]):
                chosen = set(combo)
                yield [list(combo), [p for p in players if p not in chosen]]
        best = min(both(), key=score)
    else:
        best = _local_search(players, sizes, before, score, rng or random.Random(1))
    return {p: i for i, group in enumerate(best) for p in group}


def _local_search(players, sizes, before, score, rng):
    def fill(order):
        it = iter(order)
        return [[next(it) for _ in range(n)] for n in sizes]

    best, best_score = None, None
    starts = [sorted(players, key=lambda p: before[p])]
    starts += [rng.sample(players, len(players)) for _ in range(5)]
    for order in starts:
        groups = fill(order)
        current = score(groups)
        improved = True
        while improved:
            improved = False
            for a, b in combinations(range(len(groups)), 2):
                for i in range(len(groups[a])):
                    for j in range(len(groups[b])):
                        groups[a][i], groups[b][j] = groups[b][j], groups[a][i]
                        new = score(groups)
                        if new < current:
                            current, improved = new, True
                        else:
                            groups[a][i], groups[b][j] = groups[b][j], groups[a][i]
        if best_score is None or current < best_score:
            best, best_score = [list(g) for g in groups], current
    return best


def plan(lobby: Lobby, elo: dict[str, float]) -> dict[str, int]:
    """Target team for every playing human in a lobby; empty when nothing to balance."""
    players = [p for p in lobby.players if p.name]
    teams = sorted({s.team for s in lobby.slots
                    if not s.is_observer and (s.human or s.status == SLOT_OPEN)})
    if len(teams) < 2 or len(players) < 2:
        return {}
    position = {team: i for i, team in enumerate(teams)}
    current = [sum(p.team == t for p in players) for t in teams]
    capacity = [
        sum(s.team == t and not s.is_observer and (s.human or s.status == SLOT_OPEN)
            for s in lobby.slots)
        for t in teams
    ]
    if max(capacity) == 1:
        return {}  # free-for-all
    before = {p.name: position[p.team] for p in players}
    # Players whose team is locked can be swapped but not moved to an empty slot.
    locked = any(p.team_locked and not p.is_self for p in players)
    result = split(before, current if locked else target_sizes(current, capacity), elo)
    return {name: teams[i] for name, i in result.items()}


def next_step(lobby: Lobby, target: dict[str, int]) -> tuple | None:
    """Next action towards the target: ("swap", a, b), ("move", a, team) or None."""
    wrong = [p for p in lobby.players if p.name in target and p.team != target[p.name]]
    for a in wrong:  # a direct exchange fixes two players at once
        for b in wrong:
            if a.team == target[b.name] and b.team == target[a.name]:
                return "swap", a.name, b.name
    for a in wrong:
        if a.team_locked and not a.is_self:
            continue
        goal = target[a.name]
        if any(s.team == goal and s.status == SLOT_OPEN and not s.is_observer for s in lobby.slots):
            return "move", a.name, goal
    for a in wrong:
        for b in wrong:
            if b.team == target[a.name]:
                return "swap", a.name, b.name
    return None
