"""Turns match stats into trends and plain-language insights.

THE RULES follow the project spec's section "What counts as a trend". Those shared with
the play findings are in evidence.py. They compare two groups of a team's games in the
chosen rounds, after allowing for the opponents: gaining 1,700 metres means less against
a team that gives up 1,700 to everyone.

- Nothing is said with fewer than MIN_GAMES games in a group.
- An EARLY SIGN has a gap big enough to matter: see `smallest_gap`. That is weak
  evidence, so early signs carry no advice and are listed by how near they are to a trend.
- A TREND must also have a 90% range that leaves out zero (from resampling whole games),
  keep its direction when any one game is removed, and be so clear that luck would
  produce it in fewer than 1 in 1,000 comparisons.
- A STRONG TREND was already a trend before the last LATER_GAMES games, and they show it too.

A CHANGE can start at any game that leaves CHANGE_GAMES games on each side, and the
clearest start is kept. Trying several starts gives luck more chances, so the luck test
shuffles the order of the games and picks the best start each time. A run of 4 or 5 games
can only be an early sign.

A WINNING PATTERN compares wins with losses. Every team gains more metres when it wins,
so a pattern is only shown when it is the team's own: its gap must differ from the
other teams' gap by enough to matter, and by more than luck to be a trend.
"""

from dataclasses import dataclass
from functools import lru_cache
from math import sqrt
from operator import itemgetter
from random import Random
from statistics import fmean as mean, stdev

from . import evidence, queries
from .evidence import CHANCE, CHANGE_GAMES, LATER_GAMES, SHORT_RUNS, needed_t
from .stats import STATS, TEAM_STATS

MIN_GAMES = 4
RESAMPLES = 1000
# The spec's limit for metres is about single kicks. For a team's metres in a game this is a guess.
PART_OF_METRES = 0.10
PART_OF_SECONDS = 0.05  # play-the-balls differ little: teams' averages for a season sit within about a tenth of each other
LABELS = ["Strong trend", "Trend", "Early sign"]
SIGNS_SHOWN = 3
UNUSUAL = 2.0
MIN_OTHER_GAMES = 6


@dataclass(frozen=True)
class Topic:
    key: str
    against: bool  # True for what opponents do to the team
    words: str  # follows "they have made" or "opponents have made"
    high_is_good: bool  # for the team being described
    if_weak: str  # advice to a side about to play them
    if_strong: str

    @property
    def stat(self):
        return STATS.get(self.key) or TEAM_STATS[self.key]


TOPICS = [
    Topic("points", False, "points scored", True,
          "Their attack has gone quiet. Make them score the long way and do not hand them field position.",
          "Their attack is on a run. Check on video where the tries come from before choosing your edges."),
    Topic("points", True, "points scored", False,
          "Their defence is leaking. Back your attack and keep the ball in play.",
          "They are hard to score against. Take the points on offer, including penalty goals."),
    Topic("completion", False, "completion rate", True,
          "They are not finishing sets. Be patient, and be ready to use the ball when it comes.",
          "Expect to defend full sets. Win the end of each one with your kick return."),
    Topic("play_the_ball_seconds", False, "play-the-ball time", False,
          "Their rucks have slowed. Commit numbers to the tackle and get your line set.",
          "They are playing the ball faster. Work on winning the tackle and peeling off cleanly."),
    Topic("play_the_ball_seconds", True, "play-the-ball time", True,
          "They are letting teams play fast. Run from dummy half and keep them going back.",
          "They are slowing the ruck. Use footwork before contact and offload before it closes."),
    Topic("set_distance", False, "metres per set", True,
          "They are not getting out of their own end. Kick long and keep them there.",
          "They are gaining ground each set, so contest the middle early in the count."),
    Topic("run_metres", False, "run metres", True,
          "Kick long and make them start sets deep, and see if they can still run it out.",
          "Get numbers into the first three tackles of each set to slow their start."),
    Topic("run_metres", True, "run metres", False,
          "Back your forwards to win ground early in sets. They are giving up more than usual.",
          "Expect short sets. Plan to win field position by kicking as well as running."),
    Topic("post_contact_metres", False, "post-contact metres", True,
          "One-on-one tackles are holding them more than before, so defenders can stay wider.",
          "Send a second defender in low and early. They are pushing on after contact."),
    Topic("line_breaks", False, "line breaks", True,
          "Their attack is not opening teams up, so a steady line without rushing should hold.",
          "Check on video where the breaks start, and who sets them up, before choosing your edges."),
    Topic("line_breaks", True, "line breaks", False,
          "Check on video where these breaks came from, then aim your set plays there.",
          "Set plays are not breaking them. Look to build pressure with repeat sets."),
    Topic("tackle_efficiency", False, "tackle efficiency", True,
          "Run at them one-on-one and use footwork before the line. They are missing more tackles.",
          "One-on-one runs are not paying off. Use late passes and support runners."),
    Topic("offloads", False, "offloads", True,
          "Defenders can finish the tackle without holding back for a second phase.",
          "Wrap up the ball in contact and keep someone behind the tackle."),
    Topic("offloads", True, "offloads", False,
          "Give your ball players licence to offload. This defence is letting the pass away.",
          "Offloads are low value against them. Take the tackle and play fast."),
    Topic("errors", False, "errors", False,
          "Make them play long sets. Pressure and patience are likely to get you the ball.",
          "Do not wait for mistakes. You will need to earn field position."),
    Topic("errors", True, "errors", True,
          "They are not forcing mistakes, so you can afford a more open game.",
          "Keep early tackles simple. They are forcing more mistakes than usual."),
    Topic("penalties_conceded", False, "penalties conceded", False,
          "Play fast near their line and make them defend repeat sets.",
          "They are giving little away, so do not count on penalties to get out of your own end."),
    Topic("kick_metres", False, "kick metres", True,
          "Expect to start sets in good field position. Plan for shorter kick returns.",
          "Keep your fullback and wingers deep, and work on the kick chase you will face."),
]


@dataclass(frozen=True)
class Change:
    """Two groups of games compared: `before` and `after`."""
    topic: Topic
    team_id: str
    before: float
    after: float
    before_games: int
    after_games: int
    strength: float  # how far towards passing the luck test, where 1 or more passes a plain one
    likely: tuple  # the 90% range of the change, after allowing for opponents
    label: str
    values: tuple  # (round, match_id, value, in the second group)
    others: tuple | None = None  # for a winning pattern, the other teams' two averages

    @property
    def is_trend(self):
        return self.label != "Early sign"

    @property
    def percent(self):
        return round(100 * (self.after / self.before - 1)) if self.before else None

    @property
    def good(self):
        return (self.after > self.before) == self.topic.high_is_good

    @property
    def advice(self):
        return self.topic.if_strong if self.good else self.topic.if_weak

    @property
    def order(self):
        return LABELS.index(self.label), -self.strength


def smallest_gap(topic, first, second):
    """The smallest gap between two averages that is big enough to matter."""
    if topic.stat.scale == 100:
        # Judged on the rarer side, or a miss rate going from 8% to 13% would not count.
        rarer = max(min(value, 100 - value) for value in (first, second))
        return 100 * min(evidence.MIN_POINTS, max(evidence.FEWEST_POINTS, evidence.PART_OF_RATE * rarer / 100))
    part = evidence.PART_OF_RATE
    if topic.key.endswith("metres") or topic.key == "set_distance":
        part = PART_OF_METRES
    elif topic.key.endswith("seconds"):
        part = PART_OF_SECONDS
    return part * max(first, second)


def _error(group):
    """The variance of the group's average."""
    return stdev(group) ** 2 / len(group)


def clearness(first, second):
    """The gap between two averages, measured in the size that luck usually makes it."""
    gap, error = abs(mean_of(second) - mean_of(first)), sqrt(_error(first) + _error(second))
    return gap / error if error else float("inf") if gap else 0


@lru_cache(maxsize=4096)
def _beats_shuffles(values):
    games = [(value, 1) for value in values]
    return evidence.beats_shuffles(games, evidence.best_start(games, min_plays=1)[0], min_plays=1)


def best_start(values, cuts=None):
    """Where the recent games begin, for the start that divides the games most clearly."""
    found = evidence.best_start([(value, 1) for value in values], cuts, min_plays=1)
    return found and found[1]


@lru_cache(maxsize=24)
def _draws(second, first):
    """RESAMPLES random draws for two groups of these sizes, each one a function that picks from a list. They are always the
    same ones, so a page shows the same numbers each time and many comparisons can share them."""
    rng = Random(0)
    return [[itemgetter(*rng.choices(range(size), k=size)) for size in (second, first)] for _ in range(RESAMPLES)]


def likely_range(first, second):
    """The 90% range of the change in average, from resampling whole games."""
    changes = sorted(sum(later(second)) / len(second) - sum(earlier(first)) / len(first) for later, earlier in _draws(len(second), len(first)))
    return changes[int(0.05 * RESAMPLES)], changes[int(0.95 * RESAMPLES) - 1]


def mean_of(values):
    return sum(values) / len(values)  # much faster than statistics.mean


def holds_without_any_one_game(first, second):
    """Whether the change keeps its direction whichever single game is left out."""
    direction = mean_of(second) > mean_of(first)

    def averages(values):
        return [(sum(values) - value) / (len(values) - 1) for value in values]
    return (all((average > mean_of(first)) == direction for average in averages(second))
            and all((mean_of(second) > average) == direction for average in averages(first)))


class Season:
    """Every team's games in the chosen rounds, oldest first."""

    def __init__(self, db, filters):
        rows = queries.team_games(db, filters, sorted({topic.key for topic in TOPICS}))
        self.games = {}
        for row in rows:
            self.games.setdefault(row["team_id"], []).append(row)
        self.by_match = {(row["match_id"], row["team_id"]): row for row in rows}
        self._allowances = {}

    def value(self, game, topic):
        side = game["opponent_id"] if topic.against else game["team_id"]
        row = self.by_match.get((game["match_id"], side))
        return row[topic.key] if row else None

    def allowance(self, game, topic):
        """How far this opponent's other games sit from the league average."""
        opponent = game["opponent_id"]
        # Metres we make are metres the opponent concedes, and the other way round.
        cache = self._allowances.setdefault((topic.key, topic.against), {})
        if not cache:
            for team_id, games in self.games.items():
                cache[team_id] = {}
                for played in games:
                    side = team_id if topic.against else played["opponent_id"]
                    row = self.by_match.get((played["match_id"], side))
                    if row and row[topic.key] is not None:
                        cache[team_id][played["match_id"]] = row[topic.key]
            everything = [value for values in cache.values() for value in values.values()]
            cache[None] = mean(everything) if everything else 0
        others = [value for match_id, value in cache.get(opponent, {}).items() if match_id != game["match_id"]]
        return mean(others) - cache[None] if len(others) >= MIN_GAMES else 0

    def points(self, team_id, topic):
        """[(game, value, value after allowing for the opponent)], oldest first."""
        return [(game, value, value - self.allowance(game, topic)) for game in self.games.get(team_id, [])
                if (value := self.value(game, topic)) is not None]

    def _judge(self, topic, first, second, luck):
        """(label, likely range, strength) for two groups of points, or None if the gap is too small to matter."""
        if min(len(first), len(second)) < MIN_GAMES:
            return None
        before, after = mean_of([p[1] for p in first]), mean_of([p[1] for p in second])
        fair_first, fair_second = [p[2] for p in first], [p[2] for p in second]
        fair_change, smallest = mean_of(fair_second) - mean_of(fair_first), smallest_gap(topic, before, after)
        if min(abs(after - before), abs(fair_change)) < smallest or (after > before) != (fair_change > 0):
            return None
        strength = clearness(fair_first, fair_second)
        likely = likely_range(fair_first, fair_second)
        solid = (not likely[0] <= 0 <= likely[1] and holds_without_any_one_game(fair_first, fair_second)
                 and luck(strength))
        return "Trend" if solid else "Early sign", likely, strength / needed_t(len(first) + len(second) - 2)

    def _change(self, topic, points):
        """(label, likely range, strength, where the recent games begin) or None."""
        fair = tuple(p[2] for p in points)
        cut = best_start(fair)
        found = cut and self._judge(topic, points[:cut], points[cut:], lambda _strength: _beats_shuffles(fair))
        if not found:
            short = [len(points) - run for run in SHORT_RUNS if len(points) - run >= MIN_GAMES]
            cut = short and best_start(fair, short)
            found = cut and self._judge(topic, points[:cut], points[cut:], lambda _strength: False)
            return (*found, cut) if found else None
        label, likely, strength = found
        if label == "Trend":
            old = self._change(topic, points[:-LATER_GAMES])
            if old and old[0] != "Early sign":
                earlier, recent, later = points[:old[3]], points[old[3]:-LATER_GAMES], points[-LATER_GAMES:]
                again = self._judge(topic, earlier, later, lambda _strength: False)
                averages = [mean_of([p[2] for p in group]) for group in (earlier, recent, later)]
                if again and (averages[2] > averages[0]) == (averages[1] > averages[0]):
                    label = "Strong trend"
        return label, likely, strength, cut

    def topics(self):
        """The topics that the source has numbers for."""
        return [topic for topic in TOPICS
                if any(row[topic.key] is not None for games in self.games.values() for row in games)]

    def changes(self, team_id):
        """What is different in the team's recent games, whenever that began."""
        found = []
        for topic in TOPICS:
            points = self.points(team_id, topic)
            change = self._change(topic, points)
            if change:
                label, likely, strength, cut = change
                found.append(self._as_change(topic, team_id, points[:cut], points[cut:], label, likely, strength))
        return sorted(found, key=lambda change: change.order)

    def winning_pattern(self, team_id):
        """What separates this team's wins from its losses more, or less, than it does for other teams."""
        found = []
        for topic in TOPICS:
            if topic.key == "points":
                continue  # scoring more is what winning is
            groups = {(ours, won): [] for ours in (True, False) for won in (True, False)}
            for club in self.games:
                for point in self.points(club, topic):
                    if point[0]["scored"] != point[0]["conceded"]:
                        groups[club == team_id, point[0]["scored"] > point[0]["conceded"]].append(point)
            losses, wins = groups[True, False], groups[True, True]
            verdict = self._judge(topic, losses, wins, lambda strength: strength >= needed_t(len(losses) + len(wins) - 2))
            if not verdict:
                continue
            label, likely, strength = verdict
            others = None
            if min(len(groups[False, won]) for won in (True, False)) >= MIN_GAMES:
                others = [mean_of([p[1] for p in groups[False, won]]) for won in (False, True)]
                fair = [[p[2] for p in group] for group in (losses, wins, groups[False, False], groups[False, True])]
                averages = [mean_of(group) for group in fair]
                extra = abs((averages[1] - averages[0]) - (averages[3] - averages[2]))
                if extra < smallest_gap(topic, *[mean_of([p[1] for p in group]) for group in (losses, wins)]):
                    continue
                error = sqrt(sum(map(_error, fair)))
                own = extra / error / needed_t(len(losses) + len(wins) - 2) if error else float("inf")
                strength = min(strength, own)
                if own < 1:
                    label = "Early sign"
            found.append(self._as_change(topic, team_id, losses, wins, label, likely, strength, others and tuple(others)))
        return sorted(found, key=lambda change: change.order)

    def _as_change(self, topic, team_id, first, second, label, likely, strength, others=None):
        values = [(game["round"], game["match_id"], value, group is second)
                  for group in (first, second) for game, value, _ in group]
        return Change(topic, team_id, mean_of([p[1] for p in first]), mean_of([p[1] for p in second]),
                      len(first), len(second), strength, likely, label, tuple(sorted(values, key=lambda item: item[:2])), others)

    def breakdown(self, match_id, team_id, at_least=3):
        """How one match differed from the team's other games, furthest from normal first.

        Everything at least UNUSUAL standard deviations away, and otherwise the
        `at_least` largest differences, which are marked as within the normal range.
        """
        game = self.by_match.get((match_id, team_id))
        found = []
        for topic in TOPICS if game else []:
            value = self.value(game, topic)
            others = [v for other in self.games[team_id] if other["match_id"] != match_id
                      and (v := self.value(other, topic)) is not None]
            if value is None or len(others) < MIN_OTHER_GAMES or stdev(others) == 0:
                continue
            distance = (value - mean(others)) / stdev(others)
            found.append({
                "topic": topic, "value": value, "normal": mean(others), "distance": abs(distance),
                "good": (distance > 0) == topic.high_is_good, "unusual": abs(distance) >= UNUSUAL,
            })
        found.sort(key=lambda item: -item["distance"])
        return [item for number, item in enumerate(found) if item["unusual"] or number < at_least]
