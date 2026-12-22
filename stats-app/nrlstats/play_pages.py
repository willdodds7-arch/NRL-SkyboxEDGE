"""The play explorer's pages: every play behind a filter, and one play in detail."""

import math

from flask import abort, g, render_template, request, url_for

from . import explorer, findings, wording
from .advice import advise
from .behind import look_behind
from .actions import ACTIONS, DIMENSIONS, dimensions_for
from .explorer import PlayFilters
from .saved import search_for

LIST_SIZE = 25
MAIN_FILTERS = ["kind", "outcome", "side", "area", "tackle"]  # the rest sit under "More filters"
BLOCKS = [f"{start}–{start + 10}" for start in range(0, 70, 10)] + ["70+"]


def add_to(app, read_filters, filter_context, read_page):
    """Adds the pages. The arguments are the helpers every page in web.py shares."""

    def plays():
        rounds = read_filters(team=True, position=False)
        if not explorer.has_plays(g.db):
            return render_template("no_plays.html", filters=rounds)
        filters = read_play_filters(rounds)
        return render_template("plays.html", **explorer_page(filters, read_page()), **{
            **filter_context(rounds), "filters": filters})

    def whole_games():
        rounds = read_filters(team=True, position=False)
        if not explorer.has_plays(g.db):
            return render_template("no_plays.html", filters=rounds)
        vs = request.args.get("vs")
        filters = PlayFilters("run", rounds.season, rounds.first_round, rounds.last_round, team=rounds.team,
                              vs=vs if vs in g.teams and not rounds.team else None, at="start")
        counts = explorer.type_counts(g.db, filters)
        return render_template("games.html", **{
            **filter_context(rounds), "filters": filters, "findings": find(filters, whole_games=True),
            "actions": shown_types(filters, counts), "counts": counts,
            "title": title(filters, None).replace(filters.action.label, "Sets and bench"),
            "team_options": [(team["team_id"], team["name"]) for team in g.teams.values()]})

    app.add_url_rule("/plays", "plays", plays)
    app.add_url_rule("/plays/sets-and-bench", "whole_games", whole_games)
    app.add_url_rule("/plays/<play_id>", "play", play)
    app.jinja_env.globals.update(play_link=play_link, this_page=this_page, has_plays=lambda: explorer.has_plays(g.db))
    app.jinja_env.filters.update(clock=wording.clock, sentence=wording.action_sentence, percent=wording.percent)


def play_link(filters, **changes):
    return url_for("plays", **filters.link(**changes))


def read_play_filters(rounds):
    """Filters from the address. Anything unknown is left out."""
    args = request.args
    action = ACTIONS.get(args.get("type"), ACTIONS["kick"])
    vs = args.get("vs")
    strip = args.get("strip", type=int)
    chosen = []
    for key in dimensions_for(action):
        value = args.get(key)
        if value and value in options_for(action, key):
            chosen.append((key, value))
    filters = PlayFilters(
        type=action.key, season=rounds.season, first_round=rounds.first_round, last_round=rounds.last_round,
        team=rounds.team, vs=vs if vs in g.teams and vs != rounds.team else None,
        at=args.get("at") if args.get("at") in ("start", "end") else action.place,
        strip=strip if strip is not None and 0 <= strip < explorer.STRIPS else None,
        marked=args.get("marked") if args.get("marked") in ("yes", "no") else None, chosen=tuple(chosen))
    found = {
        "match": {row["match_id"] for row in explorer.match_options(g.db, filters)},
        "player": {row["player_id"] for row in explorer.player_options(g.db, filters)},
    }
    picked = {name: args.get(name) for name, known in found.items() if args.get(name) in known}
    if args.get("other") and explorer.player_name(g.db, args["other"]):
        picked["other"] = args["other"]
    return explorer.replace(filters, **picked)


def options_for(action, key):
    return {"kind": action.kinds, "outcome": action.outcomes}.get(key) or DIMENSIONS[key].values or []


def shown_types(filters, counts):
    """Restarts and shots at goal are only shown when the source has them."""
    return {key: value for key, value in ACTIONS.items()
            if counts[key] or key == filters.type or key not in ("restart", "goal")}


def explorer_page(filters, page):
    action, counts = filters.action, explorer.type_counts(g.db, filters)
    total = explorer.summary(g.db, filters)
    # Tackles happen where the runner was stopped, so there is no line to draw.
    show = request.args.get("show")
    if show not in ("plays", "zones"):
        show = "plays" if total["n"] <= explorer.MAX_MARKS else "zones"
    splittable = [key for key in dimensions_for(action) if key not in dict(filters.chosen)]
    by = request.args.get("by")
    by = by if by in splittable else splittable[0] if splittable else None
    match = next((row for row in explorer.match_options(g.db, filters) if row["match_id"] == filters.match), None)
    return {
        "action": action,
        "actions": shown_types(filters, counts), "dimensions": DIMENSIONS, "options": {
            key: [(value, value) for value in options_for(action, key)] for key in dimensions_for(action)},
        "chosen": dict(filters.chosen), "main_filters": [key for key in MAIN_FILTERS if key in dimensions_for(action)],
        "more_filters": [key for key in dimensions_for(action) if key not in MAIN_FILTERS],
        "team_options": [(team["team_id"], team["name"]) for team in g.teams.values()],
        "match_choices": [(row["match_id"], f"R{row['round']} {g.teams[row['home_team_id']]['name']} v"
                           f" {g.teams[row['away_team_id']]['name']}") for row in explorer.match_options(g.db, filters)],
        "player_choices": [(row["player_id"], row["name"]) for row in explorer.player_options(g.db, filters)],
        "title": title(filters, match), "counts": counts,
        "total": total, "tiles": tiles(filters, total), "show": show,
        "marks": explorer.play_list(g.db, filters, explorer.MAX_MARKS) if show == "plays" else [],
        "zones": zone_cells(filters) if show == "zones" else [], "max_marks": explorer.MAX_MARKS,
        "findings": find(filters) if total["n"] else None,
        "by": by, "splittable": splittable, "rows": explorer.breakdown(g.db, filters, by) if by else [],
        "people": explorer.people(g.db, filters, "player_id"),
        "others": explorer.people(g.db, filters, "other_player_id") if action.other_label else [],
        "chart": through_chart(filters), "slowing": explorer.slowing_players(g.db, filters) if filters.type == "ruck" else [],
        "plays": explorer.play_list(g.db, filters, LIST_SIZE, (page - 1) * LIST_SIZE),
        "page": page, "page_size": LIST_SIZE,
        "other_name": explorer.player_name(g.db, filters.other) if filters.other else None,
    }


# What a field on another page can show: (label, type of action, further filters).
MAPS = {"breaks": ("Breaks and tries", "run", {"marked": "yes"}), "kicks": ("Kicks", "kick", {}),
        "errors": ("Errors", "error", {}), "missed": ("Missed tackles", "tackle", {"marked": "yes"})}
FORCED_MAPS = {"forced": ("Forced errors", "error", {"chosen": (("forced", "Forced"),)}),
               "unforced": ("Unforced errors", "error", {"chosen": (("forced", "Unforced"),)})}
PAGE_CHOICES = ("season", "from", "to", "team", "us", "them", "match", "position", "stat", "map", "by", "tackle", "player")
MAP_MARKS = 120  # more than this and marks hide each other, so zones are counted


def has_plays_from(match_id):
    return g.db.execute("SELECT 1 FROM plays WHERE match_id = ? LIMIT 1", [match_id]).fetchone() is not None


def team_sides(team):
    """The two views of a team's plays, for field_map."""
    name = g.teams[team]["name"]
    return [("us", f"By {name}", f"by {name}", {"team": team}), ("them", "Against them", f"against {name}", {"vs": team})]


def field_map(rounds, sides, maps=MAPS):
    """Where something happened, for a page to draw. Each side is one view of it: (its value
    in the address, the words on its switch, the words in the title, its filters)."""
    if not explorer.has_plays(g.db):
        return None
    key = request.args.get("map") if request.args.get("map") in maps else next(iter(maps))
    side, _, words, whose = next((each for each in sides if each[0] == request.args.get("by")), sides[0])
    label, kind, further = maps[key]
    action = ACTIONS[kind]
    filters = PlayFilters(type=kind, season=rounds.season, first_round=rounds.first_round, last_round=rounds.last_round,
                          at=action.place, **whose, **further)
    total = explorer.summary(g.db, filters)
    few = total["n"] <= MAP_MARKS
    return {
        "key": key, "title": f"{label} {words}".strip(), "action": action, "filters": filters,
        "choices": [(each, words) for each, (words, *_) in maps.items()],
        "sides": [each[:2] for each in sides] if len(sides) > 1 else [], "side": side,
        "n": total["n"], "games": total["games"],
        "marks": explorer.play_list(g.db, filters, MAP_MARKS) if few else [], "zones": [] if few else zone_cells(filters),
    }


def this_page(**changes):
    """The address of this page with some of its choices changed."""
    kept = {name: request.args[name] for name in PAGE_CHOICES if name in request.args}
    return url_for(request.endpoint, **{**kept, **changes, **request.view_args})


def title(filters, match):
    words = filters.action.label
    if filters.team:
        words += f" by {g.teams[filters.team]['name']}"
    if match:
        home, away = g.teams[match["home_team_id"]]["name"], g.teams[match["away_team_id"]]["name"]
        words += f", round {match['round']}: {home} v {away}"
    elif filters.vs:
        words += f" against {g.teams[filters.vs]['name']}"
    return words


def tiles(filters, total):
    """The headline numbers for this type of action, as (label, value)."""
    n, action = total["n"], filters.action
    if not n:
        return []

    def number(value, unit="", places=1):
        return "–" if value is None else f"{value:.{places}f}{unit}"
    found = [(action.label, f"{n:,}"), ("Per game", f"{n / total['games']:.1f}")]
    if filters.type == "ruck":
        slow = total["marked"] or 0
        return found + [("Average", number(total["seconds"], " s", 2)), ("4 s or slower", wording.percent(slow / n))]
    found.append((action.marked_short, wording.percent((total["marked"] or 0) / n)))
    if filters.type in ("kick", "restart"):
        found += [("Average distance gained", number(total["forward"], " m", 0)),
                  ("They start from, when caught", number(total["next_start"], " m out", 0)),
                  ("Time in the air", number(total["seconds"], " s"))]
    elif filters.type in ("pass", "run"):
        found += [("Metres gained by the play", number(total["metres"], " m")),
                  ("Play broke the line", wording.percent(total["line_breaks"] or 0))]
    return found


def zone_cells(filters):
    rows = explorer.zones(g.db, filters)
    most = max((row["n"] for row in rows), default=0)
    return [{"strip": row["strip"], "side": row["side"], "lane": DIMENSIONS["side"].values.index(row["side"]),
             "n": row["n"], "marked": row["marked"] or 0, "weight": row["n"] / most} for row in rows]


def find(filters, whole_games=False):
    """Findings for these filters, in words and with links to the plays. With `whole_games`
    they are about whole sets and games."""
    return as_cards(*search_for(g.db, filters, whole_games))


def as_cards(search, lists):
    """Strong trends first, then trends under their headings. Of the early signs, the
    closest few come next and the rest are folded away."""
    filters = search.filters
    names = dict(g.db.execute("SELECT player_id, name FROM players").fetchall())
    strong = [f for _, found in lists for f in found if f.label == "Strong trend"]
    unproven = [f for _, found in lists for f in found if f.label == "Early sign"] if search.subject else []
    closest = sorted(unproven, key=lambda f: -f.closeness)[:findings.CLOSEST_SHOWN]

    def card(finding, lead=False):
        name = g.teams[finding.team]["name"] if finding.team else None
        since = search.round_of(finding) if finding.since else None
        here, rest = search.links(finding)
        return {
            "finding": finding,
            "sentence": wording.finding_sentence(finding, filters.type, name, since, names.get(finding.player)),
            "evidence": wording.evidence(finding, filters.type, search.starts_of(finding)), "clues": search.clues(finding),
            "advice": advise(finding, filters.type), "also": [card(other) for other in finding.also],
            "behind": look_behind(search, finding) if finding.label != "Early sign" and lead else None,
            "here": here and play_link(filters, **here), "rest": rest and play_link(filters, **rest),
        }

    def cards(label):
        chosen = [(heading, [f for f in found if f.label == label and not any(f is other for other in closest)])
                  for heading, found in lists]
        return [(heading, [card(f, lead=True) for f in found]) for heading, found in chosen if found]
    return {"lists": ([("Strong trends", [card(f, lead=True) for f in strong])] if strong else []) + cards("Trend"),
            "early": cards("Early sign") if search.subject else [],
            "closest": [("Closest to being a trend, but not proven", [card(f) for f in closest])] if closest else [],
            "compared": search.compared, "by_chance": search.compared * findings.CHANCE, "subject": search.subject,
            "limits": findings, "averages": search.averages}


def through_chart(filters):
    """This team against the others in each 10 minutes of the match."""
    seconds, counts = filters.type == "ruck", filters.type in ("error", "penalty")

    def values(chosen, sides=1):
        games = (explorer.summary(g.db, chosen)["games"] or 1) * sides
        found = []
        rows = explorer.through_the_match(g.db, chosen)
        for block in range(len(BLOCKS)):
            row = rows.get(block)
            if counts:
                found.append((row["n"] if row else 0) / games)
            else:
                found.append(None if not row or row["n"] < 5 else row["seconds"] if seconds
                             else 100 * (row["marked"] or 0) / row["n"])
        return found, [rows[block]["n"] if block in rows else 0 for block in range(len(BLOCKS))]
    lines = [("These plays", *values(filters))]
    if filters.team and not filters.player:
        lines = [(g.teams[filters.team]["name"], *lines[0][1:])]
        rest = explorer.replace(filters.without("team"), vs=filters.vs)
        everyone, n = values(rest, sides=1 if filters.vs else 2)  # both teams in a game count
        lines.append(("Average team" if counts else "All teams", everyone, n))
    known = [value for _, line, _ in lines for value in line if value is not None]
    if len(known) < 2:
        return None
    low = math.floor(min(known) * 2) / 2 if seconds else 0
    high = max(known) or 1
    step = 0.5 if seconds else 0.2 if high <= 1 else 1 if high <= 5 else 5 if high <= 25 else 20
    high = math.ceil(high / step) * step
    high = high if high > low else low + step
    unit = " s" if seconds else "" if counts else "%"
    return {
        "unit": unit, "low": low, "high": high, "blocks": BLOCKS, "places": 0 if step >= 1 else 1,
        "heading": "Average play-the-ball" if seconds else f"{filters.action.label} per game" if counts
        else f"{filters.action.marked_short}, share of {filters.action.label.lower()}",
        "lines": [{"name": name, "points": [
            None if value is None else {"value": f"{value:.{1 if counts or seconds or value < 10 else 0}f}{unit}", "n": n,
                                        "left": 100 * (index + 0.5) / len(BLOCKS),
                                        "bottom": 100 * (value - low) / (high - low)}
            for index, (value, n) in enumerate(zip(line, sizes))]} for name, line, sizes in lines],
    }


# --- one play ----------------------------------------------------------------

def play(play_id):
    found = explorer.play(g.db, play_id) or abort(404)
    actions = explorer.play_actions(g.db, play_id)
    set_plays = explorer.set_of(g.db, found)
    place = [row["play_id"] for row in set_plays].index(play_id)
    return render_template(
        "play.html", play=found, actions=actions, set_plays=set_plays, place=place,
        evidence=[row for action in actions if (row := compared_with_usual(action))])


def compared_with_usual(action):
    """How the conditions of a notable action differ from the player's usual ones."""
    notable = {
        "error": True, "ruck": action["seconds"] is not None and action["seconds"] >= 4,
        "tackle": action["outcome"] == "Missed",
        "run": action["outcome"] in ("Line break", "Try"),
    }.get(action["type"], False)
    if not notable or not action["player_id"]:
        return None
    usual = explorer.usual(g.db, action)
    rows = []
    for label, here, normal, unit, guess in [
        ("Tackles and runs in the 10 minutes before", action["recent_work"], usual["work"], "",
         "the player had been working harder than usual"),
        ("Minutes since coming on", None if action["spell_seconds"] is None else action["spell_seconds"] / 60,
         None if usual["spell"] is None else usual["spell"] / 60, "", "the player had been on the field for longer than usual"),
        ("Play-the-ball before", action["ruck_before"], usual["ruck"], " s", "it came after slow ball"),
        ("Defenders close", action["defenders"], usual["defenders"], "", "there were more defenders close than usual"),
    ]:
        if here is None:
            continue
        higher = normal is not None and usual["n"] >= findings.MIN_PLAYS and here >= normal * 1.25 and here - normal >= 0.5
        rows.append({"label": label, "here": f"{here:.1f}{unit}", "usual": "–" if normal is None else f"{normal:.1f}{unit}",
                     "higher": higher, "guess": guess})
    # A line break is not explained by a tired runner, so only offer reasons for what went wrong.
    guesses = [row["guess"] for row in rows if row["higher"]] if action["type"] != "run" else []
    return {"action": action, "rows": rows, "n": usual["n"], "guesses": guesses} if rows else None
