"""How likely each side is to win a match still to come, and how often that has been right.

Every player has a strength, in points a match. After each match both sides' players share in the surprise: the gap between
the margin and what their strengths said. So a strength follows a player to a new club, and a side without its best
players rates lower. A club has a strength of its own as well, for what the names on the sheet do not explain.

The constants were chosen on 2017 to 2024 only. The record the app shows is for later seasons, which played no part in it.
Rest days, travel, byes and finals were tried on 2017 to 2024 and did not help. `python manage.py check-prediction` prints it all.
"""

from collections import defaultdict
from dataclasses import dataclass
from math import erf, sqrt

from . import lineups, news

WEIGHTS = {"Fullback": 1.4, "Winger": 1, "Centre": 1, "Five-eighth": 1.3, "Halfback": 1.6, "Hooker": 1.2, "Prop": 0.6,
           "Second row": 0.9, "Lock": 0.75, "Interchange": 0.42}  # share of the match, and more for those who run it
LEARN = 0.003  # of a surprise that each player takes on
FADE = 0.7  # of a player's strength that lasts into the next season
NEWCOMER = -1.0  # the strength of a player nobody has seen
CLUB_LEARN, CLUB_FADE, CLUB_HOME = 0.045, 0.6, 3.0
BIGGEST = 40  # points; a thrashing beyond this says nothing more
FEWEST_PLAYERS = 13
LAST_CHOSEN_ON = 2024
FEWEST_MATCHES = 200  # in the record before a chance is worth showing
SHOWN = 0.5  # points: a smaller reason is not worth a line


@dataclass(frozen=True)
class Blend:
    """Points that turn strengths into an expected margin, and how far real margins spread around it."""
    home: float
    players: float
    club: float
    spread: float

    def margin(self, players, club, home=1):
        return self.home * home + self.players * players + self.club * club

    def chance(self, margin):
        return (1 + erf(margin / self.spread / sqrt(2))) / 2


LIKELY = Blend(home=2.15, players=0.85, club=0.47, spread=17.0)  # when the sides are guessed
NAMED = Blend(home=2.0, players=1.53, club=0, spread=16.7)  # when they are known


@dataclass(frozen=True)
class Prediction:
    chance: float  # that the first team wins, 0 to 1
    margin: float  # points it is expected to win by, below zero for a loss
    reasons: list  # up to three, in plain words, biggest first
    right: float  # share of matches it picked the winner of, in seasons it was not built on
    matches: int  # in that record
    ladder_right: float  # what picking the higher side on the ladder got in the same matches
    home_right: float  # and what always picking the home side got
    is_named: bool  # whether both sides have been named, or are the likely ones


@dataclass(frozen=True)
class Game:
    season: int
    round: int
    margin: int
    likely: float  # expected margin to the home side, from the likely sides
    named: float  # and from those who played
    ladder: float  # home side's league points a match, less the away side's
    starters: float  # how many of the 13 starters the likely sides had right, on average
    opens_season: bool  # for either side


def strength_of(side, strengths):
    """`side` is [(player, position)]."""
    return sum(WEIGHTS[position] * strengths.get(player, NEWCOMER) for player, position in side)


def replay(db, since=0):
    """(players' strengths, clubs' strengths, [Game]) after going through every match in order. Only has the games from the
    season `since` on, because working out the likely sides is most of the work."""
    sides, squads = defaultdict(dict), defaultdict(set)
    seasons = dict(db.execute("SELECT match_id, season FROM matches"))
    for match_id, team, player, position in db.execute("SELECT match_id, team_id, player_id, position FROM player_match_stats"):
        sides[match_id, team][player] = position
        squads[seasons[match_id], team].add(player)
    players, clubs, games, guess, current = {}, defaultdict(float), [], lineups.Replay(squads), None
    table, last_table = defaultdict(lambda: [0, 0]), {}
    for match_id, season, number, home, away, scored, conceded in db.execute(
            "SELECT match_id, season, round, home_team_id, away_team_id, home_score, away_score FROM matches ORDER BY date, kick_off, match_id"):
        if season != current:
            current, last_table, table = season, table, defaultdict(lambda: [0, 0])
            players = {player: strength * FADE for player, strength in players.items()}
            for club in clubs:
                clubs[club] *= CLUB_FADE
        margin = scored - conceded
        surprise = max(-BIGGEST, min(BIGGEST, margin))
        club_gap = clubs[home] - clubs[away]
        both = [sides[match_id, team] for team in (home, away)]
        if min(map(len, both)) >= FEWEST_PLAYERS:
            gap = strength_of(both[0].items(), players) - strength_of(both[1].items(), players)
            likely = [guess.side(season, team) for team in (home, away)] if season >= since else []
            if likely and all(likely):
                likely_gap = _likely_strength(likely[0], players) - _likely_strength(likely[1], players)
                games.append(Game(season, number, margin, LIKELY.margin(likely_gap, club_gap), NAMED.margin(gap, club_gap),
                                  _standing(table, last_table, home) - _standing(table, last_table, away),
                                  sum(_starters_right(*pair) for pair in zip(likely, both)) / 2,
                                  not all(table[team][0] for team in (home, away))))
            for sign, team, side in zip((1, -1), (home, away), both):
                for player, position in side.items():
                    players[player] = players.get(player, NEWCOMER) + sign * LEARN * WEIGHTS[position] * (surprise - gap - NAMED.home)
                guess.add(season, team, side)
        move = CLUB_LEARN * (surprise - club_gap - CLUB_HOME)
        clubs[home] += move
        clubs[away] -= move
        for team, own in ((home, margin), (away, -margin)):
            table[team][0] += 1
            table[team][1] += 2 * (own > 0) + (own == 0)
    return players, dict(clubs), games


def _likely_strength(side, strengths):
    return strength_of([(player, lineups.STARTERS.get(jersey, "Interchange")) for jersey, player in side.items()], strengths)


def _starters_right(likely, played):
    return sum(played.get(likely.get(jersey), "Interchange") != "Interchange" for jersey in lineups.STARTERS)


def _standing(table, last_table, team):
    """League points a match, from last season's table until a side has played three."""
    played, points = table[team]
    if played < 3:
        played, points = last_table.get(team, (0, 0))
    return points / played if played else 0


def record(games):
    """(matches, right from likely sides, right from named sides, right from the ladder, home wins). Draws are left out."""
    decided = [game for game in games if game.margin]
    return (len(decided), *(sum((value > 0) == (game.margin > 0) for game, value in pairs) for pairs in (
        [(game, game.likely) for game in decided], [(game, game.named) for game in decided],
        [(game, game.ladder or 1) for game in decided], [(game, 1) for game in decided])))


def add_strengths(db):
    """Saves what `for_match` needs, so that a page does not go through every match again."""
    players, clubs, games = replay(db, since=LAST_CHOSEN_ON + 1)
    db.executemany("INSERT INTO player_strengths VALUES (?, ?)", [(player, round(strength, 4)) for player, strength in players.items()])
    db.executemany("INSERT INTO club_strengths VALUES (?, ?)", [(club, round(strength, 4)) for club, strength in clubs.items()])
    for season in sorted({game.season for game in games}):
        db.execute("INSERT INTO prediction_record VALUES (?, ?, ?, ?, ?, ?)", (season, *record([game for game in games if game.season == season])))


def for_match(db, us, them, at_home):
    """The Prediction for `us` against `them` next, or None when there is nothing fair to say.

    `at_home` is whether the match is at our ground, or None for neither side's.
    """
    matches, likely_right, named_right, ladder_right, home_right = db.execute(
        "SELECT TOTAL(matches), TOTAL(likely_right), TOTAL(named_right), TOTAL(ladder_right), TOTAL(home_right) FROM prediction_record").fetchone()
    if matches < FEWEST_MATCHES:
        return None
    clubs = dict(tuple(row) for row in db.execute("SELECT team_id, strength FROM club_strengths WHERE team_id IN (?, ?)", (us, them)))
    sides = [lineups.expected(db, team) for team in (us, them)]
    if len(clubs) < 2 or not all(sides):
        return None  # such as a club that has never played
    strengths = dict(tuple(row) for row in db.execute("SELECT player_id, strength FROM player_strengths"))
    names = dict(tuple(row) for row in db.execute("SELECT team_id, name FROM teams WHERE team_id IN (?, ?)", (us, them)))
    coming = [news.coming_up(db, team, limit=1) for team in (us, them)]
    new_season = any(each and each[0].fixture["season"] > news.latest_season(db) for each in coming)
    if new_season:
        strengths = {player: strength * FADE for player, strength in strengths.items()}
        clubs = {club: strength * CLUB_FADE for club, strength in clubs.items()}
    is_named = all(each and lineups.named_side(db, team, each[0].fixture) for team, each in zip((us, them), coming))
    blend = NAMED if is_named else LIKELY
    home = 0 if at_home is None else 1 if at_home else -1
    worth = [strength_of([(player, position) for player, _, position, _ in side.values()], strengths) for side in sides]
    form = blend.margin(worth[0] - worth[1], clubs[us] - clubs[them], home=0)
    margin = form + blend.home * home

    def better(points):
        return names[us if points > 0 else them]
    reasons = [(abs(form), f"The {better(form)} have the stronger side on recent results, by about {_points(form)}")]
    if home:
        reasons.append((blend.home, f"The {better(home)} are at home, worth about {_points(blend.home)}"))
    for team, side, own in zip((us, them), sides, worth):
        loss = None if is_named else _biggest_loss(db, team, side, own, strengths)
        if loss:
            reasons.append((blend.players * loss[0], f"The {names[team]} {loss[2]} {loss[1]}, worth about {_points(blend.players * loss[0])}"))
    right = named_right if is_named else likely_right
    return Prediction(
        blend.chance(margin), margin, [words for size, words in sorted(reasons, reverse=True) if size >= SHOWN][:3],
        right / matches, int(matches), ladder_right / matches, home_right / matches, is_named)


def _points(value):
    points = max(1, round(abs(value)))
    return "1 point" if points == 1 else f"{points} points"


def _biggest_loss(db, team, side, own, strengths):
    """(strength lost, name, "may be without" or "are without") for the injured player the likely side misses most, if it misses any."""
    found = []
    for row in news.sidelined(db, team):
        if row["player_id"] in strengths:
            with_him = lineups.expected(db, team, also={row["player_id"]})
            if any(player == row["player_id"] for player, *_ in with_him.values()):
                better = strength_of([(player, position) for player, _, position, _ in with_him.values()], strengths) - own
                found.append((better, row["name"], "may be without" if row["expected_return"] == "TBC" else "are without"))
    return max(found, default=None)


def report(db):
    """Lines that say how often the prediction was right, season by season, next to the two simpler ways."""
    games = replay(db)[2]
    yield "Share of winners picked      matches  likely sides  named sides  ladder  home side"
    seasons = sorted({game.season for game in games})
    groups = [(str(season), [game for game in games if game.season == season]) for season in seasons]
    unseen = [game for game in games if game.season > LAST_CHOSEN_ON]
    for name, group in groups + [(f"After {LAST_CHOSEN_ON}", unseen)]:
        matches, *right = record(group)
        if matches:
            yield f"{name:<28} {matches:>7}" + "".join(f"{hits / matches:>{width}.1%}" for hits, width in zip(right, (14, 13, 8, 11)))
    yield f"How the chances held up after {LAST_CHOSEN_ON} (likely sides)"
    said = [(max(chance, 1 - chance), (chance > 0.5) == (game.margin > 0)) for game in unseen if game.margin
            for chance in [LIKELY.chance(game.likely)]]
    for low in (0.5, 0.6, 0.7, 0.8):
        band = [each for each in said if low <= each[0] < (low + 0.1 if low < 0.8 else 1.01)]
        if band:
            yield f"  said {sum(chance for chance, _ in band) / len(band):.0%}, won {sum(won for _, won in band) / len(band):.0%} of {len(band)}"
    for words, opens in (("a side's first match of a season", True), ("the rest of a season", False)):
        found = [game.starters for game in games if game.opens_season == opens]
        if found:
            yield f"Likely starters who did start in {words}: {sum(found) / len(found):.1f} of 13"
