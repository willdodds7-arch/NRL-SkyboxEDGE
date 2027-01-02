"""How much heat a defence puts on the ball, and which errors it forced.

Every pass and general play kick is given the pressure its player was under: none, near, close or
contact (the distances are in actions.py). Each level is worth points, using the scale
Champion Data uses for AFL as a starting point. A rating is the average, times 100. So 0 means nobody was
ever near, and 375 would be contact every time.

Passes from dummy half are left out, because the markers always stand there.

An error is forced when whoever tagged the play said so, or when a defender was close
or in contact. Unforced means nobody was.
"""

from collections import defaultdict

from .actions import ACTIONS, FORCED, FORCED_SQL, PRESSURE, PRESSURE_SQL
from .explorer import FROM, OPPONENT
from .value import IN_ROUNDS

POINTS = {"None": 0, "Near": 1.2, "Close": 2.25, "Contact": 3.75}  # AFL: chasing and corralling, closing, physical
POINTS_SQL = f"CASE ({PRESSURE_SQL}) " + " ".join(f"WHEN '{key}' THEN {value}" for key, value in POINTS.items()) + " END"
TOUCH = "(a.type = 'kick' OR (a.type = 'pass' AND COALESCE(a.kind, '') <> 'Dummy half'))"
WRONG = f"(a.type = 'pass' AND ({ACTIONS['pass'].marked}))"
WHERE = f"WHERE {IN_ROUNDS} AND {TOUCH} AND ({PRESSURE_SQL}) IS NOT NULL"
BLOCKS = 8  # ten minutes each


def _values(filters):
    return [filters.season, filters.first_round, filters.last_round]


def levels(db, filters):
    """What happens at each level of pressure, for all teams."""
    rows = {row["level"]: row for row in db.execute(
        f"SELECT ({PRESSURE_SQL}) AS level, SUM(a.type = 'pass') AS passes, SUM({WRONG}) AS wrong,"
        f" SUM(a.type = 'kick') AS kicks, SUM(a.type = 'kick' AND ({ACTIONS['kick'].marked})) AS won"
        f" {FROM} {WHERE} GROUP BY 1", _values(filters))}
    return [(level, POINTS[level], rows.get(level)) for level in PRESSURE]


def teams(db, filters):
    """Each team's rating with and without the ball, and errors per game by whether they were forced."""
    lines = defaultdict(lambda: {"applied": None, "faced": None, **{f"own {key}": 0 for key in FORCED},
                                 **{f"theirs {key}": 0 for key in FORCED}})
    for name, column in (("applied", OPPONENT), ("faced", "a.team_id")):
        for row in db.execute(f"SELECT {column} AS team, 100 * AVG({POINTS_SQL}) AS rating, COUNT(*) AS n {FROM} {WHERE}"
                              " GROUP BY 1", _values(filters)):
            lines[row["team"]][name] = row["rating"]
    games = dict(db.execute(
        f"SELECT team, COUNT(*) FROM (SELECT DISTINCT p.match_id, p.team_id AS team FROM plays p JOIN matches m USING (match_id)"
        f" WHERE {IN_ROUNDS}) GROUP BY 1", _values(filters)).fetchall())
    for name, column in (("own", "a.team_id"), ("theirs", OPPONENT)):
        for row in db.execute(f"SELECT {column} AS team, ({FORCED_SQL}) AS forced, COUNT(*) AS n {FROM}"
                              f" WHERE {IN_ROUNDS} AND a.type = 'error' GROUP BY 1, 2", _values(filters)):
            if row["team"] in games:
                lines[row["team"]][f"{name} {row['forced']}"] = row["n"] / games[row["team"]]
    return sorted(lines.items(), key=lambda item: -(item[1]["applied"] or 0))


def through_the_match(db, filters):
    """The rating in each 10 minutes: {block: (rating, touches)}, by the filtered team or by everyone."""
    clause, values = (f" AND {OPPONENT} = ?", [filters.team]) if filters.team else ("", [])
    return {row["block"]: (row["rating"], row["n"]) for row in db.execute(
        f"SELECT MIN(p.clock / 600, {BLOCKS - 1}) AS block, 100 * AVG({POINTS_SQL}) AS rating, COUNT(*) AS n"
        f" {FROM} {WHERE}{clause} GROUP BY 1", [*_values(filters), *values])}


def defenders(db, filters, limit=10):
    """Who puts the most pressure on, in points per game. Needs a source that names the nearest defender."""
    clause, values = (f" AND {OPPONENT} = ?", [filters.team]) if filters.team else ("", [])
    return db.execute(
        f"SELECT a.closest_player_id AS id, n.name, {OPPONENT} AS team_id, SUM({POINTS_SQL}) AS points,"
        f" SUM(({PRESSURE_SQL}) IN ('Close', 'Contact')) AS close,"
        f" SUM(({PRESSURE_SQL}) IN ('Close', 'Contact') AND {WRONG}) AS wrong,"
        f" (SELECT COUNT(DISTINCT s.match_id) FROM player_match_stats s JOIN matches q USING (match_id)"
        f"  WHERE s.player_id = a.closest_player_id AND q.season = m.season AND q.round BETWEEN ? AND ?) AS games"
        f" {FROM} JOIN players n ON n.player_id = a.closest_player_id {WHERE}{clause}"
        f" GROUP BY 1, 2, 3 ORDER BY points / games DESC LIMIT ?",
        [filters.first_round, filters.last_round, *_values(filters), *values, limit]).fetchall()


def unforced(db, filters, limit=10):
    """Players with the most unforced errors."""
    clause, values = (" AND a.team_id = ?", [filters.team]) if filters.team else ("", [])
    return db.execute(
        f"SELECT a.player_id AS id, n.name, a.team_id, COUNT(*) AS n, SUM(({FORCED_SQL}) = 'Unforced') AS unforced"
        f" {FROM} JOIN players n ON n.player_id = a.player_id WHERE {IN_ROUNDS} AND a.type = 'error'{clause}"
        f" GROUP BY 1, 2, 3 HAVING unforced > 0 ORDER BY unforced DESC, n, n.name LIMIT ?",
        [*_values(filters), *values, limit]).fetchall()
