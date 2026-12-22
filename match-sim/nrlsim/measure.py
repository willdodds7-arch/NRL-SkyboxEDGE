"""Measures each planted pattern and tell in finished files, to show that it can really be found there.

Everything is measured from the finished files alone, for the planted club and for
all the other clubs together. The result goes in the answer key.
"""

import json
from collections import defaultdict
from pathlib import Path

import numpy as np

from .check import Tracks, read
from .engine import CUES, EDGE_LINE, fits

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
    "dummy_half_runs": ("dummy-half runs per tackle", "share"),
    "edge_plays": ("share of runs that are edge runs", "share"),
    "bombs": ("bombs as a share of attacking kicks", "share"),
    "kick_length": ("metres per clearing kick", "share"),
    "slow_start": ("missed tackle share in the first 20 minutes, divided by after", "ratio"),
    "own_end_errors": ("handling errors per run within 30 m of its own line, divided by elsewhere", "ratio"),
    "goal_line_misses": ("missed tackle share within 20 m of its own line, divided by elsewhere", "ratio"),
    "late_knock_ons": ("handling errors per run after 60 minutes, divided by before", "ratio"),
    "dropped_kicks": ("drops per kick by the other team, kick-offs included", "share"),
    "drive": ("metres after contact per hit-up", "share"),
    "grubbers": ("grubbers as a share of attacking kicks", "share"),
    "back_carries": ("share of hit-ups on tackles 1 and 2 from inside its own 25 m by the back three", "share"),
    "kickoff_left": ("share of kick-offs landing on the left", "share"),
    "scrum_left": ("share of scrum plays whose last pass ends left of the scrum", "share"),
    "ahead_edge": ("edge runs as a share of runs when 6 or more points ahead, divided by otherwise", "ratio"),
    "early_bench": ("average minute of an interchange", "share"),
    "cut_outs": ("share of passes after dummy half that skip a player", "share"),
    "third_man": ("share of opponents' play-the-balls with three or more tacklers", "share"),
    "go_to_lock": ("share of hit-ups by the starting lock and the replacement for that position", "share"),
    "after_try": ("missed tackle share in the 5 minutes after its own try, divided by otherwise", "ratio"),
    "offside": ("offside and dissent penalties per opponents' play-the-ball", "share"),
    "six_first": ("share of edge plays that go through the five-eighth first", "share"),
    "red_zone_ruck": ("seconds per own play-the-ball within 20 m of the other line, minus elsewhere", "difference"),
    "restart_edge": ("edge runs as a share of runs after a set restart, divided by otherwise", "ratio"),
    "knock_ons": ("handling errors per run", "share"),
}


def parts(folder, leaky=()):
    """{trait: {(team, match): [amount, chances, amount in the other group, chances in the other group]}}"""
    plays = {p["play_id"]: p for p in read(folder, "plays")}
    matches = {m["match_id"]: m for m in read(folder, "matches")}
    found = {name: defaultdict(lambda: np.zeros(4)) for name in MEASURES}
    for s in read(folder, "spells"):
        if s["ended_by"] == "interchange":
            found["early_bench"][s["player_id"][:3].upper(), s["match_id"]][:2] += float(s["seconds_off"]) / 60, 1
    last_pass, tries, edge = {}, defaultdict(list), {a["play_id"] for a in read(folder, "play_actions") if a["kind"] == "Edge run"}
    for p in plays.values():
        if p["result"] == "Try":
            tries[p["team_id"], p["match_id"]].append(float(p["end_clock"]))
    kicked = {a["play_id"] for a in read(folder, "play_actions") if a["type"] == "kick"}
    for p in plays.values():
        if p["tackle"]:
            found["dummy_half_runs"][p["team_id"], p["match_id"]][1] += 1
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
            found["bombs"][mine][:2] += a["kind"] == "Bomb", 1
            found["grubbers"][mine][:2] += a["kind"] == "Grubber", 1
        if kind in ("kick", "restart"):
            found["dropped_kicks"][theirs][1] += 1
        if kind == "kick" and a["kind"] == "Clearing":
            found["kick_length"][mine][:2] += np.hypot(float(a["end_x"]) - float(a["x"]), float(a["end_y"]) - float(a["y"])), 1
        elif kind == "restart" and a["kind"] == "Kick-off":
            found["kickoff_left"][mine][:2] += float(a["end_y"]) < 34, 1
        elif kind == "pass":
            if a["kind"] == "Dummy half" and a["play_id"] in edge:
                found["six_first"][mine][:2] += a["other_player_id"][-2:] == "06", 1
            if a["kind"] not in ("Dummy half", "Offload"):
                last_pass[a["play_id"]] = a
                found["cut_outs"][mine][:2] += a["kind"] == "Cut-out", 1
            if a["kind"] == "Offload":
                found["offloads"][mine][0] += 1
            elif a["kind"] != "Dummy half" and 24 < float(a["y"]) < 44 and int(a["other_player_id"][-2:]) in WIDE:
                found["shift_left"][mine][:2] += float(a["end_y"]) < float(a["y"]), 1
        elif kind == "run":
            found["offloads"][mine][1] += 1
            found["knock_ons"][mine][1] += 1
            found["edge_plays"][mine][:2] += a["kind"] == "Edge run", 1
            found["dummy_half_runs"][mine][0] += a["kind"] == "Dummy-half run"
            found["late_knock_ons"][mine][1 if late else 3] += 1
            play = plays[a["play_id"]]
            ahead = int(play["score_for"]) - int(play["score_against"]) >= 6
            if a["kind"] in ("Edge run", "Hit-up", "Dummy-half run"):
                found["restart_edge"][mine][[0, 1] if play["set_start"] == "Set restart" else [2, 3]] += a["kind"] == "Edge run", 1
                found["ahead_edge"][mine][[0, 1] if ahead else [2, 3]] += a["kind"] == "Edge run", 1
            if a["kind"] == "Hit-up":
                found["go_to_lock"][mine][:2] += int(a["player_id"][-2:]) in (13, 17), 1
            if a["kind"] == "Hit-up" and a["contact_x"]:
                found["drive"][mine][:2] += float(a["end_x"]) - float(a["contact_x"]), 1
            if a["kind"] == "Hit-up" and play["tackle"] in ("1", "2") and float(play["x"]) < 25:
                found["back_carries"][mine][:2] += int(a["player_id"][-2:]) in (1, 2, 5), 1
            found["own_end_errors"][mine][1 if float(a["x"]) < 30 else 3] += 1
        elif kind == "error" and a["kind"].startswith("Knock-on"):
            found["knock_ons"][mine][0] += 1
            found["late_knock_ons"][mine][0 if late else 2] += 1
            if a["kind"] == "Knock-on from a kick":
                found["dropped_kicks"][mine][0] += 1
            else:
                found["own_end_errors"][mine][0 if float(a["x"]) < 30 else 2] += 1
        elif kind == "ruck":
            seconds = float(a["seconds"])
            found["late_ruck"][mine][[0, 1] if late else [2, 3]] += seconds, 1
            found["opponent_ruck"][theirs][:2] += seconds, 1
            found["ruck_penalties"][theirs][1] += 1
            found["offside"][theirs][1] += 1
            found["red_zone_ruck"][mine][[0, 1] if float(a["x"]) > 80 else [2, 3]] += seconds, 1
            if int(a["defenders"]):
                found["third_man"][theirs][:2] += int(a["defenders"]) >= 3, 1
        elif kind == "penalty" and a["kind"] in ("Ruck infringement", "Holding down"):
            found["ruck_penalties"][mine][0] += 1
        elif kind == "penalty" and a["kind"] in ("Offside", "Other", "Dissent"):
            found["offside"][mine][0] += 1
        elif kind == "tackle":
            missed = a["outcome"] == "Missed"
            found["late_misses"][mine][[0, 1] if late else [2, 3]] += missed, 1
            found["goal_line_misses"][mine][[0, 1] if float(a["x"]) > 80 else [2, 3]] += missed, 1
            fresh_try = any(0 <= float(a["clock"]) - at < 300 for at in tries[mine])
            found["after_try"][mine][[0, 1] if fresh_try else [2, 3]] += missed, 1
            found["slow_start"][mine][[0, 1] if float(a["clock"]) < 1200 else [2, 3]] += missed, 1
            found["leak"][mine][[0, 1] if int(a["player_id"][-2:]) in leaky else [2, 3]] += missed, 1
    for play_id, a in last_pass.items():
        play = plays[play_id]
        if play["set_start"] == "Scrum" and play["tackle"] == "1" and abs(float(a["end_y"]) - float(play["y"])) > 3:
            before = play_id[:-3] + f"{int(play_id[-3:]) - 1:03d}"
            if plays[before]["team_id"] != play["team_id"] or plays[before]["set_number"] != play["set_number"]:
                found["scrum_left"][a["team_id"], play["match_id"]][:2] += float(a["end_y"]) < float(play["y"]), 1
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


def choice_of(actions):
    """What the team did with the ball, as one of the engine's CHOICES, or None if it broke down first."""
    if any(a["type"] == "kick" for a in actions):
        return "kick"
    kinds = {a["kind"] for a in actions if a["type"] == "run"}
    if actions[0]["type"] == "run" and actions[0]["kind"] == "Dummy-half run":
        return "dummy-half run"
    if "Hit-up" in kinds:
        return "hit-up"
    passes = [a for a in actions if a["type"] == "pass" and a["kind"] not in ("Dummy half", "Offload")]
    if "Edge run" in kinds and passes:
        return "shift left" if float(passes[0]["end_y"]) < float(passes[0]["y"]) else "shift right"
    return None


def visible_plays(folder):
    """Every play from a ruck, with what a defender could see half a second before the ball left dummy half."""
    actions, plays, out, arrivals = defaultdict(list), defaultdict(list), [], defaultdict(list)
    for s in read(folder, "spells"):
        if float(s["seconds_on"]) > 0:
            arrivals[s["match_id"], s["player_id"][:3].upper()].append(float(s["seconds_on"]))
    for a in read(folder, "play_actions"):
        actions[a["play_id"]].append(a)
    for p in read(folder, "plays"):
        plays[p["match_id"]].append(p)
    for match in read(folder, "matches"):
        tracks = Tracks(Path(folder) / "tracks" / f"{match['match_id']}.npz")
        for before, p in zip(plays[match["match_id"]], plays[match["match_id"]][1:]):
            rucks = [a for a in actions[before["play_id"]] if a["type"] == "ruck"]
            moves = sorted((a for a in actions[p["play_id"]] if a["type"] in ("pass", "run", "kick")), key=lambda a: float(a["clock"]))
            if not (rucks and moves and p["tackle"] and before["team_id"] == p["team_id"] and before["result"] == "Tackle"):
                continue
            choice = choice_of(moves)
            if choice is None:
                continue
            home = p["team_id"] == match["home_team_id"]
            now = tracks.positions[round(float(moves[0]["clock"]) * tracks.hz) - tracks.hz // 2]
            now = now if home else (100, 68) - now
            slot = 0 if home else 13
            clock, half = float(p["clock"]), float(match["half_time"])
            same = before["set_number"] == p["set_number"]
            seen = {"x": float(p["x"]), "y": float(p["y"]), "halfback": now[slot + 6], "fullback": now[slot],
                    "five_eighth": now[slot + 5], "left_winger": now[slot + 4], "right_winger": now[slot + 1],
                    "carrier": {15: 8, 16: 10}.get(int(rucks[-1]["player_id"][-2:]), int(rucks[-1]["player_id"][-2:])),
                    "ruck": float(rucks[-1]["seconds"]),
                    "dummy_half": 9 if moves[0]["player_id"][-2:] in ("09", "14") else 0,
                    "tacklers": int(rucks[-1]["defenders"]), "lock": now[slot + 12], "props": now[[slot + 7, slot + 9]],
                    "edges": now[[slot + role - 1 for role in EDGE_LINE]], "set_start": p["set_start"],
                    "line": now[slot:slot + 13], "left_centre": now[slot + 3],
                    "fresh": any(0 <= clock - on < 180 for on in arrivals[match["match_id"], p["team_id"]]),
                    "half_clock": clock - (half if clock > half else 0),
                    "lead": int(p["score_for"]) - int(p["score_against"]),
                    "offload": any(a["kind"] == "Offload" for a in actions[before["play_id"]]),
                    "gain": float(before["end_x"]) - float(before["x"]) if same else None,
                    "drift": float(before["end_y"]) - float(before["y"]) if same else None}
            out.append({"team": p["team_id"], "round": int(match["round"]), "match": match["match_id"],
                        "tackle": int(p["tackle"]), "x": seen["x"], "choice": choice,
                        "cues": {name for name, test in CUES.items() if test(seen)}})
    return out


def measure_tell(tell, plays):
    """How often the choice follows with and without the cue, in the tell's own situation."""
    low, high = tell.get("rounds", (1, 99))

    def rates(rows):
        out = {}
        for name, group in (("with_cue", [p for p in rows if tell["cue"] in p["cues"]]),
                            ("without_cue", [p for p in rows if tell["cue"] not in p["cues"]])):
            hits = sum(p["choice"] == tell["choice"] for p in group)
            out[name] = {"plays": len(group), "matches": len({p["match"] for p in group}),
                         "rate": round(hits / len(group), 3) if group else None}
        return out
    fitting = [p for p in plays if fits(tell, p["tackle"], p["x"])]
    if tell.get("shared"):
        return {"every team": rates(fitting)}
    mine = [p for p in fitting if p["team"] == tell["team_id"]]
    out = {"while it holds": rates([p for p in mine if low <= p["round"] <= high]),
           "rounds 1 to 18": rates([p for p in mine if p["round"] <= 18]),
           "rounds 19 to 27": rates([p for p in mine if p["round"] >= 19]),
           "other teams": rates([p for p in fitting if p["team"] != tell["team_id"]])}
    if "rounds" in tell:
        out["while it does not hold"] = rates([p for p in mine if not low <= p["round"] <= high])
    out["too_rare_to_find"] = min(out["while it holds"][name]["plays"] for name in ("with_cue", "without_cue")) < 40
    return out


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
    if key["tells"] or key["shared_by_every_team"]:
        plays = visible_plays(folder)
        for tell in key["tells"] + key["shared_by_every_team"]:
            tell["measured"] = measure_tell(tell, plays)
    path.write_text(json.dumps(key, indent=1) + "\n", encoding="utf-8")
