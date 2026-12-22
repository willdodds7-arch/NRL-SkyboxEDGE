"""Measures each planted pattern in finished files, to show that it can really be found there.

Every kind of pattern is measured from the CSV files alone, for the planted club and for
all the other clubs together. The result goes in the answer key.
"""

import json
from collections import defaultdict
from pathlib import Path

import numpy as np

from .check import read

ATTACKING_KICKS = ("Bomb", "Crossfield", "Grubber", "Chip")
WIDE = (1, 2, 3, 4, 5, 6, 11, 12)
HOUR = 3600
# trait -> (what is measured, how to combine the parts)
MEASURES = {
    "kick_left": ("share of attacking kicks landing on the left", "share"),
    "shift_left": ("share of passes to wide players from midfield that go left", "share"),
    "kick_early": ("share of fifth tackles with a kick", "share"),
    "offloads": ("offloads per run", "share"),
    "late_ruck": ("seconds per own play-the-ball, after 60 minutes minus before", "difference"),
    "opponent_ruck": ("seconds per opponents' play-the-ball", "share"),
    "ruck_penalties": ("ruck infringements per opponents' play-the-ball", "share"),
    "leak": ("missed tackle share in the leaky jerseys, divided by the same club's other jerseys", "ratio"),
    "late_misses": ("missed tackle share after 60 minutes, divided by before", "ratio"),
    "knock_ons": ("handling errors per run", "share"),
}


def parts(folder, leaky=()):
    """{trait: {(team, match): [amount, chances, amount in the other group, chances in the other group]}}"""
    plays = {p["play_id"]: p for p in read(folder, "plays")}
    matches = {m["match_id"]: m for m in read(folder, "matches")}
    found = {name: defaultdict(lambda: np.zeros(4)) for name in MEASURES}
    kicked = {a["play_id"] for a in read(folder, "play_actions") if a["type"] == "kick"}
    for p in plays.values():
        if p["tackle"] == "5":
            found["kick_early"][p["team_id"], p["match_id"]][:2] += p["play_id"] in kicked, 1
    for a in read(folder, "play_actions"):
        match = matches[plays[a["play_id"]]["match_id"]]
        team, kind = a["team_id"], a["type"]
        other = match["away_team_id"] if team == match["home_team_id"] else match["home_team_id"]
        mine, theirs = (team, match["match_id"]), (other, match["match_id"])
        late = float(a["clock"]) > HOUR
        if kind == "kick" and a["kind"] in ATTACKING_KICKS:
            found["kick_left"][mine][:2] += float(a["end_y"]) < 34, 1
        elif kind == "pass":
            if a["kind"] == "Offload":
                found["offloads"][mine][0] += 1
            elif a["kind"] != "Dummy half" and 24 < float(a["y"]) < 44 and int(a["other_player_id"][-2:]) in WIDE:
                found["shift_left"][mine][:2] += float(a["end_y"]) < float(a["y"]), 1
        elif kind == "run":
            found["offloads"][mine][1] += 1
            found["knock_ons"][mine][1] += 1
        elif kind == "error" and a["kind"].startswith("Knock-on"):
            found["knock_ons"][mine][0] += 1
        elif kind == "ruck":
            seconds = float(a["seconds"])
            found["late_ruck"][mine][[0, 1] if late else [2, 3]] += seconds, 1
            found["opponent_ruck"][theirs][:2] += seconds, 1
            found["ruck_penalties"][theirs][1] += 1
        elif kind == "penalty" and a["kind"] in ("Ruck infringement", "Holding down"):
            found["ruck_penalties"][mine][0] += 1
        elif kind == "tackle":
            missed = a["outcome"] == "Missed"
            found["late_misses"][mine][[0, 1] if late else [2, 3]] += missed, 1
            found["leak"][mine][[0, 1] if int(a["player_id"][-2:]) in leaky else [2, 3]] += missed, 1
    return found, {m: int(row["round"]) for m, row in matches.items()}


def combine(rows, how):
    amount, chances, amount2, chances2 = rows.sum(axis=0)
    if not chances or how != "share" and not (chances2 and amount2):
        return float("nan")
    first = amount / chances
    return first if how == "share" else first - amount2 / chances2 if how == "difference" else first / (amount2 / chances2)


def spread(rows, how):
    """The middle 95% of the measure when whole matches are drawn again at random."""
    rng = np.random.default_rng(1)
    draws = [combine(rows[rng.integers(0, len(rows), len(rows))], how) for _ in range(400)]
    return [round(float(v), 3) for v in np.nanpercentile(draws, (2.5, 97.5))]


def write_measured(folder, answers):
    """Add the measured size of every planted pattern to patterns.json."""
    path = Path(answers) / "patterns.json"
    key = json.loads(path.read_text(encoding="utf-8"))
    for item in key["planted"]:
        team, name = item["team_id"], item["trait"]
        traits = key["clubs"][team]
        found, rounds = parts(folder, traits["leaky_edge"])
        what, how = MEASURES[name]
        start = traits["starts"].get(name, 0)
        groups = {"planted": [], "same club before it starts": [], "other clubs": []}
        for (club, match), row in found[name].items():
            group = "other clubs" if club != team else "planted" if rounds[match] >= start else "same club before it starts"
            groups[group].append(row)
        item["measured"] = {"what": what} | {
            group: {"value": round(float(combine(np.array(rows), how)), 3), "range_95": spread(np.array(rows), how),
                    "matches": len(rows)} for group, rows in groups.items() if rows}
        if "planted" not in item["measured"]:
            continue  # it starts after the last round played
        mine, others = item["measured"]["planted"], item["measured"]["other clubs"]["value"]
        item["measured"]["clear_of_other_clubs"] = not mine["range_95"][0] <= others <= mine["range_95"][1]
    path.write_text(json.dumps(key, indent=1) + "\n", encoding="utf-8")
