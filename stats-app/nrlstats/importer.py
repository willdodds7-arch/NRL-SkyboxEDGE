"""Load a folder of CSV files into the database.

This is the seam for a real data source: write a small adapter that produces
these files, and nothing else in the app has to change. The format is described
in README.md. An import either replaces everything or adds
to what is there, and only if every row is valid, so a bad file can never leave
the app half updated.
"""

import csv
import json
import os
import re
import sqlite3
import tempfile
from collections import deque
from contextlib import closing
from datetime import date, datetime, timezone
from pathlib import Path

from . import motion
from .actions import ACTIONS, CONTACT, REASONS, RESULTS, SET_STARTS
from .looks import add_looks, from_tracks
from .prediction import add_strengths
from .queries import add_recorded
from .stats import POSITIONS, RAW_STATS
from .tells import add_tells
from .value import add_values

SCHEMA = Path(__file__).with_name("schema.sql")
MAX_ERRORS_SHOWN = 20


class ImportFailed(Exception):
    def __init__(self, errors):
        self.errors = errors
        shown = errors[:MAX_ERRORS_SHOWN]
        if len(errors) > len(shown):
            shown = shown + [f"... and {len(errors) - len(shown)} more"]
        super().__init__("\n".join(shown))


def _text(value):
    if not value:
        raise ValueError("is empty")
    return value


def _integer(value):
    if not re.fullmatch(r"\d+", value, re.ASCII):
        raise ValueError(f"must be a whole number of 0 or more, not {value!r}")
    return int(value)


def _optional_integer(value):
    return _integer(value) if value else None


def _colour(value):
    if not re.fullmatch(r"#[0-9a-fA-F]{6}", value):
        raise ValueError(f"must look like #1a2b3c, not {value!r}")
    return value


def _date(value):
    try:
        return date.fromisoformat(value).isoformat()
    except ValueError:
        raise ValueError(f"must look like 2026-03-05, not {value!r}") from None


def _one_of(options):
    def parse(value):
        if value not in options:
            raise ValueError(f"must be one of {', '.join(options)}, not {value!r}")
        return value
    return parse


def _decimal(low, high):
    def parse(value):
        if not value:
            return None
        if not re.fullmatch(r"-?\d+(\.\d+)?", value, re.ASCII) or not low <= float(value) <= high:
            raise ValueError(f"must be a number from {low} to {high}, not {value!r}")
        return float(value)
    return parse


def _optional(parse):
    return lambda value: parse(value) if value else None


def _formation(value):
    """Where one side stood, as `jersey,x,y` for each player, with spaces between."""
    if value and not re.fullmatch(r"\d+,-?\d+(\.\d+)?,-?\d+(\.\d+)?( \d+,-?\d+(\.\d+)?,-?\d+(\.\d+)?)*", value, re.ASCII):
        raise ValueError(f"must be jersey,x,y for each player with spaces between, not {value[:40]!r}")
    return value or None


ALONG, ACROSS = _decimal(-15, 115), _decimal(-5, 73)  # metres; a little past every line

FILES = {
    "teams": {"team_id": _text, "name": _text, "abbreviation": _text, "colour": _colour},
    "players": {"player_id": _text, "name": _text, "height": _optional_integer, "weight": _optional_integer, "born": _optional(_date)},
    "matches": {
        "match_id": _text, "season": _integer, "round": _integer,
        "stage": _one_of(["regular", "finals"]), "date": _date,
        "home_team_id": _text, "away_team_id": _text,
        "home_score": _integer, "away_score": _integer, "weather": _optional(_one_of(["Dry", "Wet"])),
        "venue": _optional(_text), "city": _optional(_text), "kick_off": _optional(_text), "attendance": _optional_integer,
        "conditions": _optional(_text), "ground": _optional(_text), "referee": _optional(_text),
        "temperature": _decimal(-30, 60), "humidity": _optional_integer, "rain": _decimal(0, 500), "wind": _decimal(0, 300),
    },
    "byes": {"season": _integer, "round": _integer, "team_id": _text},
    "player_match_stats": {
        "match_id": _text, "player_id": _text, "team_id": _text,
        "position": _one_of(POSITIONS), "jersey": _optional_integer,
        **{stat: _optional_integer for stat in RAW_STATS}, "play_the_ball_seconds": _decimal(0, 60),
        "distance": _decimal(0, 30_000), "high_speed_metres": _decimal(0, 10_000), "sprints": _optional_integer,
        "top_speed": _decimal(0, 15),
    },
    "team_match_stats": {
        "match_id": _text, "team_id": _text, "half_time_score": _optional_integer, "possession": _decimal(0, 100),
        "sets": _optional_integer, "completed_sets": _optional_integer, "completion": _decimal(0, 100),
        "set_distance": _decimal(0, 100), "play_the_ball_seconds": _decimal(0, 60), "kick_defusal": _decimal(0, 100),
        "interchanges": _optional_integer, "coach": _optional(_text),
    },
    "fixtures": {
        "season": _integer, "round": _integer, "home_team_id": _text, "away_team_id": _text, "date": _optional(_date),
        "kick_off": _optional(_text), "venue": _optional(_text), "city": _optional(_text), "page": _optional(_text),
    },
    "injuries": {"team_id": _text, "name": _text, "player_id": _optional(_text), "injury": _text, "expected_return": _text},
    "squads": {"team_id": _text, "name": _text, "player_id": _optional(_text)},
    "named_sides": {"season": _integer, "round": _integer, "team_id": _text, "jersey": _integer, "name": _text, "player_id": _optional(_text)},
    "trials": {
        "trial_id": _text, "season": _integer, "round": _integer, "home_team_id": _text, "away_team_id": _text, "date": _optional(_date),
        "kick_off": _optional(_text), "venue": _optional(_text), "city": _optional(_text), "page": _optional(_text),
        "home_score": _optional_integer, "away_score": _optional_integer,
    },
    "trial_players": {
        "trial_id": _text, "team_id": _text, "player_id": _text, "name": _text,
        "jersey": _optional_integer, "position": _optional(_text), "minutes": _optional_integer,
    },
    "rep_games": {"player_id": _text, "date": _date, "game": _text, "side": _text, "minutes": _integer},
    "match_events": {
        "match_id": _text, "number": _integer, "clock": _integer, "type": _text, "detail": _optional(_text), "team_id": _text,
        "player_id": _optional(_text), "other_player_id": _optional(_text),
    },
    "plays": {
        "play_id": _text, "match_id": _text, "number": _integer, "team_id": _text, "clock": _integer,
        "score_for": _optional_integer, "score_against": _optional_integer,
        "set_number": _integer, "set_start": _optional(_one_of(SET_STARTS)), "tackle": _optional_integer,
        "x": ALONG, "y": ACROSS, "end_x": ALONG, "end_y": ACROSS,
        "result": _optional(_one_of(RESULTS)), "line_break": _optional(_one_of(["0", "1"])),
        "end_clock": _decimal(0, 10_000), "clip_start": _decimal(0, 100_000), "clip_end": _decimal(0, 100_000),
        "line_back": _decimal(-20, 60), "line_width": _decimal(0, 80), "line_speed": _decimal(-10, 12),
        "attack_back": _decimal(-20, 60),
    },
    "play_actions": {
        "play_id": _text, "number": _integer, "type": _one_of(list(ACTIONS)), "kind": _optional(_text),
        "team_id": _text, "player_id": _optional(_text), "other_player_id": _optional(_text),
        "x": ALONG, "y": ACROSS, "end_x": ALONG, "end_y": ACROSS,
        "outcome": _optional(_text), "clock": _decimal(0, 10_000), "seconds": _decimal(0, 60), "defenders": _optional_integer,
        "contact": _optional(_one_of(CONTACT)), "reason": _optional(_one_of(REASONS)),
        "reason_by": _optional(_one_of(["tagger", "app"])),
        "closest": _decimal(0, 150), "closest_player_id": _optional(_text),
        "contact_x": ALONG, "contested": _optional(_one_of(["0", "1"])), "restart": _optional(_one_of(["0", "1"])),
    },
    "spells": {
        "match_id": _text, "player_id": _text, "seconds_on": _integer, "seconds_off": _integer,
        "ended_by": _optional(_text),
    },
    "formations": {"play_id": _text, "attack": _formation, "defence": _formation},
}
OPTIONAL_FILES = {"team_match_stats", "match_events", "fixtures", "injuries", "squads", "named_sides", "rep_games", "trials", "trial_players", "plays", "play_actions", "spells", "formations"}  # not every source has these
OPTIONAL_COLUMNS = {
    "jersey", *RAW_STATS, "score_for", "score_against", "set_start", "tackle", "x", "y", "end_x", "end_y",
    "result", "line_break", "clip_start", "clip_end", "kind", "other_player_id", "outcome", "seconds", "defenders",
    "contact", "reason", "reason_by", "closest", "closest_player_id",
    "weather", "venue", "city", "kick_off", "attendance", "conditions", "ground", "referee", "temperature", "humidity", "rain", "wind",
    "coach", "page", "height", "weight", "born", "play_the_ball_seconds", "end_clock", "ended_by", "contact_x", "contested", "restart", "line_back", "line_width", "line_speed", "attack_back",
    "distance", "high_speed_metres", "sprints", "top_speed",
}
KEYS = {
    "teams": ["team_id"], "players": ["player_id"], "matches": ["match_id"],
    "byes": ["season", "round", "team_id"],
    "player_match_stats": ["match_id", "player_id"],
    "team_match_stats": ["match_id", "team_id"], "match_events": ["match_id", "number"],
    "fixtures": ["season", "round", "home_team_id"], "injuries": ["team_id", "name"], "squads": ["team_id", "name"],
    "rep_games": ["player_id", "date"], "named_sides": ["season", "round", "team_id", "jersey"],
    "trials": ["trial_id"], "trial_players": ["trial_id", "player_id"],
    "plays": ["play_id"], "play_actions": ["play_id", "number"],
    "spells": ["match_id", "player_id", "seconds_on"],
    "formations": ["play_id"],
}


def _read_csv(folder, name, errors, warnings, optional=False):
    path = folder / f"{name}.csv"
    columns = FILES[name]
    if not path.exists():
        if not optional:
            errors.append(f"{path.name}: file is missing")
        return []
    rows, seen = [], set()
    with path.open(newline="", encoding="utf-8-sig") as handle:
        reader = csv.DictReader(handle)
        header = reader.fieldnames or []
        missing = [column for column in columns if column not in header]
        required = [column for column in missing if column not in OPTIONAL_COLUMNS]
        if required:
            errors.append(f"{path.name}: missing columns: {', '.join(required)}")
            return []
        if missing:
            warnings.append(f"{path.name}: not supplied, shown as not recorded: {', '.join(missing)}")
        unknown = [column for column in header if column not in columns]
        if unknown:
            warnings.append(f"{path.name}: ignored columns: {', '.join(unknown)}")
        for raw in reader:
            line, row = reader.line_num, {}
            for column, parse in columns.items():
                try:
                    row[column] = parse((raw.get(column) or "").strip())
                except ValueError as problem:
                    errors.append(f"{path.name} line {line}: {column} {problem}")
            if len(row) < len(columns):
                continue
            key = tuple(row[column] for column in KEYS[name])
            if key in seen:
                errors.append(f"{path.name} line {line}: duplicate {', '.join(KEYS[name])}")
                continue
            seen.add(key)
            row["_where"] = f"{path.name} line {line}"
            rows.append(row)
    return rows


def _read_source(folder, errors):
    path = folder / "source.json"
    if not path.exists():
        errors.append("source.json: file is missing")
        return None
    try:
        source = json.loads(path.read_text(encoding="utf-8"))
    except json.JSONDecodeError as problem:
        errors.append(f"source.json: not valid JSON ({problem})")
        return None
    if not isinstance(source, dict) or not isinstance(source.get("name"), str) or not source["name"]:
        errors.append("source.json: needs a name")
        return None
    if source.get("fetched_at") is not None:
        try:
            datetime.fromisoformat(source["fetched_at"])
        except (TypeError, ValueError):
            errors.append("source.json: fetched_at must be a date and time such as 2027-03-09T07:40:00+00:00")
    if not isinstance(source.get("is_sample"), bool):
        errors.append("source.json: is_sample must be true or false")
        return None
    # Matches someone tagged for this app themselves (see tagged.py) come from nobody else, so they have no terms.
    if not source["is_sample"] and source.get("own_work") is not True:
        url = source.get("terms_url")
        if not isinstance(url, str) or not url.startswith("https://"):
            errors.append("source.json: real data needs terms_url, an https link to the source's terms")
        if source.get("terms_checked") is not True:
            errors.append("source.json: real data needs terms_checked set to true once someone has read the terms")
    return source


def _check_references(data, errors, warnings):
    teams = {row["team_id"] for row in data["teams"]}
    players = {row["player_id"] for row in data["players"]}
    matches = {row["match_id"]: row for row in data["matches"]}

    for column in ("name", "abbreviation"):
        values = [row[column] for row in data["teams"]]
        for value in sorted({v for v in values if values.count(v) > 1}):
            errors.append(f"teams.csv: two teams share the {column} {value!r}")
    for row in data["matches"]:
        for side in ("home_team_id", "away_team_id"):
            if row[side] not in teams:
                errors.append(f"{row['_where']}: unknown {side} {row[side]!r}")
        if row["home_team_id"] == row["away_team_id"]:
            errors.append(f"{row['_where']}: a team cannot play itself")
    for row in data["byes"]:
        if row["team_id"] not in teams:
            errors.append(f"{row['_where']}: unknown team_id {row['team_id']!r}")

    for name in ("team_match_stats", "match_events"):
        for row in data[name]:
            match = matches.get(row["match_id"])
            if match is None:
                errors.append(f"{row['_where']}: unknown match_id {row['match_id']!r}")
            elif row["team_id"] not in (match["home_team_id"], match["away_team_id"]):
                errors.append(f"{row['_where']}: team {row['team_id']!r} did not play in this match")
            for column in ("player_id", "other_player_id"):
                if row.get(column) is not None and row[column] not in players:
                    errors.append(f"{row['_where']}: unknown {column} {row[column]!r}")

    for name, keys in (("fixtures", ("home_team_id", "away_team_id")), ("injuries", ("team_id",)), ("squads", ("team_id",)), ("named_sides", ("team_id",)),
                       ("trials", ("home_team_id", "away_team_id")), ("trial_players", ("team_id",))):
        for row in data[name]:
            errors += [f"{row['_where']}: unknown {key} {row[key]!r}" for key in keys if row[key] not in teams]
    trials = {row["trial_id"] for row in data["trials"]}
    errors += [f"{row['_where']}: unknown trial_id {row['trial_id']!r}" for row in data["trial_players"] if row["trial_id"] not in trials]
    for name in ("injuries", "squads", "named_sides", "rep_games"):
        errors += [f"{row['_where']}: unknown player_id {row['player_id']!r}" for row in data[name]
                   if row.get("player_id") is not None and row["player_id"] not in players]

    points = {}
    for row in data["player_match_stats"]:
        match = matches.get(row["match_id"])
        if match is None:
            errors.append(f"{row['_where']}: unknown match_id {row['match_id']!r}")
        elif row["team_id"] not in (match["home_team_id"], match["away_team_id"]):
            errors.append(f"{row['_where']}: team {row['team_id']!r} did not play in this match")
        if row["player_id"] not in players:
            errors.append(f"{row['_where']}: unknown player_id {row['player_id']!r}")
        key = row["match_id"], row["team_id"]
        points[key] = points.get(key, 0) + (
            4 * (row["tries"] or 0) + 2 * (row["goals"] or 0)
            + (row["field_goals"] or 0) + 2 * (row["two_point_field_goals"] or 0)
        )
    # Only a warning: a penalty try has no scorer, so real scores can differ.
    mismatched = sum(
        points.get((match["match_id"], match[f"{side}_team_id"])) not in (None, match[f"{side}_score"])
        for match in data["matches"] for side in ("home", "away")
    )
    if mismatched:
        warnings.append(f"{mismatched} team scores differ from the points of the players in that match")
    _check_plays(data, matches, players, errors)


def _check_plays(data, matches, players, errors):
    def sides(match):
        return match["home_team_id"], match["away_team_id"]

    plays, order = {}, set()
    for row in data["plays"]:
        plays[row["play_id"]] = row
        match = matches.get(row["match_id"])
        if match is None:
            errors.append(f"{row['_where']}: unknown match_id {row['match_id']!r}")
        elif row["team_id"] not in sides(match):
            errors.append(f"{row['_where']}: team {row['team_id']!r} did not play in this match")
        place = row["match_id"], row["number"]
        if place in order:
            errors.append(f"{row['_where']}: another play in this match has number {row['number']}")
        order.add(place)
    for row in data["play_actions"]:
        play, action = plays.get(row["play_id"]), ACTIONS[row["type"]]
        if play is None:
            errors.append(f"{row['_where']}: unknown play_id {row['play_id']!r}")
        elif play["match_id"] in matches and row["team_id"] not in sides(matches[play["match_id"]]):
            errors.append(f"{row['_where']}: team {row['team_id']!r} did not play in this match")
        for column in ("player_id", "other_player_id", "closest_player_id"):
            if row[column] is not None and row[column] not in players:
                errors.append(f"{row['_where']}: unknown {column} {row[column]!r}")
        for column, options in (("kind", action.kinds), ("outcome", action.outcomes)):
            if row[column] is not None and row[column] not in options:
                allowed = f"one of {', '.join(options)}" if options else "blank"
                errors.append(f"{row['_where']}: {column} of a {action.one} must be {allowed}, not {row[column]!r}")
    for row in data["formations"]:
        if row["play_id"] not in plays:
            errors.append(f"{row['_where']}: unknown play_id {row['play_id']!r}")
    for row in data["spells"]:
        if row["match_id"] not in matches:
            errors.append(f"{row['_where']}: unknown match_id {row['match_id']!r}")
        if row["player_id"] not in players:
            errors.append(f"{row['_where']}: unknown player_id {row['player_id']!r}")
        if row["seconds_off"] < row["seconds_on"]:
            errors.append(f"{row['_where']}: seconds_off is before seconds_on")


def _merge_existing(db_path, source, data, errors):
    """Put the rows already in the database underneath the new ones.

    A new row replaces the old one with the same key. When a match has new
    player rows they replace all its old ones, so a corrected line-up leaves
    nobody behind. Its plays and spells work the same way.

    Match events are left to _keep_events, because most of the rows are theirs.
    """
    with closing(sqlite3.connect(db_path)) as db:
        db.row_factory = sqlite3.Row
        current = db.execute("SELECT name, is_sample FROM source").fetchone()
        if (current["name"], bool(current["is_sample"])) != (source["name"], source["is_sample"]):
            errors.append(
                f"source.json: the database holds {current['name']!r}, so {source['name']!r} cannot be"
                " added to it. Import without --add to replace it")
            return data
        replaced = {name: {row["match_id"] for row in data[name]} for name in ("player_match_stats", "team_match_stats", "match_events", "plays", "spells")}
        old_matches = dict(db.execute("SELECT play_id, match_id FROM plays"))
        new_plays = {row["play_id"] for row in data["plays"]}
        seasons = {row["season"] for row in data["trials"]}  # a trial that is no longer listed was called off
        old_trials = {row["trial_id"] for row in db.execute("SELECT trial_id, season FROM trials") if row["season"] in seasons}
        merged = {}
        for name, columns in FILES.items():
            rows = {}
            if name in ("fixtures", "injuries", "squads", "named_sides") and data[name] or name == "match_events":
                merged[name] = data[name]  # as things stand now, so an older list says nothing
                continue
            for old in db.execute(f"SELECT {', '.join(columns)} FROM {name}"):
                if name in ("trials", "trial_players") and old["trial_id"] in old_trials:
                    continue
                if name in replaced and old["match_id"] in replaced[name]:
                    continue
                if name in ("play_actions", "formations") and (
                        old["play_id"] in new_plays or old_matches[old["play_id"]] in replaced["plays"]):
                    continue
                rows[tuple(old[key] for key in KEYS[name])] = {**dict(old), "_where": f"existing {name}"}
            for new in data[name]:
                rows[tuple(new[key] for key in KEYS[name])] = new
            merged[name] = list(rows.values())
    return merged


def _keep_events(db):
    """Copies the events of the matches that have no new ones from the database that is being added to."""
    columns = ", ".join(FILES["match_events"])
    db.execute(f"INSERT INTO match_events ({columns}) SELECT {columns} FROM old.match_events"
               " WHERE match_id NOT IN (SELECT match_id FROM main.match_events)")


def _add_context(db):
    """Work out what each action needs to explain it: the play-the-ball before it, the
    positions of its players, and how hard and how long its player had been working."""
    for ours, player in (("position", "player_id"), ("other_position", "other_player_id")):
        db.execute(
            f"UPDATE play_actions SET {ours} = (SELECT s.position FROM player_match_stats s JOIN plays p"
            f" ON p.match_id = s.match_id WHERE p.play_id = play_actions.play_id AND s.player_id = play_actions.{player})")
    # A source that marks set restarts leaves the other penalties blank.
    if db.execute("SELECT 1 FROM play_actions WHERE restart = 1 LIMIT 1").fetchone():
        db.execute("UPDATE play_actions SET restart = 0 WHERE type = 'penalty' AND restart IS NULL")
    db.execute("""
        UPDATE plays SET ruck_before = (
            SELECT a.seconds FROM plays b JOIN play_actions a ON a.play_id = b.play_id
            WHERE b.match_id = plays.match_id AND b.number = plays.number - 1
              AND b.set_number = plays.set_number AND a.type = 'ruck'
            ORDER BY a.number DESC LIMIT 1)""")
    last, tries = {}, []
    for play_id, match_id, team, clock, result in db.execute(
            "SELECT play_id, match_id, team_id, clock, result FROM plays ORDER BY match_id, number"):
        if match_id in last:
            by, when = last[match_id]
            tries.append((by, clock - when, play_id))
        if result == "Try":
            last[match_id] = team, clock
    db.executemany("UPDATE plays SET last_try_by = ?, since_try = ? WHERE play_id = ?", tries)
    for side in ("home", "away"):
        db.execute(
            f"UPDATE matches SET {side}_rest = (SELECT julianday(matches.date) - MAX(julianday(o.date)) FROM matches o"
            f" WHERE o.season = matches.season AND o.date < matches.date"
            f" AND matches.{side}_team_id IN (o.home_team_id, o.away_team_id))")
    spells = {}
    for match_id, player_id, on, off in db.execute("SELECT match_id, player_id, seconds_on, seconds_off FROM spells ORDER BY seconds_on"):
        spells.setdefault((match_id, player_id), []).append((on, off))
    done, updates = {}, []
    for play_id, number, kind, match_id, clock, player_id in db.execute(
            "SELECT a.play_id, a.number, a.type, p.match_id, p.clock, a.player_id"
            " FROM play_actions a JOIN plays p USING (play_id)"
            " WHERE a.player_id IS NOT NULL ORDER BY p.match_id, p.number, a.number"):
        key = match_id, player_id
        efforts = done.setdefault(key, deque())
        while efforts and efforts[0][0] <= clock - 600:
            efforts.popleft()
        earlier = sum(play != play_id for _, play in efforts)
        on = max((on for on, off in spells.get(key, []) if on <= clock <= off), default=None)
        updates.append((earlier, None if on is None else clock - on, play_id, number))
        if kind in ("run", "tackle"):
            efforts.append((clock, play_id))
    db.executemany("UPDATE play_actions SET recent_work = ?, spell_seconds = ? WHERE play_id = ? AND number = ?", updates)


def _settle_squads(db):
    """Leaves each player in one squad at most. NRL.com can list a player who is moving at both clubs. Between seasons the
    one he last played for goes. Once he has played this season, that club is the one that stays.
    If several are still left, nobody can say which is right and none is kept."""
    (season,), twice = db.execute("SELECT MIN(season) FROM fixtures").fetchone(), "SELECT player_id FROM squads GROUP BY player_id HAVING COUNT(*) > 1"
    for player, in db.execute(twice).fetchall():
        last = db.execute("SELECT s.team_id, m.season FROM player_match_stats s JOIN matches m USING (match_id)"
                          " WHERE s.player_id = ? ORDER BY m.date DESC LIMIT 1", (player,)).fetchone()
        if last:
            db.execute(f"DELETE FROM squads WHERE player_id = ? AND team_id {'!=' if last[1] == season else '='} ?", (player, last[0]))
    db.execute(f"DELETE FROM squads WHERE player_id IN ({twice})")


def import_folder(folder, db_path, add=False):
    """Validate `folder` and load it. Returns a summary.

    Replaces the database, or with `add` keeps what is there and adds to it. An
    addition only needs the files that have something new in them.
    """
    folder, db_path = Path(folder), Path(db_path)
    errors, warnings = [], []
    if not folder.is_dir():
        raise ImportFailed([f"{folder} is not a folder"])
    source = _read_source(folder, errors)
    if add and not db_path.exists():
        errors.append("There is no data to add to yet. Import without --add first")
    data = {name: _read_csv(folder, name, errors, warnings, optional=add or name in OPTIONAL_FILES) for name in FILES}
    if not errors and not data["formations"] and (folder / "tracks").is_dir():
        try:
            data["formations"] = from_tracks(folder, data)
        except ImportError:
            warnings.append("tracks: install numpy to read where players stood. Without it, some tells cannot be found")
    counts = {name: len(rows) for name, rows in data.items()}
    if add and not any(counts.values()):
        errors.append(f"{folder} has no rows to add")
    new = {name: data[name] for name in ("plays", "play_actions")}
    if not errors and add:
        data = _merge_existing(db_path, source, data, errors)
    if not errors:
        _check_references(data, errors, warnings)
        if not data["matches"]:
            errors.append("matches.csv: there are no matches")
    if errors:
        raise ImportFailed(errors)

    db_path.parent.mkdir(parents=True, exist_ok=True)
    handle, temporary = tempfile.mkstemp(dir=db_path.parent, suffix=".importing")
    os.close(handle)
    try:
        with closing(sqlite3.connect(temporary)) as db, db:
            db.execute("PRAGMA foreign_keys = ON")
            if add:
                db.execute("ATTACH ? AS old", (str(db_path),))
            db.executescript(SCHEMA.read_text(encoding="utf-8"))
            db.execute(
                "INSERT INTO source VALUES (1, ?, ?, ?, ?, ?, ?)",
                (source["name"], source["is_sample"], source.get("terms_url"), source.get("may_share") is True,
                 datetime.now(timezone.utc).isoformat(timespec="seconds"), source.get("fetched_at")),
            )
            for name, columns in FILES.items():
                names = ", ".join(columns)
                values = ", ".join(f":{column}" for column in columns)
                db.executemany(f"INSERT INTO {name} ({names}) VALUES ({values})", data[name])
            if add:
                _keep_events(db)
            _add_context(db)
            add_values(db)
            add_looks(db)
            add_tells(db)
            _settle_squads(db)
            add_strengths(db)
            add_recorded(db)
            db.execute("ANALYZE")  # tells SQLite how big each table is, which halves the time of the slower pages
        os.replace(temporary, db_path)
    except BaseException:
        Path(temporary).unlink(missing_ok=True)
        raise
    try:
        motion.save(folder, {**data, **new}, db_path, add)
    except ImportError:
        motion.beside(db_path).unlink(missing_ok=True)
        warnings.append("tracks: install numpy to keep how players moved. Without it, practice plays are rebuilt roughly")
    return {"source": source["name"], "warnings": warnings, "counts": counts}
