"""When tries come and what led to them, from the minute of each event in a match.

A source such as NRL.com says when things happened but not where. So this can show that a team
leaks tries late in halves, or straight after its own errors, but not which side they come down.
"""

from collections import Counter, namedtuple
from dataclasses import dataclass

PERIOD = 10  # minutes
PERIODS = 8  # in a match; golden point is left out
LOOK_BACK = 90  # seconds before a try in which something can have led to it. A set takes about a minute
FEWEST = 10  # tries before a share is worth marking
STANDS_OUT = 1.4  # times the league's share
MARKED = ("Try", "Goal", "Field goal", "Sin bin", "Sent off")  # on a match page, before opening the full list

# What can lead to a try, as (event, whether it was the team that conceded, words).
CAUSES = [
    ("Error", True, "Error by the side that conceded"),
    ("Penalty", True, "Penalty against them"),
    ("Set restart", False, "Set restart"),
    ("Drop-out", True, "Drop-out they were forced into"),
    ("40/20", False, "40/20"),
    ("20/40", False, "20/40"),
]
OTHERWISE = "Nothing recorded just before"

Try = namedtuple("Try", "scorers conceders clock cause")


@dataclass(frozen=True)
class Share:
    label: str
    tries: int
    share: float  # percent
    league: float  # percent, for all teams together

    @property
    def stands_out(self):
        return self.tries >= FEWEST / 2 and self.share >= STANDS_OUT * self.league


class Moments:
    def __init__(self, db, filters):
        self.tries, before = [], []
        match_id = None
        self.matches = Counter()
        sides = {}
        for row in db.execute(
                "SELECT match_id, home_team_id, away_team_id FROM matches WHERE season = ? AND round BETWEEN ? AND ?",
                [filters.season, filters.first_round, filters.last_round]):
            sides[row["match_id"]] = row["home_team_id"], row["away_team_id"]
        for row in db.execute(
                "SELECT e.match_id, e.clock, e.type, e.team_id FROM match_events e JOIN matches m USING (match_id)"
                " WHERE m.season = ? AND m.round BETWEEN ? AND ? ORDER BY e.match_id, e.clock, e.number",
                [filters.season, filters.first_round, filters.last_round]):
            if row["match_id"] != match_id:
                match_id, before = row["match_id"], []
                self.matches.update(sides[match_id])
            if row["type"] == "Try":
                home, away = sides[match_id]
                other = away if row["team_id"] == home else home
                self.tries.append(Try(row["team_id"], other, row["clock"], _cause(before, row["team_id"], row["clock"])))
                before = []  # what led to this try did not lead to the next
            else:
                before.append((row["clock"], row["type"], row["team_id"]))

    def by_period(self, team_id):
        """[(minutes, tries scored a game, conceded a game, league average)] for each ten minutes."""
        games, everyone = self.matches[team_id], sum(self.matches.values())
        found = []
        for number in range(PERIODS):
            inside = [each for each in self.tries if number == min(each.clock // (60 * PERIOD), PERIODS)]
            found.append((
                f"{number * PERIOD}–{(number + 1) * PERIOD}",
                sum(each.scorers == team_id for each in inside) / games if games else 0,
                sum(each.conceders == team_id for each in inside) / games if games else 0,
                len(inside) / everyone if everyone else 0))
        return found

    def causes(self, team_id, conceded):
        """[Share] of what came just before the tries a team conceded, or scored, most common first."""
        own = Counter(each.cause for each in self.tries if (each.conceders if conceded else each.scorers) == team_id)
        league, total, everything = Counter(each.cause for each in self.tries), sum(own.values()), len(self.tries)
        labels = [words for _, _, words in CAUSES] + [OTHERWISE]
        found = [Share(label, own[label], 100 * own[label] / total, 100 * league[label] / everything) for label in labels if own[label]]
        return sorted(found, key=lambda each: (each.label == OTHERWISE, -each.tries))


def _cause(before, scorers, clock):
    """The latest thing before a try that gave the scorers the ball or a longer set."""
    for when, kind, team in reversed(before):
        if clock - when > LOOK_BACK:
            break
        for cause, by_conceders, words in CAUSES:
            if kind == cause and (team != scorers) == by_conceders:
                return words
    return OTHERWISE


def discipline(db, filters, team_id):
    """[(what for, how many)] penalties against a team, most common first."""
    return db.execute(
        "SELECT COALESCE(e.detail, 'Other') AS reason, COUNT(*) AS times FROM match_events e JOIN matches m USING (match_id)"
        " WHERE e.type = 'Penalty' AND e.team_id = ? AND m.season = ? AND m.round BETWEEN ? AND ?"
        " GROUP BY reason ORDER BY times DESC, reason",
        [team_id, filters.season, filters.first_round, filters.last_round]).fetchall()


def in_match(db, match_id):
    return db.execute(
        "SELECT e.*, p.name, o.name AS other FROM match_events e LEFT JOIN players p USING (player_id)"
        " LEFT JOIN players o ON o.player_id = e.other_player_id WHERE match_id = ? ORDER BY clock, number", [match_id]).fetchall()


def has_events(db):
    return db.execute("SELECT 1 FROM match_events LIMIT 1").fetchone() is not None
