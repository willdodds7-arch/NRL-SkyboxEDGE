"""Puts plays and findings into plain sentences."""

from .actions import ACTIONS

KINDS = {
    "Bomb": "bombs", "Grubber": "grubbers", "Crossfield": "crossfield kicks", "Chip": "chips",
    "Clearing": "clearing kicks", "Field goal": "field goal attempts", "Penalty goal": "penalty goal attempts", "Dummy half": "passes from dummy half",
    "Short": "short passes", "Long": "long passes", "Cut-out": "cut-out passes",
    "Knock-on from a pass": "knock-ons from a pass", "Knock-on in contact": "knock-ons in contact",
    "Knock-on from a kick": "knock-ons from a kick", "Play-the-ball": "errors playing the ball",
    "Into touch": "runs into touch", "Ruck infringement": "for ruck infringements", "Offside": "for offside",
    "High tackle": "for high tackles", "Holding down": "for holding down", "Dissent": "for dissent",
    "Other": "for other reasons",
}
AREAS = {
    "Own 0–20": "within 20 m of their own line", "Own 20–40": "between their own 20 and 40 metre lines",
    "Halfway 40–60": "between the 40 metre lines", "Their 40–20": "between the attacked 40 and 20 metre lines",
    "Their last 20": "within 20 m of the attacked line", "In-goal": "in-goal",
}


def situation(dimension, value):
    """A value as words that can follow 'kicks' or 'kicks were'."""
    low = value[0].lower() + value[1:]
    return {
        "kind": lambda: KINDS.get(value, low + "s"),
        "outcome": lambda: f"with the outcome “{low}”",
        "side": lambda: {"Middle": "in the middle third"}.get(value, f"on the {low} third"),
        "area": lambda: AREAS[value],
        "tackle": lambda: f"on tackle {value}",
        "start": lambda: f"in sets starting from: {low}",
        "ended": lambda: f"in plays ending in: {low}",
        "period": lambda: "after 60 minutes" if value.startswith("60") else f"in minutes {value.replace('–', ' to ')[:-4]}",
        "score": lambda: f"when {low}",
        "recent": lambda: {"Just scored": "just after scoring a try", "Just conceded": "just after conceding a try"}.get(
            value, "not just after a try"),
        "ruck": lambda: f"after a {low} play-the-ball",
        "work": lambda: f"after {low} recent work by the player",
        "spell": lambda: {"Under 15 min": "in a player's first 15 minutes on the field",
                          "15–30 min": "after 15 to 30 minutes on the field"}.get(value, "after 30 or more minutes on the field"),
        "defenders": lambda: "with no defenders close" if value == "0" else
        f"with {value} defender{'' if value == '1' else 's'} close",
        "contact": lambda: {"None": "with no defender in contact", "One": "with one defender in contact"}.get(
            value, "with two or more defenders in contact"),
        "reason": lambda: f"tagged “{low}”",
        "pressure": lambda: {"None": "under no pressure", "Contact": "with a defender in contact"}.get(
            value, f"with a defender {low}"),
        "forced": lambda: {"Unclear": "with no sign of whether they were forced"}.get(value, f"judged {low}"),
        "length": lambda: f"of {low}",
        "position": lambda: f"by {people(low)}",
        "receiver": lambda: f"to {people(low)}",
        "origin": lambda: f"from {AREAS[value]}",
        "contested": lambda: low,
        "venue": lambda: "at home" if value == "Home" else "away from home",
        "rest": lambda: f"after {low} days’ rest",
        "change": lambda: f"for the {low} change",
        "weather": lambda: f"in the {low}",
        "given": lambda: f"given as a {low}",
    }[dimension]()


def people(position):
    """'wingers' for 'winger', but 'the interchange' and 'halfback' as 'halfbacks'."""
    return {"interchange": "interchange players", "second row": "second rowers"}.get(position, position + "s")


def percent(rate):
    return f"{100 * rate:.1f}%" if rate < 0.1 else f"{100 * rate:.0f}%"


def _measure(kind, rate, which=""):
    """How a group of plays went, as (number, words that follow it). `which` narrows the plays."""
    action = ACTIONS[kind]
    if kind == "ruck":
        return f"{rate:.1f} s", f"a play-the-ball{which}"
    if kind == "error":
        return f"{100 * rate:.1f}", f"errors per 100 runs and passes{which}"
    return percent(rate), f"of {action.label.lower()}{which} {action.marked_label}"


def amount(finding, kind, rate):
    """One of a finding's numbers, as text."""
    if finding.average:
        return f"{rate:.1f}"
    if finding.is_share:
        return percent(rate)
    return f"{100 * rate:.1f}" if finding.per else _measure(kind, rate)[0]


def _narrowed(dimension, value):
    """A situation as words straight after the name of the plays: ' on tackle 4'."""
    words = situation(dimension, value)
    return f" that were {words}" if dimension in ("contested", "kind") and not words.startswith("for ") else f" {words}"


def finding_sentence(finding, kind, team_name, since=None, player=None):
    """One sentence that says what happened, with both numbers. It never says why.
    `since` is the round a change starts from, and `player` a name."""
    here, rest = finding.rates
    first, second = (amount(finding, kind, rate) for rate in finding.rates)
    within = _narrowed(*finding.within) if finding.within and not finding.player else ""
    if finding.average:
        words = finding.average.words + within.replace(" that were ", " for ")
    elif finding.per:
        name = ACTIONS[kind].label.lower()
        if finding.value:
            words = situation("kind", finding.value)
            name = f"{name} {words}" if words.startswith("for ") else words
        words = f"{name} per 100 {finding.per}{within}"
    elif finding.is_share:
        joined = situation(finding.dimension, finding.value)
        linking = "" if finding.dimension in ("outcome", "reason") or joined.startswith("for ") else "were "
        words = f"of {ACTIONS[kind].label.lower()}{within} {linking}{joined}"
        if finding.within and finding.within[0] == "kind" and not within.startswith(" for "):
            words = f"of {KINDS.get(finding.within[1], finding.within[1].lower() + 's')} {linking}{joined}"
        if finding.of_sets:
            low, only = finding.value[0].lower() + finding.value[1:], within.replace(" in sets", "")
            words = {"start": f"of sets{only} started from: {low}", "ended": f"of sets{only} ended in: {low}",
                     "period": f"of changes were made {situation('period', finding.value)}"}[finding.dimension]
    else:
        which = _narrowed(finding.dimension, finding.value) if finding.dimension else within
        words = _measure(kind, here, which)[1]
    versus = {"habit": "in games between other teams" if finding.against else "for the other teams",
              "split": "the rest of the time",
              "change": "in the earlier games"}[finding.kind]
    if finding.kind == "change":
        words += f", in the last {finding.first[2]} games" + (f", since about round {since}" if since else "")
    if finding.player:
        place = finding.within and finding.within[1].lower()
        versus = f"for other teams’ {people(place)}" if place else versus
        team_name = f"{player or 'One player'} ({team_name}{', ' + place if place else ''})"
    elif finding.within and finding.kind == "habit" and not finding.against:
        versus = "for the other teams there" if finding.within[0] in ("area", "side", "origin") else "for the other teams"
    who = "All teams" if not team_name else f"Against {team_name}" if finding.against else team_name
    return f"{who}: {first} {words}, against {second} {versus}."


def evidence(finding, kind, starts=None):
    """The counts behind a finding, and its likely size. `starts` is the first and last
    round a change is likely to have begun in."""
    def group(total, plays, games):
        if kind == "ruck" and not finding.is_share:
            return f"{plays:,} play-the-balls in {games} games"
        if kind == "error" and not finding.is_share:
            return f"{total:,} errors from {plays:,} runs and passes in {games} games"
        if finding.average:
            plays /= 10 if finding.average.whole else 1  # see GAME in games.py
            return f"{plays:,.0f} {finding.average.counted or ACTIONS[kind].label.lower()} in {games} games"
        if finding.of_sets:
            return f"{total:,} of {plays:,} {'changes' if finding.dimension == 'period' else 'sets'} in {games} games"
        if finding.per:
            return f"{total:,} from {plays:,} {finding.per} in {games} games"
        return f"{total:,} of {plays:,} in {games} games"
    seconds = kind == "ruck" and not finding.is_share
    scale, unit = (1, "seconds") if seconds else (100, f"per 100 {finding.per}" if finding.per else "points")
    if finding.average:
        scale, unit = 1, finding.average.unit
    places = 2 if seconds or finding.average else 1 if max(finding.rates) < 0.1 else 0
    low, high = (f"{scale * end:+.{places}f}" for end in finding.likely)
    words = f"{group(*finding.first)}, against {group(*finding.second)}. Likely gap: {low} to {high} {unit}."
    if finding.others:
        here, rest = (amount(finding, kind, rate) for rate in finding.others)
        words += f" For the other teams it is {here}, against {rest}."
    if starts and starts[0] != starts[1]:
        words += f" It most likely began between rounds {starts[0]} and {starts[1]}."
    return words


def clock(seconds):
    return f"{seconds // 60}:{seconds % 60:02d}"


def action_sentence(action):
    """What one action was, for the play list, tooltips and the play page."""
    one, two = action["player"] or "Unknown player", action["other"]
    kind, outcome = (action["kind"] or "").lower(), action["outcome"]
    done = f" {outcome[0].lower()}{outcome[1:]}" if outcome else ""
    match action["type"]:
        case "pass":
            words = f"{one} to {two or 'nobody'}, {kind + ' ' if kind else ''}pass" + (f":{done}" if done else "")
        case "kick" | "restart" | "goal":
            who = {"Caught": f", caught by {two}", "Knocked on by them": f", knocked on by {two}",
                   "Regathered": f", regathered by {two}", "Try": f", try to {two}",
                   "Forced drop-out": f", {two} forced to drop out"} if two else {}
            words = f"{one}, {kind or 'kick'}" + who.get(outcome, f":{done}" if done else "")
        case "run":
            words = f"{one}, {kind or 'run'}" + (f":{done}" if done else "")
        case "tackle":
            words = f"{one} {'missed' if outcome == 'Missed' else 'tackled'} {two or 'the runner'}"
        case "ruck":
            words = f"{one} played the ball" + (f" in {action['seconds']:.1f} s" if action["seconds"] is not None else "")
        case "error":
            words = f"{one}, {kind or 'error'}" + (f" (tagged: {action['reason'].lower()})" if action["reason"] else "")
        case _:
            words = f"{one} penalised" + (f" for {kind}" if kind else "")
    return words
