"""Write made-up sample data in the import format.

Every club, player and number here is invented. Real names are avoided on
purpose, so nobody can mistake the output for real results.
"""

import csv
import json
import math
import random
from collections import Counter
from datetime import date, timedelta
from pathlib import Path

from .importer import FILES

SEASONS = {2025: date(2025, 3, 6), 2026: date(2026, 3, 5)}
ROUNDS = 27

TEAMS = [
    ("Ashbourne Anchors", "ASH", "#1f4e79"), ("Banksia Bushrangers", "BNK", "#7a3e1d"),
    ("Coral Bay Cutters", "CBC", "#d1495b"), ("Driftwood Dingoes", "DRI", "#c98a2b"),
    ("Eastmere Emus", "EAS", "#2e7d5b"), ("Fernhill Falcons", "FER", "#4b3f8f"),
    ("Gumtree Goannas", "GUM", "#5c8a1e"), ("Highpoint Hammers", "HIG", "#444b54"),
    ("Ironbark Ibises", "IRO", "#8c2f39"), ("Jindalee Jets", "JIN", "#0077a8"),
    ("Kingfisher Kelpies", "KIN", "#00857c"), ("Longreef Lancers", "LON", "#b5179e"),
    ("Moonta Mariners", "MOO", "#12355b"), ("Northgate Numbats", "NOR", "#e0632b"),
    ("Opal Ridge Outlaws", "OPA", "#6c757d"), ("Pinebank Pelicans", "PIN", "#e3b505"),
    ("Quarrytown Quolls", "QUA", "#3a5a40"),
]

# Changes planted in the last five rounds of the newest season, so that there is
# something for the insights page to find. Everyone else only varies by chance.
LATE_FORM = {
    "cbc": {"missed_tackles": 1.7},
    "lon": {"run_metres": 0.84, "post_contact_metres": 0.84},
    "jin": {"errors": 1.7},
    "gum": {"run_metres": 1.15, "post_contact_metres": 1.15},
}
LATE_FROM = ROUNDS - 4

LINE_UP = [
    "Fullback", "Winger", "Centre", "Centre", "Winger", "Five-eighth", "Halfback",
    "Prop", "Hooker", "Prop", "Second row", "Second row", "Lock",
]
SQUAD = Counter({
    "Fullback": 2, "Winger": 4, "Centre": 4, "Five-eighth": 2, "Halfback": 2,
    "Prop": 5, "Hooker": 2, "Second row": 5, "Lock": 2,
})

# Typical figures for 80 minutes. These are rough guesses for realistic shapes,
# not measurements: runs, metres per run, tackles, missed tackles, tackle breaks,
# offloads, line breaks, kick metres, errors, share of tries, share of assists.
PROFILES = {
    "Fullback":    (17, 9.8, 5, 1.2, 4.5, 0.6, 0.7, 25, 1.1, 11, 20),
    "Winger":      (14, 9.7, 4, 1.0, 3.4, 0.4, 0.8, 0, 1.1, 24, 3),
    "Centre":      (12, 9.0, 14, 2.2, 3.0, 0.8, 0.6, 5, 1.0, 13, 8),
    "Five-eighth": (8, 7.8, 17, 2.6, 2.0, 0.6, 0.4, 130, 1.0, 7, 24),
    "Halfback":    (6, 7.4, 16, 2.4, 1.4, 0.3, 0.3, 300, 0.9, 5, 32),
    "Prop":        (18, 9.2, 40, 2.0, 1.8, 1.0, 0.1, 0, 0.8, 4, 1),
    "Hooker":      (6, 8.6, 47, 2.6, 1.0, 0.3, 0.2, 35, 0.7, 5, 12),
    "Second row":  (11, 8.4, 32, 2.3, 2.1, 0.9, 0.3, 0, 0.8, 9, 3),
    "Lock":        (16, 9.0, 42, 1.9, 1.7, 0.9, 0.1, 2, 0.7, 4, 4),
}

FIRST_NAMES = (
    "Abel Ari Beau Bodie Cade Callum Cooper Darcy Dane Eli Ezra Finn Flynn Gus "
    "Harvey Hugo Isaac Jai Jonah Kai Kobe Lachie Leo Levi Mace Malakai Miles Nate "
    "Noah Otis Pita Quinn Reef Rory Sefa Sione Tama Tate Toby Vince Wade Zane"
).split()
SURNAME_STARTS = (
    "Alder Bram Cren Dorro Ember Fenna Garro Hollo Ister Jarra Kelda Lorra Marro "
    "Nerri Orla Penda Quill Rosta Sorren Tarra Ulver Varro Wenda Yarra Zell"
).split()
SURNAME_ENDS = "bourne combe dale fell gard holt kiln lock mere nock quist rell stow vane wick".split()


def _poisson(rng, mean):
    limit, count, product = math.exp(-mean), 0, rng.random()
    while product > limit:
        count += 1
        product *= rng.random()
    return count


def _around(rng, mean):
    """A whole number near `mean` that cannot be negative."""
    if mean < 12:
        return _poisson(rng, mean)
    return max(0, round(rng.gauss(mean, math.sqrt(mean) * 1.1)))


def _fixtures(team_ids):
    """Every team meets every other; later rounds repeat with home and away swapped."""
    wheel = [*team_ids, None]  # None is the bye: there is an odd number of teams
    cycle = []
    for number in range(len(wheel) - 1):
        half = len(wheel) // 2
        pairs = list(zip(wheel[:half], reversed(wheel[half:])))
        cycle.append([(b, a) if number % 2 else (a, b) for a, b in pairs])
        wheel = [wheel[0], wheel[-1], *wheel[1:-1]]
    for number in range(ROUNDS):
        pairs = cycle[number % len(cycle)]
        yield [(b, a) for a, b in pairs] if number >= len(cycle) else pairs


def _pick_side(rng, squad):
    """17 available players in jersey order, preferring each one's own position."""
    available = [player for player in squad if rng.random() > 0.08]
    if len(available) < 17:
        available = list(squad)
    available.sort(key=lambda player: -player["skill"] + rng.gauss(0, 0.05))
    side = []
    for position in LINE_UP:
        choice = next((p for p in available if p["position"] == position), available[0])
        available.remove(choice)
        side.append((choice, position))
    forwards = ("Prop", "Second row", "Lock", "Hooker")
    available.sort(key=lambda player: player["position"] not in forwards)
    return side + [(player, "Interchange") for player in available[:4]]


def _minutes(rng):
    """Minutes by jersey. A side always shares 13 x 80 = 1,040 minutes."""
    played = [80] * 7 + [
        rng.randint(44, 56), rng.randint(58, 74), rng.randint(42, 54),
        rng.randint(70, 80), rng.randint(70, 80), rng.randint(52, 66),
    ]
    left = 13 * 80 - sum(played)
    bench = [left // 4 + (1 if number < left % 4 else 0) for number in range(4)]
    shift = rng.randint(0, min(12, bench[3] - 5))
    return played + [bench[0] + shift, bench[1], bench[2], bench[3] - shift]


def _side_stats(rng, side, strength, opposition):
    tries = _poisson(rng, 3.9 * strength / opposition)
    minutes = _minutes(rng)
    lines = []
    for (player, position), played in zip(side, minutes):
        profile = PROFILES[player["position"]]
        share, skill = played / 80, player["skill"]
        runs = _around(rng, profile[0] * share)
        metres = max(runs * 3, round(runs * profile[1] * skill * rng.uniform(0.85, 1.15)))
        lines.append({
            "player": player, "position": position, "minutes": played, "runs": runs,
            "run_metres": metres,
            "post_contact_metres": round(metres * rng.uniform(0.3, 0.42)),
            "tackles": _around(rng, profile[2] * share * skill),
            "missed_tackles": _around(rng, profile[3] * share / skill),
            "tackle_breaks": _around(rng, profile[4] * share * skill),
            "offloads": _around(rng, profile[5] * share * skill),
            "line_breaks": _around(rng, profile[6] * share * skill * 0.8),
            "kick_metres": _around(rng, profile[7] * share),
            "errors": _around(rng, profile[8] * share / skill),
            "penalties_conceded": _around(rng, 0.4 * share),
            "forced_dropouts": _around(rng, 0.5 * share) if profile[7] >= 100 else 0,
            "line_break_assists": _around(rng, profile[10] / 60 * share * skill),
            "tries": 0, "try_assists": 0, "goals": 0, "goal_attempts": 0,
            "field_goals": 0, "two_point_field_goals": 0,
        })
    scoring = [PROFILES[l["player"]["position"]][9] * l["minutes"] * l["player"]["skill"] for l in lines]
    creating = [PROFILES[l["player"]["position"]][10] * l["minutes"] * l["player"]["skill"] for l in lines]
    for _ in range(tries):
        scorer = rng.choices(lines, scoring)[0]
        scorer["tries"] += 1
        scorer["line_breaks"] += rng.random() < 0.5
        maker = rng.choices(lines, creating)[0]
        if maker is not scorer:
            maker["try_assists"] += 1
    kicker = max(lines[:13], key=lambda line: line["player"]["boot"])
    kicker["goal_attempts"] = tries + _poisson(rng, 0.7)
    kicker["goals"] = sum(rng.random() < kicker["player"]["boot"] for _ in range(kicker["goal_attempts"]))
    if rng.random() < 0.04:
        lines[6]["field_goals"] = 1
    return lines


def _score(lines):
    return sum(4 * line["tries"] + 2 * line["goals"] + line["field_goals"] for line in lines)


def write_sample(folder, seed=13):
    rng = random.Random(seed)
    folder = Path(folder)
    folder.mkdir(parents=True, exist_ok=True)
    tables = {name: [] for name in FILES}

    names = [f"{first} {start}{end}" for first in FIRST_NAMES
             for start in SURNAME_STARTS for end in SURNAME_ENDS]
    rng.shuffle(names)
    squads = {}
    for name, abbreviation, colour in TEAMS:
        team_id = abbreviation.lower()
        tables["teams"].append({"team_id": team_id, "name": name,
                                "abbreviation": abbreviation, "colour": colour})
        squads[team_id] = []
        for position in SQUAD.elements():
            player = {
                "player_id": f"p{len(tables['players']) + 1:03d}", "name": names.pop(),
                "position": position, "skill": min(1.3, max(0.75, rng.gauss(1, 0.11))),
                "boot": rng.uniform(0.62, 0.86) if position in ("Fullback", "Centre", "Halfback", "Five-eighth")
                else rng.uniform(0.3, 0.55),
            }
            tables["players"].append({"player_id": player["player_id"], "name": player["name"]})
            squads[team_id].append(player)

    for season, opening_day in SEASONS.items():
        if season != min(SEASONS):
            _transfer_players(rng, squads)
        strength = {team_id: rng.uniform(0.8, 1.22) for team_id in squads}
        order = list(squads)
        rng.shuffle(order)
        for number, pairs in enumerate(_fixtures(order), start=1):
            game = 0
            for home, away in pairs:
                if home is None or away is None:
                    tables["byes"].append({"season": season, "round": number, "team_id": home or away})
                    continue
                game += 1
                match_id = f"{season}-r{number:02d}-{home}-{away}"
                sides = {
                    home: _side_stats(rng, _pick_side(rng, squads[home]), strength[home] * 1.05, strength[away]),
                    away: _side_stats(rng, _pick_side(rng, squads[away]), strength[away], strength[home] * 1.05),
                }
                if season == max(SEASONS) and number >= LATE_FROM:
                    for team_id, lines in sides.items():
                        for stat, factor in LATE_FORM.get(team_id, {}).items():
                            for line in lines:
                                line[stat] = round(line[stat] * factor)
                tables["matches"].append({
                    "match_id": match_id, "season": season, "round": number, "stage": "regular",
                    "date": opening_day + timedelta(weeks=number - 1, days=min(3, game // 2)),
                    "home_team_id": home, "away_team_id": away,
                    "home_score": _score(sides[home]), "away_score": _score(sides[away]),
                })
                for team_id, lines in sides.items():
                    for jersey, line in enumerate(lines, start=1):
                        tables["player_match_stats"].append({
                            **line, "match_id": match_id, "team_id": team_id,
                            "player_id": line["player"]["player_id"], "jersey": jersey,
                        })

    for name, columns in FILES.items():
        with (folder / f"{name}.csv").open("w", newline="", encoding="utf-8") as handle:
            writer = csv.DictWriter(handle, columns, extrasaction="ignore")
            writer.writeheader()
            writer.writerows(tables[name])
    (folder / "source.json").write_text(json.dumps({
        "name": "Made-up sample data", "is_sample": True,
    }, indent=2) + "\n", encoding="utf-8")


def _transfer_players(rng, squads):
    """Swap some players of the same position between clubs."""
    team_ids = list(squads)
    for _ in range(30):
        first, second = rng.sample(team_ids, 2)
        slot = rng.randrange(len(squads[first]))
        squads[first][slot], squads[second][slot] = squads[second][slot], squads[first][slot]
