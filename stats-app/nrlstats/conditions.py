"""How matches differ with the weather, the crowd and the referee.

These are averages of matches, side by side. They do not say that one thing caused another:
big crowds, for example, go to matches between good teams.
"""

from dataclasses import dataclass

FEWEST = 6  # matches in a group before its averages say much


@dataclass(frozen=True)
class Group:
    label: str
    matches: int
    points: float  # both teams together, a match
    margin: float
    home_wins: float  # percent
    errors: float | None
    penalties: float | None
    restarts: float | None

    @property
    def is_small(self):
        return self.matches < FEWEST


BANDS = {
    "Rain during the match": ("rain", [("None", None, 0.1), ("Up to 2 mm", 0.1, 2), ("More than 2 mm", 2, None)]),
    "Temperature at kick-off": ("temperature", [("Under 12 °C", None, 12), ("12 to 18 °C", 12, 18), ("18 to 24 °C", 18, 24), ("24 °C or more", 24, None)]),
    "Wind": ("wind", [("Under 10 km/h", None, 10), ("10 to 20 km/h", 10, 20), ("20 km/h or more", 20, None)]),
    "Crowd": ("attendance", [("Under 12,000", None, 12_000), ("12,000 to 20,000", 12_000, 20_000), ("20,000 to 30,000", 20_000, 30_000),
                             ("30,000 or more", 30_000, None)]),
}


def games(db, filters, team_id=None):
    """One row per match, with both teams' errors, penalties and set restarts added together."""
    own = "AND ? IN (m.home_team_id, m.away_team_id)" if team_id else ""
    return db.execute(
        f"""
        SELECT m.*, (SELECT SUM(errors) FROM player_match_stats s WHERE s.match_id = m.match_id) AS errors,
               (SELECT SUM(penalties_conceded) FROM player_match_stats s WHERE s.match_id = m.match_id) AS penalties,
               (SELECT NULLIF(SUM(type = 'Set restart'), 0) FROM match_events e WHERE e.match_id = m.match_id) AS restarts
        FROM matches m WHERE m.season = ? AND m.round BETWEEN ? AND ? {own}
        """,
        [filters.season, filters.first_round, filters.last_round, *([team_id] if team_id else [])]).fetchall()


def bands(rows):
    """{heading: [Group]} for the weather and the crowd, without any that the source does not record."""
    found = {}
    for heading, (column, limits) in BANDS.items():
        known = [row for row in rows if row[column] is not None]
        groups = [_group(label, [row for row in known if (low is None or row[column] >= low) and (high is None or row[column] < high)])
                  for label, low, high in limits]
        if known:
            found[heading] = [group for group in groups if group]
    return found


def by_name(rows, column):
    """[Group] for each referee or ground, busiest first."""
    names = {}
    for row in rows:
        if row[column]:
            names.setdefault(row[column], []).append(row)
    return sorted((_group(name, held) for name, held in names.items()), key=lambda group: (-group.matches, group.label))


def crowds(rows):
    """[(team id, home matches, average crowd, biggest crowd)], biggest average first."""
    held = {}
    for row in rows:
        if row["attendance"] and row["stage"] == "regular":
            held.setdefault(row["home_team_id"], []).append(row["attendance"])
    return sorted(((team, len(each), sum(each) / len(each), max(each)) for team, each in held.items()), key=lambda row: -row[2])


def _group(label, rows):
    if not rows:
        return None

    def average(column):
        known = [row[column] for row in rows if row[column] is not None]
        return sum(known) / len(known) if known else None
    return Group(
        label, len(rows), sum(row["home_score"] + row["away_score"] for row in rows) / len(rows),
        sum(abs(row["home_score"] - row["away_score"]) for row in rows) / len(rows),
        100 * sum(row["home_score"] > row["away_score"] for row in rows) / len(rows),
        average("errors"), average("penalties"), average("restarts"))
