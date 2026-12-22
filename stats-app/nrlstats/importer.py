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
from contextlib import closing
from datetime import date, datetime, timezone
from pathlib import Path

from .stats import POSITIONS, RAW_STATS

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


FILES = {
    "teams": {"team_id": _text, "name": _text, "abbreviation": _text, "colour": _colour},
    "players": {"player_id": _text, "name": _text},
    "matches": {
        "match_id": _text, "season": _integer, "round": _integer,
        "stage": _one_of(["regular", "finals"]), "date": _date,
        "home_team_id": _text, "away_team_id": _text,
        "home_score": _integer, "away_score": _integer,
    },
    "byes": {"season": _integer, "round": _integer, "team_id": _text},
    "player_match_stats": {
        "match_id": _text, "player_id": _text, "team_id": _text,
        "position": _one_of(POSITIONS), "jersey": _optional_integer,
        **{stat: _optional_integer for stat in RAW_STATS},
    },
}
OPTIONAL_COLUMNS = {"jersey", *RAW_STATS}
KEYS = {
    "teams": ["team_id"], "players": ["player_id"], "matches": ["match_id"],
    "byes": ["season", "round", "team_id"],
    "player_match_stats": ["match_id", "player_id"],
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
    if not isinstance(source.get("is_sample"), bool):
        errors.append("source.json: is_sample must be true or false")
        return None
    if not source["is_sample"]:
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


def _merge_existing(db_path, source, data, errors):
    """Put the rows already in the database underneath the new ones.

    A new row replaces the old one with the same key. When a match has new
    player rows they replace all its old ones, so a corrected line-up leaves
    nobody behind.
    """
    with closing(sqlite3.connect(db_path)) as db:
        db.row_factory = sqlite3.Row
        current = db.execute("SELECT name, is_sample FROM source").fetchone()
        if (current["name"], bool(current["is_sample"])) != (source["name"], source["is_sample"]):
            errors.append(
                f"source.json: the database holds {current['name']!r}, so {source['name']!r} cannot be"
                " added to it. Import without --add to replace it")
            return data
        replaced = {row["match_id"] for row in data["player_match_stats"]}
        merged = {}
        for name, columns in FILES.items():
            rows = {}
            for old in db.execute(f"SELECT {', '.join(columns)} FROM {name}"):
                if name == "player_match_stats" and old["match_id"] in replaced:
                    continue
                rows[tuple(old[key] for key in KEYS[name])] = {**dict(old), "_where": f"existing {name}"}
            for new in data[name]:
                rows[tuple(new[key] for key in KEYS[name])] = new
            merged[name] = list(rows.values())
    return merged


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
    data = {name: _read_csv(folder, name, errors, warnings, optional=add) for name in FILES}
    counts = {name: len(rows) for name, rows in data.items()}
    if add and not any(counts.values()):
        errors.append(f"{folder} has no rows to add")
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
            db.executescript(SCHEMA.read_text(encoding="utf-8"))
            db.execute(
                "INSERT INTO source VALUES (1, ?, ?, ?, ?)",
                (source["name"], source["is_sample"], source.get("terms_url"),
                 datetime.now(timezone.utc).isoformat(timespec="seconds")),
            )
            for name, columns in FILES.items():
                names = ", ".join(columns)
                values = ", ".join(f":{column}" for column in columns)
                db.executemany(f"INSERT INTO {name} ({names}) VALUES ({values})", data[name])
        os.replace(temporary, db_path)
    except BaseException:
        Path(temporary).unlink(missing_ok=True)
        raise
    return {"source": source["name"], "warnings": warnings, "counts": counts}
