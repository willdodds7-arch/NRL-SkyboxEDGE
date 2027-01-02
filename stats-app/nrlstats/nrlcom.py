"""Fetches a season from NRL.com's match pages, with the weather from Open-Meteo, and writes the import's CSV files.

NRL.com's terms (https://www.nrl.com/terms-of-use) allow personal, non-commercial use only. Get the NRL's
written consent before this data is shown to anyone else or used in anything that is sold. Open-Meteo's
free service is also for non-commercial use, and its data needs a credit (CC BY 4.0).

It gives every player's statistics for each match, and the minute of each try, error, penalty and interchange.
It does not say where on the field anything happened, and has no player movement.

Answers are kept in a folder, so that running it again asks only for what is new.
"""

import csv
import html
import json
import os
import re
import time
import urllib.error
import urllib.parse
import urllib.request
from datetime import datetime, timedelta, timezone
from pathlib import Path

from .stats import POSITIONS, RAW_STATS
from .tagged import CLUBS

SITE = "https://www.nrl.com"
TERMS = "https://www.nrl.com/terms-of-use"
NAME = "NRL.com, with weather from Open-Meteo"
WHO = {"User-Agent": "nrl-stats-app/1.0"}  # the app's own name: NRL.com refuses Python's default one
PAUSE = 0.6  # seconds between requests, to go easy on the site
MOST_ROUNDS = 32
FULL_TIME = "FullTime"
SIX_AGAIN = 2020  # the first season of set restarts for ruck infringements
CLOSE_ENOUGH = 0.1  # how far the players' run metres may be from their team's, as a share of it

TEAMS = {500011: "BRI", 500013: "CBR", 500010: "CBY", 500028: "CRO", 500723: "DOL", 500004: "GLD", 500002: "MAN",
         500021: "MEL", 500003: "NEW", 500012: "NQL", 500032: "NZL", 500031: "PAR", 500014: "PEN", 500022: "SGI",
         500005: "SOU", 500001: "SYD", 500023: "WST", 500947: "PER"}
PLACES = {"2nd Row": "Second row", "Five-Eighth": "Five-eighth", "Replacement": "Interchange", "Reserve": "Interchange"}
# Ours, and NRL.com's name for the same thing.
PLAYER_STATS = {
    "minutes": "minutesPlayed", "tries": "tries", "field_goals": "onePointFieldGoals",
    "two_point_field_goals": "twoPointFieldGoals", "try_assists": "tryAssists", "line_breaks": "lineBreaks",
    "line_break_assists": "lineBreakAssists", "tackle_breaks": "tackleBreaks", "offloads": "offloads", "runs": "allRuns",
    "run_metres": "allRunMetres", "post_contact_metres": "postContactMetres", "kick_metres": "kickMetres",
    "forced_dropouts": "forcedDropOutKicks", "tackles": "tacklesMade", "missed_tackles": "missedTackles", "errors": "errors",
    "penalties_conceded": "penalties", "passes": "passes", "receipts": "receipts", "hit_ups": "hitUps",
    "dummy_half_runs": "dummyHalfRuns", "kick_return_metres": "kickReturnMetres", "kicks": "kicks", "bombs": "bombKicks",
    "grubbers": "grubberKicks", "kicks_defused": "kicksDefused", "ineffective_tackles": "ineffectiveTackles",
    "intercepts": "intercepts", "one_on_one_steals": "oneOnOneSteal", "ruck_infringements": "ruckInfringements",
    "sin_bins": "sinBins", "on_reports": "onReport",
}
TEAM_STATS = {"possession": "Possession %", "completion": "Completion Rate", "set_distance": "Average Set Distance",
              "play_the_ball_seconds": "Average Play The Ball Speed", "kick_defusal": "Kick Defusal %",
              "interchanges": "Used"}
EVENTS = {  # NRL.com's type: ours
    "Try": "Try", "Goal": "Goal", "GoalMissed": "Missed goal", "Error": "Error", "Penalty": "Penalty",
    "SetRestart": "Set restart", "LineBreak": "Line break", "KickBomb": "Bomb", "LineDropout": "Drop-out",
    "OffsideWithinTenMetres": "Inside 10 metres", "RuckInfringement": "Ruck infringement", "Interchange": "Interchange",
    "SinBin": "Sin bin", "SendOff": "Sent off", "FortyTwenty": "40/20", "TwentyForty": "20/40", "OnePointFieldGoal": "Field goal",
    "TwoPointFieldGoal": "Field goal", "OnePointFieldGoalMissed": "Missed field goal", "TwoPointFieldGoalMissed": "Missed field goal",
    "CaptainsChallenge": "Captain's challenge",
}
# Latitude and longitude, close enough for the weather. A ground is looked up first, then its city.
PLACES_ON_MAP = {
    "4 Pines Park": (-33.76, 151.25), "Campbelltown Sports Stadium": (-34.05, 150.83), "CommBank Stadium": (-33.81, 151.00),
    "Accor Stadium": (-33.85, 151.06), "Ocean Protect Stadium": (-34.04, 151.14), "Sharks Stadium": (-34.04, 151.14),
    "PointsBet Stadium": (-34.04, 151.14), "Leichhardt Oval": (-33.87, 151.15), "BlueBet Stadium": (-33.76, 150.69),
    "Sydney": (-33.89, 151.22), "Kogarah": (-33.97, 151.13), "Kogarah, NSW": (-33.97, 151.13), "Brisbane": (-27.46, 153.01),
    "Redcliffe": (-27.23, 153.10), "Gold Coast": (-28.07, 153.38), "Townsville": (-19.26, 146.82), "Canberra": (-35.25, 149.10),
    "Melbourne": (-37.82, 144.98), "Newcastle": (-32.92, 151.73), "Wollongong": (-34.43, 150.90), "Gosford": (-33.43, 151.34),
    "Bathurst": (-33.42, 149.58), "Mudgee": (-32.59, 149.59), "Perth": (-31.95, 115.86), "Darwin": (-12.40, 130.89),
    "Auckland": (-36.92, 174.81), "Wellington": (-41.27, 174.79), "Christchurch": (-43.53, 172.64), "Wagga Wagga": (-35.12, 147.37),
    "Tamworth": (-31.09, 150.93), "Bundaberg": (-24.87, 152.35), "Cairns": (-16.92, 145.77), "Optus Stadium": (-31.95, 115.89),
    # Some 2016 matches name a ground and no city.
    "1300SMILES Stadium": (-19.32, 146.77), "AAMI Park": (-37.82, 144.98), "Allianz Stadium": (-33.89, 151.22),
    "Campbelltown Stadium": (-34.05, 150.83), "Cbus Super Stadium": (-28.07, 153.38), "GIO Stadium": (-35.25, 149.10),
    "Lottoland": (-33.76, 151.25), "McDonald Jones Stadium": (-32.92, 151.73), "Mt Smart Stadium": (-36.92, 174.81),
    "Netstrata Jubilee Stadium": (-33.97, 151.13), "Suncorp Stadium": (-27.46, 153.01), "WIN Stadium": (-34.43, 150.90),
    "Penrith": (-33.76, 150.69), "Dubbo": (-32.25, 148.60), "Coffs Harbour": (-30.30, 153.11), "Mackay": (-21.14, 149.19),
    "Rockhampton": (-23.37, 150.51), "Gladstone": (-23.85, 151.26), "Toowoomba": (-27.56, 151.95), "Sunshine Coast": (-26.74, 153.13),
    "Adelaide": (-34.92, 138.60), "Albury": (-36.08, 146.92), "Hamilton": (-37.78, 175.28), "Napier": (-39.49, 176.91),
    "New Plymouth": (-39.07, 174.06), "Dunedin": (-45.87, 170.50),
}
WET_WORDS = ("rain", "shower", "storm", "drizzle")
WET_GROUND = ("slippery", "wet", "heavy", "muddy")
FEWEST_METRES = 6  # a run, by both sides together. No whole match is under 7, and three that stop part way are under 5.5
FEWEST_ACTIONS = 0.1  # runs and tackles for each minute a player is on. A whole match has about 0.5
LAST_EVENT = 70 * 60  # match seconds. Something always happens in the last ten minutes, so a timeline that ends sooner was cut off
HOURS = 2  # of weather from kick-off
NOTE = "Check: "  # starts a line about something that is missing
SETTLED = timedelta(days=4)  # after kick-off. Statistics are corrected for a few days, so a match read sooner is read again
NAMED_WITHIN = timedelta(days=8)  # sides are named a few days before a match
TRIALS_DONE = timedelta(days=14)  # after the last pre-season match that is listed
WEATHER = "https://archive-api.open-meteo.com/v1/archive"


def ask(address):
    """What an address answers, as text. Tries again when the site is busy."""
    for wait in (5, 20, 60, None):
        try:
            with urllib.request.urlopen(urllib.request.Request(address, headers=WHO), timeout=30) as answer:
                return answer.read().decode("utf-8", "replace")
        except (urllib.error.URLError, TimeoutError) as problem:
            if wait is None or getattr(problem, "code", None) in (403, 404, 410):
                raise  # asking again would not help
            time.sleep(wait)


def _save(path, text):
    """Writes a file whole or not at all, so that stopping part way never leaves half a file."""
    part = path.with_name(path.name + ".part")
    part.write_text(text, encoding="utf-8")
    os.replace(part, path)


def _not_out_yet(get, address):
    """A draw that may not have been published, or None. NRL.com answers 404 for a season it has no draw for."""
    try:
        return json.loads(get(address))
    except urllib.error.HTTPError as problem:
        if problem.code != 404:
            raise
        return None


def _page(kept, season, number, each):
    return Path(kept) / str(season) / f"r{number:02}-{each['matchCentreUrl'].strip('/').split('/')[-1]}.json"


def _when(text):
    return datetime.fromisoformat(text.replace("Z", "+00:00"))


def _is_whole(doc):
    """Whether a match page has its result and both sides' statistics. They can come a while after full time."""
    stats = doc.get("stats") or {}
    players = stats.get("players") or {}
    return doc.get("matchState") == FULL_TIME and bool(stats.get("groups")) and all(players.get(side) for side in ("homeTeam", "awayTeam"))


def fetch_season(season, kept, get=ask, pause=PAUSE, say=print, now=None):
    """Puts the answer for every finished match of a season in the folder `kept`, one file each.

    A match is read again until its statistics have settled. When that was is in fetched.json; a match not listed there is settled.
    """
    now = now or datetime.now(timezone.utc)
    folder = Path(kept) / str(season)
    folder.mkdir(parents=True, exist_ok=True)
    scores, fetched = _load(folder / "scores.json"), _load(folder / "fetched.json")
    for number in range(1, MOST_ROUNDS + 1):
        draw = json.loads(get(f"{SITE}/draw/data?competition=111&season={season}&round={number}"))
        time.sleep(pause)
        if draw.get("selectedRoundId") != number:
            break  # past the last round, the site answers with another one
        matches = [each for each in draw["fixtures"] if each.get("type") == "Match"]
        finished = [each for each in matches if each.get("matchState") == FULL_TIME]
        for each in finished:
            path = _page(kept, season, number, each)
            score = [each.get(side, {}).get("score") for side in ("homeTeam", "awayTeam")]
            if None not in score:
                scores[path.stem] = score
            if not path.exists() or path.stem in fetched:
                text = get(f"{SITE}{each['matchCentreUrl']}data")
                time.sleep(pause)
                doc = json.loads(text)
                settled = now - _when(doc["startTime"]) >= SETTLED
                if _is_whole(doc) or settled and not path.exists():
                    _save(path, text)
                elif not path.exists():
                    say(f"{NOTE}{path.stem}: played, but its statistics are not out yet")
                if settled:
                    fetched.pop(path.stem, None)
                elif path.exists():
                    fetched[path.stem] = now.isoformat(timespec="seconds")
                _save(folder / "fetched.json", json.dumps(fetched))
        _save(folder / "scores.json", json.dumps(scores))
        say(f"{season} round {number}: {len(finished)} of {len(matches)} matches")
        if not finished:
            break


def fetch_profiles(kept, get=ask, pause=PAUSE, say=print):
    """Heights, weights and birthdays from the player pages of today's squads, in profiles.json,
    and who is in each squad, in squads.json."""
    path, found, squads = Path(kept) / "profiles.json", {}, _load(Path(kept) / "squads.json")
    if path.exists():
        found = json.loads(path.read_text(encoding="utf-8"))
    for team, short in TEAMS.items():
        for _ in range(5):  # the site sometimes sends the list without its players
            groups = json.loads(get(f"{SITE}/players/data?competition=111&team={team}"))["profileGroups"]
            time.sleep(pause)
            squad = [person for group in groups for person in group.get("profiles", [])]
            if squad:
                break
        else:
            say(f"{NOTE}{CLUBS[short][1]}: NRL.com sent no players, so its squad is the one from last time")
        if squad:
            squads[short] = [f"{person['firstName'].strip()} {person['lastName'].strip()}" for person in squad]
        for person in squad:
            if person["url"] not in found:
                try:
                    page = get(f"{SITE}{urllib.parse.quote(person['url'])}")
                except urllib.error.HTTPError as problem:
                    if problem.code not in (404, 410):
                        raise  # a refusal says nothing about the player
                    page = ""  # some players are listed but have no page
                found[person["url"]] = {"team": team, "first": person["firstName"], "last": person["lastName"], **read_profile(page)}
                time.sleep(pause)
        _save(path, json.dumps(found))
        _save(Path(kept) / "squads.json", json.dumps(squads))
        say(f"{CLUBS[short][1]}: {len(found)} players so far")


def fetch_ahead(season, kept, get=ask, pause=PAUSE, now=None):
    """The rest of this season's draw and all of the next one's, who is hurt, and the sides named for the coming days, in ahead.json."""
    now = now or datetime.now(timezone.utc)
    fixtures = []
    for year in (season, season + 1):
        for number in range(1, MOST_ROUNDS + 1):
            address = f"{SITE}/draw/data?competition=111&season={year}&round={number}"
            draw = json.loads(get(address)) if year == season else _not_out_yet(get, address)
            time.sleep(pause)
            if draw is None or draw.get("selectedRoundId") != number or draw.get("selectedSeasonId", year) != year:
                break
            fixtures += [{
                "season": year, "round": number, "home": each["homeTeam"].get("teamId"), "away": each["awayTeam"].get("teamId"),
                "startTime": (each.get("clock") or {}).get("kickOffTimeLong"), "venue": each.get("venue"), "venueCity": each.get("venueCity"),
                "page": each.get("matchCentreUrl"),
            } for each in draw["fixtures"] if each.get("type") == "Match" and not (
                each.get("matchState") == FULL_TIME and _page(kept, year, number, each).exists())]
    hurt = [{"team": each["teamNickname"], "name": f"{each['firstName'].strip()} {each['lastName'].strip()}",
             "injury": each["injury"], "back": each["expectedReturn"]}
            for each in json.loads(get(f"{SITE}/casualty-ward/data?competition=111"))["casualties"]]
    named = []
    for each in fixtures:
        if not each["page"] or not each["startTime"] or abs(_when(each["startTime"]) - now) > NAMED_WITHIN:
            continue
        doc = json.loads(get(f"{SITE}{each['page']}data"))
        time.sleep(pause)
        named += [{"season": each["season"], "round": each["round"], "team": doc[side]["teamId"], "jersey": person["number"],
                   "name": f"{person['firstName'].strip()} {person['lastName'].strip()}", "id": person["playerId"]}
                  for side in ("homeTeam", "awayTeam") for person in doc.get(side, {}).get("players") or [] if person.get("number")]
    _save(Path(kept) / "ahead.json", json.dumps({
        "fetched": now.isoformat(timespec="seconds"), "fixtures": fixtures, "injuries": hurt, "named": named}))


def fetch_origin(season, kept, get=ask, pause=PAUSE):
    """The three State of Origin matches of a season, one file each."""
    folder = Path(kept) / "origin"
    folder.mkdir(parents=True, exist_ok=True)
    if len(list(folder.glob(f"{season}-*.json"))) == 3:
        return
    draw = _not_out_yet(get, f"{SITE}/draw/data?competition=116&season={season}")  # one answer holds all three
    time.sleep(pause)
    for each in draw["fixtures"] if draw else []:
        path = folder / f"{season}-{each.get('matchCentreUrl', '').strip('/').split('/')[-2:][0]}.json"
        if each.get("type") == "Match" and each.get("matchState") == FULL_TIME and f"/{season}/" in each["matchCentreUrl"] and not path.exists():
            _save(path, get(f"{SITE}{each['matchCentreUrl']}data"))
            time.sleep(pause)


def fetch_trials(season, kept, get=ask, pause=PAUSE, now=None):
    """The pre-season matches of a season, one file each, whether played or not. They are kept apart from the season's own matches."""
    now = now or datetime.now(timezone.utc)
    folder = Path(kept) / "trials"
    folder.mkdir(parents=True, exist_ok=True)
    before = {path: _load(path) for path in folder.glob(f"{season}-*.json")}
    since = now - max((_when(doc["startTime"]) for doc in before.values()), default=now)
    if since > TRIALS_DONE and all(doc["settled"] for doc in before.values()) or since > 4 * TRIALS_DONE:  # one that was called off never settles
        return
    listed = set()
    for number in range(1, MOST_ROUNDS + 1):
        draw = _not_out_yet(get, f"{SITE}/draw/data?competition=119&season={season}&round={number}")
        time.sleep(pause)
        if draw is None or draw.get("selectedRoundId") != number or draw.get("selectedSeasonId") != season:
            break
        for each in draw["fixtures"]:
            if each.get("type") != "Match" or not each.get("matchCentreUrl"):
                continue
            path = folder / f"{season}-r{number:02}-{each['matchCentreUrl'].strip('/').split('/')[-1]}.json"
            listed.add(path)
            if path in before and before[path]["settled"]:
                continue
            start = each["clock"]["kickOffTimeLong"]
            if _when(start) - now > NAMED_WITHIN:  # its own page has nothing to add yet
                doc = {"matchState": each["matchState"], "url": each["matchCentreUrl"], "roundNumber": number, "startTime": start, "venue": each.get("venue"),
                       "venueCity": each.get("venueCity"), **{side: {"teamId": each[side].get("teamId")} for side in ("homeTeam", "awayTeam")}}
            else:
                doc = json.loads(get(f"{SITE}{each['matchCentreUrl']}data"))
                time.sleep(pause)
            settled = _is_whole(doc) and now - _when(doc["startTime"]) >= SETTLED
            _save(path, json.dumps({**doc, "settled": settled}))
    if listed:
        for path in before.keys() - listed:
            path.unlink()  # called off, or moved to another round


def read_profile(page):
    text = re.sub(r"<(script|style).*?</\1>", "", page, flags=re.S)
    text = re.sub(r"\s+", " ", html.unescape(re.sub(r"<[^>]+>", " ", text)))

    def part(pattern):
        match = re.search(pattern, text)
        return match and match[1]
    return {"height": part(r"Height: (\d+) cm"), "weight": part(r"Weight: (\d+) kg"),
            "born": part(r"Date of Birth: (\d+ \w+ \d{4})")}


def fetch_weather(kept, get=ask, pause=PAUSE, now=None):
    """Hourly weather for every place and season in the folder, in weather.json as {place: {hour: values}}."""
    today = (now or datetime.now(timezone.utc)).date()
    path, found = Path(kept) / "weather.json", {}
    if path.exists():
        found = json.loads(path.read_text(encoding="utf-8"))
    wanted = {}
    for doc in _read_matches(kept):
        place = _place(doc)
        hours = found.get(place, {})
        if place and not all(None not in hours.get(_hour(doc["startTime"], after), [None]) for after in range(HOURS)):
            wanted.setdefault((place, doc["startTime"][:4]), []).append(doc["startTime"][:10])
    for (place, _), days in wanted.items():
        north, east = place.split(",")
        # The source refuses a day that has not come yet.
        last = min(datetime.fromisoformat(max(days)).date() + timedelta(days=1), today)
        query = urllib.parse.urlencode({
            "latitude": north, "longitude": east, "start_date": min(days), "end_date": last, "timezone": "GMT",
            "hourly": "temperature_2m,relative_humidity_2m,precipitation,wind_speed_10m"}, safe=",")
        hourly = json.loads(get(f"{WEATHER}?{query}"))["hourly"]
        found.setdefault(place, {}).update(zip(hourly["time"], zip(
            hourly["temperature_2m"], hourly["relative_humidity_2m"], hourly["precipitation"], hourly["wind_speed_10m"])))
        time.sleep(pause)
    _save(path, json.dumps(found))


def _place(doc):
    at = PLACES_ON_MAP.get(doc.get("venue")) or PLACES_ON_MAP.get(doc.get("venueCity"))
    return at and f"{at[0]},{at[1]}"


def _hour(start, after=0):
    when = datetime.fromisoformat(start.replace("Z", "+00:00")).astimezone(timezone.utc)
    return (when.replace(minute=0, second=0) + timedelta(hours=after)).strftime("%Y-%m-%dT%H:%M")


def _read_matches(kept, seasons=None):
    for path in sorted(Path(kept).glob("20[0-9][0-9]/r[0-9][0-9]-*.json")):
        if seasons is None or int(path.parent.name) in seasons:
            yield {**json.loads(path.read_text(encoding="utf-8")), "_season": int(path.parent.name), "_name": path.stem}


def write_season(seasons, kept, folder, known=()):
    """Writes the files that `import_folder` reads, for one or more seasons. Returns the number of matches.

    `known` lists the players of a database that the files will be added to, as (id, name, latest club). Then the
    seasons may have no finished matches yet."""
    tables = {name: [] for name in ("players", "matches", "byes", "player_match_stats", "team_match_stats", "match_events",
                                   "fixtures", "injuries", "squads", "named_sides", "rep_games", "trials", "trial_players")}
    weather = _load(Path(kept) / "weather.json")
    names, played, finals, clubs, draws = {key: name for key, name, _ in known}, {}, {}, {key: team for key, _, team in known}, {}
    for doc in _read_matches(kept, seasons):
        if doc.get("matchState") != FULL_TIME or not doc.get("stats"):
            continue
        season, number = doc["_season"], doc["roundNumber"]
        home, away = (TEAMS[doc[f"{side}Team"]["teamId"]] for side in ("home", "away"))
        is_final = not re.fullmatch(r"Round \d+", doc["roundTitle"])
        if is_final:
            finals.setdefault(season, set()).add(number)
        else:
            played.setdefault((season, number), set()).update((home, away))
        match_id = f"{season}-r{number:02}-{home}-{away}".lower()
        if not doc["stats"].get("groups"):
            # A few old matches say 0-0 and hold nothing but each player's points, which add up to the score.
            for side in ("homeTeam", "awayTeam"):
                doc[side]["score"] = sum(line["points"] for line in doc["stats"]["players"][side])
        # The draw is right where a few match pages are a try or a goal short.
        for side, score in zip(("homeTeam", "awayTeam"), draws.setdefault(season, _load(Path(kept) / str(season) / "scores.json")).get(doc["_name"], ())):
            doc[side]["score"] = score
        if not doc["stats"].get("groups"):
            tables["matches"].append(_match_row(doc, match_id, home, away, is_final, weather.get(_place(doc) or "", {})))
            continue
        tables["matches"].append(_match_row(doc, match_id, home, away, is_final, weather.get(_place(doc) or "", {})))
        attempts = {}
        for event in doc.get("timeline") or []:
            if event["type"] in ("Goal", "GoalMissed") and event.get("playerId"):
                attempts[event["playerId"]] = attempts.get(event["playerId"], 0) + 1
        on_field = set()
        for side, team in (("home", home), ("away", away)):
            on_field |= _add_side(tables, doc, side, team, match_id, attempts, names, clubs)
        _add_events(tables, doc, match_id, on_field)
    if not tables["matches"] and not known:
        raise ValueError(f"No finished matches of {', '.join(map(str, seasons))} in {kept}")
    for (season, number), teams in sorted(played.items()):
        everyone = set().union(*(each for (year, _), each in played.items() if year == season))
        latest = max(each for year, each in played if year == season)
        # The latest round may be half played, and a club still to play does not have a bye.
        if number != latest or season in finals:
            tables["byes"] += [{"season": season, "round": number, "team_id": team} for team in sorted(everyone - teams)]
    profiles = _profiles(_load(Path(kept) / "profiles.json"), names, clubs)
    _add_news(tables, kept, seasons, names, clubs)
    _add_trials(tables, kept)
    tables["players"] = [{"player_id": key, "name": name, **profiles.get(key, {})} for key, name in names.items()]

    folder = Path(folder)
    folder.mkdir(parents=True, exist_ok=True)
    tables["teams"] = [{"team_id": row[0], "name": row[1], "abbreviation": row[0], "colour": row[2]} for row in CLUBS.values()]
    from .importer import FILES
    for name, rows in tables.items():
        with (folder / f"{name}.csv").open("w", newline="", encoding="utf-8") as handle:
            writer = csv.DictWriter(handle, FILES[name])
            writer.writeheader()
            writer.writerows(rows)
    (folder / "source.json").write_text(json.dumps(
        {"name": NAME, "is_sample": False, "terms_url": TERMS, "terms_checked": True, "may_share": False,
         "fetched_at": _fetched(Path(kept) / "ahead.json")}), encoding="utf-8")
    return len(tables["matches"])


def _fetched(path):
    """When ahead.json was fetched. Files from before it said so have only the time they were written."""
    if not path.exists():
        return None
    return _load(path).get("fetched") or datetime.fromtimestamp(path.stat().st_mtime, timezone.utc).isoformat(timespec="seconds")


def _load(path):
    return json.loads(path.read_text(encoding="utf-8")) if path.exists() else {}


def _match_row(doc, match_id, home, away, is_final, weather):
    words, ground = doc.get("weather") or "", doc.get("groundConditions") or ""
    hours = [weather[hour] for after in range(HOURS) if (hour := _hour(doc["startTime"], after)) in weather]
    indoor = words == "Indoor"
    wet = None
    if words or ground:
        wet = not indoor and (any(each in words.lower() for each in WET_WORDS) or any(each in ground.lower() for each in WET_GROUND))
    referee = next((each for each in doc.get("officials") or [] if each["position"] == "Referee"), None)
    row = {
        "match_id": match_id, "season": doc["_season"], "round": doc["roundNumber"], "stage": "finals" if is_final else "regular",
        "date": local_day(doc), "home_team_id": home, "away_team_id": away,
        "home_score": doc["homeTeam"]["score"], "away_score": doc["awayTeam"]["score"],
        "weather": None if wet is None else "Wet" if wet else "Dry", "venue": doc.get("venue"), "city": doc.get("venueCity"),
        "kick_off": doc["startTime"], "attendance": doc.get("attendance") or None, "conditions": words or None, "ground": ground or None,
        "referee": referee and f"{referee['firstName']} {referee['lastName']}",
    }
    if hours and not indoor:
        temperature, humidity, rain, wind = (([hour[n] for hour in hours if hour[n] is not None]) for n in range(4))
        row.update(temperature=temperature and round(temperature[0], 1), humidity=humidity and round(humidity[0]),
                   rain=rain and round(sum(rain), 1), wind=wind and round(max(wind), 1))
        row.update({key: None for key in ("temperature", "humidity", "rain", "wind") if row[key] == []})
    return row


def local_day(doc):
    """The date at the ground. No kick-off is near midnight there, so the hours only have to be about right."""
    ahead = {"Las Vegas": -7, "Perth": 8, "Auckland": 12, "Wellington": 12, "Christchurch": 12,
             "Hamilton": 12, "Napier": 12, "New Plymouth": 12, "Dunedin": 12}.get(doc.get("venueCity"), 10)
    return (datetime.fromisoformat(doc["startTime"].replace("Z", "+00:00")) + timedelta(hours=ahead)).date().isoformat()


def _add_side(tables, doc, side, team, match_id, attempts, names, clubs):
    """Adds a side's statistics. Returns the ids of its players who took the field."""
    listed = {each["playerId"]: each for each in doc[f"{side}Team"]["players"]}
    figures = {each["title"]: each[f"{side}Value"] for group in doc["stats"]["groups"] for each in group["stats"]}
    row = {"match_id": match_id, "team_id": team, "half_time_score": (doc[f"{side}Team"].get("scoring") or {}).get("halfTimeScore")}
    for ours, title in TEAM_STATS.items():
        row[ours] = (figures.get(title) or {}).get("value")
    complete = figures.get("Completion Rate") or {}
    row.update(sets=complete.get("denominator"), completed_sets=complete.get("numerator"))
    if row["interchanges"] is not None:
        row["interchanges"] = round(row["interchanges"])
    coach = next(iter(doc[f"{side}Team"].get("coaches") or []), None)
    if _cut_short(doc):
        row["set_distance"] = None  # it is worked out from the same metres
    row["coach"] = coach and f"{coach['firstName'].strip()} {coach['lastName'].strip()}"
    tables["team_match_stats"].append(row)
    on_field = set()
    for line in doc["stats"]["players"][f"{side}Team"] if _players_add_up(doc) and not _cut_short(doc) else []:
        person = listed.get(line["playerId"])
        if not person or not line["minutesPlayed"]:
            continue  # named, but never took the field
        key, position = str(line["playerId"]), person["position"]
        position = PLACES.get(position, position)
        names[key] = f"{person['firstName']} {person['lastName']}".strip()
        clubs[key] = team
        on_field.add(line["playerId"])
        stats = {ours: line[theirs] for ours, theirs in PLAYER_STATS.items() if line.get(theirs) is not None}
        # A few players lose metres overall, which the app's counts cannot hold.
        stats = {name: max(0, round(value)) for name, value in stats.items() if name in RAW_STATS}
        if doc["_season"] < SIX_AGAIN:
            stats.pop("ruck_infringements", None)  # 0 for everyone, because nobody counted them
        # Before 2021 a field goal is only in the total.
        stats["field_goals"] = max(stats.get("field_goals", 0), (line.get("fieldGoals") or 0) - stats.get("two_point_field_goals", 0))
        # Its own "goals" is 0 for some players who kicked them.
        stats["goals"] = line["conversions"] + line["penaltyGoals"]
        tables["player_match_stats"].append({
            "match_id": match_id, "player_id": key, "team_id": team, "position": position if position in POSITIONS else "Interchange",
            "jersey": person.get("number"), **stats, "goal_attempts": max(attempts.get(line["playerId"], 0), stats["goals"]),
            "play_the_ball_seconds": line.get("playTheBallAverageSpeed") or None})
    return on_field


def _players_add_up(doc):
    """Whether the players' figures cover the whole match. For a few old matches they stop part of the way through."""
    totals = next((each for group in doc["stats"]["groups"] for each in group["stats"] if each["title"] == "All Run Metres"), None)
    if totals is None:
        return True
    return all(abs(totals[f"{side}Value"]["value"] - sum(line.get("allRunMetres") or 0 for line in doc["stats"]["players"][f"{side}Team"]))
               <= CLOSE_ENOUGH * totals[f"{side}Value"]["value"] for side in ("home", "away"))


def _cut_short(doc):
    """Whether the figures themselves stop part of the way through, for the players and the team alike."""
    lines = [line for side in ("homeTeam", "awayTeam") for line in doc["stats"]["players"][side]]
    runs, metres, tackles, minutes = (sum(line.get(name) or 0 for line in lines) for name in ("allRuns", "allRunMetres", "tacklesMade", "minutesPlayed"))
    return metres < FEWEST_METRES * runs or runs + tackles < FEWEST_ACTIONS * minutes


def event_words(event):
    """(our name for an event, its detail or None), or None for one the app does not use."""
    kind, detail = EVENTS.get(event["type"]), event.get("title") or ""
    if not kind:
        return None
    if event["type"] == "Penalty":
        if detail == "Sent Off":
            kind, detail = "Sent off", ""
        elif detail == "On Report":
            kind, detail = "On report", ""
        detail = re.sub(r"^Penalt(y|ies)( - |$)", "", detail)
    elif kind not in ("Interchange", "Goal", "Missed goal", "Field goal", "Missed field goal") and detail != "Penalty Try":
        detail = ""
    return kind, detail or None


def _add_events(tables, doc, match_id, on_field):
    if max((event["gameSeconds"] for event in doc.get("timeline") or [] if event["type"] in EVENTS), default=0) < LAST_EVENT:
        return
    before = len(tables["match_events"])
    for event in doc.get("timeline") or []:
        words, team = event_words(event), TEAMS.get(event.get("teamId"))
        if not words or not team:
            continue

        def player(name):
            return str(event[name]) if event.get(name) in on_field else None  # noqa: B023
        tables["match_events"].append({
            "match_id": match_id, "number": len(tables["match_events"]) - before + 1,
            "clock": event["gameSeconds"], "type": words[0], "detail": words[1], "team_id": team,
            "player_id": player("playerId"), "other_player_id": player("offPlayerId")})


def _add_news(tables, kept, seasons, names, clubs):
    ids = {}
    for key, name in names.items():
        ids.setdefault(_plain(name), []).append(key)

    def player(name, team):
        """The id for a name. Two players who share one are told apart by their club, or left blank."""
        found = ids.get(_plain(name), [])
        if len(found) > 1:
            found = [key for key in found if clubs[key] == team]
        return found[0] if len(found) == 1 else None
    squads = _load(Path(kept) / "squads.json")
    tables["squads"] = [{"team_id": team, "name": name, "player_id": player(name, team)}
                        for team, squad in squads.items() for name in dict.fromkeys(squad)]
    ahead = _load(Path(kept) / "ahead.json")
    for each in ahead.get("fixtures", []):
        if each["home"] in TEAMS and each["away"] in TEAMS:  # finals have no teams until late in the season
            tables["fixtures"].append({
                "season": each["season"], "round": each["round"], "home_team_id": TEAMS[each["home"]], "away_team_id": TEAMS[each["away"]],
                "date": each["startTime"] and local_day(each), "kick_off": each["startTime"], "venue": each["venue"], "city": each["venueCity"],
                "page": each.get("page")})
    nicknames = {"Wests Tigers": "WST", **{row[1]: row[0] for row in CLUBS.values()}}
    tables["injuries"] = [{"team_id": team, "name": each["name"], "player_id": player(each["name"], team), "injury": each["injury"],
                           "expected_return": each["back"]} for each in ahead.get("injuries", []) if (team := nicknames.get(each["team"]))]
    tables["named_sides"] = list({(each["season"], each["round"], each["team"], each["jersey"]): {
        "season": each["season"], "round": each["round"], "team_id": TEAMS[each["team"]], "jersey": each["jersey"], "name": each["name"],
        "player_id": str(each["id"]) if str(each["id"]) in names else None} for each in ahead.get("named", []) if each["team"] in TEAMS}.values())
    for path in sorted((Path(kept) / "origin").glob("*.json")):
        if int(path.stem[:4]) not in seasons:
            continue
        doc = _load(path)
        for side in ("homeTeam", "awayTeam"):
            for line in ((doc.get("stats") or {}).get("players") or {}).get(side) or []:
                if str(line["playerId"]) in names and line["minutesPlayed"]:
                    tables["rep_games"].append({
                        "player_id": str(line["playerId"]), "date": local_day(doc), "game": f"State of Origin {doc['roundTitle']}",
                        "side": doc[side]["nickName"], "minutes": line["minutesPlayed"]})


def _add_trials(tables, kept):
    for path in sorted((Path(kept) / "trials").glob("*.json")):
        doc = _load(path)
        season, sides = int(path.stem[:4]), {side: TEAMS.get(doc[side].get("teamId")) for side in ("homeTeam", "awayTeam")}
        if None in sides.values():
            continue  # against a side from outside the NRL, or not settled yet
        over = doc.get("matchState") == FULL_TIME
        trial_id = f"{season}-trial{doc['roundNumber']}-{sides['homeTeam']}-{sides['awayTeam']}".lower()
        tables["trials"].append({
            "trial_id": trial_id, "season": season, "round": doc["roundNumber"], "home_team_id": sides["homeTeam"], "away_team_id": sides["awayTeam"],
            "date": local_day(doc), "kick_off": doc["startTime"], "venue": doc.get("venue"), "city": doc.get("venueCity"),
            "page": (doc.get("url") or "").removeprefix(SITE) or None,
            "home_score": doc["homeTeam"].get("score") if over else None, "away_score": doc["awayTeam"].get("score") if over else None})
        played = (doc.get("stats") or {}).get("players") or {}
        for side, team in sides.items():
            minutes = {line["playerId"]: line.get("minutesPlayed") or 0 for line in played.get(side) or []}
            for person in {each["playerId"]: each for each in doc[side].get("players") or []}.values():
                tables["trial_players"].append({
                    "trial_id": trial_id, "team_id": team, "player_id": person["playerId"], "jersey": person.get("number"),
                    "name": f"{person['firstName'].strip()} {person['lastName'].strip()}", "position": person.get("position"),
                    "minutes": minutes.get(person["playerId"], 0) if over and minutes else None})


def _plain(name):
    return re.sub(r"[^a-z]", "", name.lower())


def _profiles(found, names, clubs):
    """{player id: height, weight and birthday}. The player pages carry no id, so names are matched,
    and two players who share a name are told apart by their club or left out."""
    by_name = {}
    for key, name in names.items():
        by_name.setdefault(_plain(name), []).append(key)
    matched = {}
    pages = {}
    for each in found.values():
        pages.setdefault(_plain(each["first"] + each["last"]), []).append(each)
    for name, people in pages.items():
        for key in by_name.get(name, []):
            fits = list({(each["height"], each["weight"], each["born"]): each for each in people}.values())
            if len(fits) > 1 or len(by_name[name]) > 1:
                fits = [each for each in people if TEAMS.get(each["team"]) == clubs[key]]
            if len(fits) == 1:
                person = fits[0]
                born = person["born"] and datetime.strptime(person["born"], "%d %B %Y").date().isoformat()
                matched[key] = {"height": person["height"], "weight": person["weight"], "born": born}
    return matched
