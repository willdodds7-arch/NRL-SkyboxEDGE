"""Follows one match while it is being played, from its page on NRL.com.

`read` turns a match page into what a screen needs, `follow` decides when the page may be asked for again, and `replay`
shows a past match as it stood at any moment. Nobody has checked yet how the page changes during a real match: the first
chance is the trials in February 2027. So a match with a clock or events that is not clearly over counts as being played.

The rules for asking: one match, only when a screen asks, at most once a minute, and not again that day after a refusal.
"""

import json
import urllib.error
import urllib.request
from datetime import datetime, timedelta

from .nrlcom import FULL_TIME, PLAYER_STATS, SITE, TEAMS, WHO, _is_whole, _when, event_words

EVERY = timedelta(minutes=1)
NOT_YET = timedelta(minutes=10)  # before kick-off, or while the last statistics are awaited
EARLY = timedelta(hours=2)  # before kick-off. Sooner than this, the usual update is enough
REFUSALS = (401, 403, 410, 429, 451)
STOP_FOR = timedelta(days=1)
LASTS = timedelta(hours=3)  # a match, with its breaks and golden point
GIVE_UP = timedelta(hours=12)  # after kick-off, for a page that never says the match is over

TEAM_FIGURES = {  # ours, and NRL.com's title
    "possession": "Possession %", "completion": "Completion Rate", "runs": "All Runs", "run_metres": "All Run Metres",
    "post_contact_metres": "Post Contact Metres", "line_breaks": "Line Breaks", "tackle_breaks": "Tackle Breaks",
    "set_distance": "Average Set Distance", "play_the_ball_seconds": "Average Play The Ball Speed", "offloads": "Offloads", "kicks": "Kicks",
    "kick_metres": "Kicking Metres", "forced_dropouts": "Forced Drop Outs", "tackles": "Tackles Made", "missed_tackles": "Missed Tackles",
    "errors": "Errors", "penalties_conceded": "Penalties Conceded", "ruck_infringements": "Ruck Infringements", "interchanges": "Used"}
SIDES = {"home": "homeTeam", "away": "awayTeam"}


def ask_once(address):
    """What an address answers. Unlike the weekly update it never tries again by itself, because the next minute will do."""
    with urllib.request.urlopen(urllib.request.Request(address, headers=WHO), timeout=15) as answer:
        return answer.read().decode("utf-8", "replace")


def read(doc, replayed=False):
    """A match page as a plain dictionary. The README describes it."""
    clock = doc.get("gameSeconds") or 0
    state = _state(doc)
    names = {person["playerId"]: f"{person['firstName'].strip()} {person['lastName'].strip()}"
             for side in SIDES.values() for person in doc[side].get("players") or []}
    events, score = [], [0, 0]
    for event in doc.get("timeline") or []:
        words, team = event_words(event), TEAMS.get(event.get("teamId"))
        if event["type"] == "VideoReferee":
            words = "Video referee", event.get("description")
        if not words or not team:
            continue
        found = {"clock": event["gameSeconds"], "team": team, "type": words[0], "detail": words[1],
                 "player_id": _id(event.get("playerId")), "player": names.get(event.get("playerId")),
                 "off_id": _id(event.get("offPlayerId")), "off": names.get(event.get("offPlayerId")), "score": None}
        if event["type"] != "VideoReferee" and ("homeScore" in event or "awayScore" in event):
            score = [event.get(f"{side}Score") or 0 for side in SIDES]  # a side that has not scored is left out
            found["score"] = score
        events.append(found)
    has_figures = state != "upcoming" and bool((doc.get("stats") or {}).get("groups"))
    reading = {
        "season": int(doc["startTime"][:4]), "round": doc.get("roundNumber"), "start": doc["startTime"], "venue": doc.get("venue"),
        "state": state, "clock": clock, "half_time": state == "live" and clock == doc.get("segmentDuration", 2400), "golden_point": clock > 4800,
        "updated": doc.get("updated"), "replayed": replayed, "events": events,
        "figures_as_of": None if not has_figures else "full time" if state == "over" else "now"}
    for number, (side, theirs) in enumerate(SIDES.items()):
        team = TEAMS.get(doc[theirs].get("teamId"))
        said = doc[theirs].get("score")
        reading[side] = {
            "team": team, "score": None if state == "upcoming" else score[number] if said is None else said,
            "counts": _counts(events, team), "figures": _figures(doc, side) if has_figures else None,
            "players": _players(doc, theirs, has_figures, state, replayed)}
    return reading


def _id(number):
    return None if number is None else str(number)


def _state(doc):
    if doc.get("matchState") == FULL_TIME or doc.get("matchMode") == "Post":
        return "over"
    if doc.get("matchState") == "Upcoming" or doc.get("matchMode") == "Pre":
        return "upcoming"
    return "live" if doc.get("gameSeconds") or doc.get("timeline") else "upcoming"  # a match that is late or postponed has neither


def _counts(events, team):
    """How often each thing has happened so far. This can be worked out at any moment, in a replay as well."""
    counts = {}
    for event in events:
        if event["team"] == team and event["type"] != "Video referee":
            counts[event["type"]] = counts.get(event["type"], 0) + 1
    return counts


def _figures(doc, side):
    shown = {each["title"]: each.get(f"{side}Value") or {} for group in doc["stats"]["groups"] for each in group["stats"]}
    return {ours: shown[title].get("value") for ours, title in TEAM_FIGURES.items() if title in shown}


def _players(doc, side, has_figures, state, replayed):
    lines = {line["playerId"]: line for line in ((doc.get("stats") or {}).get("players") or {}).get(side) or []} if has_figures else {}
    return [{
        "id": str(person["playerId"]), "name": f"{person['firstName'].strip()} {person['lastName'].strip()}", "jersey": person.get("number"),
        "position": person.get("position"), "on_field": person.get("isOnField") if state == "live" and not replayed else None,
        "figures": {ours: line[theirs] for ours, theirs in PLAYER_STATS.items() if line.get(theirs) is not None}
        if (line := lines.get(person["playerId"])) else None} for person in doc[side].get("players") or []]


def replay(doc, clock):
    """What `read` would have said of a finished match at a moment in it, in match seconds.

    The page only keeps the last statistics, so a replay has none until full time. Until then it has the score, the
    events and the counts."""
    end = max([doc.get("gameSeconds") or 0, *(event["gameSeconds"] for event in doc.get("timeline") or [])])
    if clock >= end:
        return read(doc, replayed=True)
    sides = {side: {key: value for key, value in doc[side].items() if key not in ("score", "scoring")} for side in SIDES.values()}
    return read({**doc, **sides, "matchState": "Replay", "matchMode": "Live", "gameSeconds": clock, "stats": None, "updated": None,
                 "timeline": [event for event in doc.get("timeline") or [] if event["gameSeconds"] <= clock]}, replayed=True)


def on_now(db, now):
    """The matches that are being played, about to be, or just over: rows with a page to follow."""
    rows = [row for table in ("fixtures", "trials") for row in db.execute(
        f"SELECT '{table}' AS kind, season, round, home_team_id, away_team_id, kick_off, venue, page FROM {table}"
        " WHERE page IS NOT NULL AND kick_off IS NOT NULL")]
    return sorted((row for row in rows if -EARLY < now - _when(row["kick_off"]) < LASTS), key=lambda row: row["kick_off"])


def follow(state, page, start, now, get=ask_once):
    """Looks at a match, asking NRL.com only if it is time to. Call it whenever a screen that shows the match wants news.

    `state` is a dictionary the caller keeps, empty to begin with. It holds one match, and its limits hold for all of them.
    Returns {"reading": the latest or None, "next": seconds until there can be something new or None, "problem": words or None}."""
    if state.get("page") != page:
        state.update(page=page, reading=None, done=False, wait=EVERY)
    asked, stopped, since = state.get("asked"), state.get("stopped"), now - _when(start)
    if stopped and now - stopped < STOP_FOR:
        return _told(state, None, "refused")
    if state["done"] or since > GIVE_UP:
        return _told(state, None, None)
    if since < -EARLY:
        return _told(state, -EARLY - since, None)
    due = max(EVERY, state["wait"])
    if asked and now - asked < due:
        return _told(state, due - (now - asked), state.get("problem"))
    state.update(asked=now, problem=None, wait=EVERY)
    try:
        doc = json.loads(get(f"{SITE}{page}data"))
        state["reading"] = read(doc)
        if state["reading"]["state"] != "live":
            state.update(wait=NOT_YET if since < -NOT_YET or state["reading"]["state"] == "over" else EVERY, done=_is_whole(doc))
    except urllib.error.HTTPError as problem:
        if problem.code in REFUSALS:
            state["stopped"] = now
            return _told(state, None, "refused")
        state.update(problem="unavailable", wait=NOT_YET if problem.code == 404 else EVERY)
    except (OSError, ValueError, KeyError, TypeError, AttributeError):  # no connection, or a page that has changed
        state["problem"] = "unavailable"
    return _told(state, max(EVERY, state["wait"]), state["problem"])


def _told(state, wait, problem):
    return {"reading": state["reading"], "next": None if wait is None else max(1, round(wait.total_seconds())), "problem": problem}
