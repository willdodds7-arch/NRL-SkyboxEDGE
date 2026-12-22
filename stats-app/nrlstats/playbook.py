"""The club's own saved plays, kept in a file of their own beside the database.

An import replaces the whole database, so each saved play is a full copy of what it needs to be
shown: the steps, the names and where the ball went. Nothing here depends on the match data later.
"""

import json
import sqlite3
from contextlib import closing
from datetime import datetime, timezone

from . import explorer

LIMITS = {"title": 80, "folder": 40, "notes": 4000, "name": 60}
MOST_STEPS = 4
SCHEMA = """CREATE TABLE IF NOT EXISTS saved (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    plays TEXT NOT NULL UNIQUE, -- the ids it was copied from, so the same play is not saved twice
    title TEXT NOT NULL,
    folder TEXT NOT NULL,
    notes TEXT NOT NULL DEFAULT '',
    parts TEXT NOT NULL DEFAULT '{}', -- JSON: {player id: who takes that part}
    copy TEXT NOT NULL, -- JSON, from copy_of
    saved_at TEXT NOT NULL
)"""
KEPT = ("number", "type", "kind", "outcome", "team_id", "player_id", "other_player_id", "player", "other",
        "x", "y", "end_x", "end_y", "seconds", "reason")


class Playbook:
    def __init__(self, path):
        self.path = path

    def _open(self):
        db = sqlite3.connect(self.path)
        db.row_factory = sqlite3.Row
        db.execute(SCHEMA)
        return closing(db)

    def all(self):
        if not self.path.exists():  # looking at an empty playbook should not make a file
            return []
        with self._open() as db:
            return [_read(row) for row in db.execute("SELECT * FROM saved ORDER BY folder COLLATE NOCASE, title COLLATE NOCASE, id")]

    def get(self, number):
        return next((item for item in self.all() if item["id"] == number), None)

    def add(self, copy, title, folder):
        """The id of the new saved play, or of the one already there for the same plays."""
        plays = " ".join(step["play_id"] for step in copy["steps"])
        with self._open() as db, db:
            db.execute("INSERT OR IGNORE INTO saved (plays, title, folder, copy, saved_at) VALUES (?, ?, ?, ?, ?)",
                       [plays, trim(title, "title") or "Untitled play", trim(folder, "folder") or "Other",
                        json.dumps(copy), datetime.now(timezone.utc).isoformat(timespec="seconds")])
            return db.execute("SELECT id FROM saved WHERE plays = ?", [plays]).fetchone()[0]

    def change(self, number, title, folder, notes, parts):
        parts = {key: name for key, value in parts.items() if (name := trim(value, "name"))}
        with self._open() as db, db:
            db.execute("UPDATE saved SET title = ?, folder = ?, notes = ?, parts = ? WHERE id = ?",
                       [trim(title, "title") or "Untitled play", trim(folder, "folder") or "Other",
                        notes.replace("\r\n", "\n").strip()[:LIMITS["notes"]], json.dumps(parts), number])

    def remove(self, number):
        with self._open() as db, db:
            db.execute("DELETE FROM saved WHERE id = ?", [number])


def trim(text, name):
    return " ".join(text.split())[:LIMITS[name]]


def _read(row):
    return {**dict(row), "parts": json.loads(row["parts"]), "copy": json.loads(row["copy"])}


def copy_of(db, play_ids):
    """Everything needed to show these plays later, or None unless they follow each other in one set."""
    plays = [explorer.play(db, play_id) for play_id in play_ids]
    if not plays or len(plays) > MOST_STEPS or None in plays:
        return None
    first = plays[0]
    for number, play in enumerate(plays):
        if (play["match_id"], play["set_number"], play["team_id"], play["number"]) != (
                first["match_id"], first["set_number"], first["team_id"], first["number"] + number):
            return None
    steps = [{"play_id": play["play_id"], "tackle": play["tackle"], "x": play["x"], "y": play["y"], "result": play["result"],
              "actions": [{key: action[key] for key in KEPT} for action in explorer.play_actions(db, play["play_id"])]}
             for play in plays]
    took_part = {action[key] for step in steps for action in step["actions"] for key in ("player_id", "other_player_id")}
    people = [dict(row) for row in db.execute(
        "SELECT s.player_id, n.name, s.position, s.jersey FROM player_match_stats s JOIN players n USING (player_id)"
        " WHERE s.match_id = ? AND s.team_id = ? ORDER BY s.jersey", [first["match_id"], first["team_id"]])
        if row["player_id"] in took_part]
    names = dict(db.execute("SELECT team_id, name FROM teams"))
    away = first["away_team_id"] if first["team_id"] == first["home_team_id"] else first["home_team_id"]
    return {"steps": steps, "people": people, "team_id": first["team_id"], "team": names[first["team_id"]], "opponent": names[away],
            "season": first["season"], "round": first["round"], "clock": first["clock"]}


def with_parts(item):
    """The steps, with our own players' names in place of the ones who have been given a part.

    The other side then loses its names, because our own players may have been the ones defending that day."""
    parts, attackers = item["parts"], {person["player_id"] for person in item["copy"]["people"]}

    def name(player_id, known, unnamed):
        return known if not parts or not player_id else parts.get(player_id, known) if player_id in attackers else unnamed
    return [{**step, "actions": [
        {**action, "player": name(action["player_id"], action["player"], "A defender"),
         "other": name(action["other_player_id"], action["other"], "a defender")}
        for action in step["actions"]]} for step in item["copy"]["steps"]]


def line_up(db, team_id):
    """A team's latest match, as {(position, which one of them): name}. The two wingers count from the lower jersey."""
    found, seen = {}, {}
    for row in db.execute(
            "SELECT n.name, s.position FROM player_match_stats s JOIN players n USING (player_id) WHERE s.team_id = ?1"
            " AND s.match_id = (SELECT m.match_id FROM matches m WHERE ?1 IN (m.home_team_id, m.away_team_id)"
            "  ORDER BY m.season DESC, m.round DESC LIMIT 1) ORDER BY s.jersey", [team_id]):
        seen[row["position"]] = seen.get(row["position"], 0) + 1
        found[row["position"], seen[row["position"]]] = row["name"]
    return found


def suggested_parts(db, copy, team_id):
    """Who in this team plays the same positions as the players in the saved play."""
    ours, match_id = line_up(db, team_id), copy["steps"][0]["play_id"]
    places, seen = {}, {}
    for row in db.execute(
            "SELECT s.player_id, s.position FROM player_match_stats s WHERE s.team_id = ? AND s.match_id ="
            " (SELECT match_id FROM plays WHERE play_id = ?) ORDER BY s.jersey", [copy["team_id"], match_id]):
        seen[row["position"]] = seen.get(row["position"], 0) + 1
        places[row["player_id"]] = row["position"], seen[row["position"]]
    return {person["player_id"]: ours[places[person["player_id"]]] for person in copy["people"]
            if places.get(person["player_id"]) in ours}
