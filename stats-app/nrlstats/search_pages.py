"""The search pages: plays found from plain words, one at a time or all on one field, and plays like another."""

from functools import lru_cache

from flask import abort, g, render_template, request, url_for

from . import explorer, search, similar
from .looks import CALLS

LIST_SIZE = 25
MOST_DRAWN = 200
VIEWS = {"one": "One at a time", "all": "All on one field"}
WHOLE_FIELD = {"left": -11, "top": -1, "width": 122, "height": 70}
PLACES = {"field": "Where they happened", "ruck": "From the same ruck"}


@lru_cache(maxsize=4)
def _names(path, imported):
    """Reading every name takes a moment, and they only change with an import."""
    return search.Names(g.db)


def names():
    return _names(g.db.execute("PRAGMA database_list").fetchone()[2], g.source["imported_at"])


def add_to(app, read_filters, filter_context, read_choice, read_page):
    """Adds the pages. The arguments are the helpers every page in web.py shares."""

    def search_page():
        filters = read_filters(team=False, position=False)
        if not explorer.has_plays(g.db):
            return render_template("no_plays.html", filters=filters)
        text = request.args.get("q", "").strip()[:search.LONGEST]
        query = search.read(text, names())
        shared = {"text": text, "query": query, "examples": examples(), "views": VIEWS, "places": PLACES,
                  **filter_context(filters)}
        if query.is_empty:
            return render_template("search.html", total=0, **shared)
        view, place = read_choice("view", VIEWS, "one"), read_choice("place", PLACES, "field")
        return render_template("search.html", view=view, place=place, **found(query, filters, view, place), **shared)

    def similar_page(play_id):
        play = similar.look(g.db, play_id)
        if not play:
            abort(404)
        filters = read_filters(team=False, position=False)
        anyone = request.args.get("who") == "anyone"
        close, compared, middle, path = similar.find(g.db, play, filters, None if anyone else play["team_id"])
        line, lines = drawn(play, path, "ruck"), [drawn(match.row, match.path, "ruck") for match in close]
        return render_template(
            "similar.html", play=play, close=close, compared=compared, middle=middle, anyone=anyone, rules=similar,
            call=(play["kick_kind"] or CALLS[play["call"]]).lower(), team=g.teams[play["team_id"]],
            line=line, lines=lines, window=around_ruck([line, *lines]),
            **filter_context(filters))

    def found(query, filters, view, place):
        """Everything the page shows about these results."""
        steps = query.steps
        total = search.count(g.db, steps, filters)
        shown = {"total": total, "page": read_page(), "page_size": LIST_SIZE, "read_as": read_as(query)}
        if not total:
            return shown
        number = min(max(request.args.get("n", 1, type=int), 1), total)
        if view == "one":
            shown.update(number=number, current=one(search.results(g.db, steps, filters, 1, number - 1)[0], len(steps)))
        else:
            step = min(max(request.args.get("step", len(steps), type=int), 1), len(steps))
            lines = overlay(search.results(g.db, steps, filters, MOST_DRAWN), step, place)
            shown.update(step=step, lines=lines, window=around_ruck(lines) if place == "ruck" else WHOLE_FIELD)
        page = shown["page"]
        teams, endings = search.by_team(g.db, steps, filters), search.endings(g.db, steps, filters)
        return {**shown, "teams": teams, "endings": endings, "most_drawn": MOST_DRAWN,
                "follow": search.follow_rate(g.db, steps, filters),
                "rows": search.results(g.db, steps, filters, LIST_SIZE, (page - 1) * LIST_SIZE)}

    app.add_url_rule("/search", "search", search_page)
    app.add_url_rule("/plays/<play_id>/similar", "similar", similar_page)
    app.jinja_env.globals.update(search_link=search_link, has_look=lambda play_id: similar.look(g.db, play_id) is not None)


def examples():
    team = next(iter(g.teams.values()))["name"]
    return [words.format(team=team) for words in search.EXAMPLES]


def search_link(**changes):
    """This search, with changes. None removes one."""
    kept = {key: request.args[key] for key in ("q", "season", "from", "to", "view", "place", "step") if request.args.get(key)}
    return url_for("search", **{key: value for key, value in {**kept, **changes}.items() if value is not None})


def read_as(query):
    return [[term.label() for term in terms] or ["any play"] for terms in query.steps]


def one(row, steps):
    """One result: each play of the sequence with what happened in it."""
    plays = []
    for number in range(steps):
        play = explorer.play(g.db, row[f"play_{number}"])
        plays.append({"play": play, "actions": explorer.play_actions(g.db, play["play_id"])})
    spots = [spot for part in plays for thing in (part["play"], *part["actions"])
             for spot in ((thing["x"], thing["y"]), (thing["end_x"], thing["end_y"])) if None not in spot]
    return {"row": row, "plays": plays, "window": window(spots or [(50, 34)])}


def overlay(rows, step, place):
    wanted = [row[f"play_{step - 1}"] for row in rows]
    marks = ", ".join("?" * len(wanted))
    plays = {row["play_id"]: row for row in g.db.execute(f"SELECT * FROM plays WHERE play_id IN ({marks})", wanted)}
    went = similar.paths(g.db, [play for play in plays.values() if play["x"] is not None and play["y"] is not None])
    return [{**drawn(plays[play_id], went[play_id], place), "n": number, "round": row["round"],
             "opponent": g.teams[row["opponent_id"]]["name"]}
            for number, (play_id, row) in enumerate(zip(wanted, rows), start=1) if play_id in went]


def drawn(play, path, place):
    """A ball path ready to draw. From the same ruck, every path starts at 0,0."""
    over, across = (-path[0][0], -path[0][1]) if place == "ruck" else (0, 0)
    spots = [(x + over, y + across) for x, y in path]
    return {"spots": spots, "points": " ".join(f"{x:.1f},{y:.1f}" for x, y in spots),
            "good": bool(play["line_break"]) or play["result"] == "Try", "play": play}


def around_ruck(lines):
    return window([(0, 0), *(spot for line in lines for spot in line["spots"])])


def window(spots, around=4, least=(48, 30)):
    """The part of the field that holds these spots, so that a short play is not a speck: left, top, width, height."""
    ends = []
    for values, wanted in zip(zip(*spots), least):
        low, high = min(values) - around, max(values) + around
        spare = max(0, wanted - (high - low)) / 2
        ends.append((low - spare, high - low + 2 * spare))
    (left, width), (top, height) = ends
    return {"left": left, "top": top, "width": width, "height": height}
