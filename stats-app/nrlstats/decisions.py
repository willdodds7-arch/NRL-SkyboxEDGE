"""What teams do on the last tackle, and what each choice is worth.

Every last tackle is put into one of three choices. In each part of the field, the
average of what followed (see value.py) says what that choice was worth there.
A choice is only called better when there are enough plays of both, from enough
games, and luck would produce the gap in fewer than 1 in 100 comparisons.
Every other time the page says it is too close to call.

A team's cost is what it gave up by picking a choice that is clearly worse where it
was standing. It uses averages and not how the play turned out, so a bad choice that
came off still counts as a bad choice.

LIMIT. Teams run when they can see a chance. Part of what makes running look good is
that chance and not the choice, and the plays cannot separate the two.
"""

from collections import defaultdict
from dataclasses import dataclass

from .findings import beats_luck, enough
from .value import IN_ROUNDS, LAST_TACKLE

RUN, ATTACK, TERRITORY = "Run or pass", "Attacking kick", "Kick for territory"
CHOICES = [RUN, ATTACK, TERRITORY]
TERRITORY_KINDS = ("Clearing", "40/20 attempt")
ZONES = [(0, 20, "Own 0–20"), (20, 40, "Own 20–40"), (40, 60, "Halfway 40–60"), (60, 80, "Their 40–20"),
         (80, 90, "Their 20–10"), (90, 101, "Their last 10")]


@dataclass(frozen=True)
class Play:
    row: dict
    zone: int
    choice: str
    after: float


@dataclass(frozen=True)
class Cell:
    """One choice in one part of the field: {match: (points, plays)}."""
    games: dict

    @property
    def n(self):
        return sum(n for _, n in self.games.values())

    @property
    def worth(self):
        return sum(total for total, _ in self.games.values()) / self.n if self.n else None


class Guide:
    """What each choice is worth, from every team's last tackles in the season."""

    def __init__(self, db, season, first=0, last=10_000):
        self.plays = _last_tackles(db, season, first, last)
        found = defaultdict(lambda: defaultdict(lambda: [0.0, 0]))
        for play in self.plays:
            tally = found[play.zone, play.choice][play.row["match_id"]]
            tally[0] += play.after
            tally[1] += 1
        self.cells = {(zone, choice): Cell({k: tuple(v) for k, v in found[zone, choice].items()})
                      for zone in range(len(ZONES)) for choice in CHOICES}
        self.zones = [self._zone(number) for number in range(len(ZONES))]

    def _zone(self, number):
        cells = {choice: self.cells[number, choice] for choice in CHOICES}
        known = {choice: cell for choice, cell in cells.items() if enough(cell.games, cell.games)}
        best = max(known, key=lambda choice: known[choice].worth, default=None)
        worse = {choice for choice, cell in known.items()
                 if choice != best and beats_luck(known[best].games, cell.games)}
        total = sum(cell.n for cell in cells.values())
        return {"label": ZONES[number][2], "cells": cells, "known": set(known), "best": best, "worse": worse,
                "n": total, "proven": bool(worse) and len(worse) == len(known) - 1}

    def cost(self, play):
        """Points given up by this choice, or 0 where no other is clearly better."""
        zone = self.zones[play.zone]
        if play.choice not in zone["worse"]:
            return 0.0
        return zone["cells"][zone["best"]].worth - zone["cells"][play.choice].worth

    def teams(self, first, last):
        """Each team's last tackles in these rounds: how often it took each choice, and the cost per game."""
        lines = {}
        for play in self.plays:
            if not first <= play.row["round"] <= last:
                continue
            line = lines.setdefault(play.row["team_id"], {
                "n": 0, "games": set(), "cost": 0.0, "worse": 0, "choices": dict.fromkeys(CHOICES, 0)})
            cost = self.cost(play)
            line["n"] += 1
            line["games"].add(play.row["match_id"])
            line["cost"] += cost
            line["worse"] += cost > 0
            line["choices"][play.choice] += 1
        for line in lines.values():
            line["per_game"] = line["cost"] / len(line["games"])
        return sorted(lines.items(), key=lambda item: item[1]["per_game"])

    def costly(self, team, first, last, limit=12):
        """The latest plays where another choice is worth clearly more, dearest first."""
        found = [(self.cost(play), play) for play in self.plays
                 if first <= play.row["round"] <= last and team in (None, play.row["team_id"])]
        found = [(cost, play, self.zones[play.zone]["best"]) for cost, play in found if cost > 0]
        return sorted(found, key=lambda item: (-item[0], -item[1].row["round"], item[1].row["play_id"]))[:limit]


def _last_tackles(db, season, first, last):
    marks = ", ".join("?" * len(TERRITORY_KINDS))
    rows = db.execute(
        "SELECT p.play_id, p.match_id, p.team_id, p.clock, p.x, p.worth_after, p.score_for, p.score_against, p.result,"
        " p.owner_did, m.round, CASE WHEN m.home_team_id = p.team_id THEN m.away_team_id ELSE m.home_team_id END AS opponent_id,"
        " (SELECT name FROM players WHERE player_id = p.owner_id) AS player,"
        " SUM(a.type = 'kick') AS kicks,"
        f" SUM(a.type = 'kick' AND a.kind IN ({marks})) AS long_kicks,"
        " SUM(a.type = 'run' AND a.team_id = p.team_id) AS runs, SUM(a.type = 'pass') AS passes,"
        " SUM(a.type IN ('goal', 'restart')) AS other"
        " FROM plays p JOIN matches m USING (match_id) JOIN play_actions a USING (play_id)"
        f" WHERE {IN_ROUNDS} AND p.tackle = ? AND p.worth_after IS NOT NULL AND p.x IS NOT NULL"
        " GROUP BY p.play_id ORDER BY m.round, p.match_id, p.number",
        [*TERRITORY_KINDS, season, first, last, LAST_TACKLE]).fetchall()
    found = []
    for row in rows:
        if row["other"]:
            continue  # a shot at goal is a different question
        if row["kicks"]:
            choice = TERRITORY if row["long_kicks"] else ATTACK
        elif row["runs"] or row["passes"] > 1:
            choice = RUN
        else:
            continue  # lost before anyone could see what was planned
        x = max(0, min(100, row["x"]))
        zone = next(number for number, (low, high, _) in enumerate(ZONES) if low <= x < high)
        found.append(Play(row, zone, choice, row["worth_after"]))
    return found
