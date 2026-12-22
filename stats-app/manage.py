"""Commands: `sample` and `sample-plays` load made-up data, `import FOLDER` loads your own, `run` starts the site."""

import argparse
import sys
from pathlib import Path

from nrlstats import create_site
from nrlstats.importer import ImportFailed, import_folder
from nrlstats.preview import write_preview
from nrlstats.sample import write_sample
from nrlstats.sample_plays import write_play_sample
from nrlstats.saved import save_all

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
    commands.add_parser("sample", help="write made-up data to data/sample and import it")
    commands.add_parser("sample-plays", help="the same for four clubs, with every play, for the play explorer")
    importing = commands.add_parser("import", help="load a folder of CSV files, replacing the current data")
    importing.add_argument("folder", type=Path)
    importing.add_argument("--add", action="store_true",
                           help="keep the current data and add this folder to it, such as a new round")
    commands.add_parser("save-findings", help="work out the main play explorer pages now, so they open quickly."
                                               " Run it after each import")
    tracking = commands.add_parser("add-tracks", help="copy a folder of CSV files, adding what its tracks folder shows")
    tracking.add_argument("folder", type=Path)
    tracking.add_argument("to", type=Path, help="the folder to write, which must not exist yet")
    previewing = commands.add_parser("preview", help="save the site as files that run without a server, in data/preview")
    previewing.add_argument("engine", type=Path, help="the unpacked npm package pyodide, see README.md")
    running = commands.add_parser("run", help="start the site on this computer")
    running.add_argument("--port", type=int, default=5000)
    running.add_argument("--debug", action="store_true", help="reload when code changes")
    args = parser.parse_args()

    if args.command == "sample":
        write_sample(DATA / "sample")
        load(DATA / "sample")
    elif args.command == "sample-plays":
        write_play_sample(DATA / "sample-plays")
        load(DATA / "sample-plays")
    elif args.command == "preview":
        try:
            size = write_preview(DATABASE, args.engine, DATA / "preview", DATA / "real" / "fixtures.csv")
        except (OSError, ValueError) as problem:
            sys.exit(str(problem))
        print(f"Saved {size / 1e6:.0f} MB in {DATA / 'preview'}")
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
    elif args.command == "save-findings":
        if not DATABASE.exists():
            sys.exit("There is no data yet. Import some first")
        print(f"Saved the findings of {save_all(DATABASE)} pages")
    else:
        create_site(DATABASE, DATA / "real").run(host="127.0.0.1", port=args.port, debug=args.debug)


if __name__ == "__main__":
    main()
