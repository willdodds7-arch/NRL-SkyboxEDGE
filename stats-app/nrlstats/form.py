"""What the results alone say about a team: how it goes at home, in close games, after a bye and so on.

Everything here needs only final scores, so it works for any source.
"""

from dataclasses import dataclass

from . import queries

CLOSE = 6  # points: a margin that one converted try would level
SHORT_WEEK = 6  # days or fewer since the last match
FINALISTS = 8  # places on the ladder that make the finals


@dataclass(frozen=True)
class Record:
    label: str
    games: int
    won: int
    drawn: int
    lost: int
    scored: float  # points a game
    conceded: float


@dataclass(frozen=True)
class Game:
    home: bool
    scored: int
    conceded: int
    rest: int | None  # days since the last match
    after_bye: bool
    opponent: str
    weather: str | None


class Form:
    """Every team's games in the chosen rounds."""

    def __init__(self, db, filters):
        byes = {(row["team_id"], row["round"]) for row in db.execute(
            "SELECT team_id, round FROM byes WHERE season = ?", [filters.season])}
        self.top = {row["team_id"] for row in queries.ladder(db, filters)[:FINALISTS]}
        self.games = {}
        for row in queries.matches(db, filters):
            for side, other in (("home", "away"), ("away", "home")):
                team = row[f"{side}_team_id"]
                self.games.setdefault(team, []).append(Game(
                    side == "home", row[f"{side}_score"], row[f"{other}_score"], row[f"{side}_rest"],
                    (team, row["round"] - 1) in byes, row[f"{other}_team_id"], row["weather"]))

    def records(self, team_id):
        """[Record], leaving out any kind of game the team has not had."""
        games = self.games.get(team_id, [])
        kinds = [
            ("All games", games),
            ("Home", [game for game in games if game.home]),
            ("Away", [game for game in games if not game.home]),
            (f"Top {FINALISTS} opponents", [game for game in games if game.opponent in self.top]),
            ("Other opponents", [game for game in games if game.opponent not in self.top]),
            (f"Within {CLOSE} points", [game for game in games if abs(game.scored - game.conceded) <= CLOSE]),
            ("After a bye", [game for game in games if game.after_bye]),
            (f"{SHORT_WEEK} days off or less", [game for game in games if game.rest is not None and game.rest <= SHORT_WEEK]),
            ("Wet", [game for game in games if game.weather == "Wet"]),
            ("Last 5", games[-5:]),
        ]
        return [_record(label, kind) for label, kind in kinds if kind]

    def ranks(self, team_id):
        """[(what, points a game, place)] for scoring and conceding, where 1 is best."""
        averages = {team: _record("", games) for team, games in self.games.items()}
        if team_id not in averages:
            return []
        own = averages[team_id]
        return [("Points scored", own.scored, 1 + sum(each.scored > own.scored for each in averages.values())),
                ("Points conceded", own.conceded, 1 + sum(each.conceded < own.conceded for each in averages.values()))]


def _record(label, games):
    won, lost = (sum(sign * (game.scored - game.conceded) > 0 for game in games) for sign in (1, -1))
    return Record(label, len(games), won, len(games) - won - lost, lost,
                  sum(game.scored for game in games) / len(games), sum(game.conceded for game in games) / len(games))
