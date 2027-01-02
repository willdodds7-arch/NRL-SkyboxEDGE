"""What a team is likely to do in its next match, from the matches before it.

One match is mostly chance, and a season's plain average is often further from the next match than the league average is.
So this pulls a team towards the league average, lets some of last season carry over, counts later matches more, and adds what the
opponent usually lets teams do. The settings were chosen on 2017 to 2023: see research/README.md, which also says how often it was right.

No numpy here: the preview runs this in the browser.
"""

from math import erf, sqrt

from . import queries
from .queries import Filters

SURE = 0.6  # the smallest chance worth a tip. Every tip also shows its own
PRIOR = 8  # matches that the starting point counts for
LAST = 0.6  # of a team's gap from the average that is left from last season
HALF_LIFE = 12  # matches after which one counts for half as much
OPENING = 3  # matches a team that last season's league average counts for


def spans(db, filters):
    """(matches so far in the season of the next match, all of the season before), as Filters, where either may be None.

    The next match is the one after the chosen rounds. That is in the following season when they end a season and the draw for
    the following one is out, and then any rounds of it already played count too, even while a page still shows last season."""
    seasons = {row["season"]: Filters(row["season"], row["first_round"], row["last_round"]) for row in queries.seasons(db)}
    chosen = seasons.get(filters.season)
    if chosen and filters.last_round >= chosen.last_round:
        if db.execute("SELECT 1 FROM fixtures WHERE season = ? LIMIT 1", [filters.season + 1]).fetchone():
            return seasons.get(filters.season + 1), filters
    return filters, seasons.get(filters.season - 1)


def from_last_season(db, filters):
    """Whether what a page shows from these rounds is about last season, seen from the next match."""
    return spans(db, filters)[1] == filters


def in_ten(chance):
    """Times in 10. Never 10, because nothing is certain in one match."""
    return min(9, round(10 * chance))


class Outlook:
    """One statistic for every team. `now` is this season's matches so far and `last` all of last season's, as
    [(team, opponent, part, whole)], oldest first. The whole is 1 for something counted once a match."""

    def __init__(self, now, last, prior=PRIOR, carry=LAST, half_life=HALF_LIFE):
        self.prior, self.fade = prior, 0.5 ** (1 / half_life)
        now, last = ([row for row in rows if row[2] is not None and row[3]] for rows in (now, last))
        everything = now + last
        self.known = len(everything) > 1
        if not self.known:
            return
        self.size = sum(row[3] for row in everything) / len(everything)
        before = sum(row[2] for row in last) / sum(row[3] for row in last) if last else 0
        weight = OPENING * len({row[0] for row in last}) * self.size
        self.average = (sum(row[2] for row in now) + weight * before) / (sum(row[3] for row in now) + weight)
        gaps = [row[2] / row[3] - (self.average if number < len(now) else before) for number, row in enumerate(everything)]
        self.spread = sqrt(sum(gap ** 2 for gap in gaps) / len(gaps))
        self.gaps = []
        for side in (0, 1):  # what teams do, then what is done against them
            start = {team: carry * gap for team, gap in self._gaps(last, side, before, {}).items()}
            self.gaps.append(self._gaps(now, side, self.average, start))

    def _gaps(self, rows, side, average, start):
        """{team: how far above the average it is expected to be}"""
        top, bottom = {}, {}
        for row in rows:
            team = row[side]
            top[team] = self.fade * top.get(team, 0) + row[2] - average * row[3]
            bottom[team] = self.fade * bottom.get(team, 0) + row[3]
        held = self.prior * self.size
        return {team: (top.get(team, 0) + held * start.get(team, 0)) / (bottom.get(team, 0) + held) for team in {**start, **top}}

    def chance(self, team, opponent=None):
        """The chance that the team is above the league average in its next match, 0 to 1. A team or an opponent
        with no matches counts as average, so a new club gives a half."""
        if not self.known or not self.spread:
            return 0.5
        gap = self.gaps[0].get(team, 0) + self.gaps[1].get(opponent, 0)
        return (1 + erf(gap / self.spread / sqrt(2))) / 2
