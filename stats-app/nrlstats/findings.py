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
  zero, a gap that luck would produce in fewer than 1 in 1,000 comparisons, and the
  same direction whichever single game is removed.
- A STRONG TREND was already a trend before the last LATER_GAMES games, and those
  later games show a big enough gap in the same direction.

A split for one team is only shown when it is that team's own: its gap must differ
from the other teams' gap in the same situation by enough to matter. It is a trend
only if luck would rarely produce that difference too. Everyone breaks the line
more often on a support run, so that alone says nothing about a team.

A change can start in any round that leaves CHANGE_GAMES games on each side. The start
with the strongest evidence is kept. Trying several
starts gives luck more chances, so the luck test shuffles the order of the games and
picks the best start each time: a trend must beat 999 in 1,000 of the shuffles. It is
strong only if it was already a trend LATER_GAMES games ago and those games show it too.
A run of 4 or 5 games can only be an early sign.

A habit or change is about a share of plays ("27% of kicks were bombs") or about how
often something happens for each chance to do it ("5 penalties per 100 play-the-balls
faced"). See CHANCES in actions.py. How far kicks go is compared as an average within each
kind of kick, so that a new mix of kicks does not look like longer or shorter kicking.

Each fact is told once. How sets start is compared by counting sets, not plays. What the
tacklers' side of a play already shows for the runners, or the other way round, is listed
in SKIP_HABITS. A dropped or forward pass is an error, so it is told under errors. Findings about mostly the same plays are shown as one, the surest.

Plays in one game are alike, so whole games are the unit everywhere: they are
what is resampled, removed, and used to judge luck.

The wording says "more often when", never "because". Clues are other things that
differ between the two groups. They are places to look, not causes.
"""

from collections import defaultdict
from dataclasses import dataclass, replace
from math import hypot, sqrt
from random import Random

from .actions import CHANCES, DIMENSIONS, dimensions_for
from .explorer import ABOUT_THE_ERROR, FROM, PlayFilters
from .insights import MIN_GAMES, RESAMPLES, needed_t

MIN_PLAYS, TREND_PLAYS, LATER_GAMES = 20, 40, 4
# A page makes hundreds of comparisons, so luck may pass only 1 in 1,000 of them.
CHANCE, Z_FOR_CHANCE = 0.001, 3.2905
MIN_POINTS = 0.10  # smallest gap that matters between two rates
MIN_SECONDS = 0.3  # and between two play-the-ball speeds
MIN_METRES = 5  # and between two average distances
# 10 points would hide everything about uncommon things, such as errors. There the gap
# must be PART_OF_RATE of the higher rate, and never under FEWEST_POINTS. The two rules
# meet at 30%, so no rate falls between them.
PART_OF_RATE, FEWEST_POINTS = 1 / 3, 0.02
# A team has hundreds of runs and passes in a game, so half an error per 100 is a lot.
FEWEST_PER_CHANCE = 0.005
# When both rates are under RARE, a trend also needs RARE_EVENTS, or one or two could make it.
RARE, RARE_EVENTS = 0.10, 10
# If both groups went alike, each should hold at least this many of the rarer result.
# With fewer, "none out of 60" can look certain when it is only luck.
MIN_EXPECTED = 5
CHANGE_GAMES = 6  # games needed on each side of a change
SHORT_RUNS = (4, 5)  # newer changes than that can only be early signs
SAME_FACT = 0.6  # two findings are one fact when their plays overlap this much (phi coefficient)
SHUFFLES = 5000
LABELS = ["Strong trend", "Trend", "Early sign"]
SHOWN = 6

# Left out because the answer is built in, or because another finding already says it.
# For example a clearing kick is never "won", and a tackle in-goal is a try.
SKIP_SPLITS = {
    "kick": {"kind", "length", "area"}, "penalty": {"kind"}, "restart": {"length", "area"}, "tackle": {"area", "ended"},
    "run": {"ended", "outcome"}, "error": {"ended"} | ABOUT_THE_ERROR,
}
SKIP_HABITS = {
    "kick": {"ended", "ruck", "length"}, "pass": {"ruck"}, "run": {"ended", "ruck"}, "ruck": {"ended", "ruck"},
    # These happen wherever the ball is, so their place follows from the runs and passes.
    "error": {"ended", "ruck", "contact", "side", "area", "tackle"},
    "penalty": {"ended", "ruck", "side", "area", "tackle"},
    "goal": {"ended", "ruck", "side", "area", "tackle", "length"},
    # The same plays as the other team's runs.
    "tackle": {"ended", "ruck", "side", "area", "tackle", "defenders", "outcome"},
    "restart": {"ended", "length"},
}
HOW_FAR = {"kick", "restart"}  # compared by average distance
# With no other filter on, the errors page already covers these. (Going wrong is one of the outcomes.)
IN_ERRORS = {"pass": {"Caught", "Dropped", "Forward"}, "run": {"Error"}}
IN_ERRORS_SPLITS = {"pass": {"side", "area", "tackle", "start", "period", "score", "ruck", "work", "spell"}}

NEXT_STEPS = {  # (type, kind of finding, dimension): only shown when it happens more
    ("kick", "habit", "kind"): "Practise defusing this kick in the week before you play them.",
    ("kick", "habit", "side"): "Have your back three ready on that side for the last tackle.",
    ("kick", "habit", "metres"): "Set your back three deeper for this kick.",
    ("pass", "habit", "side"): "Number up early on that side, and rehearse it against their shape.",
    ("run", "habit", "side"): "Number up early on that side, and rehearse it against their shape.",
    ("run", "habit", "kind"): "Set your defensive line for this kind of run first.",
    ("penalty", "habit", None): "Play fast and direct early, and see if they give the same penalties away.",
    ("penalty", "habit", "kind"): "Play fast and direct early, and see if they give the same penalty away.",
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
    per: str | None = None  # counts how often, for each of these
    metres: bool = False  # an average distance

    @property
    def rates(self):
        return self.first[0] / self.first[1], self.second[0] / self.second[1]

    @property
    def gap(self):
        return self.rates[0] - self.rates[1]


def _rate(games):
    plays = sum(n for _, n in games)
    return sum(total for total, _ in games) / plays if plays else None


def smallest_gap(highest, measure="share"):
    """The smallest gap that matters when the highest rate involved is `highest`."""
    if measure in ("seconds", "metres"):
        return MIN_SECONDS if measure == "seconds" else MIN_METRES
    return min(MIN_POINTS, max(FEWEST_PER_CHANCE if measure == "often" else FEWEST_POINTS, PART_OF_RATE * highest))


def _size(games):
    return sum(total for total, _ in games.values()), sum(n for _, n in games.values()), len(games)


def big_enough(first, second, measure="share"):
    return abs(first - second) >= smallest_gap(max(first, second), measure)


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
    return abs(gap) / error >= needed_t(freedom, Z_FOR_CHANCE)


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


def judge(first, second, measure="share", order=None, trends_only=False):
    """(label, likely range) for two groups of {match: (total, plays)}, or None.

    `order` lists match ids oldest first. Without it nothing can be a strong trend.
    """
    if not enough(first, second) or not big_enough(_rate(first.values()), _rate(second.values()), measure):
        return None
    solid = _is_solid(first, second, measure)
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
            if (big_enough(*old_rates, measure) and big_enough(*new_rates, measure)
                    and (old_rates[0] > old_rates[1]) == (new_rates[0] > new_rates[1])
                    and _is_solid(*old, measure) and not _includes_zero(likely_range(*old))):
                return "Strong trend", likely
    return "Trend", likely


def _includes_zero(likely):
    return likely[0] <= 0 <= likely[1]


def _is_solid(first, second, measure, luck=beats_luck):
    """Every test for a trend except the 90% range, which takes much longer to work out."""
    if measure not in ("seconds", "metres"):
        groups = first.values(), second.values()
        events = sum(total for group in groups for total, _ in group)
        plays = [sum(n for _, n in group) for group in groups]
        if max(map(_rate, groups)) < RARE and events < RARE_EVENTS:
            return False
        if min(plays) * min(events, sum(plays) - events) / sum(plays) < MIN_EXPECTED:
            return False
    return (enough(first, second, TREND_PLAYS) and _holds_without_any_one_game(first, second)
            and luck(first, second))


def compare_with_others(label, first, second, others, measure="share"):
    """The label once the other teams' gap is allowed for, or None if theirs is much the same."""
    if not enough(*others):
        return label
    rates = [_rate(group.values()) for group in (first, second, *others)]
    extra = abs((rates[0] - rates[1]) - (rates[2] - rates[3]))
    if extra < smallest_gap(max(rates), measure):
        return None
    return label if beats_luck(first, second, others) else "Early sign"


def best_start(games, cuts=None):
    """(strength of evidence, where the recent games begin) for the start that divides
    the games most clearly, or None. `games` is a list of (total, plays), oldest first.
    `cuts` limits which starts are tried.

    Running sums make each start cheap to try, because the luck test does it thousands of times.
    """
    sums, running = [(0, 0, 0, 0, 0)], (0, 0, 0, 0, 0)
    for total, n in games:
        a, b, c, d, e = running
        running = a + total, b + n, c + total * total, d + total * n, e + n * n
        sums.append(running)
    best = None
    for cut in cuts or range(CHANGE_GAMES, len(games) - CHANGE_GAMES + 1):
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


def judge_change(games, measure="share"):
    """(label, likely range, recent games, earlier games) or None. `games` is
    {match: (total, plays)} for one team, oldest first."""
    played = list(games)

    def start_from(found):
        """The two groups, if the gap between them is big enough to matter."""
        if found:
            groups = [{match_id: games[match_id] for match_id in part} for part in (played[found[1]:], played[:found[1]])]
            if big_enough(*(_rate(group.values()) for group in groups), measure):
                return groups
    found = best_start(list(games.values()))
    groups = start_from(found)
    if not groups:
        short = [len(games) - run for run in SHORT_RUNS if len(games) - run >= MIN_GAMES]
        groups = start_from(best_start(list(games.values()), short)) if short else None
        return groups and ("Early sign", likely_range(*groups), *groups)
    recent, earlier = groups
    likely = likely_range(recent, earlier)
    if _includes_zero(likely) or not _is_solid(
            recent, earlier, measure, lambda *_: _beats_shuffles(games.values(), found[0])):
        return "Early sign", likely, recent, earlier
    label = "Trend"
    before = judge_change({match_id: games[match_id] for match_id in played[:-LATER_GAMES]}, measure)
    if before and before[0] != "Early sign":
        later = {match_id: games[match_id] for match_id in played[-LATER_GAMES:]}
        old, new, now = (_rate(group.values()) for group in (before[3], before[2], later))
        if enough(later, before[3]) and big_enough(now, old, measure) and (now > old) == (new > old):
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
        self.dimensions = [key for key in dimensions_for(filters.action) if key not in skip]
        self._cache, self._rows, self._often, self._kicks = {}, {}, None, None
        self.chance = CHANCES.get(filters.type) if self.follows_whole_games else None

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

    def _add(self, found, kind, dimension, value, team, first, second, is_share, others=None, per=None,
             metres=False):
        first = {k: v for k, v in first.items() if v[1]}
        second = {k: v for k, v in second.items() if v[1]}
        if not enough(first, second):
            return
        self.compared += 1
        measure = self._measure(is_share, per, metres)
        verdict = judge(first, second, measure, self.order, self.trends_only)
        if verdict:
            label, likely = verdict
            usual = None
            if others:
                others = [{k: v for k, v in group.items() if v[1]} for group in others]
                label = compare_with_others(label, first, second, others, measure)
                if label is None:
                    return
                if enough(*others):
                    usual = _rate(others[0].values()), _rate(others[1].values())
            found.append(Finding(kind, dimension, value, team, self.against, _size(first), _size(second),
                                 likely, label, is_share, usual, per=per, metres=metres))

    def _add_change(self, found, dimension, value, team, games, is_share, per=None, metres=False):
        games = {match_id: games[match_id] for match_id in self.order if games.get(match_id, (0, 0))[1]}
        if len(games) < MIN_GAMES + min(SHORT_RUNS):
            return
        self.compared += 1
        verdict = judge_change(games, self._measure(is_share, per, metres))
        if verdict:
            label, likely, recent, earlier = verdict
            found.append(Finding("change", dimension, value, team, self.against, _size(recent), _size(earlier),
                                 likely, label, is_share, since=next(iter(recent)), per=per, metres=metres))

    def _measure(self, is_share, per, metres=False):
        if metres:
            return "metres"
        if per or (self.touches and not is_share):
            return "often"
        return "seconds" if self.seconds and not is_share else "share"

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
        if self._has_overall:
            self._add(found, "habit", None, None, team, *self._overall(ours, theirs), False)
        for value, groups in self._how_often(ours, theirs):
            self._add(found, "habit", value and "kind", value, team, *groups, False, per=self.chance.label)
        for dimension in self._tendencies():
            for value, groups in self._shares(self._tables(dimension, False), ours, theirs).items():
                if not self._is_told_elsewhere(dimension, value):
                    self._add(found, "habit", dimension, value, team, *groups, True)
        for value, groups in self._distances(ours, theirs).items():
            self._add(found, "habit", "kind", value, team, *groups, False, metres=True)
        self.trends_only = False
        return self._sorted(found)

    def changes(self, team):
        """The team's recent games against its earlier ones."""
        found = []

        def ours(who, match_id):
            return self._is_subject(who, match_id, team)
        if self._has_overall:
            self._add_change(found, None, None, team, self._overall(ours, self._nobody)[0], False)
        for value, (games, _) in self._how_often(ours, self._nobody):
            self._add_change(found, value and "kind", value, team, games, False, per=self.chance.label)
        for dimension in self._tendencies():
            for value, (games, _) in self._shares(self._tables(dimension, False), ours, self._nobody).items():
                if not self._is_told_elsewhere(dimension, value):
                    self._add_change(found, dimension, value, team, games, True)
        for value, (games, _) in self._distances(ours, self._nobody).items():
            self._add_change(found, "kind", value, team, games, False, metres=True)
        return self._sorted(found)

    @property
    def _has_overall(self):
        # What is marked for a penalty is only a group of kinds, and each kind is compared.
        return (self.filters.marked is None and self.filters.type != "penalty"
                and not (self.filters.type == "pass" and self.follows_whole_games))

    def _is_told_elsewhere(self, dimension, value):
        if self.follows_whole_games:
            if dimension == "outcome" and value in IN_ERRORS.get(self.filters.type, ()):
                return True
            if (self.filters.type, dimension, value) == ("pass", "ended", "Error"):
                return True
        kinds = self.chance.kinds if self.chance else ()
        return dimension == "kind" and (kinds is None or value in kinds)

    def _distances(self, in_first, in_second):
        """For each kind of kick, two groups of {match: (total metres, kicks)}."""
        groups = {}
        if self.filters.type not in HOW_FAR or "kind" not in self.dimensions:
            return groups
        if self._kicks is None:
            where, values = self.wide.where()
            self._kicks = self.db.execute(
                f"SELECT a.team_id, p.match_id, a.kind, a.x, a.y, a.end_x, a.end_y {FROM} WHERE {where}"
                " AND a.x IS NOT NULL AND a.y IS NOT NULL AND a.end_x IS NOT NULL AND a.end_y IS NOT NULL",
                values).fetchall()
        for team, match_id, kind, x, y, end_x, end_y in self._kicks:
            place = 0 if in_first(team, match_id) else 1 if in_second(team, match_id) else None
            if place is not None:
                self._merge(groups.setdefault(kind, ({}, {}))[place], match_id, (hypot(end_x - x, end_y - y), 1))
        return groups

    def _how_often(self, in_first, in_second):
        """(kind or None for all kinds, two groups of {match: (times, chances)})."""
        if not self.chance:
            return
        if self._often is None:
            self._often = self._count_chances()
        times, chances = self._often
        values = [None] if self.chance.overall else []
        kinds = self.filters.action.kinds if self.chance.kinds is None else self.chance.kinds
        for value in [*values, *kinds]:
            groups = {}, {}
            for (team, match_id), n in chances.items():
                place = 0 if in_first(team, match_id) else 1 if in_second(team, match_id) else None
                if place is not None:
                    done = times[team, match_id]
                    self._merge(groups[place], match_id, (sum(done.values()) if value is None else done.get(value, 0), n))
            yield value, groups

    def _count_chances(self):
        times, chances = defaultdict(dict), {}
        for team, match_id, kind, n in self.db.execute(
                "SELECT a.team_id, p.match_id, a.kind, COUNT(*) FROM play_actions a JOIN plays p USING (play_id)"
                " WHERE a.type = ? GROUP BY 1, 2, 3", [self.filters.type]):
            times[team, match_id][kind] = n
        for team, match_id, n in self.db.execute(
                f"SELECT team_id, match_id, COUNT(*) FROM ({self.chance.sql}) AS chances GROUP BY 1, 2"):
            if match_id in self.sides:
                home, away = self.sides[match_id]
                chances[(away if team == home else home) if self.chance.faced else team, match_id] = n
        return times, chances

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
        if self.follows_whole_games:
            skip |= IN_ERRORS_SPLITS.get(self.filters.type, set())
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
        dimension that point opposite ways, only the first is shown. The same goes for
        two findings about mostly the same plays.
        """
        def weight(finding):
            return abs(finding.gap) * finding.first[1] / finding.first[2]
        found.sort(key=lambda f: (LABELS.index(f.label), -weight(f)))
        seen, kept = defaultdict(list), []
        for finding in found:
            told = seen[finding.dimension, finding.team] if not finding.metres else []
            if told and (len(told) > 1 or (told[0].gap > 0) != (finding.gap > 0)):
                continue
            if self._already_told(finding, kept):
                continue
            told.append(finding)
            kept.append(finding)
            if len(kept) == SHOWN:
                break
        return kept

    def _already_told(self, finding, kept):
        """Whether a finding above this one is about mostly the same plays, or all the others."""
        if finding.metres:
            return False  # how far one kind of kick goes says nothing else on the page
        kept = [other for other in kept if not other.metres]
        if self._counts_how_often(finding):
            # All of something together, and one kind of it.
            return any(self._counts_how_often(other) and other.team == finding.team and (other.gap > 0) == (finding.gap > 0)
                       and None in (other.dimension, finding.dimension) for other in kept)
        touches = self.touches and finding.kind == "split"
        others = [(other, self._which_plays(other, touches)) for other in kept if other.team == finding.team]
        others = [(other, which) for other, which in others if which]
        mine = self._which_plays(finding, touches)
        if not mine or not others:
            return False
        rows = self._gather(touches)
        where, values = "1 = 1", []
        if finding.team:
            where, values = ("team_id = ?", [finding.team])
            if self.against:
                matches = [match_id for match_id, sides in self.sides.items() if finding.team in sides]
                where = f"team_id <> ? AND match_id IN ({', '.join('?' * len(matches))})"
                values += matches
        columns = [mine[0], *(which[0] for _, which in others)]
        picked = [value for _, which in [(None, mine), *others] for value in which[1]]
        inner = ", ".join(f"CASE WHEN {column} THEN 1 ELSE 0 END AS c{number}" for number, column in enumerate(columns))
        sums = ", ".join(f"SUM(c{number}), SUM(c0 * c{number})" for number in range(1, len(columns)))
        n, a, *pairs = self.db.execute(
            f"SELECT COUNT(*), SUM(c0), {sums} FROM (SELECT {inner} FROM {rows} WHERE {where}) AS plays",
            [*picked, *values]).fetchone()
        for (other, _), b, both in zip(others, pairs[::2], pairs[1::2]):
            spread = a * (n - a) * b * (n - b)
            if spread and abs(n * both - a * b) / sqrt(spread) >= SAME_FACT:
                return True
            # One group inside another, such as a kind of play and the outcome it always has.
            if both >= 0.95 * min(a, b) and max(a, b) < n / 2 and (finding.gap > 0) == (other.gap > 0):
                return True
        return False

    def _counts_how_often(self, finding):
        return finding.kind != "split" and self._measure(finding.is_share, finding.per, finding.metres) == "often"

    def _which_plays(self, finding, touches):
        """SQL and values that pick the plays a finding is about, or None if it is about all of them."""
        if finding.dimension in self.dimensions:
            return f"by_{finding.dimension} = ?", [finding.value]
        if finding.dimension is None and not (finding.per or self.seconds or self.touches):
            return "total = 1", []
        return None

    @property
    def follows_whole_games(self):
        """False when a filter is on that sets and chances cannot follow, such as a player."""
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
        dimension = "" if finding.kind == "split" else "metres" if finding.metres else finding.dimension
        return NEXT_STEPS.get((self.filters.type, finding.kind, dimension))

