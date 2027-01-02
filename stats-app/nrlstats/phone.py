"""Keeps the Android app's data up to date from the phone itself, by asking NRL.com for what is new.

It uses the same steps as the weekly update, but only for the season under way: earlier ones are already in the app's
database. `android/phone_data.js` runs it inside the app, one step at a time, and keeps the folder and the database on the phone.
"""

import csv
import hashlib
import html
import io
import json
import re
import sqlite3
import urllib.error
import zipfile
from contextlib import closing
from datetime import datetime, timedelta, timezone
from pathlib import Path

from . import nrlcom
from .importer import FILES, import_folder
from .packing import SAVED
from .weekly import _changes, _matches

ANSWERS, SEEN, SEASON = "answers.json", "seen.json", "season.json"
STEPS = ("season", "ahead", "squads", "weather")
AS_THEY_STAND = ("fixtures", "injuries", "squads", "named_sides")  # an empty list means there are none now
# How long an answer is good for, by what is in its address. The draw has its own rule.
GOOD_FOR = (("/casualty-ward/", timedelta(hours=2)), ("/players/data", timedelta(hours=20)), ("competition=116", timedelta(hours=20)),
            ("open-meteo", timedelta(hours=12)))
MATCH_PAGE = timedelta(minutes=20)  # sides are named, and statistics are corrected
QUIET_DRAW = timedelta(hours=20)  # a round with no match near today
NEAR = timedelta(days=8)
OVER = timedelta(days=7)  # a round whose statistics have settled
PRESSED = timedelta(minutes=5)  # when the reader asks for a check


class Answers:
    """Asks an address only when the last answer may be out of date, so that opening the app often is quick and easy on NRL.com."""

    def __init__(self, get, path, now, pressed=False):
        self.get, self.path, self.now, self.pressed = get, Path(path), now, pressed
        self.kept = json.loads(self.path.read_text(encoding="utf-8")) if self.path.exists() else {}
        self.asked = set()

    def __call__(self, address):
        when, text = self.kept.get(address, (None, None))
        if when is None or address not in self.asked and self.now - datetime.fromisoformat(when) >= self.good_for(address, text):
            try:
                text = self.get(address)
            except urllib.error.HTTPError as problem:
                if problem.code != 404:
                    raise
                text = None
            self.asked.add(address)
            self.kept[address] = self.now.isoformat(timespec="seconds"), text
        if text is None:
            raise urllib.error.HTTPError(address, 404, "Not found", {}, None)
        return text

    def good_for(self, address, text):
        usual = self._usually_good_for(address, text)
        return min(usual, PRESSED) if self.pressed and usual != OVER else usual

    def _usually_good_for(self, address, text):
        if "/draw/data?competition=111" in address:
            return self._draw_good_for(text)
        if "competition=119" in address or "/pre-season-trials/" in address:
            return self._trials_good_for(text)
        return next((limit for words, limit in GOOD_FOR if words in address), MATCH_PAGE)

    def _draw_good_for(self, text):
        matches = [each for each in json.loads(text)["fixtures"] if each.get("type") == "Match"] if text else []
        starts = [nrlcom._when(start) for each in matches if (start := (each.get("clock") or {}).get("kickOffTimeLong"))]
        over = bool(matches) and all(each.get("matchState") == nrlcom.FULL_TIME for each in matches)
        if over and len(starts) == len(matches) and self.now - max(starts) > nrlcom.SETTLED + timedelta(days=1):
            return OVER
        near = any(self.now - NEAR < start < self.now + NEAR for start in starts)
        left_over = not over and any(start < self.now for start in starts)  # postponed, or its result is late
        return timedelta(0) if near or left_over else QUIET_DRAW

    def _trials_good_for(self, text):
        """The draw of the trials or one trial's page. Once a day will do, except around a match."""
        doc = json.loads(text) if text else {}
        starts = [doc.get("startTime"), *((each.get("clock") or {}).get("kickOffTimeLong") for each in doc.get("fixtures", []))]
        return MATCH_PAGE if any(start and abs(self.now - nrlcom._when(start)) < timedelta(days=1) for start in starts) else QUIET_DRAW

    def save(self):
        nrlcom._save(self.path, json.dumps({address: kept for address, kept in self.kept.items()
                                            if self.now - datetime.fromisoformat(kept[0]) < timedelta(days=8)}))


def next_season(kept, db_path):
    """The season to ask about: the latest one played, until its last match has settled, and then the next."""
    with closing(sqlite3.connect(db_path)) as db:
        latest = db.execute("SELECT MAX(season) FROM matches").fetchone()[0]
    left = any(each["season"] == latest for each in nrlcom._load(Path(kept) / "ahead.json").get("fixtures", []))
    unsettled = nrlcom._load(Path(kept) / str(latest) / "fetched.json")
    return latest if left or unsettled else latest + 1


def under_way(kept):
    """The season being asked about. It only moves on once everything fetched is in the database, so the grand final is not left behind."""
    return nrlcom._load(Path(kept) / SEASON)["season"]


def move_on(kept, db_path):
    nrlcom._save(Path(kept) / SEASON, json.dumps({"season": next_season(kept, db_path)}))


def bundle(kept, db_path):
    """The start of the phone's own folder, as a zip file: what a database does not hold, for the season under way."""
    kept, held = Path(kept), io.BytesIO()
    season = next_season(kept, db_path)
    with zipfile.ZipFile(held, "w", zipfile.ZIP_DEFLATED) as archive:
        for path in sorted([*kept.glob("*.json"), *kept.glob(f"{season}/*.json"), *kept.glob(f"origin/{season}-*.json"), *kept.glob(f"trials/{season}-*.json")]):
            if path.name != "weather.json":  # the seasons before have their weather in the database
                archive.write(path, path.relative_to(kept).as_posix())
        archive.writestr(SEASON, json.dumps({"season": season}))
    return held.getvalue()


def fetch(step, kept, get, now=None, pressed=False):
    """Asks for one kind of news. A step that fails can be tried again, and what came before it is kept."""
    now, kept = now or datetime.now(timezone.utc), Path(kept)
    season, quiet = under_way(kept), lambda _words: None
    answers = Answers(get, kept / ANSWERS, now, pressed)
    first_round = f"{nrlcom.SITE}/draw/data?competition=111&season={season}&round=1"
    try:
        is_out = nrlcom._not_out_yet(answers, first_round) is not None
        if step == "season" and is_out:
            nrlcom.fetch_season(season, kept, answers, 0, quiet, now)
            nrlcom.fetch_origin(season, kept, answers, 0)
        if step == "season":
            nrlcom.fetch_trials(season, kept, answers, 0, now)
        elif step == "ahead":
            nrlcom.fetch_ahead(season if is_out else season - 1, kept, answers, 0, now)
            if not is_out:  # nothing is left of the season before, though its matches are not in this folder
                ahead = nrlcom._load(kept / "ahead.json")
                nrlcom._save(kept / "ahead.json", json.dumps({**ahead, "fixtures": []}))
        elif step == "squads":
            nrlcom.fetch_profiles(kept, answers, 0, quiet)
        elif step == "weather":
            nrlcom.fetch_weather(kept, answers, 0, now)
    finally:
        answers.save()


def apply(kept, db_path, work):
    """Adds what was fetched to the database. Returns the results that are new or corrected, or None if nothing at all has changed.

    Only the caller's copy of the database is touched, so keep it only when this has finished."""
    kept, work = Path(kept), Path(work)
    before = _matches(db_path)
    counts = _write(kept, db_path, work)
    seen = _fingerprint(work)
    if nrlcom._load(kept / SEEN) == seen:
        move_on(kept, db_path)
        return None
    with closing(sqlite3.connect(db_path)) as db, db:
        for name in AS_THEY_STAND:
            if not counts[name]:
                db.execute(f"DELETE FROM {name}")
    import_folder(work, db_path, add=True)
    nrlcom._save(kept / SEEN, json.dumps(seen))
    move_on(kept, db_path)
    return [line.strip() for line in _changes(before, _matches(db_path)) if line.startswith("  ")]


def mark_seen(kept, db_path, work):
    """Notes that the database already holds what is in the folder, so that the first check on a phone has nothing to add."""
    _write(kept, db_path, work)
    nrlcom._save(Path(kept) / SEEN, json.dumps(_fingerprint(Path(work))))


def _write(kept, db_path, work):
    with closing(sqlite3.connect(db_path)) as db:
        known = db.execute("""SELECT p.player_id, p.name, (
            SELECT s.team_id FROM player_match_stats s JOIN matches m USING (match_id) WHERE s.player_id = p.player_id
            ORDER BY m.date DESC, m.kick_off DESC LIMIT 1) FROM players p ORDER BY p.player_id""").fetchall()
    nrlcom.write_season([under_way(kept)], kept, work, known)
    counts = {}
    for name in AS_THEY_STAND:
        with (work / f"{name}.csv").open(encoding="utf-8", newline="") as handle:
            counts[name] = sum(1 for _ in csv.DictReader(handle))
    return counts


def _fingerprint(work):
    """What the files say, without the order of the players, which depends on when each was first seen."""
    return {name: hashlib.sha256("\n".join(sorted((work / f"{name}.csv").read_text(encoding="utf-8").splitlines())).encode()).hexdigest() for name in FILES
            if (work / f"{name}.csv").exists()}


def main_pages(client, db_path, team=None):
    """{address: page} for the pages opened most, ready to show before Python has started: the menu, the draw and everything about `team`."""
    with closing(sqlite3.connect(db_path)) as db:
        wanted = re.compile(SAVED.format(db.execute("SELECT MAX(season) FROM matches").fetchone()[0]))
    pages, waiting = {}, ["/", *([f"/?us={team}"] if team else [])]
    while waiting:
        address = waiting.pop()
        answer = client.get(address)
        if answer.status_code != 200:
            continue  # the app will say what is wrong when someone opens it
        pages[address] = re.sub(r"\s*\n\s*", "\n", answer.text)
        for link in re.findall(r'href="(/[^"]*)"', pages[address]):
            link = html.unescape(link)
            about = re.match(r"/(?:\?us=|teams/|players/|draw\?|antistrat\?)(?:team=|us=)?([\w-]+)", link)
            if link not in pages and link not in waiting and wanted.fullmatch(link) and (not about or about[1] == team):
                waiting.append(link)
    return pages
