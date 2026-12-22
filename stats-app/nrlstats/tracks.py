"""Turns player positions into a few measures of each play, for the explorer.

A tracks folder has one .npz file per match, named after its match_id, with:
- positions: for each moment, 26 players, (x, y) in centimetres. The home team's
  13 come first. x runs from the home team's own try line, for the whole match.
- players: for each moment, which of player_ids each of the 26 is
- hz: moments per second. Moment 0 is the start of the match clock.

Positions are too big for the app's database (about a million a match), so only
the measures are kept. They follow each play-the-ball, when both lines are set.
"""

import csv
import shutil
from pathlib import Path

import numpy as np

HALF_WAY, WIDTH = 50, 68
MOVES_UP_FOR = 1.5  # seconds
# Metres past the ball. Nearer are the markers, further are the players waiting for a kick.
LINE = (5, 16)
ATTACK_WITHIN = 25  # metres behind the ball
COLUMNS = ["line_back", "line_width", "line_speed", "attack_back"]


def add_tracks(folder, to):
    """Copies the CSV files in `folder` to `to` with COLUMNS added to plays.csv."""
    folder, to = Path(folder), Path(to)
    if not (folder / "tracks").is_dir():
        raise ValueError(f"{folder} has no tracks folder")
    to.mkdir(parents=True)
    for path in folder.iterdir():
        if path.suffix in (".csv", ".json"):
            shutil.copyfile(path, to / path.name)
    home = {row["match_id"]: row["home_team_id"] for row in _rows(folder / "matches.csv")}
    started = {}
    for action in _rows(folder / "play_actions.csv"):
        if action["type"] in ("pass", "run", "kick") and action["clock"]:
            started.setdefault(action["play_id"], float(action["clock"]))
    plays = _rows(folder / "plays.csv")
    by_match, before = {}, None
    for play in plays:
        play.update(dict.fromkeys(COLUMNS, ""))
        follows = before and (before["match_id"], before["set_number"]) == (play["match_id"], play["set_number"])
        if follows and before["result"] == "Tackle" and play["play_id"] in started and play["x"]:
            by_match.setdefault(play["match_id"], []).append(play)
        before = play
    measured = matches = 0
    for match_id, chosen in by_match.items():
        path = folder / "tracks" / f"{match_id}.npz"
        if not path.is_file():
            continue
        matches += 1
        with np.load(path, allow_pickle=False) as tracks:
            positions, hz = tracks["positions"], int(tracks["hz"])
        for play in chosen:
            found = measure(positions, hz, started[play["play_id"]], float(play["x"]), play["team_id"] == home[match_id])
            if found:
                measured += 1
                play.update({name: f"{value:.2f}" for name, value in zip(COLUMNS, found)})
    with (to / "plays.csv").open("w", newline="", encoding="utf-8") as handle:
        writer = csv.DictWriter(handle, list(plays[0]))
        writer.writeheader()
        writer.writerows(plays)
    return measured, matches


def measure(positions, hz, clock, ball_x, home_has_ball):
    """COLUMNS for one play, or None when the defence has no clear line, as near a try line."""
    start, later = round(clock * hz), round((clock + MOVES_UP_FOR) * hz)
    if later >= len(positions):
        return None
    ours, theirs = (slice(0, 13), slice(13, 26)) if home_has_ball else (slice(13, 26), slice(0, 13))

    def ahead(moment, side):
        along = positions[moment, side, 0] / 100
        return (along if home_has_ball else 2 * HALF_WAY - along) - ball_x
    defence, attack = ahead(start, theirs), ahead(start, ours)
    line = (defence >= LINE[0]) & (defence <= LINE[1])
    support = (attack < 0) & (attack >= -ATTACK_WITHIN)
    if line.sum() < 5 or support.sum() < 5:
        return None
    across = positions[start, theirs, 1][line] / 100
    moved = defence[line] - ahead(later, theirs)[line]
    return (float(np.median(defence[line])), float(np.ptp(across)), float(np.median(moved)) / MOVES_UP_FOR,
            -float(np.median(attack[support])))


def _rows(path):
    with path.open(newline="", encoding="utf-8-sig") as handle:
        return list(csv.DictReader(handle))
