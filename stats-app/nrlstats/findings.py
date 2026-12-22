"""Finds what stands out in the plays behind any filter.

THE RULES follow the project spec's section "What counts as a trend", and share
their limits with insights.py, which does the same job for match statistics.

Three kinds of finding compare two groups of plays:
- HABIT: one team against the other teams in the same situation.
- SPLIT: how it goes for the same teams in one situation against the rest.
- CHANGE: a team's last RECENT games against its earlier ones.

How sure we are:
- Nothing is said with fewer than MIN_PLAYS plays or MIN_GAMES games in a group.
- An EARLY SIGN has a gap big enough to matter. It carries no advice.
- A TREND also has TREND_PLAYS plays in each group, a 90% range that leaves out
  zero, a gap that luck would produce in fewer than 1 in 100 comparisons, and the
  same direction whichever single game is removed.
- A STRONG TREND was already a trend before the last LATER_GAMES games, and those
  later games show a big enough gap in the same direction.

Plays in one game are alike, so whole games are the unit everywhere: they are
what is resampled, removed, and used to judge luck.

The wording says "more often when", never "because". Clues are other things that
differ between the two groups. They are places to look, not causes.
"""

from collections import defaultdict
from dataclasses import dataclass
from math import sqrt
from random import Random

from .actions import DIMENSIONS, dimensions_for
from .explorer import ABOUT_THE_ERROR, FROM
from .insights import CHANCE, MIN_GAMES, RECENT, RESAMPLES, needed_t

MIN_PLAYS, TREND_PLAYS, LATER_GAMES = 20, 40, 4
MIN_POINTS = 0.10  # smallest gap that matters between two rates
MIN_SECONDS = 0.3  # and between two play-the-ball speeds
# Errors are rare, so 10 points would hide everything about them. When both rates
# are under RARE, the gap must be RARE_POINTS and one rate at least double the other.
# A trend then also needs RARE_EVENTS of them, or one or two could double a rate.
RARE, RARE_POINTS, RARE_EVENTS = 0.10, 0.02, 10
LABELS = ["Strong trend", "Trend", "Early sign"]
SHOWN = 6

# Left out because the answer is built in, or because another finding already says it.
# For example a clearing kick is never "won", and a tackle in-goal is a try.
SKIP_SPLITS = {
    "kick": {"kind", "length", "area"}, "penalty": {"kind"}, "restart": {"length", "area"}, "tackle": {"area", "ended"},
    "run": {"ended", "outcome"}, "error": {"ended"} | ABOUT_THE_ERROR,
}
SKIP_HABITS = {
    "kick": {"ended", "ruck"}, "pass": {"ruck"}, "run": {"ended"}, "ruck": {"ended", "ruck"},
    "error": {"ended", "ruck", "contact"}, "penalty": {"ruck"},
}

NEXT_STEPS = {  # (type, kind of finding, dimension): only shown when it happens more
    ("kick", "habit", "kind"): "Practise defusing this kick in the week before you play them.",
    ("kick", "habit", "side"): "Have your back three ready on that side for the last tackle.",
    ("pass", "habit", "side"): "Number up early on that side, and rehearse it against their shape.",
    ("run", "habit", "side"): "Number up early on that side, and rehearse it against their shape.",
    ("run", "habit", "kind"): "Set your defensive line for this kind of run first.",
    ("run", "habit", "ruck"): "Slow their play-the-ball first. Much of their running comes from it.",
    ("pass", "split", ""): "Try to put them in this situation more often, and be ready for the loose ball.",
    ("error", "split", ""): "Try to put them in this situation more often, and be ready for the loose ball.",
    ("run", "split", ""): "This is where they hurt teams. Plan how you will defend it.",
    ("kick", "split", ""): "This is when their kicking works. Plan to deny it.",
    ("tackle", "split", ""): "They miss more here. Plan runs that put them in this situation.",
    ("ruck", "split", ""): "Expect slower ball from them here, so your line has time to set and move up.",
}
CLUES = [
    ("a.recent_work", "tackles and runs by the player in the 10 minutes before", 1, "work"),
    ("a.spell_seconds / 60.0", "minutes since the player came on", 0, "spell"),
    ("p.ruck_before", "seconds for the play-the-ball before", 2, "ruck"),
    ("a.defenders", "defenders close", 1, "defenders"),
]


@dataclass(frozen=True)
class Finding:
    kind: str  # habit, split or change
    dimension: str | None  # None means the overall result, not a choice
    value: str | None
    team: str | None  # whose plays these are
    against: bool  # True when `team` is the side these were done to
    first: tuple  # (total, plays, games) for the group of interest
    second: tuple  # the same for the group it is compared with
    likely: tuple  # 90% range of the gap
    label: str
    is_share: bool  # a share of plays, rather than how those plays went

    @property
    def rates(self):
        return self.first[0] / self.first[1], self.second[0] / self.second[1]

    @property
    def gap(self):
        return self.rates[0] - self.rates[1]


def _rate(games):
    plays = sum(n for _, n in games)
    return sum(total for total, _ in games) / plays if plays else None


def big_enough(first, second, seconds=False):
    gap = abs(first - second)
    if seconds:
        return gap >= MIN_SECONDS
    if max(first, second) < RARE:
        return gap >= RARE_POINTS and max(first, second) >= 2 * min(first, second)
    return gap >= MIN_POINTS


def beats_luck(first, second):
    """Whether the gap is too big for luck, with the spread between games as the yardstick."""
    parts = defaultdict(float)
    for group, sign in ((first, 1), (second, -1)):
        rate, plays = _rate(group.values()), sum(n for _, n in group.values())
        for match_id, (total, n) in group.items():
            parts[match_id] += sign * (total - rate * n) / plays
    games = len(parts)
    error = sqrt(sum(part * part for part in parts.values()) * games / (games - 1))
    if error == 0:
        return True
    gap = _rate(first.values()) - _rate(second.values())
    shared = first.keys() & second.keys()
    freedom = min(len(first), len(second)) - 1 if shared else games - 2
    return abs(gap) / error >= needed_t(freedom)


def likely_range(first, second):
    """The 90% range of the gap from resampling whole games. A game that is in
    both groups is drawn for both at once."""
    rng = Random(0)  # fixed, so that a page shows the same numbers each time
    pools = [sorted(first.keys() | second.keys())] if first.keys() & second.keys() else [sorted(first), sorted(second)]
    blank, gaps = (0, 0), []
    for _ in range(RESAMPLES):
        a = b = c = d = 0
        for pool in pools:
            for match_id in rng.choices(pool, k=len(pool)):
                total, n = first.get(match_id, blank)
                a, b = a + total, b + n
                total, n = second.get(match_id, blank)
                c, d = c + total, d + n
        if b and d:
            gaps.append(a / b - c / d)
    gaps.sort()
    return gaps[int(0.05 * len(gaps))], gaps[int(0.95 * len(gaps)) - 1]


def _holds_without_any_one_game(first, second):
    ahead = _rate(first.values()) > _rate(second.values())
    for match_id in first.keys() | second.keys():
        a = _rate([game for key, game in first.items() if key != match_id])
        b = _rate([game for key, game in second.items() if key != match_id])
        if a is None or b is None or (a > b) != ahead or a == b:
            return False
    return True


def enough(first, second, plays=MIN_PLAYS):
    return all(len(group) >= MIN_GAMES and sum(n for _, n in group.values()) >= plays for group in (first, second))


def judge(first, second, seconds=False, order=None):
    """(label, likely range) for two groups of {match: (total, plays)}, or None.

    `order` lists match ids oldest first. Without it nothing can be a strong trend.
    """
    if not enough(first, second) or not big_enough(_rate(first.values()), _rate(second.values()), seconds):
        return None
    likely = likely_range(first, second)
    if not _is_trend(first, second, likely):
        return "Early sign", likely
    later = [match_id for match_id in order or [] if match_id in first][-LATER_GAMES:]
    if later:
        cut = order.index(later[0])
        before, after = set(order[:cut]), set(order[cut:])
        old = [{k: v for k, v in group.items() if k in before} for group in (first, second)]
        new = [{k: v for k, v in group.items() if k in after} for group in (first, second)]
        if enough(*old) and enough(*new):
            old_rates, new_rates = [[_rate(g.values()) for g in pair] for pair in (old, new)]
            if (big_enough(*old_rates, seconds) and big_enough(*new_rates, seconds)
                    and (old_rates[0] > old_rates[1]) == (new_rates[0] > new_rates[1])
                    and _is_trend(*old, likely_range(*old))):
                return "Strong trend", likely
    return "Trend", likely


def _is_trend(first, second, likely):
    groups = first.values(), second.values()
    if max(map(_rate, groups)) < RARE and sum(total for group in groups for total, _ in group) < RARE_EVENTS:
        return False
    return (enough(first, second, TREND_PLAYS) and not likely[0] <= 0 <= likely[1]
            and beats_luck(first, second) and _holds_without_any_one_game(first, second))


class Search:
    """Looks for findings in the plays behind one set of filters."""

    def __init__(self, db, filters):
        self.db, self.filters = db, filters
        self.seconds = filters.type == "ruck"
        self.touches = filters.type == "error"
        self.compared = 0
        rows = db.execute(
            "SELECT match_id, home_team_id, away_team_id FROM matches WHERE season = ? AND round BETWEEN ? AND ?"
            " ORDER BY round, date, match_id", [filters.season, filters.first_round, filters.last_round]).fetchall()
        self.order = [row["match_id"] for row in rows]
        self.sides = {row["match_id"]: (row["home_team_id"], row["away_team_id"]) for row in rows}
        # Habits compare teams, so the search runs without the team under study.
        self.subject = filters.team or filters.vs
        self.against = not filters.team and bool(filters.vs)
        self.wide = filters.without("team" if filters.team else "vs")
        skip = {key for key, _ in filters.chosen}
        if filters.strip is not None:
            skip |= {"side", "area"}
        self.dimensions = [key for key in dimensions_for(filters.action) if key not in skip and key != "pressure"]  # "defenders" already says it
        self._cache = {}

    def _tables(self, dimension, how_it_went):
        """{(team, match): {value: (total, plays)}} for the wide search."""
        key = dimension, how_it_went
        if key in self._cache:
            return self._cache[key]
        touches = self.touches and how_it_went
        sql = self.filters.dimension_sql(dimension) if dimension else "''"
        where, values = self.wide.where(touches)
        if touches:
            counted, plays = "a.type = 'error'", "SUM(a.type <> 'error')"
            extra = []
            for name, value in self.filters.chosen:
                if name in ABOUT_THE_ERROR:
                    counted += f" AND {self.filters.dimension_sql(name)} = ?"
                    extra.append(value)
            total = f"SUM(CASE WHEN {counted} THEN 1 ELSE 0 END)"
            values = [*extra, *values]
        elif self.seconds and how_it_went:
            total, plays = "SUM(a.seconds)", "COUNT(a.seconds)"
        else:
            total, plays = f"SUM({self.filters.action.marked})", "COUNT(*)"
        tables = defaultdict(dict)
        for team, match_id, value, amount, n in self.db.execute(
                f"SELECT a.team_id, p.match_id, {sql} AS value, {total}, {plays} {FROM} WHERE {where}"
                " GROUP BY 1, 2, 3 HAVING value IS NOT NULL", values):
            tables[team, match_id][value] = (amount or 0, n)
        self._cache[key] = tables
        return tables

    def _is_subject(self, team, match_id, subject):
        if self.against:
            return team != subject and subject in self.sides[match_id]
        return team == subject

    def _add(self, found, kind, dimension, value, team, first, second, is_share):
        first = {k: v for k, v in first.items() if v[1]}
        second = {k: v for k, v in second.items() if v[1]}
        if not enough(first, second):
            return
        self.compared += 1
        verdict = judge(first, second, self.seconds and not is_share, None if kind == "change" else self.order)
        if verdict:
            label, likely = verdict

            def size(group):
                return sum(t for t, _ in group.values()), sum(n for _, n in group.values()), len(group)
            found.append(Finding(kind, dimension, value, team, self.against, size(first), size(second),
                                 likely, label, is_share))

    @staticmethod
    def _merge(target, match_id, amount):
        old = target.get(match_id, (0, 0))
        target[match_id] = old[0] + amount[0], old[1] + amount[1]

    def _shares(self, dimension, in_first, in_second):
        """For each value, how much of each group's plays it makes up."""
        groups = {}
        tables = self._tables(dimension, False)
        values = {value for row in tables.values() for value in row}
        for (team, match_id), row in tables.items():
            place = 0 if in_first(team, match_id) else 1 if in_second(team, match_id) else None
            if place is None:
                continue
            everything = sum(n for _, n in row.values())
            for value in values:
                self._merge(groups.setdefault(value, ({}, {}))[place], match_id, (row.get(value, (0, 0))[1], everything))
        return groups

    def _overall(self, in_first, in_second):
        first, second = {}, {}
        for (team, match_id), row in self._tables(None, True).items():
            target = first if in_first(team, match_id) else second if in_second(team, match_id) else None
            if target is not None:
                self._merge(target, match_id, row[""])
        return first, second

    def habits(self, team):
        found = []

        def ours(who, match_id):
            return self._is_subject(who, match_id, team)

        def theirs(who, match_id):
            return not ours(who, match_id)
        self._compare("habit", found, team, ours, theirs)
        return self._sorted(found)

    def changes(self, team):
        """The team's last few games against its earlier ones."""
        found = []
        played = [match_id for match_id in self.order if any(
            self._is_subject(who, match_id, team) for who in self.sides[match_id])
            and (not self.filters.match or match_id == self.filters.match)]
        recent = set(played[-RECENT:])
        self._compare("change", found, team,
                      lambda who, match_id: self._is_subject(who, match_id, team) and match_id in recent,
                      lambda who, match_id: self._is_subject(who, match_id, team) and match_id not in recent)
        return self._sorted(found)

    def _compare(self, kind, found, team, in_first, in_second):
        if self.filters.marked is None:
            self._add(found, kind, None, None, team, *self._overall(in_first, in_second), False)
        for dimension in self.dimensions:
            if DIMENSIONS[dimension].tendency and dimension not in SKIP_HABITS.get(self.filters.type, ()):
                for value, groups in self._shares(dimension, in_first, in_second).items():
                    self._add(found, kind, dimension, value, team, *groups, True)

    def splits(self):
        """When it goes better or worse, for the chosen team or for everyone."""
        found = []
        if self.filters.marked is not None:
            return found
        skip = SKIP_SPLITS.get(self.filters.type, set()) | {"outcome", "ended"}
        for dimension in self.dimensions:
            if dimension in skip:
                continue
            groups = {}
            for (team, match_id), row in self._tables(dimension, True).items():
                if self.subject and not self._is_subject(team, match_id, self.subject):
                    continue
                for value, amount in row.items():
                    self._merge(groups.setdefault(value, {}), match_id, amount)
            for value, first in groups.items():
                rest = {}
                for other, games in groups.items():
                    if other != value:
                        for match_id, amount in games.items():
                            self._merge(rest, match_id, amount)
                self._add(found, "split", dimension, value, self.subject, first, rest, False)
        return self._sorted(found)

    def _sorted(self, found):
        """Surest first, then by size of gap times how often it comes up in a game.

        Two values of one dimension often tell the same story from both ends, so a
        dimension with only two values is shown once.
        """
        def weight(finding):
            return abs(finding.gap) * finding.first[1] / finding.first[2]
        found.sort(key=lambda f: (LABELS.index(f.label), -weight(f)))
        seen, kept = defaultdict(int), []
        for finding in found:
            seen[finding.dimension, finding.team] += 1
            if seen[finding.dimension, finding.team] <= 2:
                kept.append(finding)
        return kept[:SHOWN]

    @property
    def by_chance(self):
        return self.compared * CHANCE

    def links(self, finding):
        """Filters for the two groups of plays, as changes to the current address."""
        focus = {"vs" if self.against else "team": finding.team} if finding.team else {}
        pick = {finding.dimension: finding.value} if finding.dimension else {}
        if finding.kind == "change":
            played = [m for m in self.order if finding.team in self.sides[m]]
            cut = self._round(played[-RECENT:][0])
            return {**focus, **pick, "from": cut}, {**focus, **pick, "to": cut - 1}
        if finding.kind == "habit":
            return {**focus, **pick}, {"vs" if self.against else "team": None, **pick}
        return {**focus, **pick}, focus

    def _round(self, match_id):
        return self.db.execute("SELECT round FROM matches WHERE match_id = ?", [match_id]).fetchone()[0]

    def clues(self, finding):
        """Other things that differ between the two groups of a split."""
        if finding.kind != "split":
            return []
        filters = self.filters
        sql = filters.dimension_sql(finding.dimension)
        where, values = filters.where(self.touches)
        columns = ", ".join(f"AVG({column}), COUNT({column})" for column, *_ in CLUES)
        rows = {bool(row[0]): row[1:] for row in self.db.execute(
            f"SELECT {sql} = ?, {columns} {FROM} WHERE {where} AND {sql} IS NOT NULL GROUP BY 1",
            [finding.value, *values])}
        found = []
        if len(rows) == 2:
            for number, (_, words, places, about) in enumerate(CLUES):
                here, n = rows[True][2 * number:2 * number + 2]
                rest, m = rows[False][2 * number:2 * number + 2]
                if about == finding.dimension or min(n, m) < MIN_PLAYS or (self.touches and about == "defenders"):
                    continue
                if abs(here - rest) >= 0.15 * max(here, rest):
                    found.append((words, f"{here:.{places}f}", f"{rest:.{places}f}"))
        return found

    def next_step(self, finding):
        if finding.label == "Early sign" or not finding.team or self.against or finding.gap <= 0:
            return None
        dimension = "" if finding.kind == "split" else finding.dimension
        return NEXT_STEPS.get((self.filters.type, finding.kind, dimension))

