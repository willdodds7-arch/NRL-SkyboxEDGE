"""The one place that defines plays: what can happen in one, and how to slice them.

A play is one tackle of a set. An action is one thing that happened inside it.
The importer checks files against ACTIONS, and the explorer builds its filters,
summaries and findings from ACTIONS and DIMENSIONS.
"""

from dataclasses import dataclass, field

SET_STARTS = ["Kick-off", "Kick return", "Handover", "Error", "Penalty", "Drop-out",
              "20 m tap", "Scrum", "40/20", "Set restart"]
RESULTS = ["Tackle", "Try", "Error", "Penalty", "Kick", "Touch"]
CONTACT = ["None", "One", "Two or more"]
REASONS = ["Pressure", "Bad pass", "In the tackle", "Wet ball", "Unforced", "Unclear"]

FAST_RUCK, SLOW_RUCK = 3.0, 4.0  # seconds; first guesses, not a league standard
HEAVY_WORK = 8  # tackles and runs in 10 minutes; also a guess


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


ACTIONS = {action.key: action for action in [
    Action("kick", "Kicks", "kick",
           ["Bomb", "Grubber", "Crossfield", "Chip", "Clearing", "40/20 attempt", "Drop-out", "Kick-off", "Field goal"],
           ["Caught", "Regathered", "Try", "Forced drop-out", "Knocked on by them", "40/20",
            "Touch", "Dead", "Charged down", "Goal", "Missed"],
           "a.outcome IN ('Regathered', 'Try', 'Forced drop-out', 'Knocked on by them', '40/20', 'Goal')",
           "won", "Won", True, "Kicker", "Caught by", "end", ("length",)),
    Action("pass", "Passes", "pass",
           ["Dummy half", "Short", "Long", "Cut-out", "Offload"],
           ["Caught", "Dropped", "Forward", "Intercepted"],
           "a.outcome IN ('Dropped', 'Forward', 'Intercepted')",
           "went wrong", "Went wrong", False, "Passer", "Receiver", "start", ("length",)),
    Action("run", "Runs", "run", ["Hit-up", "Edge run", "Dummy-half run", "Kick return", "Support run"],
           ["Tackled", "Line break", "Try", "Passed", "Error", "Penalty", "Touch"],
           "a.outcome IN ('Line break', 'Try')",
           "became a line break or try", "Line break or try", True, "Runner"),
    Action("error", "Errors", "error",
           ["Knock-on from a pass", "Knock-on in contact", "Knock-on from a kick", "Forward pass",
            "Play-the-ball", "Into touch"],
           [], "a.kind LIKE 'Knock-on%'", "were knock-ons", "Knock-ons", False, "Player",
           slices=("contact", "reason")),
    Action("ruck", "Play-the-balls", "play-the-ball", [], [],
           f"a.seconds >= {SLOW_RUCK}", "were slow", "Slow", False, "Tackled player"),
    Action("tackle", "Tackles", "tackle", [], ["Made", "Missed"],
           "a.outcome = 'Missed'", "were missed", "Missed", False, "Tackler", "Runner"),
    Action("penalty", "Penalties", "penalty",
           ["Ruck infringement", "Offside", "High tackle", "Holding down", "Dissent", "Other"], [],
           "a.kind IN ('Ruck infringement', 'Holding down')", "were in the ruck", "In the ruck", False,
           "Player penalised"),
]}


@dataclass(frozen=True)
class Dimension:
    """A way to split actions. `sql` gives the value, and NULL where it is not recorded."""
    label: str
    sql: str
    values: list | None = None  # in display order; None means whatever is in the data
    phrase: str = "{}"  # turns a value into words that follow "44% of kicks"
    tendency: bool = True  # does choosing this say something about how a team plays?


def _bands(column, edges, names):
    whens = " ".join(f"WHEN {column} < {edge} THEN '{name}'" for edge, name in zip(edges, names))
    return f"CASE WHEN {column} IS NULL THEN NULL {whens} ELSE '{names[-1]}' END"


SIDES = ["Left", "Middle", "Right"]
AREAS = ["Own 0–20", "Own 20–40", "Halfway 40–60", "Their 40–20", "Their last 20", "In-goal"]
PERIODS = ["0–20 min", "20–40 min", "40–60 min", "60+ min"]
RUCKS = ["Fast", "Normal", "Slow"]
WORK = ["Light", "Medium", "Heavy"]
SPELLS = ["Under 15 min", "15–30 min", "30+ min"]
DEFENDERS = ["0", "1", "2", "3 or more"]
LENGTHS = ["Under 10 m", "10–20 m", "20–40 m", "40+ m"]
SCORES = ["Leading", "Level", "Trailing"]
LENGTH_SQUARED = "((a.end_x - a.x) * (a.end_x - a.x) + (a.end_y - a.y) * (a.end_y - a.y))"
MARGIN = "(p.score_for - p.score_against) * (CASE WHEN a.team_id = p.team_id THEN 1 ELSE -1 END)"

# {X} and {Y} become the start or end of the action, depending on its type.
DIMENSIONS = {
    "kind": Dimension("Kind", "a.kind", phrase="were: {}"),
    "outcome": Dimension("Outcome", "a.outcome", phrase="ended: {}"),
    "side": Dimension("Side", _bands("{Y}", (68 / 3, 136 / 3), SIDES), SIDES, "were on the {}"),
    "area": Dimension("Area", _bands("{X}", (20, 40, 60, 80, 100), AREAS), AREAS, "were in the area {}"),
    "tackle": Dimension("Tackle", "CAST(p.tackle AS TEXT)", list("123456"), "were on tackle {}"),
    "start": Dimension("Set started from", "p.set_start", SET_STARTS, "were in sets from: {}"),
    "ended": Dimension("Play ended in", "p.result", RESULTS, "were in plays ending in: {}"),
    "period": Dimension("Time in match", _bands("p.clock", (1200, 2400, 3600), PERIODS), PERIODS,
                        "came in {}", tendency=False),
    "score": Dimension("Score", f"CASE WHEN {MARGIN} > 0 THEN 'Leading' WHEN {MARGIN} < 0 THEN 'Trailing'"
                       f" WHEN {MARGIN} = 0 THEN 'Level' END", SCORES, "came when {}", tendency=False),
    "ruck": Dimension("Play-the-ball before", _bands("p.ruck_before", (FAST_RUCK, SLOW_RUCK), RUCKS), RUCKS,
                      "followed a {} play-the-ball"),
    "work": Dimension("Player's recent work", _bands("a.recent_work", (4, HEAVY_WORK), WORK), WORK,
                      "came after {} work", tendency=False),
    "spell": Dimension("Player on field for", _bands("a.spell_seconds", (900, 1800), SPELLS), SPELLS,
                       "came after {} on the field", tendency=False),
    "defenders": Dimension("Defenders close", "CASE WHEN a.defenders >= 3 THEN '3 or more'"
                           " ELSE CAST(a.defenders AS TEXT) END", DEFENDERS, "had {} defenders close"),
    "contact": Dimension("In contact with", "a.contact", CONTACT, "had this many defenders in contact: {}"),
    "reason": Dimension("Tagged reason", "a.reason", REASONS, "were tagged: {}"),
    "length": Dimension("Distance", _bands(LENGTH_SQUARED, (100, 400, 1600), LENGTHS), LENGTHS,
                        "travelled {}"),
}


def dimensions_for(action):
    """The dimensions that make sense for this type of action."""
    skip = {"length", "contact", "reason"} - set(action.slices)
    if not action.kinds:
        skip.add("kind")
    if not action.outcomes:
        skip.add("outcome")
    return {key: value for key, value in DIMENSIONS.items() if key not in skip}


def place_sql(sql, end):
    prefix = "a.end_" if end else "a."
    return sql.replace("{X}", prefix + "x").replace("{Y}", prefix + "y")
