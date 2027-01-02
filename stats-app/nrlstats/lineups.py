"""Each team's likely side for its next match, from who is in the squad, who is hurt and who has been starting where.

A player's claim to a position is the share of his own recent matches he started there, with the latest counting most.
Going by his own matches, not the team's, means that a halfback back from injury is still the halfback. The 13 places are
then filled so that the claims add up to the most. `python manage.py check-prediction` says how often this is right.
"""

from collections import defaultdict

from . import news

STARTERS = {1: "Fullback", 2: "Winger", 3: "Centre", 4: "Centre", 5: "Winger", 6: "Five-eighth", 7: "Halfback", 8: "Prop",
            9: "Hooker", 10: "Prop", 11: "Second row", 12: "Second row", 13: "Lock"}
BENCH = (14, 15, 16, 17)
FADE = 0.9  # what each match is worth against the player's next one
DOUBT = 1.5  # matches' worth of doubt, so that one start is not a certain place
KEPT = 0.5  # added to the claim of whoever started there in the team's last match, if it was this season
MISSED = 0.35  # of a claim that is left for a player who was not in that side
RECENT = 30  # of a player's matches that are looked at
UNSURE = 0.45  # a claim below this is shown as uncertain
# How far a place in one position is a claim to another. Anything not listed is ELSEWHERE.
NEAR = {
    ("Winger", "Centre"): 0.4, ("Winger", "Fullback"): 0.3, ("Centre", "Fullback"): 0.2, ("Fullback", "Five-eighth"): 0.2,
    ("Five-eighth", "Halfback"): 0.5, ("Hooker", "Halfback"): 0.15, ("Second row", "Lock"): 0.4, ("Prop", "Lock"): 0.5,
    ("Prop", "Second row"): 0.2, ("Second row", "Centre"): 0.2,
    ("Interchange", "Prop"): 0.3, ("Interchange", "Lock"): 0.25, ("Interchange", "Second row"): 0.25, ("Interchange", "Hooker"): 0.2,
}
ELSEWHERE = 0.03
BACKS = {"Fullback", "Winger", "Centre", "Five-eighth", "Halfback"}


def nearness(played, place):
    return 1 if played == place else NEAR.get((played, place)) or NEAR.get((place, played)) or ELSEWHERE


PLACES = tuple(dict.fromkeys(STARTERS.values()))
NEARNESS = {played: [nearness(played, place) for place in PLACES] for played in (*PLACES, "Interchange")}


def claims(positions, last=None):
    """({position: claim}, claim to a place in the 17) from the positions a player started in, oldest first.

    `last` is his position in the team's last match, "" if he missed it, or None if that was in another season.
    """
    shares, total, worth = defaultdict(float), DOUBT, 1.0
    for position in reversed(positions[-RECENT:]):
        shares[position] += worth
        total += worth
        worth *= FADE
    left = MISSED if last == "" else 1
    played = {position: left * share / total for position, share in shares.items()}
    if last:
        played[last] = played.get(last, 0) + KEPT
    totals = [0] * len(PLACES)
    for position, share in played.items():  # thousands of times for every update, and slow phones wait for it
        near = NEARNESS.get(position) or [nearness(position, place) for place in PLACES]
        totals = [total + share * each for total, each in zip(totals, near)]
    return dict(zip(PLACES, totals)), sum(played.values())


def pick(squad):
    """{jersey: player} for a squad of {player: (claims, claim to the 17, is a back)}. Fewer than 13 players leaves places out."""
    players = sorted(squad)
    chosen = _assign([[squad[player][0][place] for player in players] for place in STARTERS.values()]) if len(players) >= len(STARTERS) else {}
    side = {jersey: players[chosen[row]] for row, jersey in enumerate(STARTERS)} if chosen else {}
    if not side:
        return {}
    rest, backs = sorted(set(players) - set(side.values()), key=lambda player: (-squad[player][1], player)), 0
    for player in rest:
        if len(side) == len(STARTERS) + len(BENCH):
            break
        if squad[player][2]:
            backs += 1
            if backs > 1:
                continue  # a bench seldom holds two
        side[BENCH[len(side) - len(STARTERS)]] = player
    return side


def _assign(gains):
    """{row: column} that makes the gains add up to the most, one column for each row: the Hungarian method."""
    rows, columns = len(gains), len(gains[0])
    row_cost, column_cost = [0.0] * (rows + 1), [0.0] * (columns + 1)
    held, way = [0] * (columns + 1), [0] * (columns + 1)
    for row in range(1, rows + 1):
        held[0], at = row, 0
        least, used = [float("inf")] * (columns + 1), [False] * (columns + 1)
        while True:
            used[at] = True
            now, step, to = held[at], float("inf"), 0
            for column in range(1, columns + 1):
                if used[column]:
                    continue
                cost = -gains[now - 1][column - 1] - row_cost[now] - column_cost[column]
                if cost < least[column]:
                    least[column], way[column] = cost, at
                if least[column] < step:
                    step, to = least[column], column
            for column in range(columns + 1):
                if used[column]:
                    row_cost[held[column]] += step
                    column_cost[column] -= step
                else:
                    least[column] -= step
            at = to
            if held[at] == 0:
                break
        while at:
            held[at], at = held[way[at]], way[at]
    return {held[column] - 1: column - 1 for column in range(1, columns + 1) if held[column]}


def expected(db, team_id, also=()):
    """{jersey: (player id, name, position, why that is uncertain or None)} for a team's next match.

    The side NRL.com has named, once it has, and otherwise the likely one. Empty when too little is known.
    `also` holds the ids of injured players to choose from as if they were fit.
    """
    coming = news.coming_up(db, team_id, limit=1)
    fixture = coming[0].fixture if coming else None
    named = named_side(db, team_id, fixture)
    if named:
        return named
    pool = news.available(db, team_id)
    if pool is None:
        return {}
    return _expected(db, team_id, pool | set(also), fixture is None or fixture["season"] == news.latest_season(db, team_id))


def named_side(db, team_id, fixture):
    if fixture is None:
        return {}
    rows = db.execute("SELECT * FROM named_sides WHERE season = ? AND round = ? AND team_id = ? AND jersey <= ? ORDER BY jersey",
                      (fixture["season"], fixture["round"], team_id, BENCH[-1])).fetchall()
    side = {row["jersey"]: (row["player_id"], row["name"], STARTERS.get(row["jersey"], "Interchange"), None) for row in rows}
    return side if set(STARTERS) <= set(side) else {}


def _expected(db, team_id, pool, same_season):
    marks = ", ".join("?" * len(pool))
    history, names, clubs = defaultdict(list), {}, {}
    for row in db.execute(f"""
            SELECT s.player_id, s.team_id, s.position, p.name FROM player_match_stats s JOIN matches m USING (match_id)
            JOIN players p USING (player_id) WHERE s.player_id IN ({marks}) ORDER BY m.date, m.match_id""", sorted(pool)):
        history[row["player_id"]].append(row["position"])
        names[row["player_id"]], clubs[row["player_id"]] = row["name"], row["team_id"]
    last = None
    if same_season:
        last = {row["player_id"]: row["position"] for row in db.execute("""
            SELECT player_id, position FROM player_match_stats WHERE team_id = ? AND match_id = (
                SELECT match_id FROM matches WHERE ? IN (home_team_id, away_team_id)
                AND match_id IN (SELECT match_id FROM player_match_stats) ORDER BY date DESC, match_id DESC LIMIT 1)""", (team_id, team_id))}
    squad = {player: (*claims(played, last.get(player, "") if last else None), is_back(played)) for player, played in history.items()}
    hurt = {row["player_id"]: row["injury"] for row in news.injuries(db, team_id)}

    def doubt(player, position):
        if player in hurt:
            return f"back from injury: {hurt[player].lower()}"
        if clubs[player] != team_id:
            return "new to the club"
        if position != "Interchange" and squad[player][0][position] < UNSURE:
            return f"not a regular {position.lower()}"
        return None
    side = pick(squad)
    return {jersey: (player, names[player], position, doubt(player, position))
            for jersey, player in side.items() for position in [STARTERS.get(jersey, "Interchange")]}


def is_back(positions):
    recent = positions[-10:]
    return max(sorted(set(recent)), key=recent.count) in BACKS


class Replay:
    """The likely side for each match already played, using only what came before it. Past squads and injuries were never
    published, so during a season it chooses from everyone seen for the club that year. For a club's first match of a season it
    is told who played for the club at some point that year, which stands in for the squad list there would have been."""

    def __init__(self, squads):
        self.squads = squads  # {(season, team): ids of all who played}
        self.history, self.clubs, self.last = defaultdict(list), {}, {}
        self.seen = defaultdict(set)  # {(season, team): who has played so far}

    def side(self, season, team):
        before = self.last.get(team)
        same = before is not None and before[0] == season
        pool = [player for player in (self.seen if same else self.squads)[season, team]
                if self.history[player] and (not same or self.clubs[player] == (team, season))]
        return pick({player: (*claims(self.history[player], before[1].get(player, "") if same else None), is_back(self.history[player]))
                     for player in pool})

    def add(self, season, team, side):
        """`side` is {player: position} for a match that has been played."""
        for player, position in side.items():
            self.history[player].append(position)
            self.clubs[player] = team, season
            self.seen[season, team].add(player)
        self.last[team] = season, side
