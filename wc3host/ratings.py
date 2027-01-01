"""Elo on team averages, for any number of teams."""
from __future__ import annotations

START = 1500.0


def expected(own: float, other: float) -> float:
    return 1 / (1 + 10 ** ((other - own) / 400))


def k_factor(games: int) -> int:
    return 32 if games < 20 else 24


def deltas(teams: dict[int, list[str]], winner: int,
           elo: dict[str, float], games: dict[str, int]) -> dict[str, float]:
    """Rating change per player. The winner is compared with every losing team."""
    filled = {t: members for t, members in teams.items() if members}
    if winner not in filled or len(filled) < 2:
        return {}
    mean = {t: sum(elo[p] for p in m) / len(m) for t, m in filled.items()}
    losers = [t for t in filled if t != winner]
    change = {t: -expected(mean[t], mean[winner]) / len(losers) for t in losers}
    change[winner] = -sum(change.values())
    return {p: round(change[t] * k_factor(games[p]), 1) for t, m in filled.items() for p in m}
