"""Finds player mismatches between two teams.

The rule is a first guess, to be tuned with coaches. For each position, take
the players each team has used there most. Rate each one from 0 to 100 against
everyone who plays that position:

- attack: the average of their ratings for line breaks, tackle breaks and run metres
- defence: their rating for tackle efficiency

The mismatch score is the average of the attacker's attack rating and how poor
the defender's defence rating is. 50 is an even contest.
"""

from dataclasses import dataclass

from . import queries

ATTACK = ["line_breaks", "tackle_breaks", "run_metres"]
DEFENCE = "tackle_efficiency"
FLAG_AT = 70

# Bench players come on for anyone, so they have no direct opponent.
STARTERS = {
    "Fullback": 1, "Winger": 2, "Centre": 2, "Five-eighth": 1, "Halfback": 1,
    "Prop": 2, "Hooker": 1, "Second row": 2, "Lock": 1,
}


@dataclass(frozen=True)
class Rated:
    player_id: str
    name: str
    position: str
    games: int | None  # in the position, when it was counted
    stats: dict  # {key: (per game, rating)}, empty with too few games to rate
    size: str = ""

    @property
    def attack(self):
        ratings = [self.stats[key][1] for key in ATTACK if key in self.stats]
        return round(sum(ratings) / len(ratings)) if ratings else None

    @property
    def defence(self):
        return self.stats[DEFENCE][1] if DEFENCE in self.stats else None


@dataclass(frozen=True)
class Mismatch:
    attacker: Rated
    defender: Rated
    score: int


def usual_side(db, filters, team_id, ratings):
    """The players a team has used most in each position, each player once."""
    side = {position: [] for position in STARTERS}
    taken = set()
    for row in queries.position_use(db, filters, team_id):
        chosen = side.get(row["position"])
        if chosen is None or row["player_id"] in taken or len(chosen) == STARTERS[row["position"]]:
            continue
        taken.add(row["player_id"])
        chosen.append(Rated(
            row["player_id"], row["name"], row["position"], row["games"],
            ratings.get(row["position"], {}).get(row["player_id"], {}), _size(row)))
    return side


def _size(row):
    return " ".join(f"{row[key]} {unit}" for key, unit in (("height", "cm"), ("weight", "kg")) if row[key])


def next_side(db, filters, line_up, ratings):
    """The starters of a side from lineups.py, rated on their matches in that position for any team."""
    side = {position: [] for position in STARTERS}
    for _, (player_id, name, position, _) in sorted(line_up.items()):
        if position in side:
            person = db.execute("SELECT height, weight FROM players WHERE player_id = ?", (player_id,)).fetchone()
            side[position].append(Rated(player_id, name, position, None, ratings[position].get(player_id, {}), _size(person) if person else ""))
    return side


def compare(db, filters, us, them, min_games, line_ups=None):
    """Both sides, the usual ones unless `line_ups` has {team: side from lineups.py}, and the mismatches in each direction, biggest first."""
    ratings = {
        position: queries.position_ratings(db, filters, position, [*ATTACK, DEFENCE], min_games)
        for position in STARTERS
    }
    ours, theirs = (
        next_side(db, filters, line_up, ratings) if (line_up := (line_ups or {}).get(team_id)) else usual_side(db, filters, team_id, ratings)
        for team_id in (us, them))
    return ours, theirs, mismatches(ours, theirs), mismatches(theirs, ours)


def mismatches(attacking, defending):
    found = []
    for position in STARTERS:
        for attacker in attacking[position]:
            for defender in defending[position]:
                if attacker.attack is None or defender.defence is None:
                    continue
                score = round((attacker.attack + 100 - defender.defence) / 2)
                if score >= FLAG_AT:
                    found.append(Mismatch(attacker, defender, score))
    return sorted(found, key=lambda pair: (-pair.score, pair.attacker.name, pair.defender.name))
