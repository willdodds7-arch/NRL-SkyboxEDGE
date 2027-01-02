"""How every player and the ball moved during a play, for practice mode.

Tracking data is far bigger than the rest of the data, so each play is cut down to HZ
places a second, packed, and kept in a second file beside the database. Where there is no
tracking data, `rebuild` works out a rough version from where players stood and what
the play-by-play says happened.
"""

import os
import sqlite3
import struct
import sys
import tempfile
import zlib
from array import array
from collections import defaultdict
from contextlib import closing
from dataclasses import dataclass
from math import hypot
from pathlib import Path

HZ = 5  # places kept a second
LEAD = 2.0  # seconds shown before the ball leaves dummy half
AFTER = 0.4  # seconds shown after the play ends
LONGEST = 20  # seconds
ABSENT = -32768

# For rebuilding a play. All are rough guesses, in metres a second unless they say otherwise.
PASS_SPEED, KICK_SPEED, RUN_SPEED, ATTACK_SPEED, LINE_SPEED, TOP_SPEED = 15, 18, 6, 4, 3.5, 7
SLIDE = 0.5  # how far a defender follows the ball across the field, where 1 is all the way
FACING = 1.5  # metres in front of the ball where the line stops


@dataclass
class Motion:
    """Paths are lists of (x, y) in metres, HZ a second, from the view of the team with the ball."""
    attack: dict  # {jersey: path}
    defence: dict
    ball: list  # (x, y, height)
    holder: list  # the jersey with the ball at each moment: below 0 for a defender, 0 for nobody
    left: float  # seconds from the first place to the ball leaving dummy half
    kick: tuple | None = None  # the last kick: seconds after the ball left when it was kicked and landed, and x, y of where
    recorded: bool = True

    @property
    def seconds(self):
        return (len(self.ball) - 1) / HZ


def beside(db_path):
    """Where the movement for this database is kept."""
    db_path = Path(db_path)
    return db_path.with_name(f"{db_path.stem}-motion.db")


def starts(plays, actions):
    """{play_id: the action that took the ball from dummy half}, for plays that began there."""
    teams, first = {play["play_id"]: play["team_id"] for play in plays}, {}
    for action in sorted(actions, key=lambda row: row["number"]):
        if action["type"] in ("pass", "run", "kick") and action["team_id"] == teams.get(action["play_id"]):
            first.setdefault(action["play_id"], action)
    return {play_id: action for play_id, action in first.items() if action["kind"] in ("Dummy half", "Dummy-half run")}


def save(folder, data, db_path, add=False):
    """Keep the movement in `folder`/tracks for the plays in `data`. Returns how many plays have it.

    Without `add`, movement from earlier imports goes. With it, only the matches in `data` change.
    """
    path = beside(db_path)
    if add and not data["plays"]:
        return 0
    handle, temporary = tempfile.mkstemp(dir=path.parent, suffix=".importing")
    os.close(handle)
    try:
        with closing(sqlite3.connect(temporary)) as db:
            if add and path.exists():
                with closing(sqlite3.connect(path)) as old:
                    old.backup(db)
            db.execute("CREATE TABLE IF NOT EXISTS motion (play_id TEXT PRIMARY KEY, match_id TEXT NOT NULL, moves BLOB NOT NULL)")
            db.executemany("DELETE FROM motion WHERE match_id = ?", {(play["match_id"],) for play in data["plays"]})
            if (Path(folder) / "tracks").is_dir():
                db.executemany("INSERT INTO motion VALUES (?, ?, ?)", from_tracks(folder, data))
            db.commit()
            count = db.execute("SELECT COUNT(*) FROM motion").fetchone()[0]
        if count:
            os.replace(temporary, path)
        else:
            path.unlink(missing_ok=True)
        return count
    finally:
        Path(temporary).unlink(missing_ok=True)


def from_tracks(folder, data):
    """Rows of (play_id, match_id, packed movement), read from files in the match simulator's format.

    See looks.from_tracks for `positions` and `players`. `ball` is [frame, x, y or height] and
    `holder` is the slot of the player with the ball, or -1.
    """
    import numpy as np  # only needed here, so the website runs without it

    home = {row["match_id"]: row["home_team_id"] for row in data["matches"]}
    jersey = {(row["match_id"], row["player_id"]): (row["team_id"], row["jersey"]) for row in data["player_match_stats"]}
    first, ends, plays = starts(data["plays"], data["play_actions"]), {}, defaultdict(list)
    for action in data["play_actions"]:
        if action["clock"] is not None:
            ends[action["play_id"]] = max(ends.get(action["play_id"], 0), _end(action))
    for play in data["plays"]:
        if play["play_id"] in first and play["play_id"] in ends:
            plays[play["match_id"]].append(play)
    for match_id, found in plays.items():
        path = Path(folder) / "tracks" / f"{match_id}.npz"
        if not path.exists() or match_id not in home:
            continue
        with np.load(path) as tracks:
            if not {"ball", "holder"} <= set(tracks.files):
                continue
            spots, slots, ids, ball, holder = (tracks[name] for name in ("positions", "players", "player_ids", "ball", "holder"))
            every = int(tracks["hz"]) / HZ
        for play in found:
            left = first[play["play_id"]]["clock"]
            if left is None:
                continue
            last = min(ends[play["play_id"]] + AFTER, left + LONGEST)
            frames = np.round((left - LEAD) * HZ * every + np.arange(round((last - left + LEAD) * HZ) + 1) * every).astype(int)
            frames = frames[frames < len(spots)]
            if len(frames) < 2 or frames[0] < 0:
                continue
            flip = play["team_id"] != home[match_id]
            paths, order = {}, {}
            for slot in range(spots.shape[1]):
                who, places = slots[frames, slot], spots[frames, slot]
                if (who != who[0]).any() or who[0] < 0 or (places == ABSENT).any():
                    continue  # came on or went off during the play
                team_id, number = jersey.get((match_id, str(ids[who[0]])), (None, None))
                if number is None:
                    continue
                key = number if team_id == play["team_id"] else -number
                paths[key], order[slot] = _facing(places, flip), key
            flight = np.column_stack([_facing(ball[frames, :2], flip), np.round(ball[frames, 2] / 10).astype(int)])
            held = [order.get(int(slot), 0) for slot in holder[frames]]
            yield play["play_id"], match_id, _pack({key: path.T.tolist() for key, path in paths.items()}, flight.T.tolist(), held)


def _facing(places, flip):
    """Centimetres from the home team's view, as tenths of a metre from the attack's."""
    import numpy as np
    places = places.astype(int)
    return np.round(((10000, 6800) - places if flip else places) / 10).astype(int)


def _end(action):
    """The match second at which an action stops mattering. A play-the-ball only marks the end of the tackle."""
    return action["clock"] + (0 if action["type"] in ("ruck", "penalty", "error") else action["seconds"] or 0)


def _pack(paths, ball, held):
    """Whole numbers that mostly change a little, so each is written as its change from the one before."""
    keys = sorted(paths)
    changes = array("h")
    for line in [*(line for key in keys for line in paths[key]), *ball, held]:
        changes.extend([line[0], *(now - before for before, now in zip(line, line[1:]))])
    if sys.byteorder == "big":
        changes.byteswap()
    header = struct.pack(f"<BH{len(keys)}b", len(keys), len(held), *keys)
    # The two halves of every number are kept apart, because the upper half is nearly always the same.
    halves = changes.tobytes()
    return header + zlib.compress(halves[::2] + halves[1::2], 6)


def _unpack(packed):
    count, length = struct.unpack_from("<BH", packed)
    keys = struct.unpack_from(f"<{count}b", packed, 3)
    halves = zlib.decompress(packed[3 + count:])
    mixed = bytearray(len(halves))
    mixed[::2], mixed[1::2] = halves[:len(halves) // 2], halves[len(halves) // 2:]
    changes = array("h", bytes(mixed))
    if sys.byteorder == "big":
        changes.byteswap()
    lines = []
    for start in range(0, len(changes), length):
        line, now = [], 0
        for change in changes[start:start + length]:
            now += change
            line.append(now)
        lines.append(line)
    metres = [[value / 10 for value in line] for line in lines[:-1]]
    paths = {key: list(zip(metres[2 * n], metres[2 * n + 1])) for n, key in enumerate(keys)}
    return Motion({key: path for key, path in paths.items() if key > 0},
                  {-key: path for key, path in paths.items() if key < 0},
                  list(zip(*metres[-3:])), lines[-1], LEAD)


def recorded(db_path, play_id):
    """The recorded movement of a play, or None."""
    path = beside(db_path)
    if not path.exists():
        return None
    with closing(sqlite3.connect(f"{path.resolve().as_uri()}?mode=ro", uri=True)) as db:
        row = db.execute("SELECT moves FROM motion WHERE play_id = ?", [play_id]).fetchone()
    return _unpack(row[0]) if row else None


def rebuild(actions, attack, defence):
    """A rough version of a play. `attack` and `defence` are {jersey: (x, y)} just before the ball left
    dummy half, and each action names its players by jersey, as `by` and `to`.

    Whoever touched the ball or made a tackle is in the right place when they did. Everyone else follows
    the ball in a simple way, and times that were not recorded come from the distance covered.
    """
    moves = [action for action in actions
             if action["type"] in ("pass", "run", "kick") and None not in (action["x"], action["y"], action["end_x"], action["end_y"])]
    if not moves or not attack or not defence:
        return None
    ball, touches, ended, now = [], defaultdict(list), {}, 0.0
    held, kick, catches = [], None, {}  # held is (from, until, jersey)
    for action in moves:
        start, end = (action["x"], action["y"]), (action["end_x"], action["end_y"])
        if ball and ball[-1][1:] != start:  # carried a little way before letting go
            now += _apart(ball[-1][1:], start) / RUN_SPEED
        ball.append((now, *start))
        carrier = action["by"]
        if carrier in attack:
            touches[carrier].append((now, *start))
        far, begun = _apart(start, end), now
        if action["type"] == "run":
            now += max(action["seconds"] or far / RUN_SPEED, 0.2)
            held.append((begun, now, carrier or 0))
            ended[carrier] = now
            if carrier in attack:
                touches[carrier].append((now, *end))
        else:
            takes = action["seconds"] or far / (PASS_SPEED if action["type"] == "pass" else KICK_SPEED)
            catcher = action["to"]
            if action["type"] == "pass" and catcher in attack:
                known = touches[catcher][-1] if touches[catcher] else (0, *attack[catcher])
                takes = max(takes, _apart(known[1:], end) / TOP_SPEED - (now - known[0]))
                touches[catcher].append((now + takes, *end))
            now += max(takes, 0.2)
        ball.append((now, *end))
        if action["type"] == "kick":
            kick = begun, now, *end
            if action["outcome"] == "Caught" and action["to"] in defence:
                catches = {action["to"]: (now, *end)}
    tackles = {}
    for action in actions:
        if action["type"] == "tackle" and action["by"] in defence and None not in (action["x"], action["y"]):
            tackles.setdefault(action["by"], (ended.get(action["to"], now), action["x"], action["y"]))
    seconds = min(now + AFTER, LONGEST)
    times = [n / HZ for n in range(round(seconds * HZ) + 1)]
    flight = [_at(ball, time) for time in times]
    for jersey, start in defence.items():
        if jersey in tackles and tackles[jersey][0] <= 0:
            tackles[jersey] = (1 / HZ, *tackles[jersey][1:])
    still = round(LEAD * HZ)
    return Motion(
        {jersey: _led(still, _support(start, touches.get(jersey), flight, times)) for jersey, start in attack.items()},
        {jersey: _led(still, _defend(jersey, start, catches.get(jersey) or tackles.get(jersey), flight, times)) for jersey, start in defence.items()},
        [(*spot, 0.0) for spot in _led(still, flight)],
        _led(still, [next((who for begun, until, who in held if begun <= time <= until), 0) for time in times]),
        LEAD, kick, recorded=False)


def _led(still, path):
    return [path[0]] * still + path


def _apart(one, two):
    return hypot(two[0] - one[0], two[1] - one[1])


def _at(points, time):
    """Where something is, from (time, x, y) points in order."""
    if time <= points[0][0]:
        return points[0][1:]
    for (before, x, y), (after, end_x, end_y) in zip(points, points[1:]):
        if time <= after:
            share = (time - before) / (after - before) if after > before else 1
            return x + (end_x - x) * share, y + (end_y - y) * share
    return points[-1][1:]


def _support(start, touches, flight, times):
    if touches:
        return [_at([(0, *start), *touches] if touches[0][0] > 0 else touches, time) for time in times]
    path = [start]
    for ball in flight[1:]:
        x, y = path[-1]
        path.append((x + min(max(ball[0] - 2 - x, 0), ATTACK_SPEED / HZ), y))
    return path


def _defend(jersey, start, tackle, flight, times):
    if tackle:
        return [_at([(0, *start), tackle], time) for time in times]
    path = [start]
    for ball in flight[1:]:
        x, y = path[-1]
        goal = x if jersey == 1 else ball[0] + FACING, start[1] + (ball[1] - flight[0][1]) * SLIDE
        far = _apart((x, y), goal)
        share = min(1, LINE_SPEED / HZ / far) if far else 0
        path.append((x + (goal[0] - x) * share, y + (goal[1] - y) * share))
    return path
