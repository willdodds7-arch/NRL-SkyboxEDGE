"""Turns match stats into trends and plain-language insights.

THE RULES follow the project spec's section "What counts as a trend" and are kept
together here. They compare a team's last RECENT games with its earlier games in
the chosen rounds, after allowing for the opponents: gaining 1,700 metres means
less against a team that gives up 1,700 to everyone.

- Nothing is said with fewer than MIN_GAMES games on either side.
- An EARLY SIGN is a change of at least the topic's `min_change`, where the 90%
  range of the change leaves out zero. The range comes from resampling whole
  games. It carries no advice.
- A TREND must also keep its direction when any one game is removed, and be so
  large that luck would produce it in fewer than 1 in 100 comparisons (a t-test).
  That last part is stricter than the spec. A 90% range alone lets through about
  1 comparison in 10, which over a dozen statistics is one false trend per team.

"More often when they won" applies the same rules to wins against losses.
"""

from dataclasses import dataclass
from math import sqrt
from random import Random
from statistics import mean, stdev

from . import queries
from .stats import STATS

RECENT = 5
MIN_GAMES = 4
RESAMPLES = 1000
CHANCE = 0.01
Z_FOR_CHANCE = 2.5758  # normal quantile for a two-sided 1 in 100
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
    min_change: float = 0.10  # as a share of the earlier average

    @property
    def stat(self):
        return STATS[self.key]


TOPICS = [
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
          "One-on-one runs are not paying off. Use late passes and support runners.", 0.02),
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
    strength: float  # the t statistic, larger is surer
    likely: tuple  # the 90% range of the change, after allowing for opponents
    is_trend: bool  # otherwise an early sign
    values: tuple  # (round, match_id, value, in the second group)

    @property
    def percent(self):
        return round(100 * (self.after / self.before - 1)) if self.before else None

    @property
    def good(self):
        return (self.after > self.before) == self.topic.high_is_good

    @property
    def advice(self):
        return self.topic.if_strong if self.good else self.topic.if_weak


def needed_t(freedom, z=Z_FOR_CHANCE):
    """The t value that luck beats 1 time in 100, or as often as `z` says (Cornish-Fisher expansion)."""
    return (z + (z**3 + z) / (4 * freedom) + (5 * z**5 + 16 * z**3 + 3 * z) / (96 * freedom**2)
            + (3 * z**7 + 19 * z**5 + 17 * z**3 - 15 * z) / (384 * freedom**3))


def _t(first, second):
    """Student's t for two groups, or None when it cannot be worked out."""
    freedom = len(first) + len(second) - 2
    if len(first) < 2 or len(second) < 2:
        return None
    spread = ((len(first) - 1) * stdev(first) ** 2 + (len(second) - 1) * stdev(second) ** 2) / freedom
    if spread == 0:
        return None
    return (mean(second) - mean(first)) / sqrt(spread * (1 / len(first) + 1 / len(second)))


def likely_range(first, second):
    """The 90% range of the change in average, from resampling whole games."""
    rng = Random(0)  # fixed, so that a page shows the same numbers each time
    changes = sorted(
        mean_of(rng.choices(second, k=len(second))) - mean_of(rng.choices(first, k=len(first)))
        for _ in range(RESAMPLES))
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

    def compare(self, team_id, topic, in_second_group, trends_only=False):
        """A Change between two groups of a team's games, or None if it fails the rules."""
        points = []
        for number, game in enumerate(self.games.get(team_id, [])):
            value, second = self.value(game, topic), in_second_group(number, game)
            if value is not None and second is not None:
                points.append((game, value, value - self.allowance(game, topic), second))
        first = [p for p in points if not p[3]]
        second = [p for p in points if p[3]]
        if min(len(first), len(second)) < MIN_GAMES:
            return None
        before, after = mean(p[1] for p in first), mean(p[1] for p in second)
        fair_first, fair_second = [p[2] for p in first], [p[2] for p in second]
        fair_change = mean(fair_second) - mean(fair_first)
        smallest = topic.min_change * abs(before)
        if (abs(after - before) < smallest or abs(fair_change) < smallest
                or (after > before) != (fair_change > 0)):
            return None
        t = _t(fair_first, fair_second)
        if t is None:
            return None
        beats_luck = abs(t) >= needed_t(len(points) - 2)
        if trends_only and not beats_luck:
            return None
        low, high = likely_range(fair_first, fair_second)
        if low <= 0 <= high:
            return None
        is_trend = beats_luck and holds_without_any_one_game(fair_first, fair_second)
        if trends_only and not is_trend:
            return None
        return Change(topic, team_id, before, after, len(first), len(second), abs(t), (low, high), is_trend,
                      tuple((p[0]["round"], p[0]["match_id"], p[1], p[3]) for p in points))

    def recent_changes(self, team_id, trends_only=False):
        latest = len(self.games.get(team_id, [])) - RECENT
        return self._changes(team_id, lambda number, _game: number >= latest, trends_only)

    def winning_pattern(self, team_id):
        def won(_number, game):
            return None if game["scored"] == game["conceded"] else game["scored"] > game["conceded"]
        return self._changes(team_id, won)

    def _changes(self, team_id, in_second_group, trends_only=False):
        found = [self.compare(team_id, topic, in_second_group, trends_only) for topic in TOPICS]
        return sorted(filter(None, found), key=lambda change: (not change.is_trend, -change.strength))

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
