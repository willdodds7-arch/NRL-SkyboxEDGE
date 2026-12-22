"""Finds the plays that unfolded most like one play.

Only plays with the same call are compared (looks.py says what a call is), and a kick only with
the same kind of kick. They must also have started in about the same place. What is left is
ranked by two gaps, both in metres from the ruck, so where on the field it happened is set aside:

- the path gap: how far apart the ball was, at evenly spaced points along its path
- the line-up gap: how far apart the attackers stood just before the ball left dummy half, matched
  from left to right. It is left out for every play when the first play has no positions.

The rank is the average of the gaps. It says how alike two plays looked, not whether they were the same plan.
"""

from dataclasses import dataclass
from math import dist, hypot
from statistics import median

from .looks import unpack

UPFIELD, ACROSS = 20, 12  # metres; how near the ruck must have been
POINTS = 12  # compared along each path
SHOWN = 15
OPPONENT = "CASE WHEN m.home_team_id = p.team_id THEN m.away_team_id ELSE m.home_team_id END"


@dataclass(frozen=True)
class Match:
    row: dict
    path: list
    path_gap: float
    line_up_gap: float | None

    @property
    def gap(self):
        return self.path_gap if self.line_up_gap is None else (self.path_gap + self.line_up_gap) / 2


def ball_path(play, actions):
    """Where the ball went, as [(x, y)], from one play's own passes, runs and kicks in order."""
    path = [(play["x"], play["y"])]
    for action in actions:
        for spot in ((action["x"], action["y"]), (action["end_x"], action["end_y"])):
            if None not in spot and spot != path[-1]:
                path.append(spot)
    return path


def paths(db, rows):
    """{play_id: path} for these plays."""
    moves, ids = {row["play_id"]: [] for row in rows}, [row["play_id"] for row in rows]
    for start in range(0, len(ids), 500):  # SQLite limits how many values one query can take
        some = ids[start:start + 500]
        for action in db.execute(
                "SELECT a.play_id, a.x, a.y, a.end_x, a.end_y FROM play_actions a JOIN plays p USING (play_id)"
                " WHERE a.team_id = p.team_id AND a.type IN ('pass', 'run', 'kick')"
                f" AND a.play_id IN ({', '.join('?' * len(some))}) ORDER BY a.play_id, a.number", some):
            moves[action["play_id"]].append(action)
    return {row["play_id"]: ball_path(row, moves[row["play_id"]]) for row in rows}


def along(path, points=POINTS):
    """Evenly spaced spots along a path, measured from where it starts."""
    x, y = path[0]
    path = [(a - x, b - y) for a, b in path]
    legs = [dist(a, b) for a, b in zip(path, path[1:])]
    total, spots, leg, done = sum(legs), [], 0, 0.0
    if not total:
        return [(0.0, 0.0)] * points
    for number in range(1, points + 1):
        target = total * number / points
        while leg < len(legs) - 1 and done + legs[leg] < target:
            done += legs[leg]
            leg += 1
        part = min(1, (target - done) / legs[leg]) if legs[leg] else 0
        (ax, ay), (bx, by) = path[leg], path[leg + 1]
        spots.append((ax + part * (bx - ax), ay + part * (by - ay)))
    return spots


def _line_up(play):
    """The attackers from left to right, measured from the ruck."""
    return sorted((y - play["y"], x - play["x"]) for x, y in unpack(play["attack"]).values())


def _apart(one, two):
    return sum(hypot(a[0] - b[0], a[1] - b[1]) for a, b in zip(one, two)) / len(one)


def look(db, play_id):
    """The play with its call, or None when it did not start from dummy half."""
    return db.execute(
        f"SELECT p.*, l.call, l.kick_kind, f.attack, m.round, m.season, {OPPONENT} AS opponent_id FROM plays p"
        " JOIN looks l USING (play_id) JOIN matches m USING (match_id) LEFT JOIN formations f USING (play_id)"
        " WHERE p.play_id = ? AND p.x IS NOT NULL AND p.y IS NOT NULL", [play_id]).fetchone()


def find(db, play, filters, team=None):
    """(the closest plays, how many were compared, the middle gap among them, this play's own path)."""
    rows = db.execute(
        f"SELECT p.*, l.call, l.kick_kind, f.attack, m.round, m.season, {OPPONENT} AS opponent_id FROM looks l"
        " JOIN plays p USING (play_id) JOIN matches m USING (match_id) LEFT JOIN formations f USING (play_id)"
        " WHERE l.call = ? AND l.kick_kind IS ? AND p.play_id <> ? AND ABS(p.x - ?) <= ? AND ABS(p.y - ?) <= ?"
        " AND m.season = ? AND m.round BETWEEN ? AND ? AND (? IS NULL OR p.team_id = ?)",
        [play["call"], play["kick_kind"], play["play_id"], play["x"], UPFIELD, play["y"], ACROSS,
         filters.season, filters.first_round, filters.last_round, team, team]).fetchall()
    went, stood = paths(db, [play, *rows]), _line_up(play)
    here, found = along(went[play["play_id"]]), []
    for row in rows:
        line_up = _line_up(row) if stood else []
        if stood and len(line_up) != len(stood):
            continue  # a man in the bin, or no positions: the two gaps would not be comparable
        path = went[row["play_id"]]
        found.append(Match(row, path, _apart(here, along(path)), _apart(stood, line_up) if stood else None))
    found.sort(key=lambda match: match.gap)
    return found[:SHOWN], len(found), median(match.gap for match in found) if found else None, went[play["play_id"]]
