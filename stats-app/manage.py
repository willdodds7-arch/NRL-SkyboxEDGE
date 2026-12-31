"""Commands: `season` loads a real season's results, `sample` and `sample-plays` load made-up data, `import FOLDER` loads your own, `run` starts the site."""

import argparse
import sqlite3
import sys
from contextlib import closing
from pathlib import Path

from nrlstats import create_site
from nrlstats.brief import check
from nrlstats.importer import ImportFailed, import_folder
from nrlstats import habits, nrlcom, prediction, weekly
from nrlstats.apk import BuildFailed, write_apk
from nrlstats.preview import write_preview
from nrlstats.sample import write_sample
from nrlstats.sample_plays import write_play_sample
from nrlstats.saved import save_all
from nrlstats.thesportsdb import read_season, write_fixtures, write_season

DATA = Path(__file__).resolve().parent / "data"
DATABASE = DATA / "nrl.db"


def load(folder, add=False):
    try:
        result = import_folder(folder, DATABASE, add)
    except ImportFailed as problem:
        sys.exit(f"Nothing was imported. Fix these and try again:\n{problem}")
    counts = ", ".join(f"{count:,} {name.replace('_', ' ')}" for name, count in result["counts"].items())
    print(f"Imported {result['source']}: {counts}")
    for warning in result["warnings"]:
        print(f"Warning: {warning}")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    commands = parser.add_subparsers(dest="command", required=True)
    fetching = commands.add_parser("season", help="fetch real matches from NRL.com, for your own non-commercial use."
                                                  " Run it again after each round for what is new")
    fetching.add_argument("years", type=int, nargs="+", metavar="year")
    scores = commands.add_parser("results", help="fetch real scores only, from TheSportsDB, which lets an app keep them")
    scores.add_argument("year", type=int)
    scores.add_argument("--add", action="store_true", help="keep the seasons already loaded")
    commands.add_parser("sample", help="write made-up data to data/sample and import it")
    commands.add_parser("sample-plays", help="the same for four clubs, with every play, for the play explorer")
    importing = commands.add_parser("import", help="load a folder of CSV files, replacing the current data")
    importing.add_argument("folder", type=Path)
    importing.add_argument("--add", action="store_true",
                           help="keep the current data and add this folder to it, such as a new round")
    commands.add_parser("save-findings", help="work out the main play explorer pages now, so they open quickly."
                                               " Run it after each import")
    commands.add_parser("check-brief", help="count how often what the home page says was still true later in the season")
    commands.add_parser("check-habits", help="count how often what the Anti-strat page says was still true later")
    commands.add_parser("check-prediction", help="count how often the win prediction and the likely sides were right")
    commands.add_parser("week", help="bring every season held up to date after a round: results, sides, injuries, squads and the draw")
    tracking = commands.add_parser("add-tracks", help="copy a folder of CSV files, adding what its tracks folder shows")
    tracking.add_argument("folder", type=Path)
    tracking.add_argument("to", type=Path, help="the folder to write, which must not exist yet")
    previewing = commands.add_parser("preview", help="save the site as files that run without a server, in data/preview")
    previewing.add_argument("engine", type=Path, help="the unpacked npm package pyodide, see README.md")
    previewing.add_argument("--private", action="store_true", help="allow data that may not be shared, for a preview only you can open")
    wrapping = commands.add_parser("apk", help="wrap the files in data/preview in an Android app, data/nrl-match-prep.apk. Run preview first")
    wrapping.add_argument("--key", type=Path, default=DATA / "apk-key.p12", help="the file to sign with, made if there is none. Keep it: updates need the same one")
    running = commands.add_parser("run", help="start the site on this computer")
    running.add_argument("--port", type=int, default=5000)
    running.add_argument("--debug", action="store_true", help="reload when code changes")
    args = parser.parse_args()

    if args.command == "week":
        print("NRL.com's terms allow personal, non-commercial use only. This takes about two minutes.")
        try:
            for line in weekly.update(DATA / "nrlcom", DATA / "season", DATABASE):
                print(line)
        except ImportFailed as problem:
            sys.exit(f"The site still shows last week's data. Fix these and try again:\n{problem}")
        except (OSError, ValueError, KeyError) as problem:
            sys.exit(f"The site still shows last week's data. What was fetched is kept, so try again. {problem!r}")
    elif args.command == "season":
        print("NRL.com's terms allow personal, non-commercial use only. The first time takes about 20 minutes.")
        folder = DATA / "nrlcom"
        try:
            for year in args.years:
                nrlcom.fetch_season(year, folder)
                nrlcom.fetch_origin(year, folder)
            for year in (max(args.years), max(args.years) + 1):
                nrlcom.fetch_trials(year, folder)
            nrlcom.fetch_ahead(max(args.years), folder)
            nrlcom.fetch_profiles(folder)
            nrlcom.fetch_weather(folder)
            nrlcom.write_season(args.years, folder, DATA / "season")
        except (OSError, ValueError) as problem:
            sys.exit(f"Nothing was imported. What was fetched is kept, so try again. {problem}")
        load(DATA / "season")
    elif args.command == "results":
        print("Fetching results from TheSportsDB. This takes about a minute and a half.")
        folder = DATA / f"season-{args.year}"
        try:
            matches = read_season(args.year)
            write_season(args.year, folder, matches)
            write_fixtures(args.year, DATA / "real" / "fixtures.csv", matches)
        except (OSError, ValueError) as problem:
            sys.exit(f"Nothing was imported. {problem}")
        load(folder, args.add)
    elif args.command == "sample":
        write_sample(DATA / "sample")
        load(DATA / "sample")
    elif args.command == "sample-plays":
        write_play_sample(DATA / "sample-plays")
        load(DATA / "sample-plays")
    elif args.command == "preview":
        if DATABASE.exists():
            with closing(sqlite3.connect(DATABASE)) as db:
                if db.execute("SELECT is_sample FROM source").fetchone()[0]:
                    sys.exit("The data loaded now is made up, and a preview only ever shows real data. Load a real season first")
        try:
            size = write_preview(DATABASE, args.engine, DATA / "preview", DATA / "real" / "fixtures.csv", args.private)
        except (OSError, ValueError) as problem:
            sys.exit(str(problem))
        print(f"Saved {size / 1e6:.0f} MB in {DATA / 'preview'}")
    elif args.command == "apk":
        target = DATA / "nrl-match-prep.apk"
        try:
            size = write_apk(DATA / "preview", DATABASE, DATA / "nrlcom", DATA / "android-tools", args.key, target)
        except (BuildFailed, OSError) as problem:
            sys.exit(str(problem))
        print(f"Saved {size / 1e6:.0f} MB in {target}. It holds the whole database, so only give it to people who may have the data")
    elif args.command == "add-tracks":
        try:
            from nrlstats.tracks import add_tracks  # needs numpy, which nothing else here does
            plays, matches = add_tracks(args.folder, args.to)
        except ImportError:
            sys.exit("This needs numpy: pip install numpy")
        except (OSError, ValueError) as problem:
            sys.exit(str(problem))
        print(f"Measured {plays:,} plays in {matches} matches. Now run: python manage.py import {args.to}")
    elif args.command == "import":
        load(args.folder, args.add)
        print("To make the play explorer open quickly, now run: python manage.py save-findings")
    elif args.command == "check-brief":
        with closing(sqlite3.connect(DATABASE)) as db:
            db.row_factory = sqlite3.Row
            for words, next_season in (("later in the season", False), ("in the next season", True)):
                for kind, (held, said) in check(db, next_season).items():
                    print(f"{kind}: still true {words} {held} times out of {said}")
    elif args.command == "check-habits":
        with closing(sqlite3.connect(DATABASE)) as db:
            db.row_factory = sqlite3.Row
            for words, held in habits.check(db):
                for what, (still, said) in held.items():
                    print(f"{what}: still true {words} {still} times out of {said}")
    elif args.command == "check-prediction":
        with closing(sqlite3.connect(DATABASE)) as db:
            for line in prediction.report(db):
                print(line)
    elif args.command == "save-findings":
        if not DATABASE.exists():
            sys.exit("There is no data yet. Import some first")
        print(f"Saved the findings of {save_all(DATABASE)} pages")
    else:
        create_site(DATABASE, DATA / "real").run(host="127.0.0.1", port=args.port, debug=args.debug)


if __name__ == "__main__":
    main()
