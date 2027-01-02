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
  Luck passes 1 in 1,000 often enough on a page that makes hundreds of comparisons. So a
  plain trend must also be rarer than LUCKY_PER_TEAM allows for the number made.
- A STRONG TREND passes 1 in 1,000, was already a trend before the last LATER_GAMES games, and those
  later games show a big enough gap in the same direction.

A split for one team is only shown when it is that team's own: its gap must differ
from the other teams' gap in the same situation by enough to matter. It is a trend
only if luck would rarely produce that difference too. Everyone breaks the line
more often on a support run, so that alone says nothing about a team.

A change can start in any round that leaves CHANGE_GAMES games on each side. The start
that leaves the least spread inside the two groups is kept, and the likely range of starts
is shown with it. Trying several
starts gives luck more chances, so the luck test shuffles the order of the games and
picks the best start each time: a trend must beat 999 in 1,000 of the shuffles. It is
strong only if it was already a trend LATER_GAMES games ago and those games show it too.
A run of 4 or 5 games can only be an early sign.

A habit or change is about a share of plays ("27% of kicks were bombs") or about how
often something happens for each chance to do it ("5 penalties per 100 play-the-balls
faced"). See CHANCES in actions.py. Or it is about an average, such as metres after contact
(AVERAGES), or about how plays went. With a team chosen, each is also compared in one
situation at a time, such as one kind of play, area, position or time. A split also asks
whether a team chooses differently in a situation (CHOICES), such as when it trails. How far kicks go is only compared
within each kind, so that a new mix of kicks does not look like longer kicking.

A player is compared with the other teams' players in the same position, and must go further
than nearly all of them (AS_FAR), and with their own
earlier games.

Early signs are ranked by how close they are to being a trend.

What is not about single plays, such as sets, tempo and the bench, is in games.py.

Each fact is told once. What the
tacklers' side of a play already shows for the runners, or the other way round, is listed
in SKIP_HABITS. A dropped or forward pass is an error, so it is told under errors. Findings about mostly the same plays are shown as one, the surest.
One change can show up in many places, such as in who passes and in who runs. Changes in the
same players' work that may have begun together are one card, with the others under the surest.

Plays in one game are alike, so whole games are the unit everywhere: they are
what is resampled, removed, and used to judge luck.

The wording says "more often when", never "because". Clues are other things that
differ between the two groups. They are places to look, not causes.
"""

from collections import Counter, defaultdict
from dataclasses import dataclass, field, replace
from functools import lru_cache
from math import sqrt
from operator import itemgetter
from random import Random

from .actions import (
    AVERAGES, CHANCES, DIMENSIONS, JUST_CONCEDED, JUST_SCORED, OTHER_TIMES, dimensions_for, place_sql)
from .evidence import (
    CHANCE, CHANGE_GAMES, FEWEST_POINTS, LATER_GAMES, MIN_POINTS, PART_OF_RATE, SHORT_RUNS, best_start,
    chance_of, likely_starts, needed_t, shuffled_bar)
from .explorer import ABOUT_THE_ERROR, FROM, PlayFilters
from .insights import MIN_GAMES, RESAMPLES

MIN_PLAYS, TREND_PLAYS = 20, 40
MIN_SECONDS = 0.3  # smallest gap that matters between two play-the-ball speeds
# A gap of MIN_POINTS between two rates always matters. But 10 points would hide everything about uncommon things, such as errors. There the gap
# must be PART_OF_RATE of the higher rate, and never under FEWEST_POINTS. The two rules
# meet at 30%, so no rate falls between them.
# A team has hundreds of runs and passes in a game, so half an error per 100 is a lot.
FEWEST_PER_CHANCE = 0.005
# When both rates are under RARE, a trend also needs RARE_EVENTS, or one or two could make it.
RARE, RARE_EVENTS = 0.10, 10
# If both groups went alike, each should hold at least this many of the rarer result.
# With fewer, "none out of 60" can look certain when it is only luck.
MIN_EXPECTED = 5
SAME_FACT = 0.6  # two findings are one fact when their plays overlap this much (phi coefficient)
LABELS = ["Strong trend", "Trend", "Early sign"]
SHOWN = 6

# What these say about how a play went is built in: it is the result, or part of it.
RESULTS = {"outcome", "ended"}
SKIP_SPLITS = {"penalty": {"kind"}, "error": ABOUT_THE_ERROR}
# So is this for some values. A clearing kick is never "won", and a tackle in-goal is a try.
BUILT_IN = {
    ("kick", "kind"): {"Clearing", "40/20 attempt"}, ("kick", "area"): {"In-goal"}, ("restart", "area"): {"In-goal"},
    ("run", "area"): {"In-goal"}, ("tackle", "area"): {"In-goal"}, ("error", "area"): {"In-goal"},
    ("restart", "kind"): {"Touch finder"}, ("kick", "receiver"): set(DIMENSIONS["receiver"].values),
}
# Only there to be compared with. "Not just after a try" is no finding of its own.
REST_ONLY = {("recent", OTHER_TIMES)}
SKIP_HABITS = {
    "kick": {"ended", "ruck", "length"}, "pass": {"ruck"}, "run": {"ended", "ruck"}, "ruck": {"ended", "ruck"},
    # These happen wherever the ball is, so their place follows from the runs and passes.
    "error": {"ended", "ruck", "contact", "side", "area", "tackle"},
    "penalty": {"ended", "ruck", "side", "tackle"},
    "goal": {"ended", "ruck", "side", "area", "tackle", "length", "position"},
    # The same plays as the other team's runs.
    "tackle": {"ended", "ruck", "side", "area", "tackle", "defenders", "outcome"},
    "restart": {"ended", "length", "position"},
}
# Each kind of play is compared on these, and each average within them.
PLACES = ("side", "area", "tackle", "position", "receiver", "origin")
AVERAGE_WITHIN = ("kind", "area", "position", "tackle", "period", "score", "recent")
# What a team chooses, by type of play, compared between situations.
CHOICES = {
    "kick": ("kind", "side", "receiver", "position", "tackle", "length", "contested"), "restart": ("kind", "side", "length"),
    "pass": ("kind", "side", "receiver"), "run": ("kind", "side", "position"),
}
CHOOSING_WHEN = ("score", "recent", "start", "period", "area", "origin", "tackle", "ruck", "venue", "weather", "rest")
CHANCE_WHEN = ("score", "recent", "start", "period", "area", "tackle", "venue", "weather")
# The other team's view of the same moment.
OTHER_SIDE = {"Leading": "Trailing", "Trailing": "Leading", "Home": "Away", "Away": "Home",
              JUST_SCORED: JUST_CONCEDED, JUST_CONCEDED: JUST_SCORED}
# Players are compared on these, besides how their plays went and the averages. Props, second
# rowers and wide players keep to one side by their jersey, so that says little about them.
PLAYERS_ON = {"kick": ("side", "kind"), "run": ("side",), "pass": ("side", "length")}
FREE_TO_ROAM = {"Fullback", "Five-eighth", "Halfback", "Hooker", "Lock"}
# A plain trend must also be rarer than this many comparisons would throw up by luck. The
# goal is about LUCKY_PER_TEAM in all, over every page about one team: each type of play
# by and against it, and whole games by and against it.
LUCKY_PER_TEAM, PAGES_PER_TEAM = 1, 20
# A gap must also be big and hold without any one game, so luck passes less often than its
# test allows: about this often, measured on seasons shuffled so that no team has habits.
PASSES = 1 / 4
# A player only stands out when fewer than this share of the others in the position go as far.
# In a position with two roles, half of the players differ from the average.
AS_FAR, FEWEST_OTHERS = 0.1, 5
AS_SURE = 3  # a finding is about as sure as another when luck gives it at most this many times as often
ROLES = {"position", "receiver"}  # who does the work
CLOSEST_SHOWN = 3  # early signs shown before the rest are folded away
# With no other filter on, the errors page already covers these. (Going wrong is one of the outcomes.)
IN_ERRORS = {"pass": {"Caught", "Dropped", "Forward"}, "run": {"Error"}}
IN_ERRORS_SPLITS = {"pass": {"side", "area", "tackle", "start", "period", "score", "recent", "ruck", "work", "spell",
                             "position", "venue", "weather", "rest"}}

CLUES = [
    ("a.recent_work", "tackles and runs by the player in the 10 minutes before", 1, "work"),
    ("a.spell_seconds / 60.0", "minutes since the player came on", 0, "spell"),
    ("p.ruck_before", "seconds for the play-the-ball before", 2, "ruck"),
    ("a.defenders", "defenders close", 1, "defenders"),
]


@dataclass(frozen=True)
class Finding:
    """A question about two groups of plays and, once it has been judged, the answer."""
    kind: str = ""  # habit, split or change
    dimension: str | None = None  # None means the overall result, not a choice
    value: str | None = None
    team: str | None = None  # whose plays these are
    against: bool = False  # True when `team` is the side these were done to
    first: tuple = ()  # (total, plays, games) for the group of interest
    second: tuple = ()  # the same for the group it is compared with
    likely: tuple = ()  # 90% range of the gap
    label: str = ""
    is_share: bool = False  # a share of plays, rather than how those plays went
    others: tuple | None = None  # for a split, the other teams' two rates
    since: str | None = None  # for a change, the first game of the recent ones
    of_sets: bool = False  # counts sets, not plays
    per: str | None = None  # counts how often, for each of these
    average: object = None  # the Average that is compared
    within: tuple | None = None  # (dimension, value): only plays in this situation
    player: str | None = None  # one player, against others in `within`'s position
    chance: float = 1  # how often luck alone would give evidence this strong
    groups: tuple = field(default=(), compare=False, repr=False)  # the two groups, game by game
    starts: tuple | None = None  # the first and last match a change may have begun in
    closeness: float = 1  # how near an early sign is to being a trend; 1 is there
    also: tuple = field(default=(), compare=False)  # other findings that tell more of the same story

    @property
    def rates(self):
        return self.first[0] / self.first[1], self.second[0] / self.second[1]

    @property
    def gap(self):
        return self.rates[0] - self.rates[1]

    @property
    def situations(self):
        return [pair for pair in ((self.dimension, self.value), self.within) if pair]


def unpacked(cards):
    """Every finding on these cards, the first of each card before the ones under it."""
    return [finding for card in cards for finding in (card, *card.also)]


def _rate(games):
    plays = sum(n for _, n in games)
    return sum(total for total, _ in games) / plays if plays else None


def smallest_gap(highest, measure="share"):
    """The smallest gap that matters when the highest rate involved is `highest`.
    `measure` is "share", "often", "seconds", or a number for an average."""
    if measure == "seconds":
        return MIN_SECONDS
    if not isinstance(measure, str):
        return measure  # the least gap that matters for this average
    return min(MIN_POINTS, max(FEWEST_PER_CHANCE if measure == "often" else FEWEST_POINTS, PART_OF_RATE * highest))


def _size(games):
    return sum(total for total, _ in games.values()), sum(n for _, n in games.values()), len(games)


def big_enough(first, second, measure="share"):
    return abs(first - second) >= smallest_gap(max(first, second), measure)


def beats_luck(first, second, others=None, counts=False):
    return evidence_for(first, second, others, counts) >= 1


def evidence_for(first, second, others=None, counts=False):
    """1 or more when the gap is too big for luck."""
    t, freedom = _t_value(first, second, others, counts)
    return t / needed_t(freedom)


def _t_value(first, second, others=None, counts=False):
    """(t value, degrees of freedom) of the gap, with the spread between games as the yardstick.

    With `others`, a pair of groups like the first two, it asks this about how far
    the gap is from theirs.

    When the totals are `counts` of plays, the gap must also be too big for the luck of
    counting alone. Otherwise "none out of 100" would look certain, as every game is alike.
    """
    groups = [(first, 1), (second, -1)] + ([(others[0], -1), (others[1], 1)] if others else [])
    parts = defaultdict(float)
    for group, sign in groups:
        rate, plays = _rate(group.values()), sum(n for _, n in group.values())
        for match_id, (total, n) in group.items():
            parts[match_id] += sign * (total - rate * n) / plays
    games = len(parts)
    error = sqrt(sum(part * part for part in parts.values()) * games / (games - 1))
    gap = abs(sum(sign * _rate(group.values()) for group, sign in groups))
    freedom = min(len(first), len(second)) - 1 if first.keys() & second.keys() else games - 2
    tests = [(gap / error if error else float("inf"), freedom)]
    if counts:
        spread = 0
        for pair in ((first, second), others or ()):
            sizes = [_size(group) for group in pair]
            if sizes:
                rate = min(1, sum(size[0] for size in sizes) / sum(size[1] for size in sizes))
                spread += rate * (1 - rate) * sum(1 / size[1] for size in sizes)
        # Every play counts here, not every game, so there is no lack of freedom.
        tests.append((gap / sqrt(spread) if spread else float("inf"), sum(_size(group)[1] for group, _ in groups)))
    return min(tests, key=lambda test: test[0] / needed_t(test[1]))


@lru_cache(maxsize=16)
def _draws(sizes):
    """RESAMPLES random draws, each one a function that picks from a list of that size, for
    every pool. The same sizes always give the same draws, so a page shows the same numbers
    each time and many comparisons can share them."""
    rng = Random(0)
    return [[itemgetter(*rng.choices(range(size), k=size)) for size in sizes] for _ in range(RESAMPLES)]


def likely_range(first, second):
    """The 90% range of the gap from resampling whole games. A game that is in
    both groups is drawn for both at once."""
    pools = [sorted(first.keys() | second.keys())] if first.keys() & second.keys() else [sorted(first), sorted(second)]
    blank, gaps = (0, 0), []
    # For each pool, the four columns to add up: total and plays, in the first group and the second.
    columns = [[[group.get(match_id, blank)[part] for match_id in pool] for group in (first, second) for part in (0, 1)]
               for pool in pools]
    for draw in _draws(tuple(map(len, pools))):
        a, b, c, d = (sum(sum(pick(column)) for pick, column in zip(draw, same)) for same in zip(*columns))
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
    """(label, likely range) for two groups of {match: (total, plays)}, or None. An early sign
    may come without the range, which takes long to work out and is only needed when shown.

    `order` lists match ids oldest first. Without it nothing can be a strong trend.
    """
    if not enough(first, second) or not big_enough(_rate(first.values()), _rate(second.values()), measure):
        return None
    if not _is_solid(first, second, measure):
        return None if trends_only else ("Early sign", None)
    likely = likely_range(first, second)
    if _includes_zero(likely):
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
    if measure in ("share", "often"):
        groups = first.values(), second.values()
        events = sum(total for group in groups for total, _ in group)
        plays = [sum(n for _, n in group) for group in groups]
        if max(map(_rate, groups)) < RARE and events < RARE_EVENTS:
            return False
        if min(plays) * min(events, sum(plays) - events) / sum(plays) < MIN_EXPECTED:
            return False
    return (enough(first, second, TREND_PLAYS) and _holds_without_any_one_game(first, second)
            and luck(first, second, counts=_is_count(measure)))


def _is_count(measure):
    return measure in ("share", "often")


def closeness(first, second, measure, others=None, tries=1):
    """How near an early sign is to being a trend, from 0 to 1: its weakest test.
    `tries` lowers the evidence for a gap that was picked as the best of many."""
    plays = [sum(n for _, n in group.values()) for group in (first, second)]
    tests = [evidence_for(first, second, counts=_is_count(measure)) / tries, min(plays) / TREND_PLAYS]
    if others and enough(*others):
        tests.append(evidence_for(first, second, others, _is_count(measure)))
    if measure in ("share", "often"):
        events = sum(total for group in (first, second) for total, _ in group.values())
        tests.append(min(plays) * min(events, sum(plays) - events) / sum(plays) / MIN_EXPECTED)
    return max(0, min(1, *tests))


def compare_with_others(label, first, second, others, measure="share"):
    """The label once the other teams' gap is allowed for, or None if theirs is much the same."""
    if not enough(*others):
        return label
    rates = [_rate(group.values()) for group in (first, second, *others)]
    # When nobody grubbers from their own half, that says nothing about a team that grubbers more elsewhere.
    if abs(rates[0] - rates[2]) < smallest_gap(max(rates[0], rates[2]), measure):
        return None
    extra = abs((rates[0] - rates[1]) - (rates[2] - rates[3]))
    if extra < smallest_gap(max(rates), measure):
        return None
    return label if beats_luck(first, second, others, _is_count(measure)) else "Early sign"


def judge_change(games, measure="share"):
    """(label, likely range, recent games, earlier games, chance) or None. `games` is
    {match: (total, plays)} for one team, oldest first. The chance is how often luck
    gives evidence this strong, and only a trend has one."""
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
        return groups and ("Early sign", None, *groups, 1)
    recent, earlier = groups
    bars = []

    def luck(*_, **__):
        bars.append(shuffled_bar(games.values(), found[0]))
        return bars[0] is not None
    likely = likely_range(recent, earlier) if _is_solid(recent, earlier, measure, luck) else None
    if likely is None or _includes_zero(likely):
        return "Early sign", likely, recent, earlier, 1
    # How far past the shuffles' bar it is, on the scale of a single comparison.
    freedom = len(games) - 2
    chance = chance_of(needed_t(freedom) * found[0] / bars[0], freedom)
    label = "Trend"
    before = judge_change({match_id: games[match_id] for match_id in played[:-LATER_GAMES]}, measure)
    if before and before[0] != "Early sign":
        later = {match_id: games[match_id] for match_id in played[-LATER_GAMES:]}
        old, new, now = (_rate(group.values()) for group in (before[3], before[2], later))
        if enough(later, before[3]) and big_enough(now, old, measure) and (now > old) == (new > old):
            label = "Strong trend"
    return label, likely, recent, earlier, chance


class Search:
    """Looks for findings in the plays behind one set of filters."""

    def __init__(self, db, filters):
        self.db, self.filters = db, filters
        self.seconds = filters.type == "ruck"
        self.touches = filters.type == "error"
        self.compared = 0
        rows = db.execute(
            "SELECT match_id, round, home_team_id, away_team_id FROM matches WHERE season = ? AND round BETWEEN ? AND ?"
            " ORDER BY round, date, match_id", [filters.season, filters.first_round, filters.last_round]).fetchall()
        self.order = [row["match_id"] for row in rows]
        self.rounds = {row["match_id"]: row["round"] for row in rows}
        self.sides = {row["match_id"]: (row["home_team_id"], row["away_team_id"]) for row in rows}
        # Habits compare teams, so the search runs without the team under study.
        self.subject = filters.team or filters.vs
        self.trends_only, self._waiting, self._teams = False, False, set()
        self.against = not filters.team and bool(filters.vs)
        self.wide = filters.without("team" if filters.team else "vs")
        skip = {key for key, _ in filters.chosen}
        if filters.strip is not None:
            skip |= {"side", "area"}
        self.dimensions = [key for key in dimensions_for(filters.action) if key not in skip and key != "pressure"]  # "defenders" already says it
        self._cache, self._rows, self._columns, self._often = {}, {}, {}, None
        self.averages = AVERAGES.get(filters.type, [])
        db.create_function("sqrt", 1, lambda value: None if value is None else sqrt(value), deterministic=True)  # not every build of SQLite has it
        self.chance = CHANCES.get(filters.type) if self.follows_whole_games else None

    def _tables(self, dimension, total, within=None, plays="plays", touches=False):
        """{within value: {(team, match): {value: (sum of `total`, sum of `plays`)}}} for the wide search."""
        key = dimension, total, within, touches
        if key not in self._cache:
            column, situation = (f"by_{name}" if name else "''" for name in (dimension, within))
            found = defaultdict(lambda: defaultdict(dict))
            for team, match_id, value, where, amount, n in self.db.execute(
                    f"SELECT team_id, match_id, {column}, {situation}, SUM({total}), SUM({plays})"
                    f" FROM {self._gather(touches)}"
                    f" WHERE {column} IS NOT NULL AND {situation} IS NOT NULL AND {total} IS NOT NULL GROUP BY 1, 2, 3, 4"):
                found[where][team, match_id][value] = (amount, n)
            self._cache[key] = found
        return self._cache[key]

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
            total, plays = "a.seconds", "1"
        else:
            total, plays = f"CASE WHEN {self.filters.action.marked} THEN 1 ELSE 0 END", "1"
        name = f"search_{'touches' if touches else 'plays'}"
        columns = "".join(f", {self.filters.dimension_sql(key)} AS by_{key}" for key in self.dimensions)
        columns += "".join(f", {average.sql} AS avg_{average.key}" for average in self.averages if not touches)
        self.db.execute(f"DROP TABLE IF EXISTS temp.{name}")
        self.db.execute(
            f"CREATE TEMPORARY TABLE {name} AS SELECT a.team_id, p.match_id, a.player_id AS by_player,"
            f" {total} AS total, {plays} AS plays{columns} {FROM} WHERE {where}", [*extra, *values])
        self._rows[touches] = name
        return name

    def _is_subject(self, team, match_id, subject):
        if self.against:
            return team != subject and subject in self.sides[match_id]
        return team == subject

    def _add(self, found, kind, team, question, first, second, others=None):
        if REST_ONLY.intersection(question.situations):
            return
        first = {k: v for k, v in first.items() if v[1]}
        second = {k: v for k, v in second.items() if v[1]}
        if not enough(first, second):
            return
        self.compared += 1
        measure = self._measure(question)
        usual, own = None, "Strong trend"
        if others:
            others = [{k: v for k, v in group.items() if v[1]} for group in others]
            if big_enough(_rate(first.values()), _rate(second.values()), measure):
                own = compare_with_others(own, first, second, others, measure)
                if own is None:
                    return
            if enough(*others):
                usual = _rate(others[0].values()), _rate(others[1].values())
        # Only a gap that is this team's own needs every test, which take a while.
        verdict = judge(first, second, measure, self.order, self.trends_only) if own != "Early sign" else (own, None)
        if verdict:
            label, likely = verdict
            near = closeness(first, second, measure, others) if label == "Early sign" else 1
            tests = [_t_value(first, second, pair, _is_count(measure))
                     for pair in (None, others) if pair is None or pair and enough(*pair)]
            chance = max(chance_of(*test) for test in tests)
            found.append(replace(question, kind=kind, team=team, against=self.against, first=_size(first),
                                 second=_size(second), likely=likely, label=label, others=usual, closeness=near, chance=chance,
                                 groups=(first, second)))

    def _add_change(self, found, team, question, games):
        games = {match_id: games[match_id] for match_id in self.order if games.get(match_id, (0, 0))[1]}
        if len(games) < MIN_GAMES + min(SHORT_RUNS) or REST_ONLY.intersection(question.situations):
            return
        self.compared += 1
        measure = self._measure(question)
        verdict = judge_change(games, measure)
        if verdict:
            label, likely, recent, earlier, chance = verdict
            near = 1
            if label == "Early sign":
                # The best of many starts looks strong by luck. In shuffled seasons this brings changes
                # level with habits. A short run cannot pass yet.
                near = closeness(recent, earlier, measure, tries=1.45) / (1 if len(recent) >= CHANGE_GAMES else 2)
            played = list(games)
            starts = tuple(played[start] for start in likely_starts(list(games.values()))) \
                if len(recent) >= CHANGE_GAMES else None
            found.append(replace(question, kind="change", team=team, against=self.against, first=_size(recent),
                                 second=_size(earlier), likely=likely, label=label, since=next(iter(recent)),
                                 closeness=near, chance=chance, starts=starts,
                                 groups=(recent, earlier)))

    def _measure(self, question):
        if question.average:
            return question.average.least
        if question.per or (self.touches and not question.is_share):
            return "often"
        return "seconds" if self.seconds and not question.is_share else "share"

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

    def _results(self, tables, in_first, in_second):
        """For each value, how those plays went in each group."""
        groups = {}
        for (team, match_id), row in tables.items():
            place = 0 if in_first(team, match_id) else 1 if in_second(team, match_id) else None
            if place is not None:
                for value, amount in row.items():
                    self._merge(groups.setdefault(value, ({}, {}))[place], match_id, amount)
        return groups

    def _questions(self, in_first, in_second, closely):
        """Everything to compare, as (unanswered finding, two groups of {match: (total, plays)}).
        `closely` adds each situation on its own, which would swamp a page about every team."""
        def outcomes(dimension):
            return self._results(self._tables(dimension, "total", touches=self.touches)[""], in_first, in_second).items()
        if self._has_overall:
            for _, groups in outcomes(None):
                yield Finding(), groups
        for value, groups in self._how_often(in_first, in_second):
            yield Finding(dimension=value and "kind", value=value, per=self.chance.label), groups
        for dimension in self._tendencies():
            for value, groups in self._shares(self._tables(dimension, "plays")[""], in_first, in_second).items():
                if not self._is_told_elsewhere(dimension, value):
                    yield Finding(dimension=dimension, value=value, is_share=True), groups
        for average in self.averages:
            column = f"avg_{average.key}"
            if average.overall:
                for _, groups in self._results(self._tables(None, column)[""], in_first, in_second).items():
                    yield Finding(average=average), groups
            for dimension in self._average_within(average) if closely else ("kind",):
                if dimension in self.dimensions:
                    for value, groups in self._results(self._tables(dimension, column)[""], in_first, in_second).items():
                        yield Finding(average=average, within=(dimension, value)), groups
        if not closely:
            return
        for dimension in PLACES if "kind" in self.dimensions else ():
            if dimension in self._tendencies():
                for kind, tables in self._tables(dimension, "plays", within="kind").items():
                    for value, groups in self._shares(tables, in_first, in_second).items():
                        yield Finding(dimension=dimension, value=value, is_share=True, within=("kind", kind)), groups
        if self._has_overall:
            for dimension in self._situations():
                for value, groups in outcomes(dimension):
                    if not self._is_built_in(dimension, value):
                        yield Finding(within=(dimension, value)), groups

    def _average_within(self, average):
        if not average.overall:
            return ["kind"] if "kind" in self.dimensions else []
        return [key for key in AVERAGE_WITHIN if key in self.dimensions and (average.of_player or key != "position")]

    def _situations(self):
        """Dimensions that can say when plays go better or worse."""
        skip = SKIP_SPLITS.get(self.filters.type, set()) | RESULTS
        if self.follows_whole_games:
            skip = skip | IN_ERRORS_SPLITS.get(self.filters.type, set())
        return [key for key in self.dimensions if key not in skip]

    def _is_built_in(self, dimension, value):
        return value in BUILT_IN.get((self.filters.type, dimension), ())

    def habits(self, team, trends_only=False):
        found, self.trends_only = [], trends_only
        self._teams.add(team)

        def ours(who, match_id):
            return self._is_subject(who, match_id, team)

        def theirs(who, match_id):
            return not ours(who, match_id)
        for question, groups in self._questions(ours, theirs, closely=not trends_only):
            self._add(found, "habit", team, question, *groups)
        self.trends_only = False
        return self._sorted(found)

    def changes(self, team):
        """The team's recent games against its earlier ones."""
        found = []

        def ours(who, match_id):
            return self._is_subject(who, match_id, team)
        for question, groups in self._questions(ours, self._nobody, closely=True):
            self._add_change(found, team, question, groups[0])
        return self._sorted(found)

    def players(self, team):
        """Each of the team's players against the other teams' players in the same position,
        and against their own earlier games."""
        found = []
        if self.against or self.filters.player or "position" not in self.dimensions:
            return found
        tests = [(Finding(average=average), f"avg_{average.key}", None, False) for average in self.averages
                 if average.overall and average.of_player]
        if self._has_overall:
            tests.append((Finding(), "total", None, self.touches))
        tests += [(Finding(is_share=True), "plays", dimension, False) for dimension in PLAYERS_ON.get(self.filters.type, ())
                  if dimension in self.dimensions]
        for question, total, dimension, touches in tests:
            rows = self._gather(touches)
            column = f"by_{dimension}" if dimension else "''"
            ours, theirs, peers = (defaultdict(lambda: defaultdict(dict)) for _ in range(3))
            for who, match_id, player, position, value, amount, n in self.db.execute(
                    f"SELECT team_id, match_id, by_player, by_position, {column},"
                    f" SUM({total}), SUM(plays) FROM {rows} WHERE by_position IS NOT NULL AND {total} IS NOT NULL"
                    f" AND {column} IS NOT NULL GROUP BY 1, 2, 3, 4, 5"):
                self._merge((ours[position, player] if who == team else theirs[position])[who, match_id], value, (amount, n))
                if who != team:
                    self._merge(peers[position][player], value, (amount, n))
            for (position, player), tables in ours.items():
                if player is None:
                    continue
                if dimension and position not in FREE_TO_ROAM:
                    continue
                self._add_player(found, team, replace(question, dimension=dimension, player=player), position,
                                 {**theirs[position], **tables}, peers[position].values())
            if not dimension:
                games = defaultdict(dict)
                for (_, player), tables in ours.items():
                    for (_, match_id), row in tables.items():
                        self._merge(games[player], match_id, row[""])
                for player in games.keys() - {None}:
                    self._add_change(found, team, replace(question, player=player), games[player])
        return self._sorted(found)

    def _add_player(self, found, team, question, position, tables, peers):
        """`peers` has {value: (total, plays)} for each of the other teams' players in the position."""
        if position == "Interchange":
            return  # the bench holds every position, so there is nobody to compare like with like
        groups = (self._shares if question.is_share else self._results)(
            tables, lambda who, _: who == team, lambda who, _: who != team)
        peers = [(row, plays) for row in peers if (plays := sum(n for _, n in row.values())) >= MIN_PLAYS]
        for value, pair in groups.items():
            mine, usual = (_rate(group.values()) for group in pair)
            others = [row.get(value, (0, 0))[1] / plays if question.is_share else row[value][0] / plays for row, plays in peers]
            if len(others) < FEWEST_OTHERS or None in (mine, usual):
                continue
            as_far = sum(other >= mine if mine > usual else other <= mine for other in others)
            if as_far >= AS_FAR * len(others):
                continue
            self._add(found, "habit", team, replace(
                question, value=value if question.dimension else None, within=("position", position)), *pair)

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

    def splits(self):
        """When it goes better or worse, for the chosen team or for everyone, and with a
        team chosen, when it chooses differently from the rest of the time."""
        found = []
        if self.filters.marked is not None:
            return found
        for dimension in self._situations():
            self._add_shifts(found, self._tables(dimension, "total", touches=self.touches)[""], lambda value, name=dimension:
                             None if self._is_built_in(name, value) else Finding(dimension=name, value=value))
        if not self.subject:
            return self._sorted(found)
        for average in self.averages:
            for dimension in self._average_within(average) if average.overall else ():
                self._add_shifts(found, self._tables(dimension, f"avg_{average.key}")[""],
                                 lambda value, name=dimension: Finding(average=average, within=(name, value)))
        for choice, situation in self._choices():
            for value, tables in self._shares_by(self._counts(choice, situation)).items():
                self._add_shifts(found, tables, lambda where: Finding(
                    dimension=choice, value=value, is_share=True, within=(situation, where)))
        for kind, situation, tables in self._rates_by_situation():
            self._add_shifts(found, tables, lambda where: Finding(
                dimension=kind and "kind", value=kind, per=self.chance.label, within=(situation, where)))
        return self._sorted(found)

    def _add_shifts(self, found, tables, question):
        """Compares each situation with the rest, and that gap with the other teams' gap.
        `tables` is {(team, match): {situation: (total, plays)}}."""
        ours, theirs = {}, {}
        for (team, match_id), row in tables.items():
            mine = not self.subject or self._is_subject(team, match_id, self.subject)
            for value, amount in row.items():
                self._merge((ours if mine else theirs).setdefault(value, {}), match_id, amount)
        # What is built in is no part of the rest either.
        ours, theirs = ({value: games for value, games in groups.items() if question(value)} for groups in (ours, theirs))
        for value in ours:
            self._add(found, "split", self.subject, question(value), *self._against_the_rest(ours, value),
                      self._against_the_rest(theirs, value) if self.subject else None)

    def _choices(self):
        """What a team chooses, with each situation that may change it."""
        for choice in CHOICES.get(self.filters.type, ()):
            if choice in self.dimensions:
                for situation in CHOOSING_WHEN:
                    if situation in self.dimensions and situation != choice:
                        yield choice, situation

    def _counts(self, choice, situation):
        """{((team, match), situation, choice): plays}. There are dozens of these pairs, and
        counting columns that are already in memory is several times faster than a query for each."""
        rows = self._gather(False)
        for name in ("team_id, match_id", f"by_{choice}", f"by_{situation}"):
            if name not in self._columns:
                found = self.db.execute(f"SELECT {name} FROM {rows} ORDER BY rowid")
                self._columns[name] = [tuple(row) if "," in name else row[0] for row in found]
        return Counter(zip(*(self._columns[name] for name in ("team_id, match_id", f"by_{situation}", f"by_{choice}"))))

    @staticmethod
    def _shares_by(counts):
        """{value: {(team, match): {situation: (plays with the value, plays)}}}."""
        everything = defaultdict(int)
        for (key, situation, value), n in counts.items():
            if situation is not None and value is not None:
                everything[key, situation] += n
        found = defaultdict(lambda: defaultdict(dict))
        for value in {value for _, _, value in counts} - {None}:
            for (key, situation), n in everything.items():
                found[value][key][situation] = (counts.get((key, situation, value), 0), n)
        return found

    def _rates_by_situation(self):
        """(kind, situation, tables like _add_shifts needs) for how often something happens."""
        if not (self.chance and self.chance.during):
            return
        situations = [name for name in CHANCE_WHEN if name in self.dimensions]
        columns = ", ".join(place_sql(DIMENSIONS[name].sql, False) for name in situations)
        # Reading each situation on its own would go through the whole season many times.
        done, faced = ([row for row in self.db.execute(
            f"SELECT a.team_id, p.match_id, a.kind, {columns} {FROM} WHERE {condition}") if row[1] in self.sides]
            for condition in (f"a.type = '{self.filters.type}'", self.chance.during))
        kinds = self.filters.action.kinds if self.chance.kinds is None else self.chance.kinds
        for column, situation in enumerate(situations, 3):
            times = Counter((row[0], row[1], row[column], row[2]) for row in done)
            chances = defaultdict(dict)
            for (team, match_id, value), n in Counter((row[0], row[1], row[column]) for row in faced).items():
                if value is None:
                    continue
                if self.chance.faced:
                    home, away = self.sides[match_id]
                    team, value = (away if team == home else home), OTHER_SIDE.get(value, value)
                chances[team, match_id][value] = n
            every = defaultdict(int)
            for (team, match_id, value, _), n in times.items():
                every[team, match_id, value] += n
            for kind in ([None] if self.chance.overall else []) + list(kinds):
                yield kind, situation, {(team, match_id): {value: (
                    every.get((team, match_id, value), 0) if kind is None else times.get((team, match_id, value, kind), 0), n)
                    for value, n in rows.items()} for (team, match_id), rows in chances.items()}

    def _against_the_rest(self, groups, value):
        rest = {}
        for other, games in groups.items():
            if other != value:
                for match_id, amount in games.items():
                    self._merge(rest, match_id, amount)
        return groups.get(value, {}), rest

    def _sorted(self, found):
        """Strong trends, then trends, by size of gap times how often it comes up in a game.
        Then early signs by how close they are to being a trend.

        More kicks to the left means fewer to the right, so of two findings about one
        dimension that point opposite ways, only the first is shown. The same goes for
        two findings about mostly the same plays.

        Findings that tell the same story in other plays go under the first one, in `also`.
        """
        if self._waiting:
            return found  # report() sorts once it knows how many comparisons were made
        found = [replace(finding, label="Early sign") if finding.label == "Trend" and finding.chance > self.bar else finding
                 for finding in found]

        def weight(finding):
            size = abs(finding.gap) / smallest_gap(max(finding.rates), self._measure(finding))
            return size * finding.first[1] / finding.first[2]
        found.sort(key=lambda f: (LABELS.index(f.label), -f.closeness, f.chance if f.label == "Early sign" else 0, -weight(f)))
        found = self._exact_first(found)
        seen, kept, cards = defaultdict(list), [], []
        for finding in found:
            card = next((card for card in cards if self._same_story(finding, card)), None)
            if finding.label == "Early sign" and len(cards) == SHOWN:
                break
            if not card and len(cards) == SHOWN or card and finding.label == "Early sign":
                continue  # an early sign adds nothing to a card that is surer
            told = seen[finding.dimension, finding.within, finding.player, finding.team] if finding.dimension else []
            if told and (len(told) > 1 or (told[0].gap > 0) != (finding.gap > 0)):
                continue
            if self._already_told(finding, kept) and not (
                    card and finding.label != "Early sign" and self._is_part_of(card[0], finding)):
                continue
            told.append(finding)
            kept.append(finding)
            finding = finding if finding.likely else replace(finding, likely=likely_range(*finding.groups))
            if card:
                card.append(finding)
            else:
                cards.append([finding])
        return [replace(first, also=tuple(rest)) for first, *rest in cards]

    def _exact_first(self, found):
        """Of one finding about all plays and the same one about some of them, puts first the
        one to lead with: the exact one when its gap is bigger and it is about as sure. A gap
        that is really everywhere is much surer over all the plays, and then that one leads."""
        found = list(found)
        for broad in [finding for finding in found if finding.label != "Early sign"]:
            parts = [other for other in found if other.label == broad.label and self._is_part_of(other, broad)]
            exact = [other for other in parts if abs(other.gap) > abs(broad.gap) and other.chance <= broad.chance * AS_SURE]
            if parts:
                lead = min(exact, key=lambda other: other.chance) if exact else broad
                place = min(map(found.index, [broad, *parts]))
                found.remove(lead)
                found.insert(place, lead)
        return found

    def _is_part_of(self, finding, broad):
        """Whether a finding is the broad one again, in only some of its plays."""
        if (finding.team, finding.gap > 0) != (broad.team, broad.gap > 0) or finding is broad:
            return False
        if self._about(finding) == self._about(broad):
            return broad.within is None and finding.within is not None
        # All penalties, say, and one kind of penalty.
        return bool(finding.per and broad.per and not broad.dimension and finding.within == broad.within
                    and finding.kind == broad.kind and finding.player == broad.player)

    def _same_story(self, finding, card):
        """Whether a finding shows what a card already shows, in other plays: a change in how
        the same players are used that began at the same time, or a habit of the same players."""
        first = card[0]
        if (finding.kind, finding.team) != (first.kind, first.team):
            return False
        if finding.kind == "change" and not self._may_start_with(finding, first):
            return False
        return any(self._is_like(finding, other) for other in card)

    def _is_like(self, finding, other):
        same_way = (finding.gap > 0) == (other.gap > 0)
        if self._about(finding) == self._about(other) and same_way and finding.kind != "split" and not finding.player:
            return True  # the same thing in another situation
        if not (self._is_role(finding) and self._is_role(other)):
            return False
        if finding.kind == "change":
            # When one position takes over from another, one share rises as the other falls.
            return bool(self._places(finding) & self._places(other)) or finding.dimension == other.dimension and not same_way
        return finding.kind == "habit" and same_way and bool(self._places(finding) & self._places(other))

    @staticmethod
    def _is_role(finding):
        """Whether a finding is about how much of the work players in a position do."""
        return bool(finding.is_share and finding.dimension in ROLES)

    @staticmethod
    def _places(finding):
        return {value for name, value in finding.situations if name in ROLES}

    def _may_start_with(self, finding, other):
        """Whether two changes may have begun in the same round."""
        if not (finding.starts and other.starts):
            return finding.since == other.since
        place = {match_id: number for number, match_id in enumerate(self.order)}
        (first, last), (start, end) = ([place[match_id] for match_id in each.starts] for each in (finding, other))
        return first <= end and start <= last

    @property
    def bar(self):
        """How rarely luck alone may give a trend, so that few pages show a lucky one."""
        each = self.compared / max(1, len(self._teams))
        return min(CHANCE, LUCKY_PER_TEAM / PAGES_PER_TEAM / each / PASSES) if each else CHANCE

    def _after_all(self, searches):
        """Runs every search first, because the bar depends on how many comparisons they make."""
        self._waiting = True
        found = [search() for search in searches]
        self._waiting = False
        return [self._sorted(each) for each in found]

    def together(self, team):
        """Habits, splits, changes and players, with each fact told once. "They
        miss more after 60 minutes than others do" and "than they usually do" are the same fact."""
        habits, splits, changes, players = self._after_all([
            lambda: self.habits(team), self.splits, lambda: self.changes(team), lambda: self.players(team)])
        return self._one_story(habits, splits, changes, players)

    def _one_story(self, habits, splits, changes, players):
        """The four lists, each without what another list already says."""
        habits, splits = self._told_once(habits, splits)
        habits, changes = self._newly_so(habits, changes)
        return habits, splits, changes, self._own_changes(players, changes)

    @staticmethod
    def _leave_out(found, told):
        """The cards without the findings for which `told` is true."""
        left = [[finding for finding in unpacked([card]) if not told(finding)] for card in found]
        return [replace(card[0], also=tuple(card[1:])) for card in left if card]

    def _newly_so(self, habits, changes):
        """Puts a habit under the change it comes from: the team only differs from the others
        since the change, not before it."""
        moved = defaultdict(list)
        for habit in unpacked(habits):
            for number, card in enumerate(changes):
                if card.label != "Early sign" and any(
                        self._about(replace(habit, kind="change")) == self._about(change) and habit.within == change.within
                        and (habit.gap > 0) == (change.gap > 0)
                        and not (big_enough(change.rates[1], habit.rates[1], self._measure(habit))
                                 and (change.rates[1] > habit.rates[1]) == (habit.gap > 0))
                        for change in unpacked([card])):
                    moved[number].append(habit)
                    break
        gone = [habit for each in moved.values() for habit in each]
        return (self._leave_out(habits, lambda habit: any(habit is other for other in gone)),
                [replace(card, also=(*card.also, *moved[number])) for number, card in enumerate(changes)])

    def _own_changes(self, players, changes):
        """Leaves out players who only changed the way the whole team did."""
        return self._leave_out(players, lambda finding: finding.kind == "change" and any(
            (other.average, other.dimension, other.within) == (finding.average, finding.dimension, finding.within)
            and other.label != "Early sign" and (other.gap > 0) == (finding.gap > 0) for other in unpacked(changes)))

    def _told_once(self, habits, splits):
        """Leaves out of each list what the other already says, keeping the surer one."""
        def told(finding, others, place):
            return any(place(other) == place(finding) and (other.gap > 0) == (finding.gap > 0)
                       and LABELS.index(other.label) <= LABELS.index(finding.label) for other in unpacked(others))

        def place(finding):
            if finding.kind == "split" and not finding.within:
                return None, None, None, (finding.dimension, finding.value)
            return (finding.average, finding.dimension, finding.value, finding.within) if finding.within else object()
        kept = self._leave_out(habits, lambda finding: told(finding, splits, place))
        return kept, self._leave_out(splits, lambda finding: told(finding, kept, place))

    def _already_told(self, finding, kept):
        """Whether a finding above this one is about mostly the same plays, or all the others."""
        # The same thing for all plays and in one situation, or for one player and their position.
        about = self._about(finding)
        same = [other for other in kept if self._about(other) == about and other.team == finding.team
                and (other.gap > 0) == (finding.gap > 0)]
        if any(self._holds(other.within, finding.within) for other in same):
            return True
        if finding.player:
            return False
        if finding.within:
            kept = same
        elif finding.average:
            return False
        else:
            kept = [other for other in kept if not (other.average or other.within or other.player)]
        if self._counts_how_often(finding) and not finding.within:
            # All of something together, and one kind of it.
            return any(self._counts_how_often(other) and other.team == finding.team and (other.gap > 0) == (finding.gap > 0)
                       and None in (other.dimension, finding.dimension) for other in kept)
        touches = self.touches and not finding.is_share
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

    def _about(self, finding):
        """What a finding measures, whichever plays it is about."""
        measured = finding.average and (finding.average.family or finding.average.key)
        return measured, finding.kind, finding.player, finding.per, finding.dimension, finding.value

    @staticmethod
    def _holds(one, other):
        """Whether one situation contains the other."""
        return one is None or other is None or one == other

    def _counts_how_often(self, finding):
        return finding.kind != "split" and self._measure(finding) == "often"

    def _which_plays(self, finding, touches):
        """SQL and values that pick the plays a finding is about, or None if it is about all of them."""
        if finding.within:
            return f"by_{finding.within[0]} = ?", [finding.within[1]]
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
        if finding.within:
            pick[finding.within[0]] = finding.within[1]
        if finding.player:
            focus["player"] = finding.player
        if finding.kind == "change":
            cut = self.round_of(finding)
            return {**focus, **pick, "from": cut}, {**focus, **pick, "to": cut - 1}
        if finding.player:
            return {**focus, **pick}, {"team": None, **pick}
        if finding.kind == "habit":
            return {**focus, **pick}, {"vs" if self.against else "team": None, **pick}
        return {**focus, **pick}, focus

    def round_of(self, change):
        """The round a change starts from."""
        return self.rounds[change.since]

    def starts_of(self, change):
        """The first and last round a change is likely to have begun in."""
        return change.starts and tuple(self.rounds[match_id] for match_id in change.starts)

    def clues(self, finding):
        """Other things that differ between the two groups of a split."""
        if finding.kind != "split" or finding.within:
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
