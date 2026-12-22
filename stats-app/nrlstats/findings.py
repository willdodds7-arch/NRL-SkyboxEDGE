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
faced"). See CHANCES in actions.py. Or it is about an average, such as metres after contact
(AVERAGES), or about how plays went. With a team chosen, each is also compared in one
situation at a time, such as one kind of play, area, position or time. How far kicks go is only compared
within each kind, so that a new mix of kicks does not look like longer kicking.

A player is compared with the other teams' players in the same position, and with their own
earlier games.

Early signs are ranked by how close they are to being a trend.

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
from math import sqrt
from random import Random

from .actions import AVERAGES, CHANCES, DIMENSIONS, MOVEMENT, dimensions_for
from .explorer import ABOUT_THE_ERROR, FROM, PlayFilters
from .insights import MIN_GAMES, RESAMPLES, needed_t

MIN_PLAYS, TREND_PLAYS, LATER_GAMES = 20, 40, 4
# A page makes hundreds of comparisons, so luck may pass only 1 in 1,000 of them.
CHANCE, Z_FOR_CHANCE = 0.001, 3.2905
MIN_POINTS = 0.10  # smallest gap that matters between two rates
MIN_SECONDS = 0.3  # and between two play-the-ball speeds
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

# What these say about how a play went is built in: it is the result, or part of it.
RESULTS = {"outcome", "ended"}
SKIP_SPLITS = {"penalty": {"kind"}, "error": ABOUT_THE_ERROR}
# So is this for some values. A clearing kick is never "won", and a tackle in-goal is a try.
BUILT_IN = {
    ("kick", "kind"): {"Clearing", "40/20 attempt"}, ("kick", "area"): {"In-goal"}, ("restart", "area"): {"In-goal"},
    ("run", "area"): {"In-goal"}, ("tackle", "area"): {"In-goal"}, ("error", "area"): {"In-goal"},
    ("restart", "kind"): {"Touch finder"}, ("kick", "receiver"): set(DIMENSIONS["receiver"].values),
}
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
AVERAGE_WITHIN = ("kind", "area", "position", "tackle", "period", "score")
# Players are compared on these, besides how their plays went and the averages. Props, second
# rowers and wide players keep to one side by their jersey, so that says little about them.
PLAYERS_ON = {"kick": ("side", "kind"), "run": ("side",), "pass": ("side", "length")}
FREE_TO_ROAM = {"Fullback", "Five-eighth", "Halfback", "Hooker", "Lock"}
CLOSEST_SHOWN = 3  # early signs shown before the rest are folded away
# With no other filter on, the errors page already covers these. (Going wrong is one of the outcomes.)
IN_ERRORS = {"pass": {"Caught", "Dropped", "Forward"}, "run": {"Error"}}
IN_ERRORS_SPLITS = {"pass": {"side", "area", "tackle", "start", "period", "score", "ruck", "work", "spell",
                             "position", "venue", "weather"}}

NEXT_STEPS = {  # (type, kind of finding, dimension): only shown when it happens more
    ("kick", "habit", "kind"): "Practise defusing this kick in the week before you play them.",
    ("kick", "habit", "side"): "Have your back three ready on that side for the last tackle.",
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
    closeness: float = 1  # how near an early sign is to being a trend; 1 is there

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


def beats_luck(first, second, others=None):
    return evidence_for(first, second, others) >= 1


def evidence_for(first, second, others=None):
    """1 or more when the gap is too big for luck, with the spread between games as the yardstick.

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
        return float("inf")
    gap = sum(sign * _rate(group.values()) for group, sign in groups)
    shared = first.keys() & second.keys()
    freedom = min(len(first), len(second)) - 1 if shared else games - 2
    return abs(gap) / error / needed_t(freedom, Z_FOR_CHANCE)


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
    if measure in ("share", "often"):
        groups = first.values(), second.values()
        events = sum(total for group in groups for total, _ in group)
        plays = [sum(n for _, n in group) for group in groups]
        if max(map(_rate, groups)) < RARE and events < RARE_EVENTS:
            return False
        if min(plays) * min(events, sum(plays) - events) / sum(plays) < MIN_EXPECTED:
            return False
    return (enough(first, second, TREND_PLAYS) and _holds_without_any_one_game(first, second)
            and luck(first, second))


def closeness(first, second, measure, others=None, tries=1):
    """How near an early sign is to being a trend, from 0 to 1: its weakest test.
    `tries` lowers the evidence for a gap that was picked as the best of many."""
    plays = [sum(n for _, n in group.values()) for group in (first, second)]
    tests = [evidence_for(first, second) / tries, min(plays) / TREND_PLAYS]
    if others and enough(*others):
        tests.append(evidence_for(first, second, others))
    if measure in ("share", "often"):
        events = sum(total for group in (first, second) for total, _ in group.values())
        tests.append(min(plays) * min(events, sum(plays) - events) / sum(plays) / MIN_EXPECTED)
    return max(0, min(1, *tests))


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
        self._cache, self._rows, self._often = {}, {}, None
        self.averages = AVERAGES.get(filters.type, [])
        db.create_function("sqrt", 1, sqrt, deterministic=True)  # not every build of SQLite has it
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
        first = {k: v for k, v in first.items() if v[1]}
        second = {k: v for k, v in second.items() if v[1]}
        if not enough(first, second):
            return
        self.compared += 1
        measure = self._measure(question)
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
            near = closeness(first, second, measure, others) if label == "Early sign" else 1
            found.append(replace(question, kind=kind, team=team, against=self.against, first=_size(first),
                                 second=_size(second), likely=likely, label=label, others=usual, closeness=near))

    def _add_change(self, found, team, question, games):
        games = {match_id: games[match_id] for match_id in self.order if games.get(match_id, (0, 0))[1]}
        if len(games) < MIN_GAMES + min(SHORT_RUNS):
            return
        self.compared += 1
        measure = self._measure(question)
        verdict = judge_change(games, measure)
        if verdict:
            label, likely, recent, earlier = verdict
            near = 1
            if label == "Early sign":
                # Trying many starts raises the bar by about a quarter. A short run cannot pass yet.
                near = closeness(recent, earlier, measure, tries=1.25) / (1 if len(recent) >= CHANGE_GAMES else 2)
            found.append(replace(question, kind="change", team=team, against=self.against, first=_size(recent),
                                 second=_size(earlier), likely=likely, label=label, since=next(iter(recent)),
                                 closeness=near))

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
            ours, theirs = defaultdict(lambda: defaultdict(dict)), defaultdict(lambda: defaultdict(dict))
            for who, match_id, player, position, value, amount, n in self.db.execute(
                    f"SELECT team_id, match_id, CASE WHEN team_id = ? THEN by_player END AS player, by_position, {column},"
                    f" SUM({total}), SUM(plays) FROM {rows} WHERE by_position IS NOT NULL AND {total} IS NOT NULL"
                    f" AND {column} IS NOT NULL GROUP BY 1, 2, 3, 4, 5", [team]):
                group = ours[position, player] if who == team else theirs[position]
                group[who, match_id][value] = (amount, n)
            for (position, player), tables in ours.items():
                if player is None:
                    continue
                if dimension and position not in FREE_TO_ROAM:
                    continue
                self._add_player(found, team, replace(question, dimension=dimension, player=player), position,
                                 {**theirs[position], **tables}, self._shares if dimension else self._results)
            if not dimension:
                games = defaultdict(dict)
                for (_, player), tables in ours.items():
                    for (_, match_id), row in tables.items():
                        self._merge(games[player], match_id, row[""])
                for player in games.keys() - {None}:
                    self._add_change(found, team, replace(question, player=player), games[player])
        return self._sorted(found)

    def _add_player(self, found, team, question, position, tables, group_by):
        if position == "Interchange":
            return  # the bench holds every position, so there is nobody to compare like with like
        groups = group_by(tables, lambda who, _: who == team, lambda who, _: who != team)
        for value, pair in groups.items():
            self._add(found, "habit", team, replace(
                question, value=value if question.dimension else None, within=("position", position)), *pair)

    def movement(self, team):
        """How far and fast the team and its players move in a game, from GPS or tracking."""
        found = []
        for average in MOVEMENT:
            total, per = average.sql
            everyone, places = defaultdict(dict), defaultdict(lambda: defaultdict(dict))
            players = defaultdict(lambda: defaultdict(dict))
            for who, match_id, player, position, amount, n in self.db.execute(
                    f"SELECT team_id, match_id, player_id, position, {total}, {per} FROM player_match_stats"
                    f" WHERE {total} IS NOT NULL AND minutes > 0"):
                if match_id not in self.sides:
                    continue
                self._merge(everyone[who, match_id], "", (amount, n))
                self._merge((players[player, position] if who == team else places[position])[who, match_id], "", (amount, n))
            question = Finding(average=average)
            for _, groups in self._results(everyone, lambda who, _: who == team, lambda who, _: who != team).items():
                self._add(found, "habit", team, question, *groups)
                self._add_change(found, team, question, groups[0])
            games = defaultdict(dict)
            for (player, position), tables in players.items():
                self._add_player(found, team, replace(question, player=player), position,
                                 {**places[position], **tables}, self._results)
                for (_, match_id), row in tables.items():
                    self._merge(games[player], match_id, row[""])
            for player, played in games.items():
                self._add_change(found, team, replace(question, player=player), played)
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
            question = Finding(dimension="start", value=value, is_share=True, of_sets=True)
            self._add(found, "habit", team, question, *groups)
            if not trends_only:
                self._add_change(found, team, question, groups[0])
        self.trends_only = False
        return [finding for kind in ("habit", "change") for finding in self._sorted([f for f in found if f.kind == kind])]

    def splits(self):
        """When it goes better or worse, for the chosen team or for everyone."""
        found = []
        if self.filters.marked is not None:
            return found
        tests = [(dimension, None, self._tables(dimension, "total", touches=self.touches)[""])
                 for dimension in self._situations()]
        if self.subject:
            tests += [(dimension, average, self._tables(dimension, f"avg_{average.key}")[""])
                      for average in self.averages if average.overall for dimension in self._average_within(average)]
        for dimension, average, tables in tests:
            ours, theirs = {}, {}
            for (team, match_id), row in tables.items():
                mine = not self.subject or self._is_subject(team, match_id, self.subject)
                for value, amount in row.items():
                    if average or not self._is_built_in(dimension, value):
                        self._merge((ours if mine else theirs).setdefault(value, {}), match_id, amount)
            for value in ours:
                question = Finding(average=average, within=(dimension, value)) if average else \
                    Finding(dimension=dimension, value=value)
                self._add(found, "split", self.subject, question,
                          *self._against_the_rest(ours, value),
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
        """Trends by size of gap times how often it comes up in a game, then early signs by
        how close they are to being a trend.

        More kicks to the left means fewer to the right, so of two findings about one
        dimension that point opposite ways, only the first is shown. The same goes for
        two findings about mostly the same plays.
        """
        def weight(finding):
            size = abs(finding.gap) / smallest_gap(max(finding.rates), self._measure(finding))
            return size * finding.first[1] / finding.first[2]
        found.sort(key=lambda f: (LABELS.index(f.label), -f.closeness, -weight(f)))
        seen, kept = defaultdict(list), []
        for finding in found:
            told = seen[finding.dimension, finding.within, finding.player, finding.team] if finding.dimension else []
            if told and (len(told) > 1 or (told[0].gap > 0) != (finding.gap > 0)):
                continue
            if self._already_told(finding, kept):
                continue
            told.append(finding)
            kept.append(finding)
            if len(kept) == SHOWN:
                break
        return kept

    def together(self, team):
        """Habits, splits and changes, with each fact in only one of the lists. "They miss more
        after 60 minutes than others do" and "than they usually do" are the same fact."""
        habits, splits, changes = self.habits(team), self.splits(), self.changes(team)

        def told(finding, others, place):
            return any(place(other) == place(finding) and (other.gap > 0) == (finding.gap > 0)
                       and LABELS.index(other.label) <= LABELS.index(finding.label) for other in others)

        def place(finding):
            if finding.kind == "split" and not finding.average:
                return None, (finding.dimension, finding.value)
            return (finding.average, finding.within) if finding.within and not finding.dimension else object()
        kept = [finding for finding in habits if not told(finding, splits, place)]
        return kept, [finding for finding in splits if not told(finding, kept, place)], changes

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
        if finding.of_sets:
            pick["type"] = "run"  # the list shows plays, and nearly every set has a run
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
        return self.db.execute("SELECT round FROM matches WHERE match_id = ?", [change.since]).fetchone()[0]

    def clues(self, finding):
        """Other things that differ between the two groups of a split."""
        if finding.kind != "split" or finding.average:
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
        if finding.average or finding.within or finding.player:
            return None
        dimension = "" if finding.kind == "split" else finding.dimension
        return NEXT_STEPS.get((self.filters.type, finding.kind, dimension))

