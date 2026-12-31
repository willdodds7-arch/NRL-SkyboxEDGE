"""How well can a team's next match be forecast from matches already played?

    python research/forecast.py nrl.db

It only looks at 2017 to 2023. 2024 to 2026 are kept for one test of whatever is chosen here.

Every match is forecast from matches on earlier dates only. The yardstick is guessing the league average.

- gain: how much of the squared error of that guess a way removes, in percent. Below zero is worse than the guess.
  It is never near 100, because a single match is mostly chance.
- side: of the times a way calls a team clearly high or low, how often the match fell on that side of the average.
- luck: what "side" would be if the calls had nothing to do with the matches. Not always 50, because a few big numbers can pull an average up.
"""

import sys
from collections import defaultdict
from dataclasses import dataclass
from multiprocessing import Pool

import numpy as np

import panel

OPENING = 3  # matches per team that last season's league average counts for in a new season


@dataclass(frozen=True)
class Way:
    """Settings of a forecast."""
    prior: float  # how many matches the starting point counts for
    last: float  # how much of last season's gap from the average is kept in it
    half_life: float | None  # matches after which one counts for half


def shares(rows, part, whole):
    """What the forecasts need: arrays in date order, with the team and opponent of each row as numbers."""
    parts, wholes = panel.values(rows, part, whole)
    teams = {team: number for number, team in enumerate(sorted({row["team"] for row in rows}))}
    return {"part": parts, "whole": wholes, "season": np.array([row["season"] for row in rows]), "date": np.array([row["date"] for row in rows]),
            "team": np.array([teams[row["team"]] for row in rows]), "against": np.array([teams[row["against"]] for row in rows]), "teams": len(teams)}


def averages(data):
    """The league average before each row, which starts a season on last season's and moves with this one's matches."""
    known = ~np.isnan(data["part"])
    out, last = np.full(len(data["part"]), np.nan), None
    for season in np.unique(data["season"]):
        here = data["season"] == season
        part = whole = 0.0
        size = data["whole"][here & known].mean() if (here & known).any() else 0
        for date in np.unique(data["date"][here]):
            now = here & (data["date"] == date)
            weight = OPENING * data["teams"] * size if last is not None else 0
            if weight + whole:
                out[now] = (part + weight * (last or 0)) / (weight + whole)
            part += data["part"][now & known].sum()
            whole += data["whole"][now & known].sum()
        last = part / whole if whole else None
    return out


def forecast(data, usual, way, by="team"):
    """How far above the average each row's team should be. With by="against", how far above it teams go against that opponent."""
    gap = data["part"] - usual * data["whole"]
    known = ~np.isnan(gap)
    out, size = np.zeros(len(gap)), np.nanmean(data["whole"])
    fade = 0.5 ** (1 / way.half_life) if way.half_life else 1.0
    top, bottom, before = np.zeros(data["teams"]), np.zeros(data["teams"]), np.zeros(data["teams"])
    season, start = None, 0
    while start < len(gap):
        stop = start
        while stop < len(gap) and data["date"][stop] == data["date"][start]:
            stop += 1
        if data["season"][start] != season:
            season = data["season"][start]
            before = way.last * (top + way.prior * size * before) / (bottom + way.prior * size)
            top[:], bottom[:] = 0, 0
        for row in range(start, stop):
            who = data[by][row]
            out[row] = (top[who] + way.prior * size * before[who]) / (bottom[who] + way.prior * size)
        for row in range(start, stop):
            if known[row]:
                who = data[by][row]
                top[who] = fade * top[who] + gap[row]
                bottom[who] = fade * bottom[who] + data["whole"][row]
        start = stop
    return out


def as_now(data, usual, rows_team):
    """What the app does today: the season so far once a team has played 6 matches, and last season until then."""
    gap, out, history = data["part"] - usual * data["whole"], np.zeros(len(usual)), defaultdict(list)
    for row in range(len(gap)):
        own = [each for each in history[rows_team[row]] if data["date"][each] < data["date"][row]]
        now = [each for each in own if data["season"][each] == data["season"][row]]
        if len(now) < 6:
            now = [each for each in own if data["season"][each] == data["season"][row] - 1]
        if now:
            out[row] = gap[now].sum() / data["whole"][now].sum()
        if not np.isnan(gap[row]):
            history[rows_team[row]].append(row)
    return out


def score(data, usual, guess, seasons):
    """(gain, side, luck, calls): see the top. A call is a guess in the outer third of the guesses."""
    use = np.isin(data["season"], list(seasons)) & ~np.isnan(data["part"]) & ~np.isnan(usual) & (data["whole"] > 0)
    truth, weight = data["part"][use] / data["whole"][use] - usual[use], data["whole"][use]
    mine = guess[use]
    gain = 1 - (weight * (truth - mine) ** 2).sum() / (weight * truth ** 2).sum()
    calls = np.abs(mine) >= np.quantile(np.abs(mine), 2 / 3)
    high, said = (truth[calls] > 0), (mine[calls] > 0)
    luck = high.mean() * said.mean() + (1 - high.mean()) * (1 - said.mean())
    return 100 * gain, 100 * (high == said).mean(), 100 * luck, int(calls.sum())


GRID = [Way(prior, last, half) for prior in (2, 4, 8, 16, 32) for last in (0, 0.3, 0.5, 0.7) for half in (None, 12)]


def compare(job):
    """A line of the table: the app as it is now, the best way from the team's own matches, and that with the opponent's effect added."""
    path, name, (part, whole) = job
    data = shares(panel.load(path), part, whole)
    usual = averages(data)

    def best(by):
        return max((forecast(data, usual, way, by) for way in GRID), key=lambda guess: score(data, usual, guess, panel.CHOOSE)[0])
    own, other = best("team"), best("against")
    return name, [score(data, usual, guess, panel.CHOOSE) for guess in (as_now(data, usual, data["team"]), own, own + other)]


if __name__ == "__main__":
    names = panel.HABITS | panel.SIDES | panel.SCORERS
    print(f"{'gain, side, luck':24}{'as now':>18}{'best own':>18}{'and opponent':>18}")
    with Pool() as pool:
        for name, found in pool.imap(compare, [(sys.argv[1], name, each) for name, each in names.items()]):
            print(f"{name:24}" + "".join(f"{gain:8.1f}{side:5.0f}{luck:5.0f}" for gain, side, luck, _ in found), flush=True)
