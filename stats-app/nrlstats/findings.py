"""Finds what stands out in the plays behind any filter.

THE RULES follow the project spec's section "What counts as a trend", and share
their limits with insights.py, which does the same job for match statistics.

Three kinds of finding compare two groups of plays:
- HABIT: one team against the other teams in the same situation.
- SPLIT: how it goes for the same teams in one situation against the rest.
- CHANGE: a team's last few games against its earlier ones that season.

How sure we are:
- Nothing is said with fewer than MIN_PLAYS plays or MIN_GAMES games in a group.
- An EARLY SIGN has a gap big enough to matter. It carries no advice.
- A TREND also has TREND_PLAYS plays in each group, a 90% range that leaves out
  zero, a gap that luck would produce in fewer than 1 in 100 comparisons, and the
  same direction whichever single game is removed.
- A STRONG TREND was already a trend before the last LATER_GAMES games, and those
  later games show a big enough gap in the same direction.

A split for one team is only shown when it is that team's own: its gap must differ
from the other teams' gap in the same situation by enough to matter. It is a trend
only if luck would rarely produce that difference too. Everyone breaks the line
more often on a support run, so that alone says nothing about a team.

A change can start in any round that leaves FEWEST_RECENT to MOST_RECENT games since
and MIN_GAMES before. The start with the strongest evidence is kept. Trying several
starts gives luck more chances, so the luck test shuffles the order of the games and
picks the best start each time: a trend must beat 99 in 100 of the shuffles. It is
strong only if it was already a trend LATER_GAMES games ago and those games show it too.

How sets start is compared by counting sets. Counting plays would tell the same fact
once for each type of play.

Plays in one game are alike, so whole games are the unit everywhere: they are
what is resampled, removed, and used to judge luck.

The wording says "more often when", never "because". Clues are other things that
differ between the two groups. They are places to look, not causes.
"""

from collections import defaultdict
from dataclasses import dataclass, replace
from math import sqrt
from random import Random

from .actions import DIMENSIONS, dimensions_for
from .explorer import ABOUT_THE_ERROR, FROM, PlayFilters
from .insights import CHANCE, MIN_GAMES, RESAMPLES, needed_t

MIN_PLAYS, TREND_PLAYS, LATER_GAMES = 20, 40, 4
MIN_POINTS = 0.10  # smallest gap that matters between two rates
MIN_SECONDS = 0.3  # and between two play-the-ball speeds
# 10 points would hide everything about uncommon things, such as errors. There the gap
# must be PART_OF_RATE of the higher rate, and never under FEWEST_POINTS. The two rules
# meet at 25%, so no rate falls between them.
PART_OF_RATE, FEWEST_POINTS = 0.4, 0.02
# When both rates are under RARE, a trend also needs RARE_EVENTS, or one or two could make it.
RARE, RARE_EVENTS = 0.10, 10
# If both groups went alike, each should hold at least this many of the rarer result.
# With fewer, "none out of 60" can look certain when it is only luck.
MIN_EXPECTED = 5
FEWEST_RECENT, MOST_RECENT = 4, 10  # games since a change began
SHUFFLES = 1000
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
    "error": {"ended", "ruck", "contact"}, "penalty": {"ruck"}, "restart": {"ended"}, "goal": {"ended"},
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
    others: tuple | None = None  # for a split, the other teams' two rates
    since: str | None = None  # for a change, the first game of the recent ones
    of_sets: bool = False  # counts sets, not plays

    @property
    def rates(self):
        return self.first[0] / self.first[1], self.second[0] / self.second[1]

    @property
    def gap(self):
        return self.rates[0] - self.rates[1]


def _rate(games):
    plays = sum(n for _, n in games)
    return sum(total for total, _ in games) / plays if plays else None


def smallest_gap(highest, seconds=False):
    """The smallest gap that matters when the highest rate involved is `highest`."""
    return MIN_SECONDS if seconds else min(MIN_POINTS, max(FEWEST_POINTS, PART_OF_RATE * highest))


def _size(games):
    return sum(total for total, _ in games.values()), sum(n for _, n in games.values()), len(games)


def big_enough(first, second, seconds=False):
    return abs(first - second) >= smallest_gap(max(first, second), seconds)


def beats_luck(first, second, others=None):
    """Whether the gap is too big for luck, with the spread between games as the yardstick.

    With `others`, a pair of groups like the first two, it asks this about how far
    the gap is from theirs.
    """
    groups = [(first, 1), (second, -1)] + ([(others[0], -1), (others[1], 1)] if others else [])
    parts = defaultdict(float)
    for group, sign in groups:
        rate, plays = _rate(group.values()), sum(n for _, n in group.values())
        for match_id, (total, n) in group.items():
            parts[match_id] += sign * (total - rate * n) / plays
    games = len(parts)
    error = sqrt(sum(part * part for part in parts.values()) * games / (games - 1))
    if error == 0:
        return True
    gap = sum(sign * _rate(group.values()) for group, sign in groups)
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


def judge(first, second, seconds=False, order=None, trends_only=False):
    """(label, likely range) for two groups of {match: (total, plays)}, or None.

    `order` lists match ids oldest first. Without it nothing can be a strong trend.
    """
    if not enough(first, second) or not big_enough(_rate(first.values()), _rate(second.values()), seconds):
        return None
    solid = _is_solid(first, second, seconds)
    if trends_only and not solid:
        return None
    likely = likely_range(first, second)
    if not solid or _includes_zero(likely):
        return None if trends_only else ("Early sign", likely)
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
                    and _is_solid(*old, seconds) and not _includes_zero(likely_range(*old))):
                return "Strong trend", likely
    return "Trend", likely


def _includes_zero(likely):
    return likely[0] <= 0 <= likely[1]


def _is_solid(first, second, seconds, luck=beats_luck):
    """Every test for a trend except the 90% range, which takes much longer to work out."""
    if not seconds:
        groups = first.values(), second.values()
        events = sum(total for group in groups for total, _ in group)
        plays = [sum(n for _, n in group) for group in groups]
        if max(map(_rate, groups)) < RARE and events < RARE_EVENTS:
            return False
        if min(plays) * min(events, sum(plays) - events) / sum(plays) < MIN_EXPECTED:
            return False
    return (enough(first, second, TREND_PLAYS) and _holds_without_any_one_game(first, second)
            and luck(first, second))


def compare_with_others(label, first, second, others, seconds=False):
    """The label once the other teams' gap is allowed for, or None if theirs is much the same."""
    if not enough(*others):
        return label
    rates = [_rate(group.values()) for group in (first, second, *others)]
    extra = abs((rates[0] - rates[1]) - (rates[2] - rates[3]))
    if extra < smallest_gap(max(rates), seconds):
        return None
    return label if beats_luck(first, second, others) else "Early sign"


def best_start(games):
    """(strength of evidence, where the recent games begin) for the start that divides
    the games most clearly, or None. `games` is a list of (total, plays), oldest first.

    Running sums make each start cheap to try, because the luck test does it thousands of times.
    """
    sums, running = [(0, 0, 0, 0, 0)], (0, 0, 0, 0, 0)
    for total, n in games:
        a, b, c, d, e = running
        running = a + total, b + n, c + total * total, d + total * n, e + n * n
        sums.append(running)
    best = None
    for cut in range(max(MIN_GAMES, len(games) - MOST_RECENT), len(games) - FEWEST_RECENT + 1):
        rates, error = [], 0
        for count, (total, n, squares, crossed, plays_squared) in (
                (cut, sums[cut]), (len(games) - cut, [end - start for end, start in zip(running, sums[cut])])):
            if n < MIN_PLAYS:
                break
            rate = total / n
            rates.append(rate)
            error += max(0, squares - 2 * rate * crossed + rate * rate * plays_squared) / (n * n) * count / (count - 1)
        if len(rates) == 2:
            gap = abs(rates[1] - rates[0])
            evidence = gap / sqrt(error) if error > 1e-18 else float("inf") if gap > 1e-9 else 0
            if best is None or evidence > best[0]:
                best = evidence, cut
    return best


def _beats_shuffles(games, evidence):
    rng, games = Random(0), list(games)
    allowed = SHUFFLES * CHANCE
    for _ in range(SHUFFLES):
        rng.shuffle(games)
        found = best_start(games)
        if found and found[0] >= evidence:
            allowed -= 1
            if allowed <= 0:
                return False  # no need to finish: luck already does it too often
    return True


def judge_change(games, seconds=False):
    """(label, likely range, recent games, earlier games) or None. `games` is
    {match: (total, plays)} for one team, oldest first."""
    found = best_start(list(games.values()))
    if not found:
        return None
    evidence, cut = found
    played = list(games)
    recent, earlier = ({match_id: games[match_id] for match_id in part} for part in (played[cut:], played[:cut]))
    if not big_enough(_rate(recent.values()), _rate(earlier.values()), seconds):
        return None
    likely = likely_range(recent, earlier)
    if _includes_zero(likely) or not _is_solid(
            recent, earlier, seconds, lambda *_: _beats_shuffles(games.values(), evidence)):
        return "Early sign", likely, recent, earlier
    label = "Trend"
    before = judge_change({match_id: games[match_id] for match_id in played[:-LATER_GAMES]}, seconds)
    if before and before[0] != "Early sign":
        later = {match_id: games[match_id] for match_id in played[-LATER_GAMES:]}
        old, new, now = (_rate(group.values()) for group in (before[3], before[2], later))
        if enough(later, before[3]) and big_enough(now, old, seconds) and (now > old) == (new > old):
            label = "Strong trend"
    return label, likely, recent, earlier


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
        self.trends_only = False
        self.against = not filters.team and bool(filters.vs)
        self.wide = filters.without("team" if filters.team else "vs")
        skip = {key for key, _ in filters.chosen}
        if filters.strip is not None:
            skip |= {"side", "area"}
        self.dimensions = [key for key in dimensions_for(filters.action) if key not in skip and key != "pressure"]  # "defenders" already says it
        self._cache, self._rows = {}, {}

    def _tables(self, dimension, how_it_went):
        """{(team, match): {value: (total, plays)}} for the wide search."""
        key = dimension, how_it_went
        if key in self._cache:
            return self._cache[key]
        rows = self._gather(self.touches and how_it_went)
        total, plays = ("total", "plays") if how_it_went else ("plays", "plays")
        column = f"by_{dimension}" if dimension else "''"
        tables = defaultdict(dict)
        for team, match_id, value, amount, n in self.db.execute(
                f"SELECT team_id, match_id, {column} AS value, SUM({total}), SUM({plays}) FROM {rows}"
                f" WHERE {column} IS NOT NULL GROUP BY 1, 2, 3"):
            tables[team, match_id][value] = (amount or 0, n)
        self._cache[key] = tables
        return tables

    def _gather(self, touches):
        """Puts every play the search needs in a temporary table, one column for each
        dimension, so the many comparisons do not each read the whole season again."""
        if touches in self._rows:
            return self._rows[touches]
        where, values = self.wide.where(touches)
        extra = []
        if touches:
            counted, plays = "a.type = 'error'", "CASE WHEN a.type = 'error' THEN 0 ELSE 1 END"
            for name, value in self.filters.chosen:
                if name in ABOUT_THE_ERROR:
                    counted += f" AND {self.filters.dimension_sql(name)} = ?"
                    extra.append(value)
            total = f"CASE WHEN {counted} THEN 1 ELSE 0 END"
        elif self.seconds:
            total, plays = "a.seconds", "CASE WHEN a.seconds IS NULL THEN 0 ELSE 1 END"
        else:
            total, plays = f"CASE WHEN {self.filters.action.marked} THEN 1 ELSE 0 END", "1"
        name = f"search_{'touches' if touches else 'plays'}"
        columns = "".join(f", {self.filters.dimension_sql(key)} AS by_{key}" for key in self.dimensions)
        self.db.execute(f"DROP TABLE IF EXISTS temp.{name}")
        self.db.execute(
            f"CREATE TEMPORARY TABLE {name} AS SELECT a.team_id, p.match_id, {total} AS total, {plays} AS plays"
            f"{columns} {FROM} WHERE {where}", [*extra, *values])
        self._rows[touches] = name
        return name

    def _is_subject(self, team, match_id, subject):
        if self.against:
            return team != subject and subject in self.sides[match_id]
        return team == subject

    def _add(self, found, kind, dimension, value, team, first, second, is_share, others=None):
        first = {k: v for k, v in first.items() if v[1]}
        second = {k: v for k, v in second.items() if v[1]}
        if not enough(first, second):
            return
        self.compared += 1
        verdict = judge(first, second, self.seconds and not is_share, self.order, self.trends_only)
        if verdict:
            label, likely = verdict
            usual = None
            if others:
                others = [{k: v for k, v in group.items() if v[1]} for group in others]
                label = compare_with_others(label, first, second, others, self.seconds)
                if label is None:
                    return
                if enough(*others):
                    usual = _rate(others[0].values()), _rate(others[1].values())
            found.append(Finding(kind, dimension, value, team, self.against, _size(first), _size(second),
                                 likely, label, is_share, usual))

    def _add_change(self, found, dimension, value, team, games, is_share):
        games = {match_id: games[match_id] for match_id in self.order if games.get(match_id, (0, 0))[1]}
        if len(games) < MIN_GAMES + FEWEST_RECENT:
            return
        self.compared += 1
        verdict = judge_change(games, self.seconds and not is_share)
        if verdict:
            label, likely, recent, earlier = verdict
            found.append(Finding("change", dimension, value, team, self.against, _size(recent), _size(earlier),
                                 likely, label, is_share, since=next(iter(recent))))

    @staticmethod
    def _merge(target, match_id, amount):
        old = target.get(match_id, (0, 0))
        target[match_id] = old[0] + amount[0], old[1] + amount[1]

    @staticmethod
    def _nobody(team, match_id):
        return False

    def _shares(self, tables, in_first, in_second):
        """For each value, how much of each group's plays it makes up."""
        groups = {}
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

    def habits(self, team, trends_only=False):
        found, self.trends_only = [], trends_only

        def ours(who, match_id):
            return self._is_subject(who, match_id, team)

        def theirs(who, match_id):
            return not ours(who, match_id)
        if self.filters.marked is None:
            self._add(found, "habit", None, None, team, *self._overall(ours, theirs), False)
        for dimension in self._tendencies():
            for value, groups in self._shares(self._tables(dimension, False), ours, theirs).items():
                self._add(found, "habit", dimension, value, team, *groups, True)
        self.trends_only = False
        return self._sorted(found)

    def changes(self, team):
        """The team's recent games against its earlier ones."""
        found = []

        def ours(who, match_id):
            return self._is_subject(who, match_id, team)
        if self.filters.marked is None:
            self._add_change(found, None, None, team, self._overall(ours, self._nobody)[0], False)
        for dimension in self._tendencies():
            for value, (games, _) in self._shares(self._tables(dimension, False), ours, self._nobody).items():
                self._add_change(found, dimension, value, team, games, True)
        return self._sorted(found)

    def _tendencies(self):
        return [key for key in self.dimensions
                if DIMENSIONS[key].tendency and key not in SKIP_HABITS.get(self.filters.type, ())]

    def set_starts(self, team, trends_only=False):
        """Habits and changes in how sets start, counting each set once. A set restart
        begins the tackle count again, so it is counted as a start of its own."""
        tables = defaultdict(dict)
        for who, match_id, value, n in self.db.execute(
                "SELECT team_id, match_id, set_start, COUNT(DISTINCT set_number) FROM plays"
                " WHERE set_start IS NOT NULL GROUP BY 1, 2, 3"):
            if match_id in self.sides:
                tables[who, match_id][value] = (n, n)
        found, self.trends_only = [], trends_only

        def ours(who, match_id):
            return self._is_subject(who, match_id, team)

        def theirs(who, match_id):
            return not ours(who, match_id)
        for value, groups in self._shares(tables, ours, theirs).items():
            self._add(found, "habit", "start", value, team, *groups, True)
            if not trends_only:
                self._add_change(found, "start", value, team, groups[0], True)
        self.trends_only = False
        return [replace(finding, of_sets=True) for kind in ("habit", "change")
                for finding in self._sorted([f for f in found if f.kind == kind])]

    def splits(self):
        """When it goes better or worse, for the chosen team or for everyone."""
        found = []
        if self.filters.marked is not None:
            return found
        skip = SKIP_SPLITS.get(self.filters.type, set()) | {"outcome", "ended"}
        for dimension in self.dimensions:
            if dimension in skip:
                continue
            ours, theirs = {}, {}
            for (team, match_id), row in self._tables(dimension, True).items():
                mine = not self.subject or self._is_subject(team, match_id, self.subject)
                for value, amount in row.items():
                    self._merge((ours if mine else theirs).setdefault(value, {}), match_id, amount)
            for value in ours:
                self._add(found, "split", dimension, value, self.subject, *self._against_the_rest(ours, value), False,
                          self._against_the_rest(theirs, value) if self.subject else None)
        return self._sorted(found)

    def _against_the_rest(self, groups, value):
        rest = {}
        for other, games in groups.items():
            if other != value:
                for match_id, amount in games.items():
                    self._merge(rest, match_id, amount)
        return groups.get(value, {}), rest

    def _sorted(self, found):
        """Surest first, then by size of gap times how often it comes up in a game.

        More kicks to the left means fewer to the right, so of two findings about one
        dimension that point opposite ways, only the first is shown.
        """
        def weight(finding):
            return abs(finding.gap) * finding.first[1] / finding.first[2]
        found.sort(key=lambda f: (LABELS.index(f.label), -weight(f)))
        seen, kept = defaultdict(list), []
        for finding in found:
            told = seen[finding.dimension, finding.team]
            if not told or (len(told) == 1 and (told[0].gap > 0) == (finding.gap > 0)):
                told.append(finding)
                kept.append(finding)
        return kept[:SHOWN]

    @property
    def counts_every_set(self):
        """False when a filter is on that sets cannot follow, such as a player."""
        only = PlayFilters(self.filters.type, self.filters.season, self.filters.first_round, self.filters.last_round,
                           at=self.filters.at, **{"vs" if self.against else "team": self.subject})
        return self.filters == only

    @property
    def by_chance(self):
        return self.compared * CHANCE

    def links(self, finding):
        """Filters for the two groups of plays, as changes to the current address."""
        focus = {"vs" if self.against else "team": finding.team} if finding.team else {}
        pick = {finding.dimension: finding.value} if finding.dimension else {}
        if finding.of_sets:
            pick["type"] = "run"  # the list shows plays, and nearly every set has a run
        if finding.kind == "change":
            cut = self.round_of(finding)
            return {**focus, **pick, "from": cut}, {**focus, **pick, "to": cut - 1}
        if finding.kind == "habit":
            return {**focus, **pick}, {"vs" if self.against else "team": None, **pick}
        return {**focus, **pick}, focus

    def round_of(self, change):
        """The round a change starts from."""
        return self.db.execute("SELECT round FROM matches WHERE match_id = ?", [change.since]).fetchone()[0]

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

