"""Rates kickers against how hard their kicks were.

Each general play kick is compared with what usually follows a kick like it, in points
(see value.py). A kick is like another when it has the same kind, starts in the same
part of the field, is under the same pressure and comes on the same sort of tackle. When there are few of
those, wider groups fill in: everything but the tackle, then the pressure, then the place. A
kicker's own kicks are left out of what they are compared with.

The rating is points above or below that, for every 10 kicks. It is only called better or
worse when luck would produce the gap in fewer than 1 in 100 comparisons.
"""

from collections import defaultdict

from .actions import ACTIONS, PRESSURE_SQL
from .findings import MIN_PLAYS, beats_luck, enough
from .value import IN_ROUNDS, LAST_TACKLE

BORROW = 10  # a group of this many kicks counts as much as the wider group around it


def _groups(row):
    place = min(max(int(row["x"] // 20), 0), 4)
    kind = row["kind"]
    return [(), (kind,), (kind, place), (kind, place, row["pressure"]),
            (kind, place, row["pressure"], (row["tackle"] or 0) >= LAST_TACKLE)]


class Ratings:
    def __init__(self, db, season):
        self.kicks = [dict(row) for row in db.execute(
            f"SELECT a.play_id, a.number, a.kind, a.outcome, a.x, a.y, a.end_x, a.end_y, a.player_id, a.team_id, a.defenders, a.closest,"
            f" ({PRESSURE_SQL}) AS pressure, ({ACTIONS['kick'].marked}) AS won, p.worth_after AS after, p.match_id, p.clock,"
            f" p.tackle, m.round, n.name AS player, two.name AS other,"
            f" CASE WHEN m.home_team_id = a.team_id THEN m.away_team_id ELSE m.home_team_id END AS opponent_id"
            f" FROM play_actions a JOIN plays p USING (play_id) JOIN matches m USING (match_id)"
            f" JOIN players n ON n.player_id = a.player_id LEFT JOIN players two ON two.player_id = a.other_player_id"
            f" WHERE a.type = 'kick' AND {IN_ROUNDS} AND p.worth_after IS NOT NULL AND a.x IS NOT NULL"
            f" ORDER BY m.round, p.match_id, p.number", [season, 0, 10_000])]
        everyone, own = defaultdict(lambda: [0, 0.0, 0]), defaultdict(lambda: [0, 0.0, 0])
        for kick in self.kicks:
            for group in _groups(kick):
                for tally in (everyone[group], own[kick["player_id"], group]):
                    tally[0] += 1
                    tally[1] += kick["after"]
                    tally[2] += kick["won"] or 0
        for kick in self.kicks:
            after = won = 0.0
            for level, group in enumerate(_groups(kick)):
                n, points, wins = (a - b for a, b in zip(everyone[group], own[kick["player_id"], group]))
                borrow = BORROW if level else 0
                if n + borrow:
                    after = (points + borrow * after) / (n + borrow)
                    won = (wins + borrow * won) / (n + borrow)
            kick["expected"], kick["expected_won"] = after, won
            kick["above"] = kick["after"] - after

    def chosen(self, filters, player=None):
        return [kick for kick in self.kicks if filters.first_round <= kick["round"] <= filters.last_round
                and filters.team in (None, kick["team_id"]) and player in (None, kick["player_id"])]

    def kickers(self, filters):
        """One line per kicker with enough kicks, best first, and how many were left out."""
        kickers = defaultdict(list)
        for kick in self.chosen(filters):
            kickers[kick["player_id"]].append(kick)
        lines = [_line(kicks) for kicks in kickers.values()]
        shown = [line for line in lines if line["n"] >= MIN_PLAYS]
        return sorted(shown, key=lambda line: -line["rating"]), len(lines) - len(shown)

    def kinds(self, filters, player):
        kinds = defaultdict(list)
        for kick in self.chosen(filters, player):
            kinds[kick["kind"]].append(kick)
        return sorted(((kind, _line(kicks)) for kind, kicks in kinds.items()), key=lambda item: -item[1]["n"])


def _line(kicks):
    n = len(kicks)
    games = defaultdict(lambda: [0.0, 0])
    for kick in kicks:
        games[kick["match_id"]][0] += kick["above"]
        games[kick["match_id"]][1] += 1
    games = {match_id: tuple(tally) for match_id, tally in games.items()}
    level = {match_id: (0.0, count) for match_id, (_, count) in games.items()}
    total = sum(kick["above"] for kick in kicks)
    return {
        "player_id": kicks[-1]["player_id"], "player": kicks[-1]["player"], "team_id": kicks[-1]["team_id"],
        "n": n, "games": len(games), "rating": 10 * total / n,
        "won": sum(kick["won"] or 0 for kick in kicks) / n, "expected_won": sum(kick["expected_won"] for kick in kicks) / n,
        "expected": sum(kick["expected"] for kick in kicks) / n,
        "pressed": sum(kick["pressure"] in ("Close", "Contact") for kick in kicks) / n,
        "proven": enough(games, level) and beats_luck(games, level),
    }
