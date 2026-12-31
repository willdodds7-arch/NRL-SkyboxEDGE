"""Builds the Android app on the made-up season of test_weekly.py, for trying it on an emulator. Then answers in place of NRL.com.

    python tests/phone/build.py FOLDER PYODIDE_PACKAGE     writes FOLDER/test.apk
    python tests/phone/build.py FOLDER                     answers on port 8765

The app is made the day before round 1, and the stand-in answers as of now, just after the first match. So the app has one result to find.
"""

import sys
import urllib.error
from datetime import datetime, timedelta, timezone
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path[:0] = [str(HERE.parent), str(HERE.parents[1])]

import test_weekly  # noqa: E402

from nrlstats import nrlcom, weekly  # noqa: E402
from nrlstats.apk import write_apk  # noqa: E402
from nrlstats.preview import write_preview  # noqa: E402

PORT = 8765
COMPUTER = f"http://10.0.2.2:{PORT}/"  # what an emulator calls the computer it runs on


def build(folder, engine):
    season = test_weekly.Season()
    kept, db = folder / "kept", folder / "nrl.db"
    nrlcom.fetch_season(2026, kept, season, 0, lambda _words: None, season.now)
    season.now = test_weekly.START - timedelta(days=1)
    weekly.update(kept, folder / "csv", db, season, 0, season.now)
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
