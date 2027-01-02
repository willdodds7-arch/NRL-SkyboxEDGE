"""Brings the data up to date after a round, and says what changed.

It can be run at any time and as often as you like: part way through a round, twice in a row, or again after it was
stopped. The site keeps showing the old data until the new data has passed every check.
"""

import csv
import json
import sqlite3
from contextlib import closing
from datetime import datetime, timezone
from pathlib import Path

from . import nrlcom
from .importer import import_folder

SOONEST_SEASON_MONTH = 2  # the first matches of a season are in late February


def update(kept, folder, db_path, get=nrlcom.ask, pause=nrlcom.PAUSE, now=None):
    """Fetches what is new, rebuilds the database, and returns lines that say what changed."""
    kept, now = Path(kept), now or datetime.now(timezone.utc)
    seasons = sorted(int(path.name) for path in kept.glob("20[0-9][0-9]") if path.is_dir())
    if not seasons:
        raise ValueError(f"There is nothing in {kept} to add to. Run the season command first")
    current = max(seasons[-1], now.year if now.month >= SOONEST_SEASON_MONTH else 0)
    get = _draws_once(get)
    before, draw, said = _matches(db_path), _draw(kept), []
    for season in sorted({seasons[-1], current}):  # the last one too, in case its final rounds were never fetched
        nrlcom.fetch_season(season, kept, get, pause, said.append, now)
        nrlcom.fetch_origin(season, kept, get, pause)
    for season in sorted({seasons[-1], current, current + 1}):
        nrlcom.fetch_trials(season, kept, get, pause, now)
    nrlcom.fetch_ahead(current, kept, get, pause, now)
    nrlcom.fetch_profiles(kept, get, pause, said.append)
    nrlcom.fetch_weather(kept, get, pause, now)
    nrlcom.write_season(sorted({*seasons, current}), kept, folder)
    with (Path(folder) / "matches.csv").open(encoding="utf-8", newline="") as handle:
        lost = set(before) - {row["match_id"] for row in csv.DictReader(handle)}
    if lost:
        raise ValueError(f"{len(lost)} matches that the site shows now are missing from the new data, such as {min(lost)}")
    result = import_folder(folder, db_path)
    return [*_changes(before, _matches(db_path)), *_draw_changes(draw, _draw(kept)), *_now(db_path),
            *(words for words in said if words.startswith(nrlcom.NOTE)), *(f"Warning: {words}" for words in result["warnings"])]


def _draws_once(get):
    """Asks for each page of the draw once, although both the results and what is still to come are read from it."""
    seen = {}

    def ask(address):
        if "/draw/data" not in address:
            return get(address)
        if address not in seen:
            seen[address] = get(address)
        return seen[address]
    return ask


def _matches(db_path):
    """{match id: (words for it, everything that a correction would change)}"""
    if not Path(db_path).exists():
        return {}
    with closing(sqlite3.connect(db_path)) as db:
        totals = ", ".join(f"SUM(s.{stat})" for stat in ("tries", "run_metres", "tackles", "missed_tackles", "errors", "minutes"))
        try:
            rows = db.execute(f"""
                SELECT m.match_id, m.season, m.round, h.name, m.home_score, m.away_score, a.name, {totals} FROM matches m
                JOIN teams h ON h.team_id = m.home_team_id JOIN teams a ON a.team_id = m.away_team_id
                LEFT JOIN player_match_stats s USING (match_id) GROUP BY m.match_id ORDER BY m.date, m.kick_off""").fetchall()
        except sqlite3.OperationalError:  # a database from an older version of the app
            return {}
    return {row[0]: (f"{row[1]} round {row[2]}: {row[3]} {row[4]}, {row[6]} {row[5]}", row[4:]) for row in rows}


def _changes(before, after):
    new = [words for match, (words, _) in after.items() if match not in before]
    corrected = [words for match, (words, figures) in after.items() if match in before and before[match][1] != figures]
    yield f"New matches: {len(new)}"
    yield from (f"  {words}" for words in new[-20:])
    if corrected:
        yield f"Corrected since last time: {len(corrected)}"
        yield from (f"  {words}" for words in corrected)


def _draw(kept):
    path = Path(kept) / "ahead.json"
    fixtures = json.loads(path.read_text(encoding="utf-8"))["fixtures"] if path.exists() else []
    return {(each["season"], each["round"], each["home"], each["away"]): (each["startTime"], each["venue"]) for each in fixtures
            if each["home"] in nrlcom.TEAMS and each["away"] in nrlcom.TEAMS}


def _draw_changes(before, after):
    moved = [key for key in sorted(after) if key in before and before[key] != after[key]]
    if moved:
        yield f"Moved in the draw: {len(moved)}"
    for key in moved[:20]:
        season, number, home, away = key
        (start, venue), (new_start, new_venue) = before[key], after[key]
        what = [f"{was or 'not set'} is now {now or 'not set'}" for was, now in ((start, new_start), (venue, new_venue)) if was != now]
        yield f"  {season} round {number}: {nrlcom.TEAMS[home]} v {nrlcom.TEAMS[away]}, {' and '.join(what)}"


def _now(db_path):
    with closing(sqlite3.connect(db_path)) as db:
        for words, table in (("Matches still to play", "fixtures"), ("Injured players", "injuries"), ("Players in squads", "squads"),
                             ("Pre-season trials", "trials WHERE season = (SELECT MAX(season) FROM trials)")):
            yield f"{words}: {db.execute(f'SELECT COUNT(*) FROM {table}').fetchone()[0]}"
        yield f"Sides named: {db.execute('SELECT COUNT(DISTINCT team_id) FROM named_sides').fetchone()[0]}"
