"""Queries behind the play explorer: filters, summary, field map and play lists.

SQL text comes only from actions.py. Every value from a request is bound.
"""

from dataclasses import dataclass, field, replace

from .actions import ACTIONS, DIMENSIONS, dimensions_for, place_sql

FROM = ("FROM play_actions a JOIN plays p ON p.play_id = a.play_id"
        " JOIN matches m ON m.match_id = p.match_id")
OPPONENT = "CASE WHEN m.home_team_id = a.team_id THEN m.away_team_id ELSE m.home_team_id END"
ABOUT_THE_ERROR = {"kind", "outcome", "contact", "reason", "defenders", "length", "pressure", "forced"}
MAX_MARKS = 300
LANES, STRIPS = 3, 12  # the zone grid: 10 metre strips, with in-goal at each end


@dataclass(frozen=True)
class PlayFilters:
    type: str
    season: int
    first_round: int
    last_round: int
    team: str | None = None  # the team that did it
    vs: str | None = None  # the team it was done against
    match: str | None = None
    player: str | None = None
    other: str | None = None
    at: str = ""  # "start" or "end": which end of the action its zone refers to
    strip: int | None = None  # one 10 metre strip, picked from the zone map
    marked: str | None = None  # "yes" or "no"
    chosen: tuple = field(default=())  # ((dimension, value), ...)

    @property
    def action(self):
        return ACTIONS[self.type]

    def dimension_sql(self, key):
        return place_sql(DIMENSIONS[key].sql, self.at == "end")

    @property
    def strip_sql(self):
        x = place_sql("{X}", self.at == "end")
        return f"MIN(MAX(CAST(({x} + 10) / 10 AS INTEGER), 0), {STRIPS - 1})"

    def without(self, *names):
        return replace(self, **{name: None for name in names})

    def where(self, touches=False):
        """The WHERE clause. With `touches`, errors are counted against the runs and
        passes they could have happened on, so filters about the error itself are left out."""
        clauses = ["m.season = ?", "m.round BETWEEN ? AND ?"]
        values = [self.season, self.first_round, self.last_round]
        if touches:
            clauses.append("a.type IN ('run', 'pass', 'error')")
        else:
            clauses.append("a.type = ?")
            values.append(self.type)
        for column, value in (("a.team_id", self.team), (OPPONENT, self.vs), ("p.match_id", self.match),
                              ("a.player_id", self.player), ("a.other_player_id", self.other)):
            if value is not None:
                clauses.append(f"{column} = ?")
                values.append(value)
        if self.strip is not None:
            clauses.append(f"{self.strip_sql} = ?")
            values.append(self.strip)
        if self.marked and not touches:
            clauses.append(f"COALESCE(({self.action.marked}), 0) = {1 if self.marked == 'yes' else 0}")
        for key, value in self.chosen:
            if not (touches and key in ABOUT_THE_ERROR):
                clauses.append(f"{self.dimension_sql(key)} = ?")
                values.append(value)
        return " AND ".join(clauses), values

    def link(self, **changes):
        """The address parameters for this view, with changes. None removes one."""
        base = {
            "type": self.type, "season": self.season, "from": self.first_round, "to": self.last_round,
            "team": self.team, "vs": self.vs, "match": self.match, "player": self.player, "other": self.other,
            "at": None if self.at == self.action.place else self.at, "strip": self.strip, "marked": self.marked,
            **dict(self.chosen), **changes,
        }
        return {key: value for key, value in base.items() if value not in (None, "")}


    def changed(self, **changes):
        """The filters behind link(**changes)."""
        link = self.link(**changes)
        action = ACTIONS[link.pop("type")]
        named = {name: link.pop(name, None) for name in ("team", "vs", "match", "player", "other", "strip", "marked")}
        return PlayFilters(action.key, link.pop("season"), link.pop("from"), link.pop("to"), at=link.pop("at", action.place),
                           chosen=tuple(link.items()), **named)


def has_plays(db):
    return db.execute("SELECT 1 FROM play_actions LIMIT 1").fetchone() is not None


def type_counts(db, filters):
    """How many of each type there are under the filters every type shares."""
    counts = {}
    for key, action in ACTIONS.items():
        shared = tuple((name, value) for name, value in filters.chosen
                       if name in dimensions_for(action) and name not in ABOUT_THE_ERROR)
        where, values = replace(filters, type=key, at=action.place, chosen=shared, marked=None, other=None,
                                strip=None).where()
        counts[key] = db.execute(f"SELECT COUNT(*) {FROM} WHERE {where}", values).fetchone()[0]
    return counts


def summary(db, filters):
    where, values = filters.where()
    return db.execute(
        f"SELECT COUNT(*) AS n, SUM({filters.action.marked}) AS marked, AVG(a.seconds) AS seconds,"
        f" COUNT(DISTINCT p.match_id) AS games, AVG(a.end_x - a.x) AS forward,"
        f" AVG(p.line_break) AS line_breaks, AVG(p.end_x - p.x) AS metres,"
        f" AVG(CASE WHEN a.outcome = 'Caught' THEN 100 - a.end_x END) AS next_start"
        f" {FROM} WHERE {where}", values).fetchone()


def breakdown(db, filters, key):
    """One row per value of a dimension, in its display order."""
    sql = filters.dimension_sql(key)
    where, values = filters.where()
    rows = db.execute(
        f"SELECT {sql} AS value, COUNT(*) AS n, SUM({filters.action.marked}) AS marked, AVG(a.seconds) AS seconds"
        f" {FROM} WHERE {where} AND {sql} IS NOT NULL GROUP BY 1 ORDER BY n DESC", values).fetchall()
    order = DIMENSIONS[key].values
    return sorted(rows, key=lambda row: order.index(row["value"])) if order else rows


def people(db, filters, column, limit=10):
    where, values = filters.where()
    return db.execute(
        f"SELECT a.{column} AS id, n.name, COUNT(*) AS n, SUM({filters.action.marked}) AS marked,"
        f" AVG(a.seconds) AS seconds, COUNT(DISTINCT p.match_id) AS games"
        f" {FROM} JOIN players n ON n.player_id = a.{column}"
        f" WHERE {where} GROUP BY 1 ORDER BY n DESC, n.name LIMIT ?", [*values, limit]).fetchall()


def through_the_match(db, filters):
    """Count, marked count and average seconds in each 10 minutes of the match."""
    where, values = filters.where()
    rows = db.execute(
        f"SELECT MIN(p.clock / 600, 7) AS block, COUNT(*) AS n, SUM({filters.action.marked}) AS marked,"
        f" AVG(a.seconds) AS seconds {FROM} WHERE {where} GROUP BY 1", values).fetchall()
    return {row["block"]: row for row in rows}


def zones(db, filters):
    """Counts by 10 metre strip and side of the field."""
    side = filters.dimension_sql("side")
    where, values = filters.where()
    return db.execute(
        f"SELECT {filters.strip_sql} AS strip, {side} AS side, COUNT(*) AS n, SUM({filters.action.marked}) AS marked"
        f" {FROM} WHERE {where} AND {side} IS NOT NULL AND {filters.strip_sql} IS NOT NULL GROUP BY 1, 2",
        values).fetchall()


def places(db, filters):
    """{(side, area): how many}."""
    side, area = filters.dimension_sql("side"), filters.dimension_sql("area")
    where, values = filters.where()
    return {(row[0], row[1]): row[2] for row in db.execute(
        f"SELECT {side}, {area}, COUNT(*) {FROM} WHERE {where} AND {side} IS NOT NULL AND {area} IS NOT NULL GROUP BY 1, 2",
        values)}


PLAY_COLUMNS = (
    f"a.*, {OPPONENT} AS opponent_id, p.match_id, p.number AS play_number, p.clock AS play_clock, p.tackle, p.set_start,"
    " p.result, p.clip_start, p.clip_end, p.ruck_before, p.team_id AS ball_team_id, m.round, m.season,"
    " one.name AS player, two.name AS other")
PEOPLE = (" LEFT JOIN players one ON one.player_id = a.player_id"
          " LEFT JOIN players two ON two.player_id = a.other_player_id")


def play_list(db, filters, limit, offset=0):
    """Newest first."""
    where, values = filters.where()
    return db.execute(
        f"SELECT {PLAY_COLUMNS}, COALESCE(({filters.action.marked}), 0) AS marked {FROM}{PEOPLE} WHERE {where}"
        " ORDER BY m.season DESC, m.round DESC, m.match_id, p.number, a.number LIMIT ? OFFSET ?",
        [*values, limit, offset]).fetchall()


def one_from_each_game(db, filters, order, by_order, limit):
    """The play that comes first by `order` in each game. The games are the latest ones, or
    with `by_order` those whose play comes first."""
    where, values = filters.where()
    measure = order.rsplit(" ", 1)[0]
    ranked = f"ORDER BY {order}, p.number, a.number"
    return db.execute(
        f"SELECT * FROM (SELECT {PLAY_COLUMNS}, ROW_NUMBER() OVER (PARTITION BY p.match_id {ranked}) AS place,"
        f" ROW_NUMBER() OVER ({ranked}) AS overall {FROM}{PEOPLE} WHERE {where} AND {measure} IS NOT NULL) AS found"
        f" WHERE place = 1 ORDER BY {'overall' if by_order else 'round DESC, match_id'} LIMIT ?", [*values, limit]).fetchall()


def play(db, play_id):
    return db.execute(
        "SELECT p.*, m.round, m.season, m.home_team_id, m.away_team_id"
        " FROM plays p JOIN matches m USING (match_id) WHERE play_id = ?", [play_id]).fetchone()


def play_actions(db, play_id):
    return db.execute(f"SELECT {PLAY_COLUMNS} {FROM}{PEOPLE} WHERE a.play_id = ? ORDER BY a.number",
                      [play_id]).fetchall()


def set_of(db, found):
    """Every play in the same set, with its ball carrier or kicker."""
    return db.execute(
        "SELECT p.*, (SELECT n.name FROM play_actions a JOIN players n USING (player_id)"
        "  WHERE a.play_id = p.play_id AND a.team_id = p.team_id ORDER BY a.number DESC LIMIT 1) AS player"
        " FROM plays p WHERE match_id = ? AND set_number = ? ORDER BY number",
        [found["match_id"], found["set_number"]]).fetchall()


def usual(db, action):
    """This player's usual figures that season, without this match. An error is compared
    with the runs and passes it could have happened on, anything else with its own type."""
    types = ("run", "pass") if action["type"] == "error" else (action["type"],)
    return db.execute(
        "SELECT COUNT(*) AS n, AVG(a.recent_work) AS work, AVG(a.spell_seconds) AS spell, AVG(a.seconds) AS seconds,"
        f" AVG(p.ruck_before) AS ruck, AVG(a.defenders) AS defenders {FROM}"
        f" WHERE a.player_id = ? AND a.type IN ({', '.join('?' * len(types))}) AND m.season = ? AND p.match_id <> ?",
        [action["player_id"], *types, action["season"], action["match_id"]]).fetchone()


def match_options(db, filters):
    """Matches for the drop-down, limited to the chosen teams."""
    teams = [team for team in (filters.team, filters.vs) if team]
    clause = " AND ? IN (home_team_id, away_team_id)" * len(teams)
    return db.execute(
        "SELECT * FROM matches WHERE season = ? AND round BETWEEN ? AND ?" + clause + " ORDER BY round, match_id",
        [filters.season, filters.first_round, filters.last_round, *teams]).fetchall()


def player_options(db, filters):
    clause, values = ("", []) if not filters.team else (" AND s.team_id = ?", [filters.team])
    return db.execute(
        "SELECT DISTINCT n.player_id, n.name FROM player_match_stats s JOIN matches m USING (match_id)"
        " JOIN players n USING (player_id) WHERE m.season = ?" + clause + " ORDER BY n.name",
        [filters.season, *values]).fetchall()


def player_name(db, player_id):
    row = db.execute("SELECT name FROM players WHERE player_id = ?", [player_id]).fetchone()
    return row["name"] if row else None


def slowing_players(db, filters, limit=8):
    """Players whose play-the-ball is slower after a busy 10 minutes, largest gap first."""
    where, values = filters.where()
    quiet, busy = "a.recent_work <= 3", "a.recent_work >= 6"
    return db.execute(
        f"SELECT a.player_id AS id, n.name, a.team_id,"
        f" AVG(CASE WHEN {quiet} THEN a.seconds END) AS quiet, SUM({quiet}) AS quiet_n,"
        f" AVG(CASE WHEN {busy} THEN a.seconds END) AS busy, SUM({busy}) AS busy_n"
        f" {FROM} JOIN players n ON n.player_id = a.player_id WHERE {where} AND a.seconds IS NOT NULL"
        " GROUP BY 1 HAVING quiet_n >= 15 AND busy_n >= 15 AND busy > quiet"
        " ORDER BY busy - quiet DESC LIMIT ?", [*values, limit]).fetchall()
