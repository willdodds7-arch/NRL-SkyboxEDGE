"""The pages for tagging real matches while watching the video. static/tagging_page.js runs the tagging itself."""

import re
import secrets
from datetime import date

from flask import abort, jsonify, redirect, render_template, request, url_for

from .actions import ACTIONS, CONTACT, REASONS, SET_STARTS
from .tagged import CLUBS, SIDES, fixtures, new_match, progress
from .wording import clock

ENDPOINTS = ("tagging", "tag_match", "save_tagged", "remove_tagged")
# What the tagging page offers, so that a tag is always something the importer accepts.
CHOICES = {
    "kick": ACTIONS["kick"].kinds + ["Field goal"], "kick_outcome": ACTIONS["kick"].outcomes, "error": ACTIONS["error"].kinds,
    "penalty": ACTIONS["penalty"].kinds, "pass": ACTIONS["pass"].kinds, "run": ACTIONS["run"].kinds,
    "reason": REASONS, "contact": CONTACT, "start": SET_STARTS,
}


def add_to(app, store):
    def tagging():
        problem = None
        if request.method == "POST":
            try:
                doc = read_new(request.form)
                if any(all(doc[key] == each[key] for key in ("season", "round", "home", "away")) for each in store.all()):
                    raise ValueError("You already have this match. Open it from the list")
                store.put(doc)
                return redirect(url_for("tag_match", match_id=doc["id"]), 303)
            except ValueError as found:
                problem = str(found)
        matches = [{"doc": doc, "home": CLUBS[doc["home"]][1], "away": CLUBS[doc["away"]][1], **progress(doc)} for doc in store.all()]
        return render_template("tagging.html", matches=matches, clubs=CLUBS, problem=problem, form=request.form,
                               fixtures=fixtures(store.folder / "fixtures.csv"), forgets=app.config.get("TAGS_FORGET", False),
                               this_year=date.today().year)

    def tag_match(match_id):
        doc = store.get(match_id) or abort(404)
        clubs = {side: {"name": CLUBS[doc[side]][1], "short": doc[side], "colour": CLUBS[doc[side]][2],
                        "ink": app.jinja_env.filters["ink"](CLUBS[doc[side]][2])} for side in SIDES}
        return render_template("tag_match.html", doc=doc, clubs=clubs, choices=CHOICES, at=request.args.get("at", type=float),
                               no_youtube=app.config.get("NO_YOUTUBE", False),
                               forgets=app.config.get("TAGS_FORGET", False))

    def save_tagged(match_id):
        doc = request.get_json()
        if not isinstance(doc, dict) or doc.get("id") != match_id:
            abort(400)
        try:
            store.put(doc)
        except (ValueError, KeyError, TypeError) as problem:
            return jsonify(problem=str(problem)), 400
        return jsonify(saved=True)

    def remove_tagged(match_id):
        store.remove(match_id)
        return redirect(url_for("tagging"), 303)

    def tagged_so_far():
        return [{"words": f"{CLUBS[doc['home']][1]} v {CLUBS[doc['away']][1]}, round {doc['round']}, "
                 + ("whole match" if doc["done"] else f"tagged to {clock(progress(doc)['to'])}")} for doc in store.all() if doc["plays"]][:6]

    app.add_url_rule("/tag", "tagging", tagging, methods=["GET", "POST"])
    app.add_url_rule("/tag/<match_id>", "tag_match", tag_match)
    app.add_url_rule("/tag/<match_id>/save", "save_tagged", save_tagged, methods=["POST"])
    app.add_url_rule("/tag/<match_id>/remove", "remove_tagged", remove_tagged, methods=["POST"])
    app.jinja_env.globals["tagged_so_far"] = tagged_so_far


def read_new(form):
    def number(name, words):
        value = form.get(name, "").strip()
        if value and not re.fullmatch(r"\d{1,4}", value, re.ASCII):
            raise ValueError(f"{words} must be a whole number")
        return int(value) if value else None
    season, round_ = number("season", "The season"), number("round", "The round")
    if not season or not round_:
        raise ValueError("Fill in the season and the round")
    try:
        day = date.fromisoformat(form.get("date", "")).isoformat()
    except ValueError:
        raise ValueError("Fill in the date of the match") from None
    home, away = form.get("home"), form.get("away")
    # The letters at the end keep two people's tagging of one match apart.
    match_id = f"{season}-r{round_:02d}-{home}-{away}-{secrets.token_hex(2)}".lower()
    weather = form.get("weather") if form.get("weather") in ("Dry", "Wet") else None
    return new_match(match_id, home, away, season, round_, day, (number("home_score", "The score"), number("away_score", "The score")), weather)
