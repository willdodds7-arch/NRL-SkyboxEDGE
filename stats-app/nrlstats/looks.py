"""What a defender could see just before each play, and what the attack then did.

A play has a "look" when it started with a pass or run from dummy half. Its CALL is what
the attack did. Its CUES are what could be seen before the ball left dummy half: how the last
play went, and where the attackers stood MOMENT seconds earlier. Nothing later is used, or
the app would be reading the answer.

Cues about where someone stood compare them with where they usually stand for that team, on
that part of the field. Every distance here is a first guess for coaches to correct.
"""

from collections import defaultdict
from statistics import median

from .actions import FAST_RUCK, SLOW_RUCK

MOMENT = 0.5  # seconds before the ball leaves dummy half
WIDE = 12  # metres from the ruck to where a single pass ended, for a shift
BIG_GAIN, SMALL_GAIN = 12, 5  # metres gained by the play before
ASIDE = 5  # metres to one side of the ruck
MOVED, DEEPER, EDGE_DEEPER, EXTRA_MEN = 3, 2, 1.5, 2  # how far from usual counts
NEARBY = 10  # plays before and after, to see who is playing dummy half at that time
MIN_USUAL = 20  # looks needed before a team has a "usual"
THIRD = 68 / 3

CALLS = {
    "close": "run close to the ruck", "dummy": "run from dummy half", "left": "shift left", "right": "shift right",
    "attack": "attacking kick", "territory": "kick for territory",
}
TERRITORY = {"Clearing", "40/20 attempt"}
KICK_SIDES = {"kick left": "kick to the left", "kick middle": "kick to the middle", "kick right": "kick to the right"}
MEN = {"half": ("Halfback", "halfback"), "five": ("Five-eighth", "five-eighth"), "full": ("Fullback", "fullback")}

CUES = {
    "fast": "after a fast play-the-ball", "slow": "after a slow play-the-ball",
    "was left": "after a shift left", "was right": "after a shift right", "was close": "after a run close to the ruck",
    "big gain": f"after a gain of {BIG_GAIN} m or more", "small gain": f"after a gain under {SMALL_GAIN} m",
    "back tackled": "when a back was the one tackled", "other dummy": "when someone other than the usual dummy half is there",
    **{f"{key} {side}": f"when the {name} stands to the {side} of the ruck"
       for key, (_, name) in MEN.items() for side in ("left", "right")},
    **{f"{key} more {side}": f"when the {name} stands further {side} than usual"
       for key, (_, name) in MEN.items() for side in ("left", "right")},
    **{f"{key} {how}": f"when the {name} stands {'deeper' if how == 'deep' else 'flatter'} than usual"
       for key, (_, name) in MEN.items() for how in ("deep", "flat")},
    **{f"{side} edge {how}": f"when the {side} edge stands {'deeper' if how == 'deep' else 'flatter'} than usual"
       for side in ("left", "right") for how in ("deep", "flat")},
    "extra left": "when more players than usual line up on the left", "extra right": "when more players than usual line up on the right",
}
BACKS = {"Fullback", "Winger", "Centre", "Five-eighth", "Halfback"}


def pack(men):
    """{jersey: (x, y)} as text, to the nearest half metre: '7,43.5,20 9,40,12'."""
    return " ".join(f"{jersey},{round(2 * x) / 2:g},{round(2 * y) / 2:g}" for jersey, (x, y) in sorted(men.items()))


def unpack(text):
    return {int(jersey): (float(x), float(y)) for jersey, x, y in (man.split(",") for man in (text or "").split())}


def call_of(y, actions):
    """What the attack did with the ball. `actions` are its own passes, runs and kicks in order."""
    if not actions or (actions[0]["kind"] not in ("Dummy half", "Dummy-half run")):
        return None
    kick = next((a for a in actions if a["type"] == "kick"), None)
    if kick:
        return "territory" if kick["kind"] in TERRITORY else "attack"
    if actions[0]["type"] == "run":
        return "dummy"
    ends = []  # where each pass went, up to the first offload
    for action in actions:
        if action["type"] == "pass":
            if action["kind"] == "Offload":
                break
            if action["end_y"] is not None:
                ends.append(action["end_y"])
    # Any pass beyond the first receiver is a shift, however short. So is one long pass.
    across = ends[-1] - ends[0] if len(ends) > 1 else ends[0] - y if ends and abs(ends[0] - y) >= WIDE else 0
    return "left" if across < 0 else "right" if across > 0 else "close"


def usual_dummy_half(passers):
    """Who is playing dummy half at each play, given who did in every play of a team's match, in order.

    A replacement hooker is listed as an interchange player, so positions alone would not say.
    """
    found = []
    for number in range(len(passers)):
        near = passers[max(0, number - NEARBY):number + NEARBY + 1]
        found.append(max(near, key=near.count))
    return found


def third(y):
    return min(2, max(0, int(y / THIRD)))


def _measures(x, y, men, positions):
    """Where the attack stood, in metres from the ruck."""
    found = {}
    for key, (position, _) in MEN.items():
        spot = next((men[jersey] for jersey in men if positions.get(jersey) == position), None)
        if spot:
            found[key, "across"], found[key, "back"] = spot[1] - y, x - spot[0]
    spots = list(men.values())
    for side, sign in (("left", -1), ("right", 1)):
        edge = [x - spot[0] for spot in spots if sign * (spot[1] - y) > 10]
        if edge:
            found[side, "back"] = sum(edge) / len(edge)
    found["extra", "across"] = sum((spot[1] > y + 3) - (spot[1] < y - 3) for spot in spots)
    return found


def _position_cues(now, usual):
    cues = set()
    for key in MEN:
        across, back = now.get((key, "across")), now.get((key, "back"))
        if across is None:
            continue
        if abs(across) > ASIDE:
            cues.add(f"{key} {'left' if across < 0 else 'right'}")
        if (key, "across") in usual:
            moved, deeper = across - usual[key, "across"], back - usual[key, "back"]
            if abs(moved) >= MOVED:
                cues.add(f"{key} more {'left' if moved < 0 else 'right'}")
            if abs(deeper) >= DEEPER:
                cues.add(f"{key} {'deep' if deeper > 0 else 'flat'}")
    for side in ("left", "right"):
        if (side, "back") in now and (side, "back") in usual:
            deeper = now[side, "back"] - usual[side, "back"]
            if abs(deeper) >= EDGE_DEEPER:
                cues.add(f"{side} edge {'deep' if deeper > 0 else 'flat'}")
    if ("extra", "across") in usual:
        extra = now["extra", "across"] - usual["extra", "across"]
        if abs(extra) >= EXTRA_MEN:
            cues.add("extra left" if extra < 0 else "extra right")
    return cues


def add_looks(db):
    """Fill the looks table. Runs at the end of an import."""
    moves = defaultdict(list)
    for play_id, *move in db.execute(
            "SELECT a.play_id, a.type, a.kind, a.player_id, a.end_y FROM play_actions a JOIN plays p USING (play_id)"
            " WHERE a.team_id = p.team_id AND a.type IN ('pass', 'run', 'kick') ORDER BY a.play_id, a.number"):
        moves[play_id].append(dict(zip(("type", "kind", "player_id", "end_y"), move)))
    carried = dict(db.execute("SELECT play_id, player_id FROM play_actions WHERE type = 'ruck' ORDER BY number"))
    positions, jerseys = {}, defaultdict(dict)
    for match_id, team_id, player_id, jersey, position in db.execute(
            "SELECT match_id, team_id, player_id, jersey, position FROM player_match_stats"):
        positions[match_id, player_id] = position
        jerseys[match_id, team_id][jersey] = position
    stood = dict((row[0], row[1]) for row in db.execute("SELECT play_id, attack FROM formations"))

    passers = defaultdict(list)  # {(match, team): [(play, who passed or ran from dummy half)]}
    for play_id, match_id, team_id in db.execute("SELECT play_id, match_id, team_id FROM plays ORDER BY match_id, number"):
        if moves[play_id] and moves[play_id][0]["kind"] in ("Dummy half", "Dummy-half run"):
            passers[match_id, team_id].append((play_id, moves[play_id][0]["player_id"]))
    stand_ins = set()
    for listed in passers.values():
        regulars = usual_dummy_half([player for _, player in listed])
        stand_ins |= {play_id for (play_id, player), regular in zip(listed, regulars) if player != regular}

    looks, measured, before = [], {}, None
    for play in db.execute(
            "SELECT play_id, match_id, team_id, set_number, tackle, x, y, end_x, ruck_before FROM plays ORDER BY match_id, number"):
        play_id, match_id, team_id, set_number, tackle, x, y, end_x, ruck = play
        actions = moves[play_id]
        call = call_of(y, actions) if y is not None else None
        if call and tackle is not None and x is not None:
            cues = set()
            if ruck is not None:
                cues |= {"fast"} if ruck < FAST_RUCK else {"slow"} if ruck >= SLOW_RUCK else set()
            if before and before["set"] == (match_id, set_number, team_id):
                if before["call"] in ("left", "right", "close"):
                    cues.add(f"was {before['call']}")
                if before["gain"] is not None:
                    cues |= {"big gain"} if before["gain"] >= BIG_GAIN else {"small gain"} if before["gain"] < SMALL_GAIN else set()
                if positions.get((match_id, before["tackled"])) in BACKS:
                    cues.add("back tackled")
            if play_id in stand_ins:
                cues.add("other dummy")
            men = unpack(stood.get(play_id))
            if men:
                measured[play_id] = (team_id, third(y)), _measures(x, y, men, jerseys[match_id, team_id])
            kick = next((a for a in actions if a["type"] == "kick"), None)
            side = None
            if kick and kick["end_y"] is not None:
                side = ("kick left", "kick middle", "kick right")[third(kick["end_y"])]
            looks.append((play_id, call, kick["kind"] if kick else None, side, cues))
        before = {"set": (match_id, set_number, team_id), "call": call, "tackled": carried.get(play_id),
                  "gain": end_x - x if end_x is not None and x is not None else None}

    seen = defaultdict(lambda: defaultdict(list))
    for place, now in measured.values():
        for key, value in now.items():
            seen[place][key].append(value)
    usual = {place: {key: median(values) for key, values in found.items() if len(values) >= MIN_USUAL}
             for place, found in seen.items()}
    db.executemany("INSERT INTO looks VALUES (?, ?, ?, ?, ?)", [
        (play_id, call, kind, side, "|".join(sorted(
            cues | (_position_cues(measured[play_id][1], usual[measured[play_id][0]]) if play_id in measured else set()))))
        for play_id, call, kind, side, cues in looks])


def from_tracks(folder, data):
    """Rows for formations.csv, read from a match simulator or GPS export in `folder`/tracks.

    Each match is one .npz file: `positions` [frame, slot, x or y] in centimetres from the
    home team's view, `players` [frame, slot] as places in `player_ids`, and `hz`.
    """
    import numpy as np  # only needed here, so the website runs without it

    matches = {row["match_id"]: row for row in data["matches"]}
    jersey = {(row["match_id"], row["player_id"]): (row["team_id"], row["jersey"]) for row in data["player_match_stats"]}
    plays, first = defaultdict(list), {}
    for row in data["plays"]:
        plays[row["match_id"]].append(row)
    teams = {row["play_id"]: row["team_id"] for row in data["plays"]}
    for action in sorted(data["play_actions"], key=lambda row: row["number"]):
        if action["type"] in ("pass", "run", "kick") and action["team_id"] == teams.get(action["play_id"]):
            first.setdefault(action["play_id"], action)
    rows = []
    for match_id, found in plays.items():
        path = folder / "tracks" / f"{match_id}.npz"
        if not path.exists() or match_id not in matches:
            continue
        with np.load(path) as tracks:
            spots, slots, ids, hz = (tracks[name] for name in ("positions", "players", "player_ids", "hz"))
        for play in found:
            action = first.get(play["play_id"])
            if not action or action["clock"] is None or action["kind"] not in ("Dummy half", "Dummy-half run"):
                continue
            frame = min(max(0, round((action["clock"] - MOMENT) * int(hz))), len(spots) - 1)
            sides = {}
            for slot, (x, y) in enumerate(spots[frame].tolist()):
                if x == -32768:
                    continue
                team_id, number = jersey.get((match_id, str(ids[slots[frame, slot]])), (None, None))
                if number is None:
                    continue
                x, y = x / 100, y / 100
                if play["team_id"] != matches[match_id]["home_team_id"]:
                    x, y = 100 - x, 68 - y
                sides.setdefault(team_id == play["team_id"], {})[number] = x, y
            rows.append({"play_id": play["play_id"], "attack": pack(sides.get(True, {})),
                         "defence": pack(sides.get(False, {})), "_where": path.name})
    return rows
