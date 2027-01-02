"""The one place that defines plays: what can happen in one, and how to slice them.

A play is one tackle of a set. An action is one thing that happened inside it.
The importer checks files against ACTIONS, and the explorer builds its filters,
summaries and findings from ACTIONS and DIMENSIONS.
"""

from dataclasses import dataclass, field

from .stats import POSITIONS

SET_STARTS = ["Kick-off", "Kick return", "Handover", "Error", "Penalty", "Drop-out",
              "20 m tap", "Scrum", "40/20", "Set restart"]
RESULTS = ["Tackle", "Try", "Error", "Penalty", "Kick", "Touch"]
CONTACT = ["None", "One", "Two or more"]
REASONS = ["Pressure", "Bad pass", "In the tackle", "Wet ball", "Unforced", "Unclear"]

FAST_RUCK, SLOW_RUCK = 3.0, 4.0  # seconds; first guesses, not a league standard
PRESSURE_METRES = (1.0, 3.0, 6.0)  # up to these, a defender is in contact, close or near; guesses too
HEAVY_WORK = 8  # tackles and runs in 10 minutes; also a guess
JUST_NOW = 300  # seconds after a try that still count as just after it; also a guess


@dataclass(frozen=True)
class Action:
    key: str
    label: str  # plural
    one: str
    kinds: list
    outcomes: list
    marked: str  # SQL that is true for the outcome worth picking out
    marked_label: str  # finishes "12 of 40 ..."
    marked_short: str
    marked_is_good: bool
    player_label: str
    other_label: str = ""
    place: str = "start"  # which end of the action its zone refers to
    slices: tuple = field(default=())  # dimensions that only suit this action


KICK_OUTCOMES = ["Caught", "Regathered", "Try", "Forced drop-out", "Knocked on by them", "40/20",
                 "Touch", "Dead", "Charged down"]
WON = "a.outcome IN ('Regathered', 'Try', 'Forced drop-out', 'Knocked on by them', '40/20')"

ACTIONS = {action.key: action for action in [
    Action("kick", "Kicks", "kick",
           ["Bomb", "Grubber", "Crossfield", "Chip", "Clearing", "40/20 attempt"], KICK_OUTCOMES, WON,
           "won", "Won", True, "Kicker", "Caught by", "end", ("length", "origin", "contested", "receiver")),
    Action("pass", "Passes", "pass",
           ["Dummy half", "Short", "Long", "Cut-out", "Offload"],
           ["Caught", "Dropped", "Forward", "Intercepted"],
           "a.outcome IN ('Dropped', 'Forward', 'Intercepted')",
           "went wrong", "Went wrong", False, "Passer", "Receiver", "start", ("length", "receiver")),
    Action("run", "Runs", "run", ["Hit-up", "Edge run", "Dummy-half run", "Kick return", "Support run"],
           ["Tackled", "Line break", "Try", "Passed", "Error", "Penalty", "Touch"],
           "a.outcome IN ('Line break', 'Try')",
           "became a line break or try", "Line break or try", True, "Runner"),
    Action("error", "Errors", "error",
           ["Knock-on from a pass", "Knock-on in contact", "Knock-on from a kick", "Forward pass",
            "Play-the-ball", "Into touch"],
           [], "a.kind LIKE 'Knock-on%'", "were knock-ons", "Knock-ons", False, "Player",
           slices=("contact", "reason", "forced")),
    Action("ruck", "Play-the-balls", "play-the-ball", [], [],
           f"a.seconds >= {SLOW_RUCK}", "were slow", "Slow", False, "Tackled player"),
    Action("tackle", "Tackles", "tackle", [], ["Made", "Missed"],
           "a.outcome = 'Missed'", "were missed", "Missed", False, "Tackler", "Runner"),
    Action("penalty", "Penalties", "penalty",
           ["Ruck infringement", "Offside", "High tackle", "Holding down", "Dissent", "Other"], [],
           "a.kind IN ('Ruck infringement', 'Holding down')", "were in the ruck", "In the ruck", False,
           "Player penalised", slices=("given",)),
    # Kept apart from kicks, so they do not blur how well a team kicks in general play.
    Action("restart", "Restarts", "restart", ["Kick-off", "Drop-out", "Touch finder"], KICK_OUTCOMES, WON,
           "won back", "Won back", True, "Kicker", "Caught by", "end", ("length", "contested")),
    Action("goal", "Shots at goal", "shot at goal", ["Conversion", "Penalty goal", "Field goal"], ["Goal", "Missed"],
           "a.outcome = 'Goal'", "successful", "Successful", True, "Kicker", slices=("length",)),
]}


@dataclass(frozen=True)
class Chance:
    """What gives an action the chance to happen, so teams can be compared on how often
    they do it. Shares alone hide a team that simply does more of something."""
    label: str  # finishes "3.1 penalties per 100 ..."
    sql: str  # one row per chance, with team_id and match_id
    faced: bool = False  # the chances are the other team's plays
    overall: bool = True  # compare all of these actions together
    kinds: tuple | None = ()  # and these kinds; None means every kind
    during: str = ""  # the plays that give the chance, as a condition, to compare one situation at a time


_ACTIONS_OF = "SELECT a.team_id, p.match_id FROM play_actions a JOIN plays p USING (play_id) WHERE a.type IN "
CHANCES = {
    "kick": Chance("sets", "SELECT DISTINCT team_id, match_id, set_number FROM plays WHERE set_start IS NOT NULL"),
    "pass": Chance("runs", f"{_ACTIONS_OF} ('run')", overall=False, kinds=("Offload",),
                   during="a.type = 'run'"),
    "penalty": Chance("play-the-balls faced", f"{_ACTIONS_OF} ('ruck')", faced=True, kinds=None,
                      during="a.type = 'ruck'"),
    # What a team does with a penalty, when it was not a set restart.
    "goal": Chance("penalties received", f"{_ACTIONS_OF} ('penalty') AND COALESCE(a.restart, 0) = 0", faced=True,
                   overall=False, kinds=("Penalty goal",), during="a.type = 'penalty' AND COALESCE(a.restart, 0) = 0"),
    # All errors together are already counted per run and pass.
    "error": Chance("runs and passes", f"{_ACTIONS_OF} ('run', 'pass')", overall=False, kinds=None),
}


@dataclass(frozen=True)
class Average:
    """Something measured for each action, compared as an average."""
    key: str
    words: str  # finishes "3.1 ..."
    sql: str
    least: float  # the smallest gap that matters; first guesses, like the other limits
    unit: str  # for the likely range
    family: str = ""  # averages that largely move together, so only one is told
    overall: bool = True  # False when it depends so much on the kind that a new mix would change it
    of_player: bool = True  # False when it measures the whole line, not the player
    whole: bool = False  # True when there is one number for a game, not for a play
    counted: str = ""  # what the evidence counts, when that is not the plays


_LENGTH = "sqrt((a.end_x - a.x) * (a.end_x - a.x) + (a.end_y - a.y) * (a.end_y - a.y))"
AVERAGES = {
    "run": [
        Average("gained", "m gained a run", "a.end_x - a.x", 1.5, "metres", "run"),
        Average("after", "m after contact a run", "a.end_x - a.contact_x", 0.75, "metres", "run"),
        Average("before", "m before contact a run", "a.contact_x - a.x", 1, "metres", "run"),
    ],
    "kick": [
        Average("far", "m a kick", _LENGTH, 5, "metres", overall=False),
        Average("hang", "s in the air a kick", "a.seconds", 0.3, "seconds", overall=False),
        Average("room", "m from the nearest defender a kick", "a.closest", 0.75, "metres"),
        Average("wait", "s from the start of the play to a kick", "a.clock - p.clock", 0.75, "seconds"),
    ],
    "restart": [
        Average("far", "m a kick", _LENGTH, 5, "metres", overall=False),
        Average("hang", "s in the air a kick", "a.seconds", 0.3, "seconds", overall=False),
    ],
    "pass": [
        Average("far", "m a pass", _LENGTH, 2, "metres", overall=False),
        Average("room", "m from the nearest defender a pass", "a.closest", 0.75, "metres"),
        Average("depth", "m behind the ball for the attack", "p.attack_back", 1, "metres", of_player=False),
    ],
    "tackle": [
        Average("held", "s to complete a tackle", "a.seconds", 0.3, "seconds"),
        Average("line_speed", "m a second of line speed", "p.line_speed", 0.3, "metres a second", of_player=False),
        Average("line_back", "m back for the defensive line", "p.line_back", 1, "metres", of_player=False),
        Average("line_width", "m wide for the defensive line", "p.line_width", 4, "metres", of_player=False),
    ],
}
# From player_match_stats, so these are for whole games. `sql` is (total, what it is divided by).
MOVEMENT = [
    Average("distance", "m covered a minute", ("distance", "minutes"), 4, "metres", counted="player minutes"),
    Average("high_speed", "m at high speed a minute", ("high_speed_metres", "minutes"), 1, "metres",
            counted="player minutes"),
    Average("sprints", "sprints every 10 minutes", ("sprints * 10.0", "minutes"), 0.3, "sprints",
            counted="player minutes"),
    Average("top_speed", "m a second at top speed", ("top_speed", "1"), 0.3, "metres a second",
            counted="player games"),
]


@dataclass(frozen=True)
class Dimension:
    """A way to split actions. `sql` gives the value, and NULL where it is not recorded."""
    label: str
    sql: str
    values: list | None = None  # in display order; None means whatever is in the data
    tendency: bool = True  # does choosing this say something about how a team plays?
    # "start" is not one, or a single fact would repeat for every type of play. Search.set_starts counts sets instead.


def _bands(column, edges, names):
    whens = " ".join(f"WHEN {column} < {edge} THEN '{name}'" for edge, name in zip(edges, names))
    return f"CASE WHEN {column} IS NULL THEN NULL {whens} ELSE '{names[-1]}' END"


SIDES = ["Left", "Middle", "Right"]
AREAS = ["Own 0–20", "Own 20–40", "Halfway 40–60", "Their 40–20", "Their last 20", "In-goal"]
PERIODS = ["0–20 min", "20–40 min", "40–60 min", "60+ min"]
RUCKS = ["Fast", "Normal", "Slow"]
WORK = ["Light", "Medium", "Heavy"]
RESTS = ["6 or fewer", "7–8", "9 or more"]
SPELLS = ["Under 15 min", "15–30 min", "30+ min"]
DEFENDERS = ["0", "1", "2", "3 or more"]
LENGTHS = ["Under 10 m", "10–20 m", "20–40 m", "40+ m"]
PRESSURE = ["None", "Near", "Close", "Contact"]
FORCED = ["Forced", "Unforced", "Unclear"]
SCORES = ["Leading", "Level", "Trailing"]
JUST_SCORED, JUST_CONCEDED, OTHER_TIMES = RECENT = ["Just scored", "Just conceded", "Other times"]
LENGTH_SQUARED = "((a.end_x - a.x) * (a.end_x - a.x) + (a.end_y - a.y) * (a.end_y - a.y))"
MARGIN = "(p.score_for - p.score_against) * (CASE WHEN a.team_id = p.team_id THEN 1 ELSE -1 END)"

# Distance is the better measure. Without it, the number of defenders close stands in.
PRESSURE_SQL = (
    "CASE WHEN a.contact IN ('One', 'Two or more') THEN 'Contact'"
    + " WHEN a.closest IS NOT NULL THEN CASE"
    + "".join(f" WHEN a.closest <= {metres} THEN '{name}'" for metres, name in zip(PRESSURE_METRES, PRESSURE[:0:-1]))
    + " ELSE 'None' END"
    " WHEN a.defenders IS NULL THEN NULL WHEN a.defenders = 0 THEN 'None' WHEN a.defenders = 1 THEN 'Near'"
    " WHEN a.defenders = 2 THEN 'Close' ELSE 'Contact' END")
# A person who watched the play is believed first, then how close the defence was.
FORCED_SQL = (
    "CASE WHEN a.reason IN ('Pressure', 'In the tackle') THEN 'Forced' WHEN a.reason = 'Unforced' THEN 'Unforced'"
    f" WHEN ({PRESSURE_SQL}) IN ('Close', 'Contact') THEN 'Forced'"
    f" WHEN ({PRESSURE_SQL}) IS NULL THEN 'Unclear' ELSE 'Unforced' END")

# {X} and {Y} become the start or end of the action, depending on its type.
DIMENSIONS = {
    "kind": Dimension("Kind", "a.kind"),
    "outcome": Dimension("Outcome", "a.outcome"),
    "side": Dimension("Side", _bands("{Y}", (68 / 3, 136 / 3), SIDES), SIDES),
    "area": Dimension("Area", _bands("{X}", (20, 40, 60, 80, 100), AREAS), AREAS),
    "tackle": Dimension("Tackle", "CAST(p.tackle AS TEXT)", list("0123456")),
    "start": Dimension("Set started from", "p.set_start", SET_STARTS, tendency=False),
    "ended": Dimension("Play ended in", "p.result", RESULTS),
    "period": Dimension("Time in match", _bands("p.clock", (1200, 2400, 3600), PERIODS), PERIODS, tendency=False),
    "score": Dimension("Score", f"CASE WHEN {MARGIN} > 0 THEN 'Leading' WHEN {MARGIN} < 0 THEN 'Trailing'"
                       f" WHEN {MARGIN} = 0 THEN 'Level' END", SCORES, tendency=False),
    "recent": Dimension("After a try", f"CASE WHEN COALESCE(p.since_try, {JUST_NOW} + 1) > {JUST_NOW} THEN '{OTHER_TIMES}'"
                        f" WHEN p.last_try_by = a.team_id THEN '{JUST_SCORED}' ELSE '{JUST_CONCEDED}' END", RECENT, tendency=False),
    "ruck": Dimension("Play-the-ball before", _bands("p.ruck_before", (FAST_RUCK, SLOW_RUCK), RUCKS), RUCKS),
    "work": Dimension("Player's recent work", _bands("a.recent_work", (4, HEAVY_WORK), WORK), WORK, tendency=False),
    "spell": Dimension("Player on field for", _bands("a.spell_seconds", (900, 1800), SPELLS), SPELLS, tendency=False),
    "defenders": Dimension("Defenders close", "CASE WHEN a.defenders >= 3 THEN '3 or more'"
                           " ELSE CAST(a.defenders AS TEXT) END", DEFENDERS),
    "contact": Dimension("In contact with", "a.contact", CONTACT),
    "reason": Dimension("Tagged reason", "a.reason", REASONS),
    "pressure": Dimension("Pressure", PRESSURE_SQL, PRESSURE),
    "forced": Dimension("Forced or unforced", FORCED_SQL, FORCED),
    "venue": Dimension("Home or away", "CASE WHEN a.team_id = m.home_team_id THEN 'Home' ELSE 'Away' END",
                       ["Home", "Away"], tendency=False),
    "weather": Dimension("Weather", "m.weather", ["Dry", "Wet"], tendency=False),
    "rest": Dimension("Days since last game", _bands(
        "CASE WHEN a.team_id = m.home_team_id THEN m.home_rest ELSE m.away_rest END", (7, 9), RESTS), RESTS, tendency=False),
    "position": Dimension("Player's position", "a.position", POSITIONS),
    "receiver": Dimension("Received by", "a.other_position", POSITIONS),
    "origin": Dimension("Kicked from", _bands("a.x", (20, 40, 60, 80, 100), AREAS), AREAS),
    "contested": Dimension("Contested", "CASE a.contested WHEN 1 THEN 'Contested' WHEN 0 THEN 'Not contested' END",
                           ["Contested", "Not contested"]),
    "given": Dimension("Given as", "CASE a.restart WHEN 1 THEN 'Set restart' WHEN 0 THEN 'Penalty' END",
                       ["Set restart", "Penalty"]),
    "length": Dimension("Distance", _bands(LENGTH_SQUARED, (100, 400, 1600), LENGTHS), LENGTHS),
}


def dimensions_for(action):
    """The dimensions that make sense for this type of action."""
    skip = {"length", "contact", "reason", "receiver", "origin", "contested", "given", "forced"} - set(action.slices)
    if action.key in ("restart", "goal"):
        skip.add("recent")  # a conversion or kick-off nearly always follows a try
    if action.key not in ("pass", "kick", "error"):
        skip.add("pressure")
    if not action.kinds:
        skip.add("kind")
    if not action.outcomes:
        skip.add("outcome")
    return {key: value for key, value in DIMENSIONS.items() if key not in skip}


def place_sql(sql, end):
    prefix = "a.end_" if end else "a."
    return sql.replace("{X}", prefix + "x").replace("{Y}", prefix + "y")
