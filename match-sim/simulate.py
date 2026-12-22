"""Command line for the match simulator. See README.md.

    python simulate.py match --home CBR --away PAR --out out/one-match
    python simulate.py season --fixtures fixtures.csv --out out/season
    python simulate.py check out/season
    python simulate.py view out/season 2026-r01-cbr-par
"""

import argparse
import csv
import json
import os
import sys
import zlib
from concurrent.futures import ProcessPoolExecutor
from pathlib import Path

from nrlsim import check
from nrlsim.clubs import FOCUS, PLANTED, make_clubs
from nrlsim.engine import Match
from nrlsim.export import Tables, write_replay, write_tracks
from nrlsim.measure import write_measured
from nrlsim.viewer import write_match

SEASON = 2026
NAME = "Simulated 2026 data (not real matches)"


def read_fixtures(path):
    """Rows of round, date, home_team, away_team. Teams can be ids or any name ending in the nickname."""
    clubs = make_clubs()

    def team_id(text):
        for club in clubs.values():
            if text == club.team_id or text.lower().endswith(club.name.lower()):
                return club.team_id
        raise SystemExit(f"{path}: unknown team {text!r}")
    with open(path, newline="", encoding="utf-8-sig") as handle:
        return [(int(r["round"]), r["date"], team_id(r["home_team"]), team_id(r["away_team"])) for r in csv.DictReader(handle)]


def round_robin():
    """A made-up draw for when there is no fixture file: the four focus clubs play each other twice."""
    pairs = [((0, 1), (2, 3)), ((2, 0), (3, 1)), ((0, 3), (1, 2))]
    return [(n + 1, f"2026-03-{5 + 7 * n:02d}" if n < 4 else f"2026-04-{7 * n - 26:02d}",
             FOCUS[b if n > 2 else a], FOCUS[a if n > 2 else b]) for n in range(6) for a, b in pairs[n % 3]]


def play(job):
    """Simulate one match and write its tracks. Returns its rows for the shared CSV files."""
    seed, planted, out, answers, number, date, home, away = job
    clubs = make_clubs(seed, planted)
    match_id = f"{SEASON}-r{number:02d}-{home.lower()}-{away.lower()}"
    match = Match(clubs[home], clubs[away], zlib.crc32(f"{seed} {match_id}".encode()), number).run()
    tables = Tables()
    tables.add_match(match, match_id, SEASON, number, date)
    write_tracks(match, Path(out) / "data" / "tracks" / f"{match_id}.npz", Path(answers) / "tiredness" / f"{match_id}.npz")
    return match_id, tables


def run(fixtures, seed, out, planted=PLANTED, answers=None):
    answers = answers or Path(out) / "answers"
    clubs = make_clubs(seed, planted)
    playing = {team for f in fixtures for team in f[2:]}
    everything = Tables()
    everything.add_clubs([c for c in clubs.values() if c.team_id in playing])
    jobs = [(seed, planted, str(out), str(answers), *fixture) for fixture in fixtures]
    with ProcessPoolExecutor(min(len(jobs), os.cpu_count() or 1)) as pool:
        for match_id, tables in pool.map(play, jobs):
            for name, rows in tables.rows.items():
                everything.rows[name] += rows
            everything.truth += tables.truth
            done = everything.rows["matches"][-1]
            print(f"{match_id}: {done['home_score']}-{done['away_score']}", flush=True)
    rounds = {number for number, *_ in fixtures}
    if len(fixtures) > 1:
        for team in FOCUS:
            if team in playing:
                idle = rounds - {n for n, _, h, a in fixtures if team in (h, a)}
                everything.rows["byes"] += [{"season": SEASON, "round": n, "team_id": team} for n in sorted(idle)]
    everything.write(Path(out) / "data", NAME)
    everything.write_answers(answers, [clubs[t] for t in sorted(playing)], seed)
    if len(fixtures) > 1:
        write_measured(Path(out) / "data", answers)


def main():
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    commands = parser.add_subparsers(dest="command", required=True)
    one = commands.add_parser("match", help="simulate one match")
    one.add_argument("--home", default="CBR")
    one.add_argument("--away", default="PAR")
    one.add_argument("--round", type=int, default=1)
    one.add_argument("--date", default="2026-03-05")
    many = commands.add_parser("season", help="simulate every match in a fixture file")
    many.add_argument("--fixtures", help="CSV with round, date, home_team, away_team; a made-up draw if left out")
    for command in (one, many):
        command.add_argument("--seed", type=int, default=2026)
        command.add_argument("--out", required=True)
        command.add_argument("--patterns", help="JSON of what to plant, as {team: {trait: value}}; see Traits in nrlsim/clubs.py")
        command.add_argument("--answers", help="where the answer key goes; OUT/answers if left out")
    checker = commands.add_parser("check", help="check finished files against the tracks and real averages")
    checker.add_argument("folder")
    clip = commands.add_parser("replay", help="write some plays of one match for the 2D field replay")
    clip.add_argument("--home", default="CBR")
    clip.add_argument("--away", default="PAR")
    clip.add_argument("--round", type=int, default=1)
    clip.add_argument("--seed", type=int, default=2026)
    clip.add_argument("--first", type=int, required=True)
    clip.add_argument("--last", type=int, required=True)
    clip.add_argument("--out", required=True)
    view = commands.add_parser("view", help="prepare one match for the match viewer")
    view.add_argument("folder")
    view.add_argument("match_id")
    view.add_argument("--out", default=Path(__file__).with_name("viewer") / "match.json")
    args = parser.parse_args()

    planted = json.loads(Path(args.patterns).read_text()) if getattr(args, "patterns", None) else PLANTED
    if args.command == "check":
        sys.exit(bool(check.report(Path(args.folder) / "data")))
    if args.command == "view":
        write_match(Path(args.folder) / "data", args.match_id, args.out)
    elif args.command == "match":
        run([(args.round, args.date, args.home, args.away)], args.seed, args.out, planted, args.answers)
    elif args.command == "season":
        run(read_fixtures(args.fixtures) if args.fixtures else round_robin(), args.seed, args.out, planted, args.answers)
    else:
        clubs = make_clubs(args.seed)
        match_id = f"{SEASON}-r{args.round:02d}-{args.home.lower()}-{args.away.lower()}"
        match = Match(clubs[args.home], clubs[args.away], zlib.crc32(f"{args.seed} {match_id}".encode()), args.round).run()
        write_replay(match, args.out, args.first, args.last)


if __name__ == "__main__":
    main()
