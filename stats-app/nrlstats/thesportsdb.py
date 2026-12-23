"""Fetches every NRL result of a season from TheSportsDB and writes the import's CSV files.

TheSportsDB (https://www.thesportsdb.com) lets anyone keep a copy of its results while building an
app. Putting the app on an app store needs its paid plan. It has scores, dates and grounds for the NRL,
but no player statistics, team statistics or play-by-play, so the app shows none of those.
"""

import csv
import json
import time
import urllib.error
import urllib.request
from datetime import date, datetime, timedelta
from pathlib import Path

from .tagged import CLUBS

API = "https://www.thesportsdb.com/api/v1/json/123/eventsround.php?id=4416&r={round}&s={season}"  # 123 is the free key
TERMS = "https://www.thesportsdb.com/docs_terms_of_use.php"
PAUSE = 2.1  # seconds between requests: the free key allows 30 a minute
MOST_ROUNDS = 30
# TheSportsDB's own numbers for the weeks of the finals, in order. Some seasons skip some.
FINALS = [125, 150, 160, 170, 180, 200]
FIXTURE_COLUMNS = ["strSeason", "intRound", "dateEventLocal", "strHomeTeam", "strAwayTeam", "intHomeScore", "intAwayScore"]
FINISHED = {"FT", "AET", "AP", "Match Finished"}


def fetch(season, number):
    """The matches of one round, as TheSportsDB gives them."""
    address = API.format(round=number, season=season)
    for wait in (5, 15, 30, None):
        try:
            with urllib.request.urlopen(address, timeout=30) as answer:
                return json.load(answer).get("events") or []
        except (urllib.error.URLError, TimeoutError, json.JSONDecodeError):
            if wait is None:
                raise
            time.sleep(wait)


def read_season(season, get=fetch, pause=PAUSE):
    """[(round, stage, event)] for every finished match. Finals carry on the round numbers."""
    found, last = [], 0
    for number in range(1, MOST_ROUNDS + 1):
        events = get(season, number)
        time.sleep(pause)
        if not events:
            break
        last = number
        found += [(number, "regular", event) for event in events]
    for number in FINALS:
        events = get(season, number)
        time.sleep(pause)
        if events:
            last += 1
            found += [(last, "finals", event) for event in events]
    return [each for each in found if is_finished(each[2])]


def is_finished(event):
    return event.get("strStatus") in FINISHED and event.get("intHomeScore") not in (None, "") \
        and event.get("intAwayScore") not in (None, "")


def played_on(event):
    """The date at the ground. Some matches carry a stand-in local date from before the draw was
    settled. It is then days away from the start time in UTC, which was updated."""
    local = date.fromisoformat(event["dateEventLocal"] or event["dateEvent"])
    if event.get("strTimestamp"):
        start = datetime.fromisoformat(event["strTimestamp"]).replace(tzinfo=None)
        if abs((start.date() - local).days) > 1:
            return (start + timedelta(hours=10)).date()  # eastern Australia, where nearly all are played
    return local


def write_season(season, folder, matches):
    """Writes the files that `import_folder` reads. Returns the number of matches."""
    ids = {row[3]: row[0] for row in CLUBS.values()}
    unknown = sorted({event[side] for _, _, event in matches for side in ("strHomeTeam", "strAwayTeam")} - set(ids))
    if unknown:
        raise ValueError(f"TheSportsDB has clubs this app does not know: {', '.join(unknown)}")
    if not matches:
        raise ValueError(f"TheSportsDB has no finished matches for {season}")
    rows, playing = [], {}
    for number, stage, event in matches:
        home, away = ids[event["strHomeTeam"]], ids[event["strAwayTeam"]]
        if stage == "regular":
            playing.setdefault(number, set()).update((home, away))
        rows.append([f"{season}-r{number:02}-{home}-{away}".lower(), season, number, stage, played_on(event).isoformat(),
                     home, away, event["intHomeScore"], event["intAwayScore"], (event.get("strVenue") or "").strip()])
    everyone = set().union(*playing.values())
    # The latest round may be half played, and a club still to play does not have a bye.
    latest = max(playing)
    settled = [number for number in playing if number != latest or any(stage == "finals" for _, stage, _ in matches)]
    byes = [[season, number, club] for number in sorted(settled) for club in sorted(everyone - playing[number])]

    folder = Path(folder)
    folder.mkdir(parents=True, exist_ok=True)

    def write(name, header, lines):
        with (folder / f"{name}.csv").open("w", newline="", encoding="utf-8") as handle:
            csv.writer(handle).writerows([header, *lines])
    write("teams", ["team_id", "name", "abbreviation", "colour"], [[row[0], row[1], row[0], row[2]] for row in CLUBS.values()])
    write("matches", ["match_id", "season", "round", "stage", "date", "home_team_id", "away_team_id", "home_score", "away_score", "venue"], rows)
    write("byes", ["season", "round", "team_id"], byes)
    write("players", ["player_id", "name"], [])
    write("player_match_stats", ["match_id", "player_id", "team_id", "position"], [])
    (folder / "source.json").write_text(json.dumps({
        "name": "TheSportsDB", "is_sample": False, "terms_url": TERMS, "terms_checked": True, "may_share": True}), encoding="utf-8")
    return len(rows)


def write_fixtures(season, path, matches):
    """Writes the same results where the tagging page looks for them, keeping other seasons in the file."""
    path = Path(path)
    kept = []
    if path.exists():
        with path.open(newline="", encoding="utf-8") as handle:
            kept = [[row.get(column, "") for column in FIXTURE_COLUMNS] for row in csv.DictReader(handle)
                    if row.get("strSeason") != str(season)]
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("w", newline="", encoding="utf-8") as handle:
        csv.writer(handle).writerows([FIXTURE_COLUMNS, *kept, *(
            [season, number, played_on(event).isoformat(), event["strHomeTeam"], event["strAwayTeam"],
             event["intHomeScore"], event["intAwayScore"]] for number, _, event in matches)])
