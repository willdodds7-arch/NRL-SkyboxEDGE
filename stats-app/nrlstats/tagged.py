"""Real matches that someone has tagged while watching the video.

Each match is one JSON document, kept in `tagged.db`, and the tagging page (static/tagging.js)
writes it. `build` turns every document into the same CSV files as any other source and imports
them, so the rest of the app needs to know nothing about tagging.

A DOCUMENT holds the match, the names that were typed in, and a list of plays. Places are [x, y]
in metres as the video shows the field: x runs left to right from 0 to 100 and y from the far
touchline to the near one. `right` says who attacks to the right in each half. Anything
that was not tagged is missing, and becomes a blank, never a zero.
"""

import csv
import hashlib
import json
import re
import sqlite3
import tempfile
import threading
from contextlib import closing
from datetime import date
from pathlib import Path

from .importer import FILES, SCHEMA, import_folder
from .stats import POSITIONS, RAW_STATS

SOURCE = "Matches tagged from video"
MOST_BYTES = 240_000  # for one match. The preview's own store takes 256 KiB
WAIT = 15  # seconds: a longer gap between a tackle and the ball being played is a stoppage
CLIP_BEFORE, CLIP_AFTER = 8, 1  # seconds of video around a play whose start was not marked
HOME, AWAY = SIDES = ("home", "away")
RETURNS = ("Kick return", "Kick-off", "Drop-out")  # the ball did not come from dummy half
RUNNERS, TACKLERS, PASSERS = "runners", "tacklers", "passers"

CLUBS = {row[0]: row for row in [  # id, name, colour, and the name in lists of fixtures
    ("BRI", "Broncos", "#7a1f4b", "Brisbane Broncos"), ("CBR", "Raiders", "#7ab800", "Canberra Raiders"),
    ("CBY", "Bulldogs", "#3b78c9", "Canterbury Bankstown Bulldogs"), ("CRO", "Sharks", "#2f9fc4", "Cronulla Sharks"),
    ("DOL", "Dolphins", "#c8372d", "Dolphins"), ("GLD", "Titans", "#c9a227", "Gold Coast Titans"),
    ("MAN", "Sea Eagles", "#8a2350", "Manly Sea Eagles"), ("MEL", "Storm", "#5b3a96", "Melbourne Storm"),
    ("NEW", "Knights", "#2b5fa8", "Newcastle Knights"), ("NQL", "Cowboys", "#4d6fa5", "North Queensland Cowboys"),
    ("NZL", "Warriors", "#3f8f6b", "New Zealand Warriors"), ("PAR", "Eels", "#0a5ec2", "Parramatta Eels"),
    ("PEN", "Panthers", "#4f4f57", "Penrith Panthers"), ("SGI", "Dragons", "#d5002b", "St. George Illawara Dragons"),
    ("SOU", "Rabbitohs", "#1f7a45", "South Sydney Rabbitohs"), ("SYD", "Roosters", "#a83246", "Sydney Roosters"),
    ("WST", "Tigers", "#f57600", "Wests Tigers"), ("PER", "Bears", "#8c1d18", "Perth Bears"),
]}
LINE_UP = ["Fullback", "Winger", "Centre", "Centre", "Winger", "Five-eighth", "Halfback", "Prop", "Hooker", "Prop",
           "Second row", "Second row", "Lock"]


class Store:
    """The documents, in a file that an import never touches."""

    def __init__(self, folder):
        self.folder = Path(folder)
        self.path, self.db_path = self.folder / "tagged.db", self.folder / "nrl.db"
        self.building = threading.Lock()

    def _open(self):
        self.folder.mkdir(parents=True, exist_ok=True)
        db = sqlite3.connect(self.path)
        db.execute("CREATE TABLE IF NOT EXISTS tagged (id TEXT PRIMARY KEY, doc TEXT NOT NULL)")
        db.execute("CREATE TABLE IF NOT EXISTS built (id INTEGER PRIMARY KEY CHECK (id = 1), stamp TEXT NOT NULL)")
        return closing(db)

    def all(self):
        if not self.path.exists():
            return []
        with self._open() as db:
            found = [json.loads(doc) for doc, in db.execute("SELECT doc FROM tagged")]
        return sorted(found, key=lambda doc: (-doc["season"], -doc["round"], doc["id"]))

    def get(self, match_id):
        return next((doc for doc in self.all() if doc["id"] == match_id), None)

    def put(self, doc):
        check(doc)
        with self._open() as db, db:
            db.execute("INSERT OR REPLACE INTO tagged VALUES (?, ?)", [doc["id"], json.dumps(doc, separators=(",", ":"))])

    def remove(self, match_id):
        with self._open() as db, db:
            db.execute("DELETE FROM tagged WHERE id = ?", [match_id])

    def refresh(self):
        """Bring the app's database up to date with what has been tagged. Quick when nothing has changed."""
        if not self.path.exists():
            return
        with self.building:
            docs = [doc for doc in self.all() if doc["plays"]]
            stamp = hashlib.sha256(json.dumps(docs).encode() + SCHEMA.read_bytes() + Path(__file__).read_bytes()).hexdigest()
            with self._open() as db:
                built = db.execute("SELECT stamp FROM built").fetchone()
            if built and built[0] == stamp and self.db_path.exists() == bool(docs):
                return
            if docs:
                build(docs, self.db_path)
            else:
                self.db_path.unlink(missing_ok=True)
            with self._open() as db, db:
                db.execute("INSERT OR REPLACE INTO built VALUES (1, ?)", [stamp])


def check(doc):
    """Raises ValueError unless this is a document the app can keep. The importer checks the plays themselves."""
    if not isinstance(doc, dict) or not re.fullmatch(r"[A-Za-z0-9-]{1,60}", str(doc.get("id", ""))):
        raise ValueError("This match has no id")
    if doc.get("home") not in CLUBS or doc.get("away") not in CLUBS or doc["home"] == doc["away"]:
        raise ValueError("Choose two different clubs")
    if type(doc.get("season")) is not int or type(doc.get("round")) is not int or not (1900 < doc["season"] < 2200 and 0 < doc["round"] < 40):
        raise ValueError("The season or round is not a number the app can use")
    date.fromisoformat(doc.get("date") or "")
    if not isinstance(doc.get("plays"), list) or not all(
            isinstance(play, dict) and play.get("team") in SIDES and play.get("kind") in ("run", "kick", "restart", "goal")
            and type(play.get("clock")) is int for play in doc["plays"]):
        raise ValueError("The plays are not in a form the app can read")
    if len(json.dumps(doc)) > MOST_BYTES:
        raise ValueError("This match has grown too big to save")


def new_match(match_id, home, away, season, number, day, scores=(None, None), weather=None):
    return {"id": match_id, "season": season, "round": number, "date": day, "home": home, "away": away,
            "home_score": scores[0], "away_score": scores[1], "weather": weather, "right": {"1": HOME},
            "names": {HOME: {}, AWAY: {}}, "video": None, "sync": None, "now": None, "done": False,
            "changes": [], "plays": [], "changed": 0}


def fixtures(path):
    """Results from TheSportsDB, to fill in the form for a new match. Leaves out any that cannot be read."""
    if not Path(path).exists():
        return []
    known, found = {row[3]: row[0] for row in CLUBS.values()}, []
    with Path(path).open(newline="", encoding="utf-8") as handle:
        for row in csv.DictReader(handle):
            try:
                found.append({"season": int(row["strSeason"]), "round": int(row["intRound"]), "date": row["dateEventLocal"],
                              "home": known[row["strHomeTeam"]], "away": known[row["strAwayTeam"]],
                              "home_score": int(row["intHomeScore"]), "away_score": int(row["intAwayScore"])})
            except (KeyError, ValueError):
                continue
    return found


def progress(doc):
    """What has been tagged so far, for the list of matches."""
    plays = doc["plays"]
    return {"plays": len(plays), "to": max((play["clock"] for play in plays), default=0),
            "kicks": sum(play["kind"] == "kick" for play in plays), "tries": sum(play.get("result") == "Try" for play in plays)}


# --- from documents to the app's data -----------------------------------------

def build(docs, db_path):
    tables = {name: [] for name in FILES}
    used = sorted({doc[side] for doc in docs for side in SIDES})
    tables["teams"] = [{"team_id": key, "name": CLUBS[key][1], "abbreviation": key, "colour": CLUBS[key][2]} for key in used]
    players = {}
    for doc in docs:
        _Match(doc, tables, players).add()
    tables["players"] = [{"player_id": key, "name": name} for key, name in players.items()]
    with tempfile.TemporaryDirectory() as folder:
        for name, columns in FILES.items():
            with (Path(folder) / f"{name}.csv").open("w", newline="", encoding="utf-8") as handle:
                writer = csv.DictWriter(handle, columns, extrasaction="ignore")
                writer.writeheader()
                writer.writerows(tables[name])
        (Path(folder) / "source.json").write_text(json.dumps({"name": SOURCE, "is_sample": False, "own_work": True}), encoding="utf-8")
        import_folder(folder, db_path)


def _slug(name):
    return re.sub(r"[^a-z0-9]+", "-", name.lower()).strip("-")


class _Match:
    def __init__(self, doc, tables, players):
        self.doc, self.tables, self.players = doc, tables, players
        self.score = {HOME: 0, AWAY: 0}
        self.lines = {}  # {(side, jersey): the player's statistics}
        self.seen = set()  # which kinds of detail were tagged at all

    def person(self, side, jersey):
        """The id of a player. Someone with no name is only known by club and number."""
        if not jersey:
            return None
        name = " ".join(str(self.doc["names"][side].get(str(jersey), "")).split())
        club = self.doc[side]
        key = f"{club}-{_slug(name) or jersey}".lower()
        self.players[key] = name or f"{CLUBS[club][1]} no. {jersey}"
        self.lines.setdefault((side, jersey), dict.fromkeys(RAW_STATS, 0))
        return key

    def count(self, side, jersey, **amounts):
        if jersey:
            self.person(side, jersey)
            for stat, amount in amounts.items():
                self.lines[side, jersey][stat] += amount

    def add(self):
        doc = self.doc
        for side in SIDES:
            for jersey in doc["names"][side]:
                self.person(side, int(jersey))
        set_number, start = 0, None
        for index, play in enumerate(doc["plays"]):
            before = doc["plays"][index - 1] if index else None
            if (before is None or play.get("start") not in (None, "Set restart") or play["team"] != before["team"]
                    or play["kind"] == "restart"):
                set_number += 1
                start = None
            start = play.get("start") or start
            following = doc["plays"][index + 1] if index + 1 < len(doc["plays"]) else None
            self.play(index + 1, play, following, set_number, start)
        final = [doc[f"{side}_score"] if doc[f"{side}_score"] is not None else self.score[side] for side in SIDES]
        self.tables["matches"].append({
            "match_id": doc["id"], "season": doc["season"], "round": doc["round"], "stage": "regular", "date": doc["date"],
            "home_team_id": doc[HOME], "away_team_id": doc[AWAY], "home_score": final[0], "away_score": final[1],
            "weather": doc.get("weather")})
        self.spells()
        self.statistics()

    # Places turn round so that the team with the ball always attacks to the right.
    def turned(self, play):
        half, right = play["half"], self.doc["right"]
        first = right.get("1", HOME)
        facing = right.get(str(half)) or (first if half != 2 else AWAY if first == HOME else HOME)
        if facing == play["team"]:
            return lambda spot: (None, None) if not spot else (round(spot[0], 1), round(spot[1], 1))
        return lambda spot: (None, None) if not spot else (round(100 - spot[0], 1), round(68 - spot[1], 1))

    def play(self, number, play, following, set_number, start):
        side = play["team"]
        other = AWAY if side == HOME else HOME
        spot, kind, result = self.turned(play), play["kind"], play.get("result")
        play_id = f"{self.doc['id']}-{number:03d}"
        actions = []

        def act(type_, by, jersey, at=None, to=None, with_=None, **more):
            (x, y), (end_x, end_y) = spot(at), spot(to)
            actions.append({"play_id": play_id, "number": len(actions) + 1, "type": type_, "team_id": self.doc[by],
                            "player_id": self.person(by, jersey), "other_player_id": self.person(*with_) if with_ else None,
                            "x": x, "y": y, "end_x": end_x, "end_y": end_y, **more})
        begun, ended = play.get("t"), play.get("end")
        base = begun if begun is not None else ended
        before = self.score[side], self.score[other]

        def at_clock(seconds):
            return None if seconds is None or begun is None else round(play["clock"] + max(0, seconds - base), 1)

        ball, holder, passer = play.get("from"), None, None
        for step, each in enumerate(play.get("passes") or []):
            first = step == 0 and play.get("start") not in RETURNS
            holder = each.get("by") or holder
            way = each.get("type") or ("Dummy half" if first else _length(spot(ball), spot(each.get("at"))))
            fate = each.get("outcome") or "Caught"
            act("pass", side, holder, ball, each.get("at"), (side, each.get("to")), kind=way, outcome=fate, clock=at_clock(each.get("t")))
            self.seen.add(PASSERS)
            self.count(side, holder, offloads=way == "Offload")
            ball, passer, holder = each.get("at") or ball, holder, each.get("to")

        if kind == "run":
            self.run(play, act, ball, passer, side, other, spot)
        elif kind == "goal":
            goal = play["goal"]
            # A conversion is taken in line with the try, but nobody marks how far back.
            act("goal", side, goal.get("by"), None if goal["type"] == "Conversion" else play.get("from"), None, kind=goal["type"], outcome=goal["outcome"])
            self.shot(side, goal, 2)
        else:
            self.kick(play, act, ball, holder, side, other, spot, at_clock)

        if kind == "run" and result == "Tackle" and following and following["team"] == side and following["half"] == play["half"]:
            wait = None if ended is None or following.get("t") is None else round(following["t"] - ended, 1)
            timed = wait is not None and 0 < wait <= WAIT and following["kind"] != "goal"
            act("ruck", side, play.get("runner"), play.get("to"), seconds=wait if timed else None)
            if play.get("restart"):
                self.penalty(play, act, other)
        x, y = spot(play.get("from"))
        end_x, end_y = spot(play.get("to"))
        watched = (self.doc.get("video") or {}).get("kind") in ("file", "youtube") and base is not None
        self.tables["plays"].append({
            "play_id": play_id, "match_id": self.doc["id"], "number": number, "team_id": self.doc[side], "clock": play["clock"],
            "score_for": before[0], "score_against": before[1], "set_number": set_number,
            "set_start": start if kind in ("run", "kick") else None, "tackle": play.get("tackle") if kind in ("run", "kick") else None,
            "x": x, "y": y, "end_x": end_x, "end_y": end_y, "result": result,
            "line_break": int(bool(play.get("broke"))) if kind == "run" else None, "end_clock": at_clock(ended),
            "clip_start": round(max(0, begun if begun is not None else base - CLIP_BEFORE), 1) if watched else None,
            "clip_end": round(max(base, ended or base) + CLIP_AFTER, 1) if watched else None})
        self.tables["play_actions"].extend(actions)

    def run(self, play, act, ball, passer, side, other, spot):
        result, to, mistake = play.get("result"), play.get("to"), (play.get("error") or {}).get("type")
        # A fumble in a tackle ends a run. The other errors come before one starts.
        ran = result != "Error" or mistake in (None, "Knock-on in contact", "Into touch")
        runner = play.get("runner") or ((play.get("error") or {}).get("by") if ran else None)
        outcome = ("Line break" if play.get("broke") and result not in ("Try", "Error") else
                   {"Tackle": "Tackled"}.get(result, result))
        if ran:
            act("run", side, runner, ball, to, kind=play.get("run") or self.run_kind(play, spot(ball)), outcome=outcome)
            start, end = spot(ball)[0], spot(to)[0]
            if runner:
                self.seen.add(RUNNERS)
            self.count(side, runner, runs=1, tries=result == "Try", line_breaks=bool(play.get("broke")),
                       run_metres=max(0, round(min(end, 100) - max(start, 0))) if None not in (start, end) else 0)
            self.count(side, passer, try_assists=result == "Try", line_break_assists=bool(play.get("broke")))
        for made, tacklers in ((False, play.get("missed") or []), (True, play.get("tacklers") or [])):
            for jersey in tacklers:
                self.seen.add(TACKLERS)
                act("tackle", other, jersey, to, with_=(side, runner), outcome="Made" if made else "Missed")
                self.count(other, jersey, **{"tackles" if made else "missed_tackles": 1})
                if not made:
                    self.count(side, runner, tackle_breaks=1)
        if result == "Try":
            self.score[side] += 4
        elif result in ("Error", "Touch"):
            error = play.get("error") or {}
            who = error.get("by") or runner
            act("error", side, who, to or ball, kind="Into touch" if result == "Touch" else error.get("type"),
                reason=error.get("reason"), reason_by="tagger" if error.get("reason") else None,
                contact=error.get("contact"))
            self.count(side, who, errors=1)
        elif result == "Penalty":
            self.penalty(play, act, other)

    @staticmethod
    def run_kind(play, start):
        """What sort of run it was, when enough was tagged to tell."""
        passes = play.get("passes") or []
        if play.get("start") in RETURNS:
            return "Kick return"
        if not passes or start[1] is None:
            return None
        return "Edge run" if start[1] < 20 or start[1] > 48 else "Hit-up" if len(passes) == 1 else "Support run"

    def penalty(self, play, act, other):
        given = play.get("penalty") or {}
        by = given.get("team") or other
        act("penalty", by, given.get("by"), play.get("to"), kind=given.get("type"), restart=int(bool(play.get("restart"))))
        self.count(by, given.get("by"), penalties_conceded=1)

    def kick(self, play, act, ball, holder, side, other, spot, at_clock):
        kick, to, restart = play["kick"], play.get("to"), play["kind"] == "restart"
        kicker, outcome, start = kick.get("by") or holder, kick.get("outcome"), kick.get("from") or ball
        if kick["type"] == "Field goal":
            act("goal", side, kicker, start, None, kind="Field goal", outcome=outcome)
            far = spot(start)[0]
            self.shot(side, {"by": kicker, "type": "Field goal", "outcome": outcome}, 2 if far is not None and far < 60 else 1)
            return
        kept = outcome in ("Regathered", "Try")
        air = None if kick.get("t") is None or kick.get("landed") is None else round(kick["landed"] - kick["t"], 1)
        with_ = (side if kept else other, kick["other"]) if kick.get("other") else None
        act("restart" if restart else "kick", side, kicker, start, to, with_, kind=kick["type"], outcome=outcome,
            seconds=air if air and 0 < air < 12 else None, clock=at_clock(kick.get("t")),
            contested=None if kick.get("contested") is None else int(kick["contested"]), defenders=kick.get("defenders"))
        begin, end = spot(start)[0], spot(to)[0]
        if not restart:
            self.count(side, kicker, forced_dropouts=outcome == "Forced drop-out", try_assists=outcome == "Try",
                       kick_metres=max(0, round(end - begin)) if None not in (begin, end) else 0)
        if outcome == "Try":
            self.score[side] += 4
            self.count(side, kick.get("other"), tries=1)
        elif outcome == "Knocked on by them":
            act("error", other, kick.get("other"), to, kind="Knock-on from a kick")
            self.count(other, kick.get("other"), errors=1)

    def shot(self, side, goal, points):
        made = goal["outcome"] == "Goal"
        self.score[side] += points * made
        if goal["type"] == "Field goal":
            self.count(side, goal.get("by"), **{"field_goals" if points == 1 else "two_point_field_goals": made})
        else:
            self.count(side, goal.get("by"), goals=made, goal_attempts=1)

    def spells(self):
        """Who was on the field when, for a team whose changes were tagged."""
        self.minutes = {}
        for side in SIDES:
            changes = sorted((change for change in self.doc.get("changes") or [] if change["team"] == side), key=lambda each: each["clock"])
            if not changes:
                continue
            on, found = dict.fromkeys(range(1, 14), 0), []
            last = max((play["clock"] for play in self.doc["plays"]), default=0)
            for change in changes:
                if change["off"] in on:
                    found.append((change["off"], on.pop(change["off"]), change["clock"], "interchange"))
                on.setdefault(change["on"], change["clock"])
            found += [(jersey, begun, max(last, begun), None) for jersey, begun in on.items()]
            for jersey, begun, ended, why in found:
                self.minutes[side, jersey] = self.minutes.get((side, jersey), 0) + (ended - begun) / 60
                self.tables["spells"].append({"match_id": self.doc["id"], "player_id": self.person(side, jersey),
                                              "seconds_on": begun, "seconds_off": ended, "ended_by": why})

    def statistics(self):
        needs = {"runs": RUNNERS, "run_metres": RUNNERS, "line_breaks": RUNNERS, "tackles": TACKLERS, "missed_tackles": TACKLERS,
                 "tackle_breaks": TACKLERS, "offloads": PASSERS, "try_assists": PASSERS, "line_break_assists": PASSERS}
        timed = {side for side, _ in self.minutes}
        rows = {}
        for (side, jersey), line in sorted(self.lines.items()):
            known = {stat: line[stat] if needs.get(stat, stat) in self.seen or stat not in needs else None for stat in RAW_STATS}
            known["post_contact_metres"] = None
            known["minutes"] = round(self.minutes.get((side, jersey), 0)) if side in timed else None
            player = self.person(side, jersey)
            position = LINE_UP[jersey - 1] if jersey <= 13 else POSITIONS[-1]
            if player not in rows:  # one name typed against two numbers is one person
                rows[player] = {"match_id": self.doc["id"], "player_id": player, "team_id": self.doc[side],
                                "position": position, "jersey": jersey, **{key: None if value is None else int(value) for key, value in known.items()}}
        self.tables["player_match_stats"].extend(rows.values())


def _length(start, end):
    if None in (*start, *end):
        return None
    return "Long" if abs(end[1] - start[1]) > 11 else "Short"
