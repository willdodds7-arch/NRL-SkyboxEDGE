"""Keeps the findings of the main play explorer pages, so that they open quickly.

`manage.py save-findings` works them out once after an import: every type of play, for all
teams together and by and against each team, over the whole of the latest season. A page
with any other filter works its findings out when it is opened. An import makes a new
database, so nothing saved ever outlives the data it came from. After a change to the rules
in findings.py, games.py or evidence.py, run the command again.
"""

import json
import sqlite3
from contextlib import closing
from dataclasses import fields

from . import explorer, queries
from .actions import ACTIONS, AVERAGES, MOVEMENT
from .explorer import PlayFilters
from .findings import LABELS, SHOWN, Finding, Search
from .games import BENCH, SETS, GameSearch

STANDS_OUT, WHEN, CHANGED, PLAYERS = (
    "What stands out from other teams", "When it is different", "What has changed this season", "Players who stand out")
WHOLE_GAMES = "games"


def search_for(db, filters, whole_games=False):
    """(the search, [(heading, findings)]), from the saved ones when there are any."""
    search = (GameSearch if whole_games else Search)(db, filters)
    row = db.execute("SELECT compared, found FROM saved_findings WHERE page = ?", [_page(filters, whole_games)]).fetchone()
    if row:
        search.compared = row[0]
        averages = _averages(filters.type, whole_games)
        return search, [(heading, [_unpack(each, averages) for each in found]) for heading, found in json.loads(row[1])]
    return search, _work_out(db, search, whole_games)


def _work_out(db, search, whole_games):
    teams = [team["team_id"] for team in queries.teams(db)]
    if whole_games:
        return list((search.report(search.subject) if search.subject else {STANDS_OUT: search.trends(teams)}).items())
    if search.subject:
        return list(zip((STANDS_OUT, WHEN, CHANGED, PLAYERS), search.together(search.subject)))
    # Early signs for every team at once would swamp the page.
    habits = [finding for team in teams for finding in search.habits(team, trends_only=True)]
    habits.sort(key=lambda finding: (LABELS.index(finding.label), -abs(finding.gap)))
    return [(STANDS_OUT, habits[:SHOWN]), (WHEN, search.splits())]


def save_all(path, workers=None):
    """Works out and saves every main page. Returns how many."""
    from concurrent.futures import ProcessPoolExecutor  # not there when the site runs inside a browser
    with closing(_open(path)) as db:
        if not explorer.has_plays(db):
            return 0
        season = queries.seasons(db)[0]
        jobs = [(path, kind, season["season"], season["first_round"], season["last_round"], team, vs)
                for each in [None, *(team["team_id"] for team in queries.teams(db))]
                for team, vs in ([(each, None), (None, each)] if each else [(None, None)])
                for kind in [*ACTIONS, WHOLE_GAMES]]
        with ProcessPoolExecutor(workers) as pool:
            rows = list(pool.map(_work_out_page, jobs))
        with db:
            db.execute("DELETE FROM saved_findings")
            db.executemany("INSERT INTO saved_findings VALUES (?, ?, ?)", rows)
    return len(rows)


def _work_out_page(job):
    path, kind, season, first_round, last_round, team, vs = job
    whole_games = kind == WHOLE_GAMES
    action = ACTIONS["run" if whole_games else kind]
    filters = PlayFilters(action.key, season, first_round, last_round, team=team, vs=vs,
                          at="start" if whole_games else action.place)
    with closing(_open(path)) as db:
        search = (GameSearch if whole_games else Search)(db, filters)
        found = [(heading, [_pack(each) for each in findings]) for heading, findings in _work_out(db, search, whole_games)]
    return _page(filters, whole_games), search.compared, json.dumps(found, separators=(",", ":"))


def _open(path):
    db = sqlite3.connect(path)
    db.row_factory = sqlite3.Row
    return db


def _page(filters, whole_games):
    """What tells one page from another: all of its filters."""
    return json.dumps([WHOLE_GAMES if whole_games else "plays", *sorted(filters.link().items())])


def _averages(kind, whole_games):
    averages = [*SETS.values(), *BENCH.values(), *MOVEMENT] if whole_games else AVERAGES.get(kind, [])
    return {average.key: average for average in averages}


def _pack(finding):
    """A finding as plain values, without what is not set."""
    packed = {each.name: value for each in fields(Finding)
              if (value := getattr(finding, each.name)) != each.default and each.name not in ("average", "also", "groups")}
    if finding.average:
        packed["average"] = finding.average.key
    if finding.also:
        packed["also"] = [_pack(other) for other in finding.also]
    if finding.label != "Early sign":
        # The other teams' games take a lot of room, and only their total is shown.
        recent, earlier = finding.groups
        packed["groups"] = [recent, earlier if finding.kind == "change" else {}]
    return packed


def _unpack(packed, averages):
    values = {name: tuple(value) if isinstance(value, list) else value for name, value in packed.items()}
    if "average" in values:
        values["average"] = averages[values["average"]]
    values["also"] = tuple(_unpack(other, averages) for other in packed.get("also", []))
    return Finding(**values)
