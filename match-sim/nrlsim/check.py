"""Checks finished files: do the actions agree with the tracks, and are the totals believable?

Everything is read back from disk, so this tests what the app will read.
"""

import csv
from collections import defaultdict
from pathlib import Path

import numpy as np

CLOSE = 0.03  # metres; positions are stored to a centimetre

# Real figures, per match for both teams together, and where they come from.
REAL = {
    "points": (50.6, "2026 rounds 1-10, SEN"),
    "play_the_balls": (284, "2021 average, NRL.com"),
    "ball_in_play_min": (55.3, "2021 average, NRL.com"),
    "metres_per_run": (8.96, "regular seasons, Rugby League Eye Test"),
    "set_restarts_per_100_tackles": (3.3, "one per 30 tackles, early 2026, AAP"),
    "goal_percentage": (75, "regular seasons, Rugby League Eye Test"),
    "distance_per_player": (6600, "2021 average, NRL.com"),
    "high_speed_per_player": (299, "2021 average above 20 km/h, NRL.com"),
    "play_the_ball_s": (3.39, "one 2026 match, nrlj.com.au"),
    "passes": (476, "one 2026 match, nrlj.com.au"),
    "runs": (391, "one 2026 match, nrlj.com.au"),
    "post_contact_metres": (1163, "one 2026 match, nrlj.com.au"),
    "line_breaks": (12, "one 2026 match, nrlj.com.au"),
    "tackles": (671, "one 2026 match, nrlj.com.au"),
    "missed_tackles": (74, "one 2026 match, nrlj.com.au"),
    "offloads": (30, "one 2026 match, nrlj.com.au"),
    "kicks": (48, "one 2026 match, nrlj.com.au"),
    "errors": (22, "2021 average, NRL.com (32 in one 2026 match)"),
    "penalties": (6, "one 2026 match, nrlj.com.au"),
}


def read(folder, name):
    with (Path(folder) / f"{name}.csv").open(newline="", encoding="utf-8") as handle:
        return list(csv.DictReader(handle))


def number(value):
    return float(value) if value not in ("", None) else None


class Tracks:
    def __init__(self, path):
        with np.load(path) as saved:
            self.positions = saved["positions"].astype(float) / 100
            self.players, self.ball = saved["players"], saved["ball"].astype(float) / 100
            self.ids, self.holder = saved["player_ids"], saved["holder"]
            self.half, self.hz = int(saved["half_time"]), int(saved["hz"])
        self.positions[self.players < 0] = np.nan
        self.seat = {str(name): k for k, name in enumerate(self.ids)}

    def at(self, player_id, clock):
        frame = round(clock * self.hz)
        slots = np.flatnonzero(self.players[frame] == self.seat[player_id])
        return self.positions[frame, slots[0]] if len(slots) else np.array([np.nan, np.nan])

    def ball_at(self, clock):
        return self.ball[round(clock * self.hz), :2]


def agreement(folder):
    """Every disagreement between the actions and the tracks, as sentences."""
    folder = Path(folder)
    plays = {p["play_id"]: p for p in read(folder, "plays")}
    matches = {m["match_id"]: m for m in read(folder, "matches")}
    actions = defaultdict(list)
    for action in read(folder, "play_actions"):
        actions[plays[action["play_id"]]["match_id"]].append(action)
    problems, checked = [], 0
    for match_id, match in matches.items():
        tracks = Tracks(folder / "tracks" / f"{match_id}.npz")

        def compare(what, action, wanted, x, y, close=CLOSE):
            nonlocal checked
            checked += 1
            mine = np.array([number(action[x]), number(action[y])], float)
            if plays[action["play_id"]]["team_id"] != match["home_team_id"]:
                mine = (100, 68) - mine
            gap = np.hypot(*(mine - wanted))
            if not gap <= close:
                problems.append(f"{action['play_id']} action {action['number']} ({action['type']}): {what} is {gap:.2f} m away")

        for a in actions[match_id]:
            clock, end = number(a["clock"]), number(a["end_clock"])
            if a["type"] in ("run", "pass", "kick", "goal", "restart", "ruck", "error", "penalty"):
                # A goal kicker stands beside the tee, so allow a stride there.
                compare("player", a, tracks.at(a["player_id"], clock), "x", "y", 1.0 if a["type"] == "goal" else CLOSE)
            if a["type"] in ("run", "pass", "kick", "goal", "restart"):
                compare("ball at the start", a, tracks.ball_at(clock), "x", "y")
                compare("ball at the end", a, tracks.ball_at(end), "end_x", "end_y")
            if a["type"] == "pass":
                compare("receiver", a, tracks.at(a["other_player_id"], end), "end_x", "end_y")
                if a["outcome"] != "Forward" and number(a["end_x"]) > number(a["x"]) + CLOSE and a["outcome"] != "Intercepted":
                    problems.append(f"{a['play_id']} action {a['number']}: the pass went forward")
            if a["type"] == "tackle":
                compare("runner where held", a, tracks.at(a["other_player_id"], end), "end_x", "end_y")
                compare("tackler at contact", a, tracks.at(a["player_id"], clock), "x", "y")
            if a["catch_clock"]:
                compare("catcher", a, tracks.at(a["other_player_id"], number(a["catch_clock"])), "catch_x", "catch_y")
        step = np.hypot(*np.moveaxis(np.diff(tracks.positions, axis=0), 2, 0)) * tracks.hz
        step[tracks.half - 1] = 0
        step[:, :][tracks.players[1:] != tracks.players[:-1]] = 0
        if np.nanmax(step) > 10:
            problems.append(f"{match_id}: a player moves at {np.nanmax(step):.1f} m/s")
        if not (np.sum(tracks.players >= 0, axis=1) <= 26).all():
            problems.append(f"{match_id}: more than 26 players on the field")
    return checked, problems


def totals(folder):
    """Averages per match, to compare with REAL."""
    plays, actions = read(folder, "plays"), read(folder, "play_actions")
    stats, matches = read(folder, "player_match_stats"), read(folder, "matches")
    games = len(matches)

    def count(test):
        return sum(1 for a in actions if test(a))

    def total(column):
        return sum(float(s[column]) for s in stats)
    rucks = [float(a["seconds"]) for a in actions if a["type"] == "ruck"]
    live = sum(float(p["end_clock"]) - float(p["clock"]) for p in plays if p["tackle"] or p["set_start"])
    made = count(lambda a: a["outcome"] == "Made")
    goals = [a["outcome"] == "Goal" for a in actions if a["kind"] == "Conversion"]
    return {
        "points": sum(int(m["home_score"]) + int(m["away_score"]) for m in matches) / games,
        "play_the_balls": len(rucks) / games,
        "ball_in_play_min": live / 60 / games,
        "metres_per_run": total("run_metres") / total("runs"),
        "set_restarts_per_100_tackles": 100 * count(lambda a: a["restart"] == "1") / len(rucks),
        "goal_percentage": 100 * sum(goals) / max(1, len(goals)),
        "distance_per_player": total("distance") / len(stats),
        "high_speed_per_player": total("high_speed_metres") / len(stats),
        "play_the_ball_s": float(np.mean(rucks)),
        "passes": count(lambda a: a["type"] == "pass") / games,
        "runs": total("runs") / games,
        "post_contact_metres": total("post_contact_metres") / games,
        "line_breaks": sum(p["line_break"] == "1" for p in plays) / games,
        "tackles": made / games,
        "missed_tackles": count(lambda a: a["outcome"] == "Missed" and a["type"] == "tackle") / games,
        "offloads": count(lambda a: a["kind"] == "Offload") / games,
        "kicks": count(lambda a: a["type"] == "kick") / games,
        "errors": count(lambda a: a["type"] == "error") / games,
        "penalties": count(lambda a: a["type"] == "penalty" and a["restart"] != "1") / games,
    }


def report(folder):
    checked, problems = agreement(folder)
    print(f"Checked {checked:,} positions against the tracks: {len(problems)} disagree")
    for problem in problems[:15]:
        print("  " + problem)
    print(f"\n{'Per match':32}{'Simulated':>10}{'Real':>8}  Source of the real figure")
    for name, value in totals(folder).items():
        real, source = REAL[name]
        print(f"{name.replace('_', ' '):32}{value:>10,.1f}{real:>8,}  {source}")
    return problems
