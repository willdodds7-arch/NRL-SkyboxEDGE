"""The website: turns a request into filters, runs queries, renders a page."""

import math
import sqlite3
from datetime import date
from functools import wraps
from itertools import groupby
from pathlib import Path

from flask import Flask, abort, g, render_template, request, url_for
from werkzeug.middleware.dispatcher import DispatcherMiddleware

from . import analysis_pages, antistrat_pages, brief, conditions, draw, form, habits, insights, lineups, live_pages, matchup, moments, news, play_pages, playbook_pages, prediction, queries, search_pages, tag_pages
from .importer import ImportFailed
from .queries import Filters
from .stats import MODES, POSITIONS, STATS, TEAM_STATS, format_value
from .tagged import Store

PAGE_SIZE = 50
REAL_MATCHES = "/real/tag"  # where the side for real matches starts
FINALS_WEEKS = 4
MOST_BENCH = 2  # bench players named on a plan
TOP_CHANGES = 6  # in plain words, before the full list
MIN_GAMES = [1, 3, 5, 10, 15, 20]

HEADLINE_BOARDS = [("tries", "total"), ("run_metres", "game"), ("tackles", "game"), ("try_assists", "total")]
PLAYER_TILES = [("points", "total"), ("tries", "total"), ("try_assists", "total"),
                ("run_metres", "game"), ("tackles", "game"), ("tackle_efficiency", "total")]
TEAM_TILES = [("tries", "game"), ("run_metres", "game"), ("line_breaks", "game"),
              ("tackle_efficiency", "total"), ("errors", "game"), ("penalties_conceded", "game")]
PROFILE = ["tries", "try_assists", "line_breaks", "tackle_breaks", "run_metres",
           "tackles", "tackle_efficiency", "errors"]
SCOUTING = ["tries", "line_breaks", "run_metres", "post_contact_metres", "tackle_breaks",
            "offloads", "kick_metres", "errors", "penalties_conceded"]
BY_POSITION = ["tries", "line_breaks", "run_metres", "tackle_breaks"]
RANKINGS = {"players": "Players", "teams": "Teams", "conceded": "Teams, by what they concede"}
CHARTABLE = [key for key, stat in STATS.items() if not stat.is_rate]


def create_site(db_path, real):
    """The whole site: the app on the data in `db_path`, and the same app again under /real, on the
    matches tagged in the folder `real`. Each has its own database, so the two never mix."""
    site, store = create_app(db_path), Store(real)
    site.config["REAL_MATCHES"] = REAL_MATCHES
    tagged = site.extensions["tagged"] = create_app(store.db_path, store)
    site.wsgi_app = DispatcherMiddleware(site.wsgi_app, {"/real": tagged.wsgi_app})
    return site


def create_app(db_path, store=None):
    """The app on one database. With a `store` of tagged matches, it also has the tagging pages."""
    app = Flask(__name__)
    db_path = Path(db_path)
    if store:
        app.extensions["store"] = store
        tag_pages.add_to(app, store)

    @app.before_request
    def open_database():
        if request.endpoint in ("static", *tag_pages.ENDPOINTS):
            return None
        if store:
            try:
                store.refresh()
            except ImportFailed as problem:
                return render_template("no_data.html", problems=problem.errors[:10]), 500
        if not db_path.exists():
            return render_template("no_data.html"), 503
        g.db = sqlite3.connect(f"{db_path.resolve().as_uri()}?mode=ro", uri=True)
        g.db.row_factory = sqlite3.Row
        g.store = store
        g.source = queries.source(g.db)
        g.seasons = queries.seasons(g.db)
        g.has_stats = queries.has_stats(g.db)
        g.has_draw = draw.season_of(g.db) is not None
        g.has_conditions = queries.has_conditions(g.db)
        g.teams = {row["team_id"]: row for row in queries.teams(g.db)}
        return None

    @app.teardown_request
    def close_database(_error):
        db = g.pop("db", None)
        if db is not None:
            db.close()

    @app.context_processor
    def shared():
        return {"positions": POSITIONS, "stats": STATS, "modes": MODES, "tagged": store,
                "real_matches": app.config.get("REAL_MATCHES")}

    app.jinja_env.filters["ink"] = readable_ink
    app.jinja_env.filters["merged"] = lambda first, second: {**first, **second}
    app.jinja_env.globals.update(show=show, page_link=page_link, team_rows=team_rows, round_words=round_words, possessive=brief.possessive, start_words=draw.start_words, nth=brief.nth, plural=brief.plural, clock=draw.clock, lean_words=lean_words, record_words=record_words, team_stats=TEAM_STATS, minute_mark=minute_mark)

    app.add_url_rule("/", "home", home)
    app.add_url_rule("/draw", "draw", draw_page)
    app.add_url_rule("/season", "season", season_page)
    app.add_url_rule("/leaderboards", "leaderboards", leaderboards)
    app.add_url_rule("/players", "players", players)
    app.add_url_rule("/players/<player_id>", "player", player)
    app.add_url_rule("/teams", "teams", teams)
    app.add_url_rule("/teams/<team_id>", "team", team)
    app.add_url_rule("/insights", "insights", insights_page)
    app.add_url_rule("/conditions", "conditions", conditions_page)
    app.add_url_rule("/matchup", "matchup", matchup_page)
    app.add_url_rule("/matches/<match_id>", "match", match)
    play_pages.add_to(app, read_filters, filter_context, read_page)
    analysis_pages.add_to(app, read_filters, filter_context)
    antistrat_pages.add_to(app, read_filters, filter_context, read_choice)
    search_pages.add_to(app, read_filters, filter_context, read_choice, read_page)
    live_pages.add_to(app)
    playbook_pages.add_to(app, db_path.with_name("playbook.db"))
    app.register_error_handler(404, lambda _error: (render_template("not_found.html"), 404))
    return app


# --- helpers -----------------------------------------------------------------

def read_filters(team=True, position=True):
    """Filters from the address. Anything unknown falls back to the default."""
    chosen = request.args.get("season", type=int)
    season = next((row for row in g.seasons if row["season"] == chosen), g.seasons[0])
    low, high = season["first_round"], season["last_round"]
    first = min(max(request.args.get("from", low, type=int), low), high)
    last = min(max(request.args.get("to", high, type=int), low), high)
    wanted_team, wanted_position = request.args.get("team"), request.args.get("position")
    return Filters(
        season=season["season"], first_round=min(first, last), last_round=max(first, last),
        team=wanted_team if team and wanted_team in g.teams else None,
        position=wanted_position if position and wanted_position in POSITIONS else None,
    )


def filter_context(filters):
    season = next(row for row in g.seasons if row["season"] == filters.season)
    return {
        "filters": filters,
        "season_options": [row["season"] for row in g.seasons],
        "round_options": range(season["first_round"], season["last_round"] + 1),
    }


def read_choice(name, options, default):
    value = request.args.get(name)
    return value if value in options else default


def read_page():
    return min(max(request.args.get("page", 1, type=int), 1), 10_000)


def page_link(number):
    return url_for(request.endpoint, **{**request.args.to_dict(), "page": number})


def team_rows(team_ids):
    """The teams in queries.TEAMS_PLAYED_FOR, each once, in the order a player first played for them."""
    played = sorted(team_ids.split(","))
    return [g.teams[team_id] for team_id in dict.fromkeys(each.split(" ")[1] for each in played)]


def round_words(game):
    """What a match's round is called, such as "Round 4" or "Grand final"."""
    if game["stage"] == "regular":
        return f"Round {game['round']}"
    week = queries.finals_rounds(g.db, game["season"]).index(game["round"]) + 1
    return "Grand final" if week == FINALS_WEEKS else f"Finals week {week}"


def needs_stats(page):
    """For pages about players: says so when the source has results only."""
    @wraps(page)
    def checked(*args, **kwargs):
        return page(*args, **kwargs) if g.has_stats else render_template("results_only.html")
    return checked


def minute_mark(clock):
    return f"{clock // 60}'"


def body_words(person):
    """Height, weight and age, as far as they are known."""
    words = [f"{person['height']} cm" if person["height"] else "", f"{person['weight']} kg" if person["weight"] else ""]
    if person["born"]:
        born, today = date.fromisoformat(person["born"]), date.today()
        words.append(f"aged {today.year - born.year - ((today.month, today.day) < (born.month, born.day))}")
    return ", ".join(filter(None, words))


def show(key, value, mode="total"):
    return format_value(STATS.get(key) or TEAM_STATS[key], value, mode)


def readable_ink(colour):
    """Black or white, whichever is easier to read on `colour`."""
    def linear(channel):
        channel /= 255
        return channel / 12.92 if channel <= 0.04045 else ((channel + 0.055) / 1.055) ** 2.4
    red, green, blue = (linear(int(colour[i:i + 2], 16)) for i in (1, 3, 5))
    luminance = 0.2126 * red + 0.7152 * green + 0.0722 * blue
    return "#000000" if luminance > 0.179 else "#ffffff"


def axis_top(value):
    """The smallest tidy number at or above `value` that halves cleanly."""
    if value <= 2:
        return 2
    unit = 10 ** math.floor(math.log10(value))
    for step in (1, 2, 3, 4, 5, 6, 8, 10):
        if step * unit >= value and step * unit % 2 == 0:
            return step * unit
    return 20 * unit


# --- pages -------------------------------------------------------------------

def home():
    """Pick your team, pick who you play, and see the few things that matter."""
    store = g.get("store")
    filters = read_filters(team=False, position=False)
    us = read_choice("us", g.teams, None)
    them = read_choice("them", [team_id for team_id in g.teams if team_id != us], None) if us else None
    if store or not g.has_stats:
        return season_page()  # results alone, or a few tagged matches, are too little to advise from
    if not them:
        return render_template("pick.html", us=g.teams.get(us), next=news.next_game(g.db, us, date.today()) if us else None, **filter_context(filters))
    squads = {team_id: news.available(g.db, team_id) for team_id in (us, them)}
    ahead = "season" not in request.args and None not in squads.values()  # about the next match, not an old season
    if "season" not in request.args:
        filters = brief.latest(g.db, g.seasons, us, them)
    found = brief.Brief(g.db, filters, ahead)
    new = [g.teams[team_id] for team_id in (us, them) if ahead and not brief.settled(g.db, g.seasons, team_id)]
    enough = all(len(found.season.games.get(team_id, [])) >= brief.FEWEST_GAMES or g.teams[team_id] in new for team_id in (us, them))
    joined, left = news.moves(g.db, them) if ahead else ([], [])
    coming = news.next_meeting(g.db, us, them)
    lean = next_line(g.db, us, them, coming) if ahead else None
    is_next = coming is not None and all(each and each[0].fixture["round"] == coming["round"] for each in (news.coming_up(g.db, team_id, limit=1) for team_id in (us, them)))
    plan, watch = found.match_up(us, them) if enough else ([], [])
    ways = habits.Habits(g.db, filters) if enough and g.teams[them] not in new else None
    table = queries.ladder(g.db, filters)
    return render_template(
        "brief.html", us=g.teams[us], them=g.teams[them], plan=plan, watch=watch, enough=enough, fewest=brief.FEWEST_GAMES,
        new=[(team, len(queries.matches(g.db, all_rounds(g.seasons[0]), team["team_id"]))) for team in new], ahead=ahead, sidelined=news.sidelined(g.db, them) if ahead else [], fetched_on=news.fetched_on(g.db),
        joined=[row for row in joined if (row["games"] or 0) >= brief.REGULAR], left=[row for row in left if row["games"] >= brief.REGULAR],
        numbers=found.numbers, standing=standing(table), let_in=found.tries_let_in(them) if enough else [], coming=coming, lean=lean, is_next=is_next,
        line_ups=[found.line_up(us), found.line_up(them)], named=lean is not None and lean.is_named,
        lately=found.changes(them) if enough else [], leak=found.try_point(them, allowed=True) if enough else None, scorer=found.try_point(them, allowed=False) if enough else None,
        seen=ways.of(them) if ways else [], who=who_does_it(ways, them, squads[them] if ahead else None) if ways else [],
        early=bool(ways and ways.late), news_words=news_words(news.sidelined(g.db, them), left, joined) if ahead else "",
        ahead_words=ahead_words(found.numbers, us, them),
        over=len(queries.finals_rounds(g.db, filters.season)) == FINALS_WEEKS,
        met=next((team_result(row, us) for row in queries.meetings(g.db, us, them)), None), **filter_context(filters))


def who_does_it(ways, team_id, squad):
    """[(player id, name, what they do, times in 10 they do it again)] for the main players who could be there, most sure first."""
    found = {}
    for job, players in ways.players(team_id):
        player_id, name, share = players[0]
        if squad is None or player_id in squad:
            found.setdefault((player_id, name), []).append((f"{100 * share:.0f}% {job.words}", job.holds[ways.late]))
    rows = [(*who, f"Takes {' and '.join(filter(None, [', '.join(words for words, _ in jobs[:-1]), jobs[-1][0]]))}", min(holds for _, holds in jobs)) for who, jobs in found.items()]
    bench = [(player_id, name, f"Comes off the bench about the {brief.nth(round(usual))} minute", habits.BENCH_HOLDS[ways.late])
             for player_id, name, _, usual, *_ in ways.bench(team_id) if squad is None or player_id in squad]
    return sorted(rows, key=lambda row: -row[3]) + bench[:MOST_BENCH]


def news_words(hurt, left, joined):
    """Short enough to read while the lists are folded away."""
    regulars = [[row for row in rows if (row["games"] or 0) >= brief.REGULAR] for rows in (left, joined)]
    counts = [f"{len(rows)} {words}" for rows, words in zip((hurt, *regulars), ("injured", "gone", "new")) if rows]
    return ", ".join(counts)


def ahead_words(numbers, us, them):
    both = [number for number in numbers if us in number.spots and them in number.spots]
    if not both:
        return f"Only the {g.teams[them if any(them in number.spots for number in numbers) else us]['name']} have numbers so far"
    ours, theirs = (sum(number.spots[one] > number.spots[other] for number in both) for one, other in ((us, them), (them, us)))
    if ours == theirs:
        return f"You're level, ahead on {ours} of {len(both)} each"
    return f"The {g.teams[us]['name'] if ours > theirs else g.teams[them]['name']} are ahead on {max(ours, theirs)} of {len(both)}"


def standing(table):
    """{team: "4th, 16–8"}, for under a team's name."""
    return {row["team_id"]: f"{brief.nth(n)}, {row['won']}–{row['lost']}" + (f"–{row['drawn']}" if row["drawn"] else "")
            for n, row in enumerate(table, start=1) if row["played"]}


def all_rounds(season):
    return Filters(season["season"], season["first_round"], season["last_round"])


def next_line(db, us, them, fixture):
    """The prediction for a match between two teams, at the ground of the fixture if there is one."""
    return prediction.for_match(db, us, them, draw.at_home(db, fixture, us) if fixture else None)


def draw_page():
    season = draw.season_of(g.db) or abort(404)
    games = draw.games(g.db, season)
    rounds = range(min(game.round for game in games), max(game.round for game in games) + 1)
    team = read_choice("team", g.teams, None)
    number = request.args.get("round", type=int)
    coming = [game for game in games if not game.match]
    if number not in rounds:
        number = coming[0].round if coming else rounds[-1]
    if team:
        own = {game.round: game for game in games if team in (game.home, game.away)}
        return render_template("draw.html", year=season, rounds=rounds, round=number, team=g.teams[team], leans={},
                               by_round=[(each, own.get(each)) for each in rounds])
    listed = [game for game in games if game.round == number]
    leans = {}
    for game in listed:
        first = [next(each for each in coming if team_id in (each.home, each.away)) for team_id in (game.home, game.away)] if not game.match else []
        if first and all(each == game for each in first):
            fixture = news.next_meeting(g.db, game.home, game.away)
            leans[game.round, game.home] = next_line(g.db, game.home, game.away, fixture)
    playing = {team_id for game in listed for team_id in (game.home, game.away)}
    return render_template(
        "draw.html", year=season, rounds=rounds, round=number, team=None, leans={key: lean for key, lean in leans.items() if lean},
        days=[(day, list(group)) for day, group in groupby(listed, key=lambda game: game.start and game.start.date())],
        resting=[each for each in g.teams.values() if each["team_id"] not in playing])


def lean_words(chance, us, them):
    """Such as "Panthers more likely, 64%"."""
    percent = round(100 * max(chance, 1 - chance))
    return "Too close to call" if percent <= 52 else f"{us if chance > 0.5 else them} more likely, {percent}%"


def record_words(lean):
    return (f"This way of picking got {100 * lean.right:.0f} winners in every 100 over {lean.matches} games it hadn't seen."
            f" The ladder alone got {100 * lean.ladder_right:.0f}.")


def season_page():
    filters = read_filters(team=False, position=False)
    games = queries.matches(g.db, filters)
    rounds = [(round_words(each[0]), each) for _, group in groupby(games, key=lambda row: row["round"]) if (each := list(group))][::-1]
    boards = [
        (STATS[key], mode, queries.leaderboard(g.db, filters, STATS[key], mode, limit=5)[0])
        for key, mode in HEADLINE_BOARDS
    ] if g.has_stats else []
    return render_template(
        "season.html", rounds=rounds, map=play_pages.field_map(filters, [("", "", "by all teams", {})]), boards=boards, ladder=queries.ladder(g.db, filters)[:None if not g.has_stats else 8],
        **filter_context(filters))


@needs_stats
def leaderboards():
    filters = read_filters()
    recorded = queries.recorded(g.db)
    stat = STATS[read_choice("stat", recorded, "run_metres")]
    by = read_choice("by", RANKINGS, "players")
    modes = {key: label for key, label in MODES.items() if by == "players" or key != "80"}
    mode = "total" if stat.is_rate else read_choice("mode", modes, "game")
    min_games = request.args.get("min", type=int)
    if min_games not in MIN_GAMES:
        # Without a minimum, one big game tops every average. Ask for a third of the rounds.
        rounds = filters.last_round - filters.first_round + 1
        averaged = stat.is_rate or mode != "total"
        min_games = max((n for n in MIN_GAMES if n <= rounds / 3), default=1) if averaged else 1
    page = read_page()
    rows, total = queries.leaderboard(
        g.db, filters, stat, mode, by, min_games, PAGE_SIZE, (page - 1) * PAGE_SIZE)
    top = rows if page == 1 else queries.leaderboard(g.db, filters, stat, mode, by, min_games, 1)[0]
    return render_template(
        "leaderboards.html", stats=recorded, rows=rows, top=max((row["value"] or 0 for row in top), default=0), total=total, page=page, page_size=PAGE_SIZE,
        stat=stat, mode=mode, mode_options=modes, by=by, rankings=RANKINGS, min_games=min_games,
        min_games_options=MIN_GAMES, **filter_context(filters))


@needs_stats
def players():
    filters = read_filters()
    search = request.args.get("q", "").strip()[:60]
    page = read_page()
    rows, total = queries.player_list(g.db, filters, search, PAGE_SIZE, (page - 1) * PAGE_SIZE)
    return render_template(
        "players.html", rows=rows, total=total, page=page, page_size=PAGE_SIZE,
        search=search, **filter_context(filters))


@needs_stats
def player(player_id):
    person = queries.player(g.db, player_id) or abort(404)
    filters = read_filters(team=False)
    recorded = queries.recorded(g.db)
    chartable = [key for key in CHARTABLE if key in recorded]
    chart_stat = STATS[read_choice("stat", chartable, "run_metres")]
    log = queries.player_log(g.db, filters, player_id)
    position = filters.position or queries.main_position(g.db, filters, player_id)
    needed = insights.MIN_GAMES
    profile, group_size = {}, 0
    if position:
        ratings = queries.position_ratings(g.db, filters, position, PROFILE, needed)
        profile, group_size = ratings.get(player_id, {}), len(ratings)
    points = brief.player_points(profile, position) if position else []
    return render_template(
        "player.html", person=person, points=points, map=play_pages.field_map(
            filters, [("", "", f"by {person['name']}", {"player": player_id})]), log=log, position=position, profile=profile,
        group_size=group_size, needed=needed, chart_stat=chart_stat, chartable=chartable, profile_words=body_words(person),
        tiles=PLAYER_TILES, totals=queries.summary(g.db, filters, PLAYER_TILES, player_id=player_id),
        history=queries.player_seasons(g.db, player_id),
        chart=columns_by_round(filters, log, chart_stat.key), **filter_context(filters))


def columns_by_round(filters, log, key):
    by_round = {row["round"]: row for row in log}
    top = axis_top(max((row[key] or 0 for row in log), default=0))
    return {"top": top, "columns": [
        {"round": number, "row": by_round.get(number),
         "height": 100 * ((by_round[number][key] or 0) if number in by_round else 0) / top}
        for number in range(filters.first_round, filters.last_round + 1)
    ]}


def teams():
    filters = read_filters(team=False, position=False)
    return render_template("teams.html", ladder=queries.ladder(g.db, filters), **filter_context(filters))


def team(team_id):
    club = queries.team(g.db, team_id) or abort(404)
    filters = read_filters(team=False)
    results = [team_result(row, team_id) for row in queries.matches(g.db, filters, team_id)]
    by_round = {row["round"]: row for row in results}
    top = axis_top(max((abs(row["margin"]) for row in results), default=0))
    margins = [
        {"round": number, "row": by_round.get(number),
         "height": 100 * abs(by_round[number]["margin"]) / top if number in by_round else 0}
        for number in range(filters.first_round, filters.last_round + 1)
    ]
    table = queries.ladder(g.db, filters)
    place = next((n for n, row in enumerate(table, start=1) if row["team_id"] == team_id), None)
    squad_filters = Filters(filters.season, filters.first_round, filters.last_round, team_id, filters.position)
    squad, _ = queries.player_list(g.db, squad_filters, limit=200)
    # Early in a new season the short answer stays on the last one that says enough.
    short_filters = filters
    if len(results) < brief.FEWEST_GAMES and filters.season == g.seasons[0]["season"] and brief.settled(g.db, g.seasons, team_id):
        short_filters = brief.latest(g.db, g.seasons, team_id)
    found = brief.Brief(g.db, short_filters)
    return render_template(
        "team.html", club=club, numbers=[number for number in found.numbers if team_id in number.places] if g.has_stats else [], short_season=short_filters.season, short={
            "good": [point for point in (*found.sides(team_id, True, advise=False), found.try_point(team_id, allowed=False)) if point][:brief.SHOWN],
            "poor": [point for point in (*found.sides(team_id, False, advise=False), found.try_point(team_id, allowed=True)) if point][:brief.SHOWN],
            "lately": found.changes(team_id)} if g.has_stats else None, map=play_pages.field_map(filters, play_pages.team_sides(team_id)), results=results, margins=margins, top=top, place=place,
        record=table[place - 1] if place else None, squad=squad, tiles=TEAM_TILES, form=form.Form(g.db, filters.only_rounds()),
        team_figures=queries.team_averages(g.db, filters, team_id), **moments_of(filters, team_id),
        ranks=queries.team_ranks(g.db, filters, team_id, SCOUTING),
        by_position=[
            queries.by_position(g.db, filters, team_id, BY_POSITION, conceded=conceded)
            for conceded in (False, True)],
        position_keys=BY_POSITION,
        totals=queries.summary(g.db, filters.only_rounds(), TEAM_TILES, team_id=team_id),
        coming_up=news.coming_up(g.db, team_id), trials=news.trials(g.db, team_id), injuries=news.injuries(g.db, team_id), moves=news.moves(g.db, team_id),
        coaches=news.coaches(g.db, team_id), latest_season=news.latest_season(g.db), fetched_on=news.fetched_on(g.db),
        **filter_context(filters))


def team_result(row, team_id):
    at_home = row["home_team_id"] == team_id
    scored, conceded = row["home_score"], row["away_score"]
    if not at_home:
        scored, conceded = conceded, scored
    margin = scored - conceded
    return {
        "match_id": row["match_id"], "round": row["round"], "date": row["date"], "at_home": at_home,
        "opponent": g.teams[row["away_team_id"] if at_home else row["home_team_id"]],
        "scored": scored, "conceded": conceded, "margin": margin,
        "result": "Won" if margin > 0 else "Lost" if margin < 0 else "Drew",
    }


def insights_page():
    filters = read_filters(position=False)
    season = insights.Season(g.db, filters)
    chosen = [filters.team] if filters.team else list(season.games)
    changes = sorted((change for team_id in chosen for change in season.changes(team_id)), key=lambda change: change.order)
    enough = [team_id for team_id in chosen if len(season.games.get(team_id, [])) >= 2 * insights.CHANGE_GAMES]
    compared = len(season.topics()) * len(enough)
    top = [(change.team_id, change.is_trend, brief.Brief.change_point(change)) for change in changes
           if (change.topic.key, change.topic.against) in brief.SIDES][:TOP_CHANGES]
    return render_template(
        "insights.html", top_changes=top, changes=changes, compared=compared, by_chance=compared * insights.CHANCE,
        winning=season.winning_pattern(filters.team) if filters.team else [], rules=insights,
        **filter_context(filters))


def moments_of(filters, team_id):
    """What a team page shows from the minute of each event, when the source has it."""
    if not moments.has_events(g.db):
        return {"moments": None}
    found = moments.Moments(g.db, filters)
    periods = found.by_period(team_id)
    return {"moments": {
        "periods": periods, "top": max([0.1, *(value for row in periods for value in row[1:])]),
        "causes": [("How they score", "good", found.causes(team_id, False)), ("How they concede", "poor", found.causes(team_id, True))],
        "penalties": moments.discipline(g.db, filters, team_id), "look_back": moments.LOOK_BACK}}


def conditions_page():
    filters = read_filters(position=False)
    rows = conditions.games(g.db, filters, filters.team)
    return render_template(
        "conditions.html", bands=conditions.bands(rows), referees=conditions.by_name(rows, "referee"),
        grounds=conditions.by_name(rows, "venue") if g.has_conditions else [], fewest=conditions.FEWEST,
        crowds=[] if filters.team else conditions.crowds(rows),
        after_origin=[] if filters.team else news.after_origin(g.db), **filter_context(filters))


def matchup_page():
    filters = read_filters(team=False, position=False)
    order = sorted(g.teams, key=lambda team_id: not queries.has_played(g.db, team_id))  # a team with nothing to compare goes last
    us = read_choice("us", order, order[0])
    others = [team_id for team_id in order if team_id != us]
    them = read_choice("them", others, others[0])
    needed = insights.MIN_GAMES
    current = brief.latest(g.db, g.seasons, us, them)  # last season, until there are enough games in a new one
    if not {"season", "from", "to"} & set(request.args):  # rounds that were asked for are kept
        filters = current
    line_ups = {team_id: lineups.expected(g.db, team_id) for team_id in (us, them)} if filters.season >= current.season else {}
    ours, theirs, attack, threats = matchup.compare(g.db, filters, us, them, needed, line_ups)

    def line_breaks(team_id, conceded):
        return queries.by_position(g.db, filters, team_id, ["line_breaks"], conceded=conceded)
    our_name, their_name = g.teams[us]["name"], g.teams[them]["name"]
    field = play_pages.field_map(filters, [
        ("we-make", "We make", f"by {our_name}", {"team": us}),
        ("they-allow", "They allow", f"against {their_name}", {"vs": them}),
        ("they-make", "They make", f"by {their_name}", {"team": them}),
        ("we-allow", "We allow", f"against {our_name}", {"vs": us})])
    return render_template(
        "matchup.html", from_line_ups=any(line_ups.values()), us=g.teams[us], them=g.teams[them], map=field, ours=ours, theirs=theirs, meetings=queries.meetings(g.db, us, them), form=form.Form(g.db, filters),
        attack=attack, threats=threats, starters=matchup.STARTERS, flag_at=matchup.FLAG_AT,
        missing=news.missing(g.db) if filters.season >= current.season else {}, next_meeting=news.next_meeting(g.db, us, them),
        fetched_on=news.fetched_on(g.db), needed=needed, we_make=line_breaks(us, False), we_concede=line_breaks(us, True),
        they_make=line_breaks(them, False), they_concede=line_breaks(them, True),
        **filter_context(filters))


def match(match_id):
    game = queries.match(g.db, match_id) or abort(404)
    lines = queries.match_players(g.db, match_id)
    sides = [
        (g.teams[game[f"{side}_team_id"]], game[f"{side}_score"],
         [line for line in lines if line["team_id"] == game[f"{side}_team_id"]])
        for side in ("home", "away")
    ]
    keys = [("tries", "total"), ("run_metres", "total"), ("line_breaks", "total"),
            ("tackle_breaks", "total"), ("tackles", "total"), ("tackle_efficiency", "total"),
            ("post_contact_metres", "total"), ("offloads", "total"), ("kick_metres", "total"),
            ("errors", "total"), ("penalties_conceded", "total")]
    this_round = Filters(game["season"], game["round"], game["round"])
    comparison = [
        queries.summary(g.db, this_round, keys, match_id=match_id, team_id=club["team_id"])
        for club, _, _ in sides
    ]
    whole = next(row for row in g.seasons if row["season"] == game["season"])
    season = insights.Season(g.db, Filters(whole["season"], whole["first_round"], whole["last_round"]))
    unusual = [(club, season.breakdown(match_id, club["team_id"])) for club, _, _ in sides]
    field = play_pages.field_map(this_round, [
        (side, club["name"], f"by {club['name']}", {"team": club["team_id"], "match": match_id})
        for side, (club, _, _) in zip(("home", "away"), sides)])
    winner, loser = sorted(sides, key=lambda side: -side[1])
    points = brief.match_points(season, match_id, winner[0]["team_id"], loser[0]["team_id"]) if winner[1] > loser[1] else []
    return render_template("match.html", game=game, points=points, map=field if field and play_pages.has_plays_from(match_id) else None, unusual=unusual, sides=sides, comparison=comparison,
                           figures=queries.match_teams(g.db, match_id), events=moments.in_match(g.db, match_id), marked=moments.MARKED,
                           comparison_keys=[key for key, _ in keys])
