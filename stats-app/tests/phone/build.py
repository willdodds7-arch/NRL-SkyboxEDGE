"""Builds the Android app on the made-up season of test_weekly.py, for trying it on an emulator. Then answers in place of NRL.com.

    python tests/phone/build.py FOLDER PYODIDE_PACKAGE     writes FOLDER/test.apk
    python tests/phone/build.py FOLDER                     answers on port 8765

The app is made the day before round 1, and the stand-in answers as of now, just after the first match. So the app has one result to find.
"""

import csv
import random
import shutil
import sys
import urllib.error
from datetime import date, datetime, timedelta, timezone
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path[:0] = [str(HERE.parent), str(HERE.parents[1])]

import test_weekly  # noqa: E402

from nrlstats import nrlcom, weekly  # noqa: E402
from nrlstats.apk import write_apk  # noqa: E402
from nrlstats.importer import FILES, import_folder  # noqa: E402
from nrlstats.lineups import STARTERS  # noqa: E402
from nrlstats.preview import write_preview  # noqa: E402

PORT = 8765
COMPUTER = f"http://10.0.2.2:{PORT}/"  # what an emulator calls the computer it runs on


def fill(csvs, folder, db):
    """Adds ten made-up seasons, about as much as the real app holds, because the times mean little on a few matches."""
    dice, rows = random.Random(1), {name: [] for name in ("players", "matches", "player_match_stats", "team_match_stats", "match_events")}
    teams = [row["team_id"] for row in csv.DictReader((csvs / "teams.csv").open(encoding="utf-8"))]
    squads = {team: [f"made{team}{number:02}" for number in range(40)] for team in teams}
    rows["players"] = [{"player_id": player, "name": f"Made {player[4:7].title()} {'abcdefghij'[int(player[7])]}{'abcdefghij'[int(player[8])]}"}
                       for squad in squads.values() for player in squad]
    for season in range(2016, 2026):
        for number in range(1, 27):
            order, day = dice.sample(teams, len(teams)), date(season, 3, 1) + timedelta(weeks=number)
            for home, away in zip(order[:8], order[8:16]):
                match, points = f"{season}-r{number:02}-{home}-{away}".lower(), {home: 0, away: 0}
                for team in (home, away):
                    side = dice.sample(squads[team][:25], 17)
                    for jersey, player in enumerate(side, 1):
                        runs, tries = dice.randint(3, 20), int(dice.random() < 0.15)
                        points[team] += 4 * tries
                        rows["player_match_stats"].append({
                            "match_id": match, "player_id": player, "team_id": team, "position": STARTERS.get(jersey, "Interchange"), "jersey": jersey,
                            "minutes": 80 if jersey < 14 else 30, "tries": tries, "goals": 0, "runs": runs, "run_metres": 9 * runs,
                            "tackles": dice.randint(5, 45), "missed_tackles": dice.randint(0, 5), "errors": dice.randint(0, 2), "offloads": dice.randint(0, 2),
                            "line_breaks": dice.randint(0, 1), "kicks": dice.randint(0, 3), "tackle_breaks": dice.randint(0, 5)})
                    rows["team_match_stats"].append({"match_id": match, "team_id": team, "possession": 50, "sets": 40, "completed_sets": dice.randint(25, 38)})
                    rows["match_events"] += [
                        {"match_id": match, "number": each * 2 + (team == home), "clock": 90 * each + 5, "type": "Error", "team_id": team, "player_id": dice.choice(side)}
                        for each in range(50)]
                rows["matches"].append({"match_id": match, "season": season, "round": number, "stage": "regular", "date": day.isoformat(),
                                        "home_team_id": home, "away_team_id": away, "home_score": points[home], "away_score": points[away]})
    folder.mkdir()
    shutil.copy(csvs / "source.json", folder)
    for name, lines in rows.items():
        with (folder / f"{name}.csv").open("w", newline="", encoding="utf-8") as handle:
            writer = csv.DictWriter(handle, list(FILES[name]), restval="")
            writer.writeheader()
            writer.writerows(lines)
    import_folder(folder, db, add=True)


def build(folder, engine):
    season = test_weekly.Season()
    kept, db = folder / "kept", folder / "nrl.db"
    nrlcom.fetch_season(2026, kept, season, 0, lambda _words: None, season.now)
    season.now = test_weekly.START - timedelta(days=1)
    weekly.update(kept, folder / "csv", db, season, 0, season.now)
    fill(folder / "csv", folder / "fill", db)
    write_preview(db, engine, folder / "preview", private=True)
    write_apk(folder / "preview", db, kept, HERE.parents[1] / "data" / "android-tools", folder / "key.p12", folder / "test.apk", COMPUTER)


class Answers(BaseHTTPRequestHandler):
    season = None

    def do_GET(self):
        self.season.now = datetime.now(timezone.utc)
        try:
            code, text = 200, self.season(f"https:/{self.path}")
        except urllib.error.HTTPError as problem:
            code, text = problem.code, ""
        self.send_response(code)
        self.end_headers()
        self.wfile.write(text.encode())


if __name__ == "__main__":
    place = Path(sys.argv[1])
    place.mkdir(parents=True, exist_ok=True)
    began = place / "began.txt"
    if len(sys.argv) > 2:
        began.write_text((datetime.now(timezone.utc) - timedelta(hours=3)).isoformat())
    test_weekly.START = datetime.fromisoformat(began.read_text())
    if len(sys.argv) > 2:
        build(place, sys.argv[2])
    else:
        Answers.season = test_weekly.Season()
        ThreadingHTTPServer(("127.0.0.1", PORT), Answers).serve_forever()
