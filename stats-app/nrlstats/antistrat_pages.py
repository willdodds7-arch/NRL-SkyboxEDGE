"""The Anti-strat section: an opponent's tells, our own giveaways, and a quiz to train from them."""

from functools import lru_cache
from random import Random

from flask import abort, g, render_template, request, url_for

from . import brief, habits, news, practice_pages, tells
from .looks import CALLS, CUES, MEN, UNITS, WHOLE, plain, unpack, who_moves
from .tells import QUESTIONS, SITUATIONS

ZONES = ["Own 0–30", "30–60", "60–80", "Last 20"]
EXAMPLES = 12
QUIZ_LENGTH = 10
ON_SHEET, OURS_ON_SHEET = 4, 3  # tells on the game sheet, because a team can only watch for a few things
MOST_ALSO = 3  # other cues listed on a card

# What to try when the cue appears. A first version for coaches to correct.
RESPONSES = {
    "close": "Bring the middle defenders up together and put two in the tackle. Edges can hold their width.",
    "dummy": "Markers stay square and the first defender beside the ruck holds. Do not chase early.",
    "left": "Slide a defender across to your right edge as the ball leaves dummy half, and bring that edge up together.",
    "right": "Slide a defender across to your left edge as the ball leaves dummy half, and bring that edge up together.",
    "attack": "Send a middle defender at the kicker, and drop your fullback and wingers early.",
    "territory": "Drop your back three early, and put pressure on the kicker to shorten the kick.",
    "Bomb": "Have your best catcher call early, with a blocker either side of them.",
    "Grubber": "Turn a defender early and keep your fullback close behind the line.",
    "Crossfield": "Wingers stay home and mark up on the outside. Do not get drawn in.",
    "Chip": "Your fullback holds a short position behind the line.",
    "Clearing": "Drop your back three early and set up the return.",
    "40/20 attempt": "Your winger covers the touchline as soon as the kicker sets.",
    "kick left": "Shade your fullback to your right, and warn that winger.",
    "kick middle": "Keep your fullback central, with both wingers ready to help.",
    "kick": "Get your back three ready early, and send a middle defender at the kicker.",
    "kick right": "Shade your fullback to your left, and warn that winger.",
}
# Who is best placed to see a cue and call it. Also a first version.
MARKERS = "Your markers, who are closest to it."
MIDDLES = "Your middle defenders, who face them."
EDGES = "Your edge defenders on that side, with the fullback talking to them."
HALVES = "Your halves in the line, with the fullback checking from behind."
FULLBACK = "Your fullback, who can see the whole line."
YOURS = "Your captain. This one starts with how your own line is set, so you can avoid it or set it on purpose."
EVERYONE = "Everyone. You know this before the ball is played, so say it as you get back in line."
CALLERS = {"full": FULLBACK, "five": HALVES, "half": HALVES, "hooker": MARKERS, "prop8": MIDDLES, "prop10": MIDDLES, "lock": MIDDLES,
           **{key: EDGES for unit in ("left unit", "right unit") for key in UNITS[unit][1]}}
OUR_LINE = {"short", "short left", "short right", "gap", "gap left", "gap right", "few markers", "line back", "line up",
            "left back deep", "left back up", "right back deep", "right back up"}
OWN_FIX = "Vary what you do from this look, or keep the look and use it as a decoy for something else."


@lru_cache(maxsize=16)
def _searched(path, imported, season, first, last):
    """Every team's plays, and a place to keep each team's tells. Finding them takes a second or two."""
    return tells.load(g.db, season, first, last), {}


def search(filters, team):
    """(plays, the team's tells, comparisons made)"""
    plays, known = _searched(g.db.execute("PRAGMA database_list").fetchone()[2], g.source["imported_at"],
                             filters.season, filters.first_round, filters.last_round)
    if team not in known:
        known[team] = tells.stored(g.db, filters.season, filters.first_round, filters.last_round, team)
    if known[team] is None:
        looking = tells.Search(plays)
        known[team] = looking.tells(team), looking.tried, looking.last_early
    return plays, *known[team]


def add_to(app, read_filters, filter_context, read_choice):
    """Adds the pages. The arguments are the helpers every page in web.py shares."""

    def sides():
        us = read_choice("us", g.teams, next(iter(g.teams)))
        others = [team_id for team_id in g.teams if team_id != us]
        return us, read_choice("them", others, others[0])

    def page(build):
        def view():
            filters = read_filters(team=False, position=False)
            if not has_looks():
                if build is antistrat_page and g.has_stats and not g.get("store"):
                    return habits_page(read_choice, filter_context, filters)
                return render_template("no_plays.html", filters=filters)
            us, them = sides()
            return build(filters, us, them, filter_context(filters))
        return view

    app.add_url_rule("/antistrat", "antistrat", page(antistrat_page))
    app.add_url_rule("/antistrat/tell", "tell", page(tell_page))
    app.add_url_rule("/antistrat/sheet", "sheet", page(sheet_page))
    app.add_url_rule("/antistrat/quiz", "quiz", page(quiz_page))
    app.add_url_rule("/antistrat/practice", "practice", page(practice_pages.ten_page))
    app.add_url_rule("/plays/<play_id>/practice", "practice_play", practice_pages.one_page)
    app.jinja_env.globals.update(antistrat_link=antistrat_link, choice_words=choice_words, has_looks=has_looks, has_places=has_places)


def habits_page(read_choice, filter_context, filters):
    """How a team plays, from match statistics alone. `them` is an opponent to read, `us` is your own team seen from outside."""
    them, us = (read_choice(name, g.teams, None) for name in ("them", "us"))
    team = them or us
    ahead = "season" not in request.args  # about the next match, so on the latest full season and today's squads
    if ahead and team:
        filters = brief.latest(g.db, g.seasons, team)
    if not team:
        return render_template("habits_pick.html", **filter_context(filters))
    found = habits.Habits(g.db, filters)
    squad = news.available(g.db, team) if ahead else None
    return render_template(
        "habits.html", team=g.teams[team], own=not them, seen=found.of(team), jobs=found.players(team),
        bench=[row for row in found.bench(team) if squad is None or row[0] in squad], here=squad,
        games=len(found.games.get(team, {})), fewest=brief.FEWEST_GAMES, rules=habits, late=found.late, **filter_context(filters))


def has_looks():
    return g.db.execute("SELECT 1 FROM looks LIMIT 1").fetchone() is not None


def has_places(play_id):
    """Whether it is known where the players stood, which practice mode needs."""
    return g.db.execute("SELECT 1 FROM formations WHERE play_id = ? AND attack IS NOT NULL", [play_id]).fetchone() is not None


def antistrat_link(endpoint, filters, us, them, **more):
    return url_for(endpoint, **{"season": filters.season, "from": filters.first_round, "to": filters.last_round,
                                "us": us, "them": them, **more})


def choice_words(choice):
    """A choice as a noun: 'shift left', 'bomb'."""
    return next(names[choice] for names in QUESTIONS.values() if choice in names)


DOES = {"close": "run close to the ruck", "dummy": "run from dummy half", "left": "shift left", "right": "shift right",
            "attack": "put up an attacking kick", "territory": "kick for territory", "kick": "kick"}


def cue_words(tell):
    """The cue and where it counts, as the start of a sentence."""
    cue = CUES[tell.cue]
    return f"{cue[0].upper()}{cue[1:]} {SITUATIONS[tell.situation][0]}"


def caller(cue):
    """Who on the defending side is best placed to call a cue."""
    if cue.startswith("their") or plain(cue) in OUR_LINE:
        return YOURS
    if cue == "other dummy":
        return MARKERS
    if cue.startswith("near "):
        return MIDDLES
    if cue in WHOLE and not who_moves(cue):
        return FULLBACK
    seen_by = {CALLERS[key] for key in who_moves(cue)}
    return EVERYONE if not seen_by else seen_by.pop() if len(seen_by) == 1 else FULLBACK


def how_often(times):
    """A number of times a game, in words."""
    if times >= 1.5:
        return f"about {times:.0f} times a game"
    return "about once a game" if times >= 0.75 else f"about once every {max(1 / times, 2):.0f} games"


def sentence(tell, name):
    then = (f"{name} {DOES[tell.choice]} more often than usual" if tell.question == "call"
            else f"a kick from {name} is a {choice_words(tell.choice)} more often than usual")
    return f"{cue_words(tell)}, {then}"


def card(filters, plays, tell, us, them, ours):
    """One tell, in words, with what a coach needs to act on it."""
    team = g.teams[tell.team]
    others = tells.instead(plays, tell)
    live = tell.label in tells.LIVE
    likely, share = tells.most_likely(plays, tell)
    times = tell.seen[1] / len({play.match_id for play in plays if play.team == tell.team})
    return {
        "tell": tell, "sentence": sentence(tell, team["name"]), "choice": choice_words(tell.choice),
        "also": [CUES[cue] for cue in tell.also[:MOST_ALSO]],
        "response": (OWN_FIX if ours else RESPONSES[tell.choice]) if live else None,
        "cue": cue_words(tell), "caller": caller(tell.cue), "often": how_often(times) if live else None,
        "extra": times * (tell.rate - tell.usual_rate),  # times a game the choice follows, beyond their usual rate
        "does": DOES[tell.choice] if tell.question == "call" else f"kick, and it is a {choice_words(tell.choice)}",
        "wrong": others[0] if others else None,
        "likely": None if tells.is_choice(likely, tell.choice) else (choice_words(likely), share),
        "person": person(tell, plays) if live else None,
        "link": antistrat_link("tell", filters, us, them, team=tell.team, situation=tell.situation, cue=tell.cue,
                               choice=tell.choice),
    }


def person(tell, plays):
    """Who the cue is about, when it is about one player, and whether they played the last game."""
    first, *others = tell.cue.split()
    keys = others if first in ("carried", "sub") else who_moves(tell.cue)
    if first == "sub" or len(keys) != 1:
        return None
    key = keys[0]
    who = {row["match_id"]: row for row in g.db.execute(
        "SELECT match_id, player_id, name FROM player_match_stats JOIN players USING (player_id)"
        " WHERE team_id = ? AND jersey = ?", [tell.team, MEN[key][0]])}
    counts = {}
    for play in tells.seen(plays, tell):
        if play.match_id in who:
            row = who[play.match_id]
            counts.setdefault(row["player_id"], [row["name"], 0])[1] += 1
    if not counts:
        return None
    player_id, (name, times) = max(counts.items(), key=lambda item: item[1][1])
    last = [play.match_id for play in plays if play.team == tell.team][-1]
    return {"player_id": player_id, "name": name, "times": times, "all": sum(line[1] for line in counts.values()),
            "missing": last not in who or who[last]["player_id"] != player_id, "role": MEN[key][1]}


def live_cards(cards):
    """The tells to act on: proven ones first, then by how many plays a game they change."""
    live = [item for item in cards if item["tell"].label in tells.LIVE]
    return sorted(live, key=lambda item: (tells.LIVE.index(item["tell"].label), -item["extra"]))


def sheet_page(filters, us, them, shared):
    """One page to print: what to watch for, what to do, and what we give away."""
    sides = []
    for team in (them, us):
        plays, known, *_ = search(filters, team)
        sides.append(live_cards([card(filters, plays, tell, us, them, team == us) for tell in known]))
    theirs, ours = sides
    return render_template("sheet.html", us=g.teams[us], them=g.teams[them], theirs=theirs[:ON_SHEET], ours=ours[:OURS_ON_SHEET],
                           left_out=len(theirs[ON_SHEET:]), usual=tells.usual_plays(plays_of(filters), them), zones=ZONES,
                           calls=CALLS, rules=tells, **shared)


def both_sides(filters, us, them):
    """Every tell of both teams as cards, by how much they can be trusted."""
    found = {}
    for key, team, ours in (("theirs", them, False), ("ours", us, True)):
        plays, known, tried, last_early = search(filters, team)
        cards = [card(filters, plays, tell, us, them, ours) for tell in known]
        found[key] = {"tried": tried, "last_early": last_early, "looks": sum(play.team == team for play in plays),
                      "cards": live_cards(cards),
                      "stopped": [item for item in cards if item["tell"].label == "Stopped tell"],
                      "possible": [item for item in cards if item["tell"].label == "Possible tell"]}
    return found


def antistrat_page(filters, us, them, shared):
    found = both_sides(filters, us, them)
    first = next(iter(found["theirs"]["cards"] + found["theirs"]["stopped"]), None)  # the one shown on the field
    example = None
    if first:
        seen = tells.seen(plays_of(filters), first["tell"])
        example = scene(next((play for play in seen if tells.came_off(play, first["tell"])), seen[0]), first["tell"].cue)
    return render_template(
        "antistrat.html", us=g.teams[us], them=g.teams[them], found=found, first=first, example=example,
        last_early=found["ours"]["last_early"],
        usual=tells.usual_plays(plays_of(filters), them), zones=ZONES, calls=CALLS, rules=tells, false_tells=tells.FALSE_TELLS,
        placed=g.db.execute("SELECT 1 FROM formations LIMIT 1").fetchone() is not None, **shared)


def plays_of(filters):
    return search(filters, next(iter(g.teams)))[0]


def tell_page(filters, us, them, shared):
    team = request.args.get("team")
    if team not in (us, them):
        abort(404)
    plays, known, _, last_early = search(filters, team)
    wanted = tuple(request.args.get(name) for name in ("situation", "cue", "choice"))
    tell = next((tell for tell in known if tell.key == wanted), None) or abort(404)
    seen = tells.seen(plays, tell)
    right = [play for play in seen if tells.came_off(play, tell)]
    picked = request.args.get("play")
    example = next((play for play in seen if play.play_id == picked), (right or seen)[0])
    here = seen.index(example)
    games = [{"match_id": match_id, "round": number, "right": hits, "times": times, "later": number > last_early,
              "opponent": opponent(match_id, team)} for match_id, number, hits, times in tells.by_game(plays, tell)]
    return render_template(
        "tell.html", us=g.teams[us], them=g.teams[them], team=g.teams[team],
        card=card(filters, plays, tell, us, them, team == us), tell=tell, example=scene(example, tell.cue), games=games,
        found=both_sides(filters, us, them), number=here + 1, tell_plays=len(seen), came_off=tells.came_off(example, tell),
        before=seen[here - 1].play_id if here else None, after=seen[here + 1].play_id if here + 1 < len(seen) else None,
        most=max(line["times"] for line in games), instead=tells.instead(plays, tell),
        right=[described(play) for play in right[:EXAMPLES]],
        wrong=[described(play) for play in seen if not tells.came_off(play, tell)][:EXAMPLES], ours=team == us, **shared)


def opponent(match_id, team):
    row = g.db.execute("SELECT home_team_id, away_team_id FROM matches WHERE match_id = ?", [match_id]).fetchone()
    return g.teams[row["away_team_id"] if row["home_team_id"] == team else row["home_team_id"]]


def described(play):
    row = g.db.execute("SELECT clock, tackle FROM plays WHERE play_id = ?", [play.play_id]).fetchone()
    return {"play_id": play.play_id, "round": play.round, "opponent": opponent(play.match_id, play.team),
            "clock": row["clock"], "tackle": row["tackle"], "call": CALLS[play.call],
            "kick": f"{QUESTIONS['kind'][play.kind]}" if play.kind else None}


def scene(play, cue=None):
    """The field at the moment the cue could be seen, with the player the cue is about marked."""
    row = g.db.execute("SELECT attack, defence FROM formations WHERE play_id = ?", [play.play_id]).fetchone()
    spots = {name: [{"jersey": jersey, "x": x, "y": y} for jersey, (x, y) in unpack(row[name] if row else None).items()]
             for name in ("attack", "defence")}
    after = g.db.execute(
        "SELECT end_x, end_y FROM play_actions WHERE play_id = ? AND team_id = ? AND type IN ('pass', 'kick', 'run')"
        " AND end_y IS NOT NULL ORDER BY type = 'kick' DESC, (type = 'pass' AND kind <> 'Offload') DESC, number DESC LIMIT 1",
        [play.play_id, play.team]).fetchone()
    marked = [MEN[key][0] for key in who_moves(cue or "")]
    # The part of the field a phone shows, so that it can be seen who is who.
    left = min(max(play.x - 34, -11), 51)
    return {**described(play), **spots, "x": play.x, "y": play.y, "left": left, "after": after, "team": g.teams[play.team],
            "marked": marked, "marked_them": [MEN[key][0] for key in (cue or "").split()[1:] if key in MEN] if cue and cue.startswith("their ") else []}


def dealt(filters, them, turn, use):
    """(ten of an opponent's plays with places recorded, their live tells). Half show a tell, if there is one.

    The same turn always gives the same plays, and each `use` gets its own.
    """
    plays, known, *_ = search(filters, them)
    theirs = [play for play in plays if play.team == them]
    solid = [tell for tell in known if tell.label in tells.LIVE]
    showing = {play.play_id for tell in solid for play in tells.seen(plays, tell)}
    rng = Random(f"{them} {filters} {turn}{use}")
    has_look = {row[0] for row in g.db.execute("SELECT play_id FROM formations WHERE attack IS NOT NULL")}
    pools = [[play for play in theirs if play.play_id in has_look and (play.play_id in showing) == wanted]
             for wanted in (True, False)]
    half = min(max(QUIZ_LENGTH // 2, QUIZ_LENGTH - len(pools[1])), len(pools[0]))
    asked = rng.sample(pools[0], half) + rng.sample(pools[1], min(QUIZ_LENGTH - half, len(pools[1])))
    rng.shuffle(asked)
    return asked, solid


def read_turn():
    return min(max(request.args.get("game", 1, type=int), 1), 999)


def showing_on(play, solid, name):
    """The live tells that could be seen before this play, in words."""
    return [sentence(tell, name) for tell in solid if tell.cue in play.cues and tells.fits(play, tell)]


def quiz_page(filters, us, them, shared):
    """Ten plays, each stopped just before the ball moves."""
    turn = read_turn()
    asked, solid = dealt(filters, them, turn, "")
    answers = [part for part in request.args.get("answers", "").split(".") if part in CALLS][:len(asked)]
    looking = request.args.get("look") == "1" and bool(answers)  # at the answer just given
    number = len(answers) - 1 if looking else len(answers)
    right = sum(answer == play.call for answer, play in zip(answers, asked))
    here = {"game": turn, "answers": ".".join(answers)}
    play = asked[number] if number < len(asked) else None
    return render_template(
        "quiz.html", us=g.teams[us], them=g.teams[them], calls=CALLS, number=number, total=len(asked), right=right,
        answered=len(answers), looking=looking, answer=answers[-1] if looking else None,
        scene=scene(play) if play else None, truth=play.call if play else None,
        shown=showing_on(play, solid, g.teams[them]["name"]) if play else [],
        pick=lambda call: antistrat_link("quiz", filters, us, them, game=turn, answers=".".join([*answers, call]), look=1),
        onward=antistrat_link("quiz", filters, us, them, **here),
        again=antistrat_link("quiz", filters, us, them, game=turn + 1), **shared)
