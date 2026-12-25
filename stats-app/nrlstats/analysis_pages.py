"""The Analysis section: points value, last tackle, kick ratings, pressure and match flow."""

import math

from flask import g, render_template, request, url_for

from . import decisions, flow, kicking, pressure, queries, value, wording
from .explorer import has_plays
from .play_pages import FORCED_MAPS, field_map, team_sides

TABS = [("analysis_value", "Points value"), ("analysis_decisions", "Last tackle"), ("analysis_kicking", "Kick ratings"),
        ("analysis_pressure", "Pressure"), ("analysis_flow", "Match flow")]
SHOWN = 12
BIG = 0.5  # points: a play that changed this much is picked out on the field
SHORT = {decisions.RUN: ["Run", "or pass"], decisions.ATTACK: ["Attacking", "kick"], decisions.TERRITORY: ["Kick for", "territory"]}


def add_to(app, read_filters, filter_context):
    """Adds the pages. The arguments are the helpers every page in web.py shares."""

    def page(build):
        def view():
            filters = read_filters(position=False)
            if not has_plays(g.db):
                return render_template("no_plays.html", filters=filters)
            if not value.has_values(g.db):  # plays without positions
                return render_template("no_values.html", **filter_context(filters))
            template, found = build(filters)
            return render_template(template, **found, **filter_context(filters))
        return view

    for address, endpoint, build in [
            ("/analysis", "analysis_value", value_page), ("/analysis/last-tackle", "analysis_decisions", decisions_page),
            ("/analysis/kicking", "analysis_kicking", kicking_page), ("/analysis/pressure", "analysis_pressure", pressure_page),
            ("/analysis/flow", "analysis_flow", flow_page)]:
        app.add_url_rule(address, endpoint, page(build))
    app.jinja_env.globals.update(analysis_tabs=TABS, analysis_link=analysis_link, match_flow=match_flow)
    app.jinja_env.filters.update(points=points)


def points(number, places=1):
    """A gain or loss with its sign, such as +0.4 or −1.2."""
    if number is None:
        return "–"
    words = f"{abs(number):.{places}f}"
    return words if not float(words) else ("+" if number > 0 else "−") + words


def analysis_link(endpoint, filters, **changes):
    """Another analysis page, or this one changed, with the same season, rounds and team."""
    return url_for(endpoint, **{"season": filters.season, "from": filters.first_round, "to": filters.last_round,
                                "team": filters.team, **changes})


def value_page(filters):
    table = value.table(g.db)
    strips = range(0, value.STRIPS, 2)
    most = max(abs(row["value"]) for row in table.values())
    grid = []
    for tackle in range(1, value.LAST_TACKLE + 1):
        cells = []
        for strip in strips:
            pair = [table[tackle, strip], table[tackle, strip + 1]]
            plays = sum(row["plays"] for row in pair)
            worth = (sum(row["value"] * row["plays"] for row in pair) / plays if plays
                     else sum(row["value"] for row in pair) / 2)
            cells.append({"worth": worth, "plays": plays, "weight": abs(worth) / most, "from": strip * value.STRIP})
        grid.append((tackle, cells))
    tackle = request.args.get("tackle", type=int)
    tackle = tackle if tackle in range(1, value.LAST_TACKLE + 1) else 1
    bands = [{"from": cell["from"], "width": 2 * value.STRIP, "look": "up" if cell["worth"] > 0 else "down",
              "weight": cell["weight"], "words": [points(cell["worth"])], "value": f"{points(cell['worth'], 2)} points",
              "label": f"Tackle {tackle}, {cell['from']} to {cell['from'] + 10} m from their own line"}
             for cell in grid[tackle - 1][1]]
    return "analysis_value.html", {
        "tackle": tackle, "bands": bands,
        "grid": grid, "teams": value.by_team(g.db, filters), "players": value.by_player(g.db, filters, SHOWN),
        "best": value.plays(g.db, filters), "worst": value.plays(g.db, filters, "ASC"), "try_points": value.TRY_POINTS}


def decisions_page(filters):
    guide = decisions.Guide(g.db, filters.season)
    first, last = filters.first_round, filters.last_round
    known = [cell.worth for zone in guide.zones for choice, cell in zone["cells"].items() if choice in zone["known"]]
    low, high = min([0, *known]), max([0, *known])
    span = (high - low) or 1
    return "analysis_decisions.html", {
        "bands": [decision_band(number, zone) for number, zone in enumerate(guide.zones)],
        "zones": guide.zones, "choices": decisions.CHOICES, "zero": 100 * -low / span,
        "place": lambda worth: 100 * (worth - low) / span, "teams": guide.teams(first, last),
        "costly": guide.costly(filters.team, first, last, SHOWN), "total": len(guide.plays)}


def decision_band(number, zone):
    """One part of the field, with the choice that is clearly best there or the one to avoid."""
    start, end, _ = decisions.ZONES[number]
    look, words, verdict = "", ["Too", "few"], "Not enough to compare"
    if zone["proven"]:
        look = f"choice-{decisions.CHOICES.index(zone['best']) + 1}"
        words, verdict = SHORT[zone["best"]], f"{zone['best']} is clearly best"
    elif zone["worse"]:
        avoid = next(iter(zone["worse"]))
        words, verdict = ["Avoid:", *SHORT[avoid]], f"{avoid} is clearly worse"
    elif len(zone["known"]) > 1:
        words, verdict = ["Too close", "to call"], "Too close to call"
    usual = []
    if zone["n"]:
        most = max(decisions.CHOICES, key=lambda choice: zone["cells"][choice].n)
        usual = ["Usually:", *SHORT[most], wording.percent(zone["cells"][most].n / zone["n"])]
    return {"from": start, "width": min(end, 100) - start, "look": look, "weight": 1 if look else 0, "words": words,
            "usual": usual, "value": verdict, "label": f"{zone['label']} m, {zone['n']:,} last tackles"}


def kicking_page(filters):
    ratings = kicking.Ratings(g.db, filters.season)
    lines, left_out = ratings.kickers(filters)
    player = request.args.get("player")
    kicks = ratings.chosen(filters, player) if player else []
    if not kicks:
        player, kicks = None, ratings.chosen(filters)
    ordered = sorted(kicks, key=lambda kick: -kick["above"])
    furthest = max((abs(line["rating"]) for line in lines), default=1) or 1
    return "analysis_kicking.html", {
        "lines": lines, "left_out": left_out, "needed": kicking.MIN_PLAYS, "furthest": furthest,
        "picked": kicks[0]["player"] if player else None, "player": player,
        "kinds": ratings.kinds(filters, player) if player else [],
        "best": ordered[:6], "worst": ordered[::-1][:6]}


def pressure_page(filters):
    everyone = queries.Filters(filters.season, filters.first_round, filters.last_round)
    lines = [("All teams", pressure.through_the_match(g.db, everyone))]
    if filters.team:
        lines.insert(0, (g.teams[filters.team]["name"], pressure.through_the_match(g.db, filters)))
    sides = team_sides(filters.team) if filters.team else [("", "", "by all teams", {})]
    return "analysis_pressure.html", {
        "map": field_map(filters, sides, FORCED_MAPS),
        "levels": pressure.levels(g.db, filters), "teams": pressure.teams(g.db, filters), "chart": pressure_chart(lines),
        "defenders": pressure.defenders(g.db, filters, SHOWN), "unforced": pressure.unforced(g.db, filters, SHOWN)}


def pressure_chart(lines):
    known = [rating for _, blocks in lines for rating, _ in blocks.values()]
    if not known:
        return None
    low, high = math.floor(min(known) / 20) * 20, math.ceil(max(known) / 20) * 20
    high = high if high > low else low + 20
    return {"low": low, "high": high, "blocks": [f"{n * 10}–{n * 10 + 10}" for n in range(pressure.BLOCKS - 1)] + ["70+"],
            "lines": [{"name": name, "points": [
                {"value": f"{blocks[n][0]:.0f}", "n": blocks[n][1], "left": 100 * (n + 0.5) / pressure.BLOCKS,
                 "bottom": 100 * (blocks[n][0] - low) / (high - low)} if n in blocks else None
                for n in range(pressure.BLOCKS)]} for name, blocks in lines]}


def flow_page(filters):
    played = {row["match_id"] for row in g.db.execute("SELECT DISTINCT match_id FROM plays")}
    matches = [row for row in queries.matches(g.db, filters, filters.team) if row["match_id"] in played]
    if not matches:
        return "analysis_flow.html", {"game": None, "choices": [], "flow": None}
    wanted = request.args.get("match")
    game = next((row for row in matches if row["match_id"] == wanted), None) \
        or max(matches, key=lambda row: (row["round"], row["match_id"]))
    return "analysis_flow.html", {
        "game": game, "flow": match_flow(game), "big": BIG, "choices": [
            (row["match_id"], f"R{row['round']} {g.teams[row['home_team_id']]['name']} v"
                              f" {g.teams[row['away_team_id']]['name']}") for row in matches]}


def match_flow(game):
    """The chart of one match, or None when it has no plays. The match page uses it too."""
    home, away = game["home_team_id"], game["away_team_id"]
    plays = flow.plays(g.db, game["match_id"])
    if not plays:
        return None
    line = flow.line(plays, home)
    top = max(2, math.ceil(max(abs(worth) for _, worth in line)))
    minutes = len(line)
    blocks = math.ceil(minutes / flow.BLOCK)
    swings = flow.swings(plays, home)
    # The page opens on the biggest swing, so there is always something to read.
    chosen = request.args.get("block", type=int) if request.endpoint == "analysis_flow" else None
    if chosen is None or not 0 <= chosen < blocks:
        chosen = swings[0][0]
    seconds = (chosen * flow.BLOCK * 60, (chosen + 1) * flow.BLOCK * 60)
    whole = queries.Filters(game["season"], game["round"], game["round"])
    in_block = value.plays(g.db, whole, limit=60, match_id=game["match_id"], seconds=seconds)
    named = {team: g.teams[team]["name"] for team in (home, away)}

    def label(worth):
        return "Level" if abs(worth) < 0.05 else f"{named[home if worth > 0 else away]} by {abs(worth):.1f} points"
    return {
        "home": g.teams[home], "away": g.teams[away], "top": top, "minutes": minutes, "size": flow.BLOCK,
        "points": [(minute, 100 * minute / minutes, 50 - 50 * worth / top) for minute, worth in [(0, 0.0), *line]],
        "columns": [{"minute": minute, "block": (minute - 1) // flow.BLOCK, "words": label(worth)} for minute, worth in line],
        "lanes": [(name, [{"left": 100 * clock / (60 * minutes), "home": team == home, "play_id": play_id, "words": words or "Unknown player",
                           "at": f"{g.teams[team]['name']}, {clock // 60}:{clock % 60:02d}"} for team, clock, play_id, words in found])
                  for name, found in flow.events(g.db, game["match_id"]) if found],
        "swings": [{"block": block, "minutes": f"{block * flow.BLOCK}–{(block + 1) * flow.BLOCK}", "team": g.teams[home if worth > 0 else away],
                    "worth": abs(worth)} for block, worth in swings],
        "block": chosen, "blocks": blocks, "plays": in_block, "from": chosen * flow.BLOCK, "to": (chosen + 1) * flow.BLOCK,
    }
