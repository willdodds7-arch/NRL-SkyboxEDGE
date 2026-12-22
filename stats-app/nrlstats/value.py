"""What each play was worth, in points.

THE IDEA. A tackle count and a place on the field are worth something: the average
of what the next score is from there, up to half time or full time. A score by the
team with the ball counts for it, and one by the other team counts against it. So a
first tackle near the other line is worth a few points, and a last tackle on your
own line can be worth less than zero.

A play is then worth the difference it made: what the next situation is worth, plus
any points scored, minus what the play started with.

HOW IT IS WORKED OUT. Each situation is a tackle and a 5 metre strip. Its value is the
average, over every play from there, of the points scored plus the value of the
situation that followed, with the sign turned round when the ball changed hands.
That defines every value in terms of the others, so they are worked out by going
round until they settle. Neighbouring strips are averaged together, to smooth out luck.

LIMITS. It knows only the tackle, the distance to the line and who has the ball. Side of
the field, the score, time left and who is playing are all ignored.
"""

from collections import defaultdict
from math import exp

TRY_POINTS = 5.5  # 4, plus 2 for the three conversions in four that go over
LAST_TACKLE = 6
STRIP = 5  # metres
STRIPS = 100 // STRIP
SMOOTH = 7.5  # metres; how far a strip borrows from its neighbours
NEXT_TACKLE = 0.05  # and how much from the tackles either side
HALF = 2400

ERROR, PENALTY, KICK, RUN = "error", "penalty", "kick", "run"


def add_values(db):
    """Fills field_values, and the value columns of plays."""
    chain = _chain(db)
    if not chain:
        return
    values, counts = _fit(chain)
    db.executemany("INSERT INTO field_values VALUES (?, ?, ?, ?)", [
        (tackle, strip, values[tackle, strip], counts[tackle, strip]) for tackle, strip in sorted(values)])
    owners = _owners(db)
    updates = []
    for play_id, state, points, after, sign, ended in chain:
        if after is not None:
            worth = points + sign * values[after]
        else:
            worth = points if ended else None  # nothing follows the last play of a half
        updates.append((values[state], worth, *owners.get(play_id, (None, None)), play_id))
    db.executemany("UPDATE plays SET worth = ?, worth_after = ?, owner_id = ?, owner_did = ? WHERE play_id = ?", updates)


def state(tackle, x):
    """The situation a play starts in. Tackle 0, after a 20 m tap, counts as the first."""
    return min(max(tackle or 1, 1), LAST_TACKLE), min(max(int(x // STRIP), 0), STRIPS - 1)


def _chain(db):
    """One entry per play that counts: (id, state, points, next state, sign, did it end in points).

    Kick-offs, drop-outs, touch finders and shots at goal are not situations of their
    own. What they led to is counted for the play before.
    """
    dead, points = set(), {}
    for play_id, kind, name, outcome, own in db.execute(
            "SELECT a.play_id, a.type, a.kind, a.outcome, a.team_id = p.team_id"
            " FROM play_actions a JOIN plays p USING (play_id)"
            " WHERE a.type IN ('restart', 'goal') OR a.outcome = 'Try'"):
        sign = 1 if own else -1
        if outcome == "Try":
            points[play_id] = sign * TRY_POINTS
        elif kind == "goal" and name == "Field goal":
            if outcome == "Goal":
                points[play_id] = sign
        else:
            dead.add(play_id)
            if name == "Penalty goal" and outcome == "Goal":
                points[play_id] = 2 * sign
    found = []
    last = None  # the play waiting to learn what followed it
    for play_id, match_id, team, clock, tackle, x, result in db.execute(
            "SELECT play_id, match_id, team_id, clock, tackle, x, result FROM plays ORDER BY match_id, number"):
        place = match_id, min(clock // HALF, 2)
        if play_id in dead:
            if last and last[1] == place and play_id in points:  # a penalty goal
                found.append((last[0], last[3], points[play_id] * (1 if team == last[2] else -1), None, 0, True))
                last = None
            continue
        if last:
            if last[1] != place:
                found.append((last[0], last[3], 0, None, 0, False))
            elif x is not None:
                found.append((last[0], last[3], 0, state(tackle, x), 1 if team == last[2] else -1, False))
            last = None
        if x is None:
            continue
        here = state(tackle, x)
        scored = points.get(play_id, TRY_POINTS if result == "Try" else 0)
        if scored:
            found.append((play_id, here, scored, None, 0, True))
        else:
            last = play_id, place, team, here
    if last:
        found.append((last[0], last[3], 0, None, 0, False))
    return found


def _fit(chain):
    states = [(tackle, strip) for tackle in range(1, LAST_TACKLE + 1) for strip in range(STRIPS)]
    counts = dict.fromkeys(states, 0)
    points, moves = defaultdict(float), defaultdict(lambda: defaultdict(int))
    for _, here, scored, after, sign, _ in chain:
        counts[here] += 1
        points[here] += scored
        if after is not None:
            moves[here][after] += sign
    near = {}
    for tackle, strip in states:
        weights = {}
        for other, there in states:
            share = 1 if other == tackle else NEXT_TACKLE if abs(other - tackle) == 1 else 0
            weight = share * exp(-0.5 * ((strip - there) * STRIP / SMOOTH) ** 2)
            if weight > 0.001 and counts[other, there]:
                weights[other, there] = weight
        total = sum(weight * counts[key] for key, weight in weights.items())
        near[tackle, strip] = [(key, weight / total) for key, weight in weights.items()] if total else []
    values = dict.fromkeys(states, 0.0)
    for _ in range(1000):
        sums = {key: points[key] + sum(n * values[after] for after, n in moves[key].items())
                for key in states if counts[key]}
        new = {key: sum(share * sums[there] for there, share in near[key]) for key in states}
        change = max(abs(new[key] - values[key]) for key in states)
        values = new
        if change < 1e-5:
            break
    return values, counts


def _owners(db):
    """Who each play is credited to, and for what: whoever made the error, was penalised or
    kicked the ball, or else ran it. Passers and defenders get no credit yet."""
    found = {}
    rank = {ERROR: 4, PENALTY: 3, KICK: 2, RUN: 1, "pass": 0}
    for play_id, kind, player_id, own in db.execute(
            "SELECT a.play_id, a.type, a.player_id, a.team_id = p.team_id FROM play_actions a JOIN plays p USING (play_id)"
            " WHERE a.type IN ('error', 'penalty', 'kick', 'run', 'pass') ORDER BY a.play_id, a.number"):
        if kind == ERROR and not own:
            continue  # a kick the other side dropped is still the kicker's
        if play_id not in found or rank[kind] >= rank[found[play_id][1]]:
            found[play_id] = player_id, kind
    return found


# --- questions the pages ask -------------------------------------------------

GAINED = "(p.worth_after - p.worth)"
IN_ROUNDS = "m.season = ? AND m.round BETWEEN ? AND ?"


def _rounds(filters):
    return [filters.season, filters.first_round, filters.last_round]


def has_values(db):
    return db.execute("SELECT 1 FROM field_values LIMIT 1").fetchone() is not None


def table(db):
    """{(tackle, strip): row} for the map of what each situation is worth."""
    return {(row["tackle"], row["strip"]): row for row in db.execute("SELECT * FROM field_values")}


def by_team(db, filters):
    """Points gained per game by each team with the ball, split by how each play ended, and given up without it."""
    rows = db.execute(
        f"SELECT p.team_id, CASE WHEN m.home_team_id = p.team_id THEN m.away_team_id ELSE m.home_team_id END AS other,"
        f" p.owner_did AS did, SUM({GAINED}) AS gained FROM plays p JOIN matches m USING (match_id)"
        f" WHERE {IN_ROUNDS} AND p.worth_after IS NOT NULL GROUP BY 1, 2, 3", _rounds(filters)).fetchall()
    games = dict(db.execute(
        f"SELECT p.team_id, COUNT(DISTINCT p.match_id) FROM plays p JOIN matches m USING (match_id)"
        f" WHERE {IN_ROUNDS} GROUP BY 1", _rounds(filters)).fetchall())
    teams = {team: defaultdict(float) for team in games}
    for row in rows:
        share = row["gained"] / games[row["team_id"]]
        teams[row["team_id"]][row["did"]] += share
        teams[row["team_id"]]["attack"] += share
        if row["other"] in teams:
            teams[row["other"]]["against"] += row["gained"] / games[row["other"]]
    for line in teams.values():
        line["net"] = line["attack"] - line["against"]
    return sorted(teams.items(), key=lambda item: -item[1]["net"])


def by_player(db, filters, limit=10):
    """Players by points gained on their runs, kicks and errors. A penalty that ends a play
    is usually against the other side, so penalties are left out."""
    clause, values = (" AND s.team_id = ?", [filters.team]) if filters.team else ("", [])
    return db.execute(
        f"SELECT p.owner_id AS id, n.name, s.team_id, SUM({GAINED}) AS gained, COUNT(*) AS n,"
        f" SUM(CASE WHEN p.owner_did = 'run' THEN {GAINED} ELSE 0 END) AS runs,"
        f" SUM(CASE WHEN p.owner_did = 'kick' THEN {GAINED} ELSE 0 END) AS kicks,"
        f" SUM(CASE WHEN p.owner_did = 'error' THEN {GAINED} ELSE 0 END) AS errors,"
        f" COUNT(DISTINCT p.match_id) AS games"
        f" FROM plays p JOIN matches m USING (match_id) JOIN players n ON n.player_id = p.owner_id"
        f" JOIN player_match_stats s ON s.match_id = p.match_id AND s.player_id = p.owner_id AND s.team_id = p.team_id"
        f" WHERE {IN_ROUNDS}{clause} AND p.worth_after IS NOT NULL AND p.owner_did IN ('run', 'kick', 'error')"
        f" GROUP BY 1, 2, 3 ORDER BY gained DESC LIMIT ?", [*_rounds(filters), *values, limit]).fetchall()


def plays(db, filters, order="DESC", limit=8, match_id=None, seconds=None):
    """The plays that changed the most, up (DESC) or down (ASC). With `seconds`, a range of one
    match, in the order they happened."""
    clauses, values = [IN_ROUNDS, "p.worth_after IS NOT NULL"], _rounds(filters)
    if filters.team:
        clauses.append("p.team_id = ?")
        values.append(filters.team)
    if match_id:
        clauses.append("p.match_id = ?")
        values.append(match_id)
    if seconds:
        clauses.append("p.clock >= ? AND p.clock < ?")
        values += seconds
    ordered = "p.number" if seconds else f"gained {order}, p.play_id"
    return db.execute(
        f"SELECT p.*, {GAINED} AS gained, m.round, n.name AS player,"
        f" CASE WHEN m.home_team_id = p.team_id THEN m.away_team_id ELSE m.home_team_id END AS opponent_id,"
        f" (SELECT kind FROM play_actions a WHERE a.play_id = p.play_id AND a.type = p.owner_did"
        f"  AND a.player_id = p.owner_id ORDER BY a.number DESC LIMIT 1) AS kind,"
        f" (SELECT outcome FROM play_actions a WHERE a.play_id = p.play_id AND a.type = p.owner_did"
        f"  AND a.player_id = p.owner_id ORDER BY a.number DESC LIMIT 1) AS outcome,"
        # A shot at goal counts for the penalty that won it, so say how it went.
        f" (SELECT a.outcome FROM plays f JOIN play_actions a ON a.play_id = f.play_id"
        f"  WHERE p.owner_did = 'penalty' AND f.match_id = p.match_id AND f.number = p.number + 1"
        f"  AND a.type = 'goal' AND a.kind = 'Penalty goal' LIMIT 1) AS shot"
        f" FROM plays p JOIN matches m USING (match_id) LEFT JOIN players n ON n.player_id = p.owner_id"
        f" WHERE {' AND '.join(clauses)} ORDER BY {ordered} LIMIT ?", [*values, limit]).fetchall()
