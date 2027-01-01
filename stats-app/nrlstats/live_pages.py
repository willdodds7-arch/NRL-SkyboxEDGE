"""What a screen asks for while a match is on: /live says which matches are, and /live/<kind>/<season>/<round>/<home team> follows one."""

from datetime import datetime, timezone
from threading import Lock

from flask import abort, current_app, g, jsonify

from . import live


def add_to(app):
    app.config.setdefault("LIVE_ASK", live.ask_once)  # the Android app and the tests put their own here
    app.config.setdefault("LIVE_NOW", lambda: datetime.now(timezone.utc))
    app.extensions["live"] = {}, Lock()
    app.add_url_rule("/live", "live", on_now)
    app.add_url_rule("/live/<kind>/<int:season>/<int:number>/<home>", "live_match", live_match)


def on_now():
    return jsonify([dict(row) for row in live.on_now(g.db, current_app.config["LIVE_NOW"]())])


def live_match(kind, season, number, home):
    if kind not in ("fixtures", "trials"):
        abort(404)
    row = g.db.execute(f"SELECT page, kick_off FROM {kind} WHERE season = ? AND round = ? AND home_team_id = ?", (season, number, home)).fetchone()
    if row is None or not row["kick_off"] or not (row["page"] or "").startswith("/draw/"):
        abort(404)
    state, lock = current_app.extensions["live"]
    with lock:  # two screens must not ask at the same time
        return jsonify(live.follow(state, row["page"], row["kick_off"], current_app.config["LIVE_NOW"](), current_app.config["LIVE_ASK"]))
