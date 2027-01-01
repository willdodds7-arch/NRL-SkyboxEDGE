"""One row per team per match, holding what each habit is counted from, for the tests in this folder.

These scripts are not part of the app. They need numpy, and take the path of a database that `manage.py import` made.
"""

import sqlite3
import sys
from pathlib import Path

import numpy as np

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
from nrlstats.brief import GROUPS  # noqa: E402

CHOOSE = range(2017, 2024)  # settings are chosen on these seasons
FINAL = range(2024, 2027)  # and tested once on these
# Matches NRL.com has only part of. The importer leaves them out too, but a database made before January 2027 still holds them.
NO_FIGURES = {"2016-r18-cbr-nql", "2019-r16-new-nzl", "2020-r19-new-sgi"}
NO_TIMELINE = {"2017-r02-man-sou", "2018-r09-new-sou", "2019-r16-new-nzl", "2021-r18-nzl-pen"}

SUMS = ["kicks", "bombs", "grubbers", "kick_metres", "runs", "dummy_half_runs", "offloads", "passes", "hit_ups", "tackles", "missed_tackles",
        "ruck_infringements", "run_metres", "post_contact_metres", "line_breaks", "errors", "penalties_conceded", "tries", "forced_dropouts",
        "kick_return_metres", "kicks_defused"]
TEAM = ["completion", "set_distance", "play_the_ball_seconds", "possession", "sets", "kick_defusal"]

# what is forecast: {name: (part, whole)}, where a whole of None means a match
HABITS = {"bombs": ("bombs", "kicks"), "grubbers": ("grubbers", "kicks"), "kick length": ("kick_metres", "kicks"),
          "dummy half": ("dummy_half_runs", "runs"), "offloads": ("offloads", "runs"), "passes": ("passes", "runs"),
          "hit-ups": ("hit_ups", "runs"), "two points": ("two_points", "penalties_won"), "ruck": ("ruck_infringements", "tackles")}
SIDES = {name: (name, None) for name in ["completion", "errors", "play_the_ball_seconds", "set_distance", "run_metres", "post_contact_metres",
                                         "line_breaks", "penalties_conceded"]} | {"missed tackles": ("missed_tackles", "tackles")}
SCORERS = {f"tries by {group}": (f"tries by {group}", None) for group in GROUPS}


def load(path):
    """[row] in date order. A row's "other" is the row of the side it played."""
    db = sqlite3.connect(path)
    db.row_factory = sqlite3.Row
    rows = {}
    for match in db.execute("SELECT * FROM matches"):
        for team, other, margin, home in ((match["home_team_id"], match["away_team_id"], match["home_score"] - match["away_score"], 1),
                                          (match["away_team_id"], match["home_team_id"], match["away_score"] - match["home_score"], 0)):
            rows[match["match_id"], team] = {
                "match": match["match_id"], "season": match["season"], "round": match["round"], "date": match["date"], "team": team, "against": other,
                "margin": margin, "home": home, "rain": match["rain"], "points": match["home_score"] if home else match["away_score"]} | dict.fromkeys(SUMS + TEAM + ["coach"])
    for each in db.execute(f"SELECT match_id, team_id, {', '.join(f'SUM({name}) AS {name}' for name in SUMS)} FROM player_match_stats GROUP BY 1, 2"):
        if each["match_id"] not in NO_FIGURES:
            rows[each["match_id"], each["team_id"]].update({name: each[name] for name in SUMS})
    for each in db.execute(f"SELECT match_id, team_id, coach, {', '.join(TEAM)} FROM team_match_stats"):
        rows[each["match_id"], each["team_id"]].update({name: each[name] for name in TEAM + ["coach"]})
    group_of = {position: group for group, (positions, *_) in GROUPS.items() for position in positions}
    for row in rows.values():
        row.update({"two_points": 0, "penalties_won": 0, "sin_bins": 0, "other": rows[row["match"], row["against"]]} | {name: 0 for name in SCORERS})
    for match, team, position, tries in db.execute("SELECT match_id, team_id, position, SUM(tries) FROM player_match_stats WHERE tries > 0 GROUP BY 1, 2, 3"):
        if position in group_of:
            rows[match, team][f"tries by {group_of[position]}"] += tries
    for match, team, kind, detail in db.execute("SELECT match_id, team_id, type, COALESCE(detail, '') FROM match_events WHERE type IN ('Penalty', 'Goal', 'Missed goal')"):
        if kind == "Penalty":
            rows[match, team]["other"]["penalties_won"] += 1
        elif detail.startswith("Penalty"):
            rows[match, team]["two_points"] += 1
    for (match, _), row in rows.items():
        if match in NO_TIMELINE:
            row.update({"two_points": None, "penalties_won": None})
        if match in NO_FIGURES:
            row["set_distance"] = None
    return sorted(rows.values(), key=lambda row: (row["date"], row["match"], row["home"]))


def values(rows, part, whole):
    """(part, whole) as arrays, with nan where the source has nothing."""
    parts = np.array([np.nan if row.get(part) is None else row[part] for row in rows], float)
    wholes = np.ones(len(rows)) if whole is None else np.array([row.get(whole) or np.nan for row in rows], float)
    return np.where(np.isnan(wholes), np.nan, parts), np.where(np.isnan(parts), np.nan, wholes)
