"""Read-only queries. All values are bound parameters; the only SQL built from
text comes from the definitions in stats.py, never from a request."""

from bisect import bisect_left, bisect_right
from dataclasses import dataclass, replace

from .stats import RAW_STATS, STATS, TEAM_STATS, aggregate_sql


@dataclass(frozen=True)
class Filters:
    season: int
    first_round: int
    last_round: int
    team: str | None = None
    position: str | None = None

    def only_rounds(self):
        return replace(self, team=None, position=None)


# For web.py's team_rows, which puts them in the order played for. SQLite adds up rows in no set order.
TEAMS_PLAYED_FOR = "GROUP_CONCAT(m.date || ' ' || s.team_id)"


def _where(filters, **extra):
    """WHERE clause for player_match_stats `s` joined to matches `m`."""
    clauses = ["m.season = ?", "m.round BETWEEN ? AND ?"]
    values = [filters.season, filters.first_round, filters.last_round]
    chosen = {"s.team_id": filters.team, "s.position": filters.position}
    chosen.update({f"s.{column}": value for column, value in extra.items()})
    for column, value in chosen.items():
        if value is not None:
            clauses.append(f"{column} = ?")
            values.append(value)
    return " AND ".join(clauses), values


FROM = "FROM player_match_stats s JOIN matches m USING (match_id)"
OPPONENT = "CASE WHEN m.home_team_id = s.team_id THEN m.away_team_id ELSE m.home_team_id END"


def source(db):
    return db.execute("SELECT * FROM source").fetchone()


def seasons(db):
    """Newest first, with the first and last round of each."""
    return db.execute(
        "SELECT season, MIN(round) AS first_round, MAX(round) AS last_round"
        " FROM matches GROUP BY season ORDER BY season DESC"
    ).fetchall()


def teams(db):
    return db.execute("SELECT * FROM teams ORDER BY name").fetchall()


def team(db, team_id):
    return db.execute("SELECT * FROM teams WHERE team_id = ?", [team_id]).fetchone()


def player(db, player_id):
    return db.execute("SELECT * FROM players WHERE player_id = ?", [player_id]).fetchone()


def leaderboard(db, filters, stat, mode, by="players", min_games=1, limit=50, offset=0):
    """Ranked rows and the number that qualify.

    `by` is players, teams, or conceded: what each team's opponents did to it.
    """
    where, values = _where(filters)
    having = "HAVING value IS NOT NULL AND games >= ?"
    values.append(min_games)
    if stat.min_volume:
        having += f" AND SUM({stat.per}) >= ? * games"
        values.append(stat.min_volume)
    entity, name, join = {
        "players": ("s.player_id", "p.name", "JOIN players p USING (player_id)"),
        "teams": ("s.team_id", "t.name", "JOIN teams t USING (team_id)"),
        "conceded": (OPPONENT, "t.name", f"JOIN teams t ON t.team_id = {OPPONENT}"),
    }[by]
    ranked = f"""
        SELECT {entity} AS id, {name} AS name,
               COUNT(DISTINCT s.match_id) AS games,
               {TEAMS_PLAYED_FOR} AS team_ids,
               {aggregate_sql(stat, mode)} AS value
        {FROM} {join} WHERE {where} GROUP BY {entity} {having}
    """
    rows = db.execute(
        f"SELECT *, RANK() OVER (ORDER BY value DESC) AS rank, COUNT(*) OVER () AS total"
        f" FROM ({ranked}) ORDER BY rank, name, id LIMIT ? OFFSET ?",
        [*values, limit, offset],
    ).fetchall()
    return rows, rows[0]["total"] if rows else 0


def player_list(db, filters, search="", limit=50, offset=0):
    where, values = _where(filters)
    if search:
        escaped = search.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_")
        where += " AND p.name LIKE ? ESCAPE '\\'"
        values.append(f"%{escaped}%")
    rows = db.execute(
        f"""
        SELECT s.player_id AS id, p.name, COUNT(*) AS games,
               {TEAMS_PLAYED_FOR} AS team_ids,
               GROUP_CONCAT(DISTINCT s.position) AS positions,
               SUM(s.tries) AS tries, {aggregate_sql(STATS['points'], 'total')} AS points,
               {aggregate_sql(STATS['run_metres'], 'game')} AS run_metres,
               {aggregate_sql(STATS['tackles'], 'game')} AS tackles,
               COUNT(*) OVER () AS total
        {FROM} JOIN players p USING (player_id)
        WHERE {where} GROUP BY s.player_id ORDER BY p.name, s.player_id LIMIT ? OFFSET ?
        """,
        [*values, limit, offset],
    ).fetchall()
    return rows, rows[0]["total"] if rows else 0


def summary(db, filters, stats_and_modes, **extra):
    """One row of aggregates for a single player or team."""
    where, values = _where(filters, **extra)
    columns = ", ".join(
        f"{aggregate_sql(STATS[key], mode)} AS {key}" for key, mode in stats_and_modes
    )
    return db.execute(
        f"SELECT COUNT(DISTINCT s.match_id) AS games, {columns} {FROM} WHERE {where}", values
    ).fetchone()


def player_log(db, filters, player_id):
    where, values = _where(filters, player_id=player_id)
    return db.execute(
        f"""
        SELECT s.*, m.round, m.stage, m.date, m.home_score, m.away_score,
               m.home_team_id = s.team_id AS at_home,
               {OPPONENT} AS opponent_id,
               {STATS['points'].value} AS points
        {FROM} WHERE {where} ORDER BY m.round, m.date
        """,
        values,
    ).fetchall()


def player_seasons(db, player_id):
    columns = ", ".join(
        f"{aggregate_sql(STATS[key], mode)} AS {key}"
        for key, mode in (("tries", "total"), ("points", "total"), ("try_assists", "total"),
                          ("run_metres", "game"), ("tackles", "game"), ("tackle_efficiency", "total"))
    )
    return db.execute(
        f"""
        SELECT m.season, COUNT(*) AS games, {TEAMS_PLAYED_FOR} AS team_ids, {columns}
        {FROM} WHERE s.player_id = ? GROUP BY m.season ORDER BY m.season DESC
        """,
        [player_id],
    ).fetchall()


def main_position(db, filters, player_id):
    """The position played most often within the filters."""
    where, values = _where(filters, player_id=player_id)
    row = db.execute(
        f"SELECT s.position {FROM} WHERE {where}"
        " GROUP BY s.position ORDER BY COUNT(*) DESC, s.position LIMIT 1",
        values,
    ).fetchone()
    return row["position"] if row else None


def position_ratings(db, filters, position, keys, min_games):
    """Rates everyone who has played `position` against each other, per game.

    Returns {player_id: {key: (value, rating)}}. The rating is the percentage of
    the other players beaten, so 100 is best, and statistics where low is good
    are turned around.
    """
    where, values = _where(replace(filters, team=None, position=position))
    columns = ", ".join(f"{aggregate_sql(STATS[key], 'game')} AS {key}" for key in keys)
    group = db.execute(
        f"SELECT s.player_id, {columns} {FROM} WHERE {where}"
        " GROUP BY s.player_id HAVING COUNT(*) >= ?",
        [*values, min_games],
    ).fetchall()
    ratings = {row["player_id"]: {} for row in group}
    for key in keys:
        known = sorted(row[key] for row in group if row[key] is not None)
        if len(known) < 2:
            continue
        for row in group:
            if row[key] is None:
                continue
            below = bisect_left(known, row[key])
            equal = bisect_right(known, row[key]) - below - 1  # not counting this player
            share = 100 * (below + equal / 2) / (len(known) - 1)
            rating = round(100 - share if STATS[key].lower_is_better else share)
            ratings[row["player_id"]][key] = row[key], rating
    return ratings


def position_use(db, filters, team_id):
    """Who a team has used in each position, most games first, then most recent."""
    where, values = _where(filters.only_rounds(), team_id=team_id)
    return db.execute(
        f"""
        SELECT s.player_id, p.name, p.height, p.weight, s.position, COUNT(*) AS games
        {FROM} JOIN players p USING (player_id) WHERE {where}
        GROUP BY s.player_id, s.position ORDER BY games DESC, MAX(m.round) DESC, p.name
        """,
        values,
    ).fetchall()


def team_ranks(db, filters, team_id, keys):
    """What a team does and concedes per game, each with its place in the league.

    First is always best for the team: making the most metres, conceding the
    fewest, making the fewest errors, forcing the most.
    """
    filters = filters.only_rounds()
    results = []
    for key in keys:
        stat, sides = STATS[key], {}
        for by in ("teams", "conceded"):
            rows, _ = leaderboard(db, filters, stat, "game", by=by, limit=1000)
            values = {row["id"]: row["value"] for row in rows}
            own = values.get(team_id)
            low_is_best = stat.lower_is_better == (by == "teams")
            better = [v for v in values.values() if own is not None and (v < own if low_is_best else v > own)]
            sides[by] = own, len(better) + 1 if own is not None else None
        results.append((stat, sides["teams"], sides["conceded"], len(values)))
    return results


def by_position(db, filters, team_id, keys, conceded=False):
    """What a team does from each position, or concedes to it, next to the league average.

    Both wingers count together, as do centres, props and so on. Returns
    {position: {key: (per game, percent above or below the league average, stands_out)}}.
    `stands_out` needs 15% more than average, and an average of at least 10 over the
    games played, and at least 4 games, so that one or two rare events are not called a pattern.
    """
    where, values = _where(filters.only_rounds())
    columns = ", ".join(f"{aggregate_sql(STATS[key], 'game')} AS {key}" for key in keys)
    side = OPPONENT if conceded else "s.team_id"
    results = {}
    for row in db.execute(
        f"""
        SELECT s.position, COUNT(DISTINCT s.match_id) AS games, {columns} {FROM}
        WHERE {where} AND {side} = ? GROUP BY s.position
        """,
        [*values, team_id],
    ):
        results[row["position"]] = dict(row)
    # Both sides of a match count, so the league average is per team per match.
    average_columns = ", ".join(
        f"SUM({STATS[key].value}) * 1.0 / NULLIF(COUNT(DISTINCT CASE WHEN {STATS[key].value}"
        f" IS NOT NULL THEN s.match_id || ' ' || s.team_id END), 0) AS {key}" for key in keys)
    for row in db.execute(
        f"SELECT s.position, {average_columns} {FROM} WHERE {where} GROUP BY s.position", values
    ):
        own = results.get(row["position"])
        if own:
            compared = {}
            for key in keys:
                change = None
                if own[key] is not None and row[key]:
                    change = round(100 * (own[key] / row[key] - 1))
                stands_out = change is not None and change >= 15 and row[key] * own["games"] >= 10 and own["games"] >= 4
                compared[key] = own[key], change, stands_out
            results[row["position"]] = compared
    return results


def has_stats(db):
    """Whether the source gives player statistics, and not only results."""
    return db.execute("SELECT 1 FROM player_match_stats LIMIT 1").fetchone() is not None


def has_conditions(db):
    """Whether the source gives the crowd, the referee or the weather of any match."""
    return db.execute("SELECT 1 FROM matches WHERE COALESCE(attendance, referee, temperature) IS NOT NULL LIMIT 1").fetchone() is not None


def recorded(db):
    """The statistics that the source gives, out of STATS."""
    given = {row[0] for row in db.execute("SELECT stat FROM recorded_stats")}
    held = {*RAW_STATS, "play_the_ball_seconds"}
    return {key: stat for key, stat in STATS.items()
            if ("play_the_ball_seconds" if key == "ruck_speed" else key if key in held else "tries") in given}


def add_recorded(db):
    """Saves which statistics the source gives at all, because finding out means reading every row."""
    keys = [*RAW_STATS, "play_the_ball_seconds"]
    row = db.execute(f"SELECT {', '.join(f'MAX({key} IS NOT NULL)' for key in keys)} FROM player_match_stats").fetchone()
    db.executemany("INSERT INTO recorded_stats VALUES (?)", [(key,) for key, is_given in zip(keys, row) if is_given])


def team_averages(db, filters, team_id):
    """[(stat, own average, place, opponents' average, place, teams)] for the figures that are kept for whole teams.
    First is always best for the team."""
    rows = team_games(db, filters, list(TEAM_STATS))
    by_match = {(row["match_id"], row["team_id"]): row for row in rows}
    found = []
    for key, stat in TEAM_STATS.items():
        own, against = {}, {}
        for row in rows:
            other = by_match[row["match_id"], row["opponent_id"]]
            if row[key] is not None:
                own.setdefault(row["team_id"], []).append(row[key])
            if other[key] is not None:
                against.setdefault(row["team_id"], []).append(other[key])
        cells = []
        for held, low_is_best in ((own, stat.lower_is_better), (against, not stat.lower_is_better)):
            averages = {team: sum(values) / len(values) for team, values in held.items()}
            if team_id not in averages:
                break
            mine = averages[team_id]
            cells += [mine, 1 + sum(value < mine if low_is_best else value > mine for value in averages.values())]
        if len(cells) == 4:
            found.append((stat, *cells, len(own)))
    return found


def match_teams(db, match_id):
    """{team id: its row of team_match_stats}"""
    return {row["team_id"]: row for row in db.execute("SELECT * FROM team_match_stats WHERE match_id = ?", [match_id])}


def team_games(db, filters, keys):
    """One row per team per match, oldest first, with that team's totals. The points are from the
    final score, so they are there even when the source has no player statistics."""
    columns = "".join(
        f", MAX({TEAM_STATS[key].value}) AS {key}" if key in TEAM_STATS else f", {aggregate_sql(STATS[key], 'total')} AS {key}"
        for key in keys if key != "points")
    return db.execute(
        f"""
        WITH sides AS (
            SELECT *, home_team_id AS team_id, away_team_id AS opponent_id, home_score AS scored, away_score AS conceded
            FROM matches
            UNION ALL
            SELECT *, away_team_id, home_team_id, away_score, home_score FROM matches
        )
        SELECT m.team_id, m.match_id, m.round, m.opponent_id, m.scored, m.conceded, m.scored AS points{columns}
        FROM sides m LEFT JOIN player_match_stats s ON s.match_id = m.match_id AND s.team_id = m.team_id
        LEFT JOIN team_match_stats t ON t.match_id = m.match_id AND t.team_id = m.team_id
        WHERE m.season = ? AND m.round BETWEEN ? AND ?
        GROUP BY m.match_id, m.team_id ORDER BY m.round, m.date, m.match_id
        """,
        [filters.season, filters.first_round, filters.last_round],
    ).fetchall()


def ladder(db, filters):
    """Regular-season table: 2 points for a win or a bye, 1 for a draw."""
    span = [filters.season, filters.first_round, filters.last_round]
    return db.execute(
        """
        WITH results AS (
            SELECT home_team_id AS team_id, home_score AS scored, away_score AS conceded
            FROM matches WHERE stage = 'regular' AND season = ? AND round BETWEEN ? AND ?
            UNION ALL
            SELECT away_team_id, away_score, home_score
            FROM matches WHERE stage = 'regular' AND season = ? AND round BETWEEN ? AND ?
        ), form AS (
            SELECT team_id, COUNT(*) AS played, SUM(scored > conceded) AS won,
                   SUM(scored = conceded) AS drawn, SUM(scored < conceded) AS lost,
                   SUM(scored) AS scored, SUM(conceded) AS conceded
            FROM results GROUP BY team_id
        ), rests AS (
            SELECT team_id, COUNT(*) AS byes FROM byes
            WHERE season = ? AND round BETWEEN ? AND ? GROUP BY team_id
        ), totals AS (
            SELECT t.*, COALESCE(played, 0) AS played, COALESCE(won, 0) AS won,
                   COALESCE(drawn, 0) AS drawn, COALESCE(lost, 0) AS lost,
                   COALESCE(byes, 0) AS byes, COALESCE(scored, 0) AS scored,
                   COALESCE(conceded, 0) AS conceded
            FROM teams t LEFT JOIN form USING (team_id) LEFT JOIN rests USING (team_id)
            WHERE played IS NOT NULL OR byes IS NOT NULL
        )
        SELECT *, scored - conceded AS difference, 2 * won + drawn + 2 * byes AS points
        FROM totals ORDER BY points DESC, difference DESC, scored DESC, name
        """,
        span * 3,
    ).fetchall()


def matches(db, filters, team_id=None):
    clause, values = "", [filters.season, filters.first_round, filters.last_round]
    if team_id:
        clause = "AND ? IN (home_team_id, away_team_id)"
        values.append(team_id)
    return db.execute(
        f"SELECT * FROM matches WHERE season = ? AND round BETWEEN ? AND ? {clause}"
        " ORDER BY round, date, match_id",
        values,
    ).fetchall()


def has_played(db, team_id):
    return db.execute("SELECT 1 FROM matches WHERE ? IN (home_team_id, away_team_id) LIMIT 1", [team_id]).fetchone() is not None


def meetings(db, us, them):
    """Every match between two teams, in all seasons, newest first."""
    return db.execute(
        "SELECT * FROM matches WHERE ? IN (home_team_id, away_team_id) AND ? IN (home_team_id, away_team_id)"
        " ORDER BY date DESC", [us, them]).fetchall()


def finals_rounds(db, season):
    """The round numbers of a season's finals, in order."""
    return [row[0] for row in db.execute(
        "SELECT DISTINCT round FROM matches WHERE season = ? AND stage = 'finals' ORDER BY round", [season])]


def match(db, match_id):
    return db.execute("SELECT * FROM matches WHERE match_id = ?", [match_id]).fetchone()


def match_players(db, match_id):
    return db.execute(
        f"""
        SELECT s.*, p.name, {STATS['points'].value} AS points
        FROM player_match_stats s JOIN players p USING (player_id)
        WHERE match_id = ? ORDER BY s.jersey IS NULL, s.jersey, p.name
        """,
        [match_id],
    ).fetchall()


def match_of_play(db, play_id):
    return db.execute("SELECT match_id FROM plays WHERE play_id = ?", [play_id]).fetchone()
