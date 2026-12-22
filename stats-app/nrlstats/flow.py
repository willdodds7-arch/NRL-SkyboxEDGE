"""Who was on top through a match, minute by minute.

The line adds up the points gained and lost on each play (see value.py), for the home team
less the away team. Older plays fade: they count half as much every FADE seconds. One
play counts for no more than MOST points, so a try from nowhere lifts the line without
hiding what came before and after it. Each half starts from level.
"""

from .value import HALF

FADE = 240
MOST = 1.5
BLOCK = 5  # minutes in one swing


def line(plays, home):
    """[(minute, value)] at the end of each minute. Above zero, the home team was on top."""
    length = max(80, max((play["clock"] for play in plays), default=0) // 60 + 1)
    found = []
    for minute in range(1, length + 1):
        now, half = minute * 60, min((minute * 60 - 1) // HALF, 2)
        total = 0.0
        for play in plays:
            if play["clock"] < now and min(play["clock"] // HALF, 2) == half:
                total += _for_home(play, home, MOST) * 0.5 ** ((now - play["clock"]) / FADE)
        found.append((minute, total))
    return found


def swings(plays, home, limit=5):
    """The blocks of BLOCK minutes that changed the most, largest first: (block, points for the home team)."""
    blocks = {}
    for play in plays:
        block = play["clock"] // (60 * BLOCK)
        blocks[block] = blocks.get(block, 0) + _for_home(play, home)
    return sorted(blocks.items(), key=lambda item: -abs(item[1]))[:limit]


def _for_home(play, home, most=None):
    gained = play["gained"] if play["team_id"] == home else -play["gained"]
    return gained if most is None else max(-most, min(most, gained))


def plays(db, match_id):
    return db.execute(
        "SELECT clock, team_id, worth_after - worth AS gained FROM plays"
        " WHERE match_id = ? AND worth_after IS NOT NULL ORDER BY number", [match_id]).fetchall()


def events(db, match_id):
    """What to mark under the line: (label, [(team, clock, play id or None, words)])."""
    def found(where):
        return [(row["team_id"], row["clock"], row["play_id"], row["name"] or "") for row in db.execute(
            "SELECT a.team_id, p.clock, p.play_id, n.name FROM play_actions a JOIN plays p USING (play_id)"
            f" LEFT JOIN players n ON n.player_id = a.player_id WHERE p.match_id = ? AND {where}"
            " ORDER BY p.number, a.number", [match_id])]
    changes = [(row["team_id"], row["seconds_on"], None, f"{row['name']} came on") for row in db.execute(
        "SELECT s.team_id, x.seconds_on, n.name FROM spells x JOIN players n USING (player_id)"
        " JOIN player_match_stats s USING (match_id, player_id)"
        " WHERE x.match_id = ? AND x.seconds_on NOT IN (0, ?) ORDER BY 2", [match_id, HALF])]
    return [("Tries", found("a.outcome = 'Try'")), ("Errors", found("a.type = 'error'")),
            ("Penalties given away", found("a.type = 'penalty'")), ("Interchanges", changes)]
