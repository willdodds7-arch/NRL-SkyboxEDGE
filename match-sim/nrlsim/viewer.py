"""Packs one finished match into viewer/match.json for the match viewer page."""

import base64
import gzip
import json
from pathlib import Path

import numpy as np

from .check import Tracks, read

TURF, WHITE = "#1d4532", "#ffffff"
SPARE = "#ff9a4d"  # for the away team when two clubs' colours look alike


def _rgb(colour):
    return np.array([int(colour[k:k + 2], 16) for k in (1, 3, 5)]) / 255


def _light(rgb):
    linear = np.where(rgb <= 0.04045, rgb / 12.92, ((rgb + 0.055) / 1.055) ** 2.4)
    return float(linear @ (0.2126, 0.7152, 0.0722))


def _readable(colour, ground, wanted):
    """Move a colour towards white or black until it stands out from `ground`."""
    rgb, back = _rgb(colour), _light(_rgb(ground))
    goal = np.zeros(3) if back > 0.4 else np.ones(3)
    for _ in range(40):
        high, low = max(_light(rgb), back), min(_light(rgb), back)
        if (high + 0.05) / (low + 0.05) >= wanted:
            break
        rgb = rgb + (goal - rgb) * 0.06
    return "#" + "".join(f"{round(v * 255):02x}" for v in rgb)


def _team(row, colour):
    return {"id": row["team_id"], "name": row["name"], "field": _readable(colour, TURF, 4.5), "chart": _readable(colour, WHITE, 3.5)}


def _pack(columns):
    """Differences between frames, split into low and high bytes, which compresses well."""
    steps = np.diff(columns.astype(np.int32), axis=0, prepend=0).astype(np.int16).T.ravel()
    raw = steps.view(np.uint16)
    data = np.concatenate([(raw & 255).astype(np.uint8), (raw >> 8).astype(np.uint8)]).tobytes()
    return base64.b64encode(gzip.compress(data, 9, mtime=0)).decode()


def write_match(folder, match_id, out):
    folder = Path(folder)
    match = next((m for m in read(folder, "matches") if m["match_id"] == match_id), None)
    if match is None:
        raise SystemExit(f"{folder}: there is no match {match_id!r}")
    teams = {t["team_id"]: t for t in read(folder, "teams")}
    home, away = teams[match["home_team_id"]], teams[match["away_team_id"]]
    alike = np.abs(_rgb(_readable(home["colour"], TURF, 4.5)) - _rgb(_readable(away["colour"], TURF, 4.5))).sum() < 0.6
    names = {p["player_id"]: p["name"] for p in read(folder, "players")}
    tracks = Tracks(folder / "tracks" / f"{match_id}.npz")
    index = tracks.seat

    def value(text):
        try:
            return int(text)
        except ValueError:
            try:
                return float(text)
            except ValueError:
                return text or None

    plays = [p for p in read(folder, "plays") if p["match_id"] == match_id]
    numbers = {p["play_id"]: int(p["number"]) for p in plays}
    keep = ("number", "team_id", "score_for", "score_against", "set_start", "tackle", "result", "line_break", "x", "y", "end_x", "end_y", "end_clock")
    actions = []
    for a in read(folder, "play_actions"):
        if a["play_id"] in numbers:
            row = {k: value(a[k]) for k in ("type", "kind", "team_id", "x", "y", "end_x", "end_y", "outcome", "seconds", "clock",
                                            "end_clock", "reason", "contested", "restart", "catch_x", "catch_y", "catch_clock") if a[k] != ""}
            row["play"] = numbers[a["play_id"]]
            row["player"] = index[a["player_id"]]
            if a["other_player_id"]:
                row["other"] = index[a["other_player_id"]]
            actions.append(row)
    first = {}
    for a in actions:
        first[a["play"]] = min(a["clock"], first.get(a["play"], 1e9))
    stats = [{k: value(v) for k, v in s.items() if k not in ("match_id", "team_id")} | {"player": index[s["player_id"]]}
             for s in read(folder, "player_match_stats") if s["match_id"] == match_id]

    positions = tracks.positions.copy()
    still = np.isnan(positions)
    positions[still] = 0
    frames = len(positions)
    seats = []
    for slot in range(26):
        column = tracks.players[:, slot].astype(int)
        cuts = np.flatnonzero(np.diff(column)) + 1
        seats.append([[int(f), int(column[f])] for f in (0, *cuts)])
    columns = np.concatenate([np.round(positions.reshape(frames, 52) * 100), np.round(tracks.ball * 100), tracks.holder[:, None]], axis=1)
    data = {
        "note": "Simulated by match-sim. Club names are placeholders, and every player and event is invented.",
        "match": {"id": match_id, "round": int(match["round"]), "weather": match["weather"], "half": tracks.half / tracks.hz,
                  "score": [int(match["home_score"]), int(match["away_score"])], "frames": frames, "hz": tracks.hz},
        "teams": [_team(home, home["colour"]), _team(away, SPARE if alike else away["colour"])],
        "players": [{"name": names[str(p)], "jersey": k % 19 + 1, "side": k // 19} for k, p in enumerate(tracks.ids)],
        "plays": [{k: value(p[k]) for k in keep if p[k] != ""} | {"clock": first.get(int(p["number"]), int(p["clock"]))} for p in plays],
        "actions": actions, "stats": stats, "seats": seats, "tracks": _pack(columns),
    }
    out = Path(out)
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(json.dumps(data, separators=(",", ":")), encoding="utf-8")
    print(f"{out}: {out.stat().st_size / 1e6:.1f} MB")
