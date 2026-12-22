"""Turns simulated matches into files.

The CSV files follow the stats app's import format (stats-app/nrlstats/importer.py),
with a few extra columns it ignores. Tracks are one compressed NumPy file per match.
The answer key goes in a separate folder, because the app must never see it.
"""

import csv
import json
from collections import defaultdict
from pathlib import Path

import numpy as np

from .clubs import ROLES
from .engine import FIELD, HZ, effects

STATS = ["minutes", "tries", "goals", "goal_attempts", "field_goals", "two_point_field_goals", "try_assists",
         "line_breaks", "line_break_assists", "tackle_breaks", "offloads", "runs", "run_metres",
         "post_contact_metres", "kick_metres", "forced_dropouts", "tackles", "missed_tackles", "errors",
         "penalties_conceded"]
COLUMNS = {
    "teams": ["team_id", "name", "abbreviation", "colour"],
    "players": ["player_id", "name"],
    "matches": ["match_id", "season", "round", "stage", "date", "home_team_id", "away_team_id", "home_score",
                "away_score", "half_time", "weather"],
    "byes": ["season", "round", "team_id"],
    "player_match_stats": ["match_id", "player_id", "team_id", "position", "jersey", *STATS,
                           "distance", "high_speed_metres", "sprints", "top_speed"],
    "plays": ["play_id", "match_id", "number", "team_id", "clock", "score_for", "score_against", "set_number",
              "set_start", "tackle", "x", "y", "end_x", "end_y", "result", "line_break", "clip_start", "clip_end",
              "end_clock"],
    "play_actions": ["play_id", "number", "type", "kind", "team_id", "player_id", "other_player_id", "x", "y",
                     "end_x", "end_y", "outcome", "seconds", "defenders", "contact", "reason", "reason_by", "clock",
                     "end_clock", "catch_x", "catch_y", "catch_clock", "contested", "contact_x", "restart", "closest",
                     "closest_player_id"],
    "spells": ["match_id", "player_id", "seconds_on", "seconds_off", "ended_by", "replaced_by"],
}
TYPES = {"Conversion": "goal", "Penalty goal": "goal", "Field goal": "goal",
         "Kick-off": "restart", "Drop-out": "restart", "Touch finder": "restart"}
HIGH_SPEED = 20 / 3.6  # the 20 km/h used in the NRL's published figures
SPRINT = 7.0  # metres a second, held for at least one second


def _r(value, places=2):
    return None if value is None else round(float(value), places)


def nearest_rival(m, action, markers):
    """The closest opponent in front of the ball player when the ball left them: (metres, seat)."""
    if action["type"] not in ("pass", "kick", "error") or action.get("kind") in TYPES:
        return None, None
    frame, slot = action["frame"], action["slot"]
    others = [s for s in range(13 * (1 - slot // 13), 13 * (1 - slot // 13) + 13)
              if not (action.get("kind") == "Dummy half" and s in markers)]
    gaps = m.track[frame, others].astype(float) - m.track[frame, slot]
    ahead = gaps[:, 0] * (1 if slot < 13 else -1) > -1  # an opponent behind the ball is offside or beaten
    distance = np.where(ahead, np.hypot(*gaps.T), np.nan)
    if np.isnan(distance).all():
        return None, None
    best = int(np.nanargmin(distance))
    return float(distance[best]), int(m.track_seat[frame, others[best]])


class Tables:
    """Rows for every CSV file, for one match or many."""

    def __init__(self):
        self.rows = {name: [] for name in COLUMNS}
        self.truth = []

    def add_clubs(self, clubs):
        for club in clubs:
            self.rows["teams"].append({"team_id": club.team_id, "name": club.name, "abbreviation": club.team_id,
                                       "colour": club.colour})
            self.rows["players"] += [{"player_id": p.player_id, "name": p.name} for p in club.squad.values()]

    def add_match(self, m, match_id, season, round_number, date):
        clubs = m.clubs
        team = [club.team_id for club in clubs]

        def person(seat):
            return None if seat is None else clubs[seat // 19].squad[seat % 19 + 1].player_id

        self.rows["matches"].append({
            "match_id": match_id, "season": season, "round": round_number, "stage": "regular", "date": date,
            "home_team_id": team[0], "away_team_id": team[1], "home_score": m.score[0], "away_score": m.score[1],
            "half_time": m.half_ends[0] / HZ, "weather": "Wet" if m.wet else "Dry"})
        play_ids = {p["number"]: f"{match_id}-{p['number']:03d}" for p in m.plays}
        for p in m.plays:
            self.rows["plays"].append({
                "play_id": play_ids[p["number"]], "match_id": match_id, "number": p["number"], "team_id": team[p["side"]],
                "clock": int(p["clock"]), "score_for": p["score_for"], "score_against": p["score_against"],
                "set_number": p["set_number"], "set_start": p["set_start"], "tackle": p["tackle"],
                "x": _r(p["x"]), "y": _r(p["y"]), "end_x": _r(p["end_x"]), "end_y": _r(p["end_y"]),
                "result": p["result"], "line_break": p["line_break"], "end_clock": _r(p["end_clock"], 1)})
        markers = {p["number"]: p["markers"] for p in m.plays}
        for a in m.actions:
            end, catch = a["end"], a.get("catch")
            closest, rival = nearest_rival(m, a, markers[a["play"]])
            self.rows["play_actions"].append({
                "play_id": play_ids[a["play"]], "number": a["number"],
                "type": TYPES.get(a.get("kind"), a["type"]) if a["type"] == "kick" else a["type"], "kind": a.get("kind"),
                "team_id": team[a["side"]], "player_id": person(a["seat"]), "other_player_id": person(a["other"]),
                "x": _r(a["at"][0]), "y": _r(a["at"][1]),
                "end_x": _r(end[0]) if end is not None else None, "end_y": _r(end[1]) if end is not None else None,
                "outcome": a.get("outcome"), "seconds": _r(a.get("seconds"), 1), "defenders": a.get("defenders"),
                "contact": a.get("contact"), "reason": a.get("reason"), "reason_by": "tagger" if a.get("reason") else None,
                "clock": a["frame"] / HZ, "end_clock": None if a["end_frame"] is None else a["end_frame"] / HZ,
                "catch_x": _r(catch[0]) if catch is not None else None, "catch_y": _r(catch[1]) if catch is not None else None,
                "catch_clock": a["catch_frame"] / HZ if catch is not None else None,
                "contested": None if a.get("contested") is None else int(a["contested"]),
                "contact_x": _r(a.get("contact_x")), "restart": a.get("restart"),
                "closest": _r(closest, 1), "closest_player_id": person(rival)})
        for t in m.truth:
            self.truth.append({"play_id": play_ids[t["play"]], "number": t["number"], "cause": t["cause"], "tiredness": t["tired"]})
        for s in m.spells:
            self.rows["spells"].append({
                "match_id": match_id, "player_id": person(s["seat"]), "seconds_on": int(s["on"]), "seconds_off": int(s["off"]),
                "ended_by": s["reason"], "replaced_by": person(s["replaced_by"])})
        self._add_stats(m, match_id, team, person)

    def _add_stats(self, m, match_id, team, person):
        stats = defaultdict(lambda: dict.fromkeys(STATS, 0))
        by_play = defaultdict(list)
        for a in m.actions:
            by_play[a["play"]].append(a)
            s, kind, outcome = stats[a["seat"]], a.get("kind"), a.get("outcome")
            if a["type"] == "run":
                gain = float(a["end"][0] - a["at"][0])
                if a.get("contact_x") is not None:
                    s["post_contact_metres"] += float(a["end"][0]) - float(a["contact_x"])
                if outcome != "Passed" or kind != "Edge run" or a.get("contact_x") is not None:
                    s["runs"] += 1
                    s["run_metres"] += max(0, gain)
            elif a["type"] == "tackle":
                s["tackles" if outcome == "Made" else "missed_tackles"] += 1
                if outcome == "Missed":
                    stats[a["other"]]["tackle_breaks"] += 1
            elif a["type"] == "pass" and kind == "Offload":
                s["offloads"] += 1
            elif a["type"] == "error":
                s["errors"] += 1
            elif a["type"] == "penalty":
                s["penalties_conceded"] += not a.get("restart")
            elif a["type"] == "kick":
                if kind in ("Conversion", "Penalty goal"):
                    s["goal_attempts"] += 1
                    s["goals"] += outcome == "Goal"
                elif kind == "Field goal":
                    s["field_goals"] += outcome == "Goal"
                elif kind not in TYPES:
                    s["kick_metres"] += float(np.hypot(*(a["end"] - a["at"])))
                    s["forced_dropouts"] += outcome == "Forced drop-out"
        for p in m.plays:
            moves = by_play[p["number"]]
            carriers = [a for a in moves if a["type"] == "run"]
            passes = [a for a in moves if a["type"] == "pass" and a["outcome"] == "Caught"]
            if p["result"] == "Try":
                stats[p["scorer"]]["tries"] += 1
                giver = next((a for a in reversed(moves) if a["type"] in ("pass", "kick") and a["other"] == p["scorer"]), None)
                if giver and giver["kind"] != "Dummy half":
                    stats[giver["seat"]]["try_assists"] += 1
            if p["line_break"]:
                breaker = next((a for a in carriers if a["end_frame"] >= p["break_frame"]), carriers[-1])
                stats[breaker["seat"]]["line_breaks"] += 1
                giver = next((a for a in reversed(passes) if a["end_frame"] <= breaker["frame"] and a["other"] == breaker["seat"]), None)
                if giver and giver["kind"] != "Dummy half":
                    stats[giver["seat"]]["line_break_assists"] += 1

        minutes = defaultdict(float)
        for s in m.spells:
            minutes[s["seat"]] += (s["off"] - s["on"]) / 60
        moved = np.hypot(*np.moveaxis(np.diff(m.track.astype(float), axis=0), 2, 0))
        moved[m.half_ends[0] - 1] = 0
        same = m.track_seat[1:] == m.track_seat[:-1]
        started = set(m.track_seat[0].tolist())
        for seat, time in sorted(minutes.items()):
            mine = moved[(m.track_seat[1:] == seat) & same]
            mine = mine[np.isfinite(mine)]
            fast = np.concatenate([[0], mine * HZ > SPRINT, [0]]).astype(int)
            starts, stops = np.flatnonzero(np.diff(fast) == 1), np.flatnonzero(np.diff(fast) == -1)
            line = {key: round(value) for key, value in stats[seat].items()}
            jersey = seat % 19 + 1
            self.rows["player_match_stats"].append({
                "match_id": match_id, "player_id": person(seat), "team_id": team[seat // 19],
                "position": ROLES[jersey] if seat in started else "Interchange", "jersey": jersey, **line,
                "minutes": round(time), "distance": round(mine.sum()),
                "high_speed_metres": round(mine[mine * HZ > HIGH_SPEED].sum()),
                "sprints": int((stops - starts >= HZ).sum()), "top_speed": _r(mine.max() * HZ, 2)})

    def write(self, folder, name):
        folder = Path(folder)
        folder.mkdir(parents=True, exist_ok=True)
        for table, columns in COLUMNS.items():
            with (folder / f"{table}.csv").open("w", newline="", encoding="utf-8") as handle:
                writer = csv.DictWriter(handle, columns, restval=None)
                writer.writeheader()
                writer.writerows(self.rows[table])
        (folder / "source.json").write_text(json.dumps({"name": name, "is_sample": True}, indent=2) + "\n", encoding="utf-8")

    def write_answers(self, folder, clubs, seed):
        folder = Path(folder)
        folder.mkdir(parents=True, exist_ok=True)
        (folder / "patterns.json").write_text(json.dumps({
            "note": "What the simulator planted. Keep this away from the app: it is for checking what the app finds.",
            "seed": seed,
            "planted": [{"team_id": c.team_id, "trait": name, "pattern": text} for c in clubs for name, text in c.traits.patterns().items()],
            "tells": [{"team_id": c.team_id, **tell} for c in clubs for tell in c.traits.tells if not tell.get("shared")],
            "shared_by_every_team": [t for t in clubs[0].traits.tells if t.get("shared")],
            "nothing_planted": [c.team_id for c in clubs
                                if not c.traits.patterns() and all(t.get("shared") for t in c.traits.tells)],
            "effects": effects(),
            "clubs": {c.team_id: vars(c.traits) for c in clubs},
            "players": {p.player_id: vars(p) for c in clubs for p in c.squad.values()},
        }, indent=1) + "\n", encoding="utf-8")
        with (folder / "causes.csv").open("w", newline="", encoding="utf-8") as handle:
            writer = csv.DictWriter(handle, ["play_id", "number", "cause", "tiredness"])
            writer.writeheader()
            writer.writerows(self.truth)


def write_tracks(m, path, answers=None):
    """Positions of the 26 players and the ball, ten times a second, in centimetres."""
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    clubs = m.clubs
    ids = np.array([clubs[s // 19].squad[s % 19 + 1].player_id for s in range(38)])
    gone = -32768
    positions = np.where(np.isnan(m.track), gone, np.round(np.nan_to_num(m.track) * 100)).astype(np.int16)
    np.savez_compressed(path, positions=positions, players=m.track_seat, player_ids=ids,
                        ball=np.round(m.ball_track * 100).astype(np.int16), holder=m.holder_track,
                        half_time=m.half_ends[0], hz=HZ)
    if answers:
        answers = Path(answers)
        answers.parent.mkdir(parents=True, exist_ok=True)
        np.savez_compressed(answers, tiredness=np.round(m.tired_track * 255).astype(np.uint8))


def write_replay(m, path, first, last):
    """Plays `first` to `last` as one file for the 2D field replay in field-replay/."""
    chosen = [p for p in m.plays if first <= p["number"] <= last]
    a, b = round(chosen[0]["clock"] * HZ), min(m.n - 1, round(chosen[-1]["end_clock"] * HZ) + HZ)
    clubs = m.clubs
    players, slot_id = [], {}
    for slot in range(26):
        for seat in np.unique(m.track_seat[a:b + 1, slot]):
            frames = [f for f in range(a, b + 1) if m.track_seat[f, slot] == seat]
            if seat < 0 or not frames:
                continue
            person = clubs[seat // 19].squad[seat % 19 + 1]
            slot_id[slot, int(seat)] = person.player_id
            players.append({"id": person.player_id, "team": "home" if slot < 13 else "away", "number": int(seat % 19 + 1),
                            "position": ROLES[person.role],
                            "track": [[_r((f - a) / HZ, 1), _r(m.track[f, slot, 0]), _r(m.track[f, slot, 1])] for f in frames]})
    possession, before = [], "start"
    for f in range(a, b + 1):
        slot = int(m.holder_track[f])
        who = None if slot < 0 else slot_id.get((slot, int(m.track_seat[f, slot])))
        if who != before:
            possession.append([_r((f - a) / HZ, 1), who])
            before = who
    numbers = {p["number"] for p in chosen}
    events = []
    for action in m.actions:
        if action["play"] in numbers and action["type"] != "tackle":
            person = clubs[action["seat"] // 19].squad[action["seat"] % 19 + 1]
            words = " ".join(str(w) for w in (action.get("kind"), action["type"], action.get("outcome")) if w)
            events.append({"t": _r((action["frame"] - a) / HZ, 1), "type": action["type"], "player": person.player_id, "text": words})
    events.sort(key=lambda e: e["t"])
    Path(path).parent.mkdir(parents=True, exist_ok=True)
    Path(path).write_text(json.dumps({
        "format": "nrl-replay", "version": 1, "sample": True, "id": f"simulated-{first}-{last}",
        "title": f"Simulated plays {first} to {last}", "source": "Simulated by match-sim. Not from a real match.",
        "field": {"length": 100, "width": 68, "inGoal": 8},
        "teams": {side: {"name": c.name, "color": c.colour} for side, c in zip(("home", "away"), clubs)},
        "duration": _r((b - a) / HZ, 1), "players": players, "possession": possession, "events": events,
        "ball": [[_r((f - a) / HZ, 1), *(_r(v) for v in m.ball_track[f])] for f in range(a, b + 1)],
    }, separators=(",", ":")), encoding="utf-8")
