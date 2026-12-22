"""What a defender could see just before each play, and what the attack then did.

A play has a "look" when it started with a pass or run from dummy half. Its CALL is what
the attack did. Its CUES are what could be seen before the ball left dummy half: how the last
play went, and where both teams stood MOMENT seconds earlier. Nothing later is used, or
the app would be reading the answer.

Cues about where someone stood compare them with where they usually stand for that team, with
the ruck in that place. One cut-off can water down a cue,
so distances and times are tried at several. Every distance here is a first guess for coaches to correct.
"""

from collections import defaultdict
from itertools import combinations
from statistics import median

from .actions import FAST_RUCK, SLOW_RUCK

MOMENT = 0.5  # seconds before the ball leaves dummy half
WIDE = 12  # metres from the ruck to where a single pass ended, for a shift
BIG_GAIN, SMALL_GAIN = 12, 5  # metres gained by the play before
WENT = 8  # metres across the field, for the last play to have gone one way
ASIDE = 5  # metres to one side of the ruck
MOVED, DEEPER, EDGE_DEEPER, EXTRA_MEN = 3, 2, 1.5, 2  # how far from usual counts
FAR_ACROSS, FAR_BACK = 8, 6  # how far from usual is out of place
SPREAD, GAP, DROPPED = 5, 4, 4  # the same for the width of the line, the space in it, and a defender's depth
UNIT_MOVED, UNIT_DEEPER, UNIT_WIDER = 2.5, 1.5, 5  # the same for a group of players, on average
BESIDE = 4  # metres apart, for two players to stand together
# Other cut-offs to try, besides the first ones above. Each makes a cue of its own.
MORE_FAST, MORE_SLOW = (2.7, 3.3), (3.6, 5)  # seconds for the play-the-ball
MORE_BIG, MORE_SMALL, MORE_WENT = (8, 20), (1, 3), (16,)
MORE_MOVED, MORE_DEEPER = (2, 6), (1, 3.5)
MORE_UNIT_MOVED, MORE_UNIT_DEEPER = (1.5, 5), (0.8, 3)
SPACING, MORE_SPACING = 3, (1.5, 5)  # the gap between two neighbours in the line
RECENT = (180, 360)  # seconds, for something to have just happened
MARKER = 3  # metres from the ruck
IN_LINE = 18  # metres in front of the ruck: a defender further back is not in the line
CLOSING, LEAD = 600, 6  # seconds left in a half, and points ahead or behind
NEARBY = 10  # plays before and after, to see who is playing dummy half at that time
MIN_USUAL = 20  # looks needed before a team has a "usual"
THIRD = 68 / 3

CALLS = {
    "close": "run close to the ruck", "dummy": "run from dummy half", "left": "shift left", "right": "shift right",
    "attack": "attacking kick", "territory": "kick for territory",
}
TERRITORY = {"Clearing", "40/20 attempt"}
KICK_SIDES = {"kick left": "kick to the left", "kick middle": "kick to the middle", "kick right": "kick to the right"}
SIDES = ("left", "right")
# Every place in the team, by jersey. A replacement takes the place he mostly stands in.
MEN = {
    "full": (1, "fullback"), "rwing": (2, "right winger"), "rcentre": (3, "right centre"), "lcentre": (4, "left centre"),
    "lwing": (5, "left winger"), "five": (6, "five-eighth"), "half": (7, "halfback"), "prop8": (8, "left prop"),
    "hooker": (9, "hooker"), "prop10": (10, "right prop"), "lrow": (11, "left second-rower"),
    "rrow": (12, "right second-rower"), "lock": (13, "lock"),
}
FLOATERS = ("full", "five", "half", "prop8", "prop10", "lock")  # they may stand on either side of the ruck
PAIRS = list(combinations(FLOATERS, 2))
# Groups that work together: (name, the places in it, whether they stand close enough for their width to mean something)
UNITS = {
    "back three": ("back three", ("full", "rwing", "lwing"), False),
    "pivots": ("halves", ("five", "half"), True),
    "middles": ("middle forwards", ("prop8", "prop10", "lock"), True),
    "centres": ("centres", ("rcentre", "lcentre"), False),
    "second row": ("second-rowers", ("lrow", "rrow"), False),
    "left unit": ("left edge three", ("lrow", "lcentre", "lwing"), True),
    "right unit": ("right edge three", ("rrow", "rcentre", "rwing"), True),
    "forwards": ("forwards", ("prop8", "prop10", "lock", "lrow", "rrow"), False),
}
# Neighbours in the line, from left to right.
NEIGHBOURS = [("lwing", "lcentre"), ("lcentre", "lrow"), ("lrow", "five"), ("half", "rrow"), ("rrow", "rcentre"), ("rcentre", "rwing")]
RECENTLY = {
    "scored": "they scored a try", "conceded": "they conceded a try", "won ball": "the other team made an error",
    "lost ball": "they made an error", "won penalty": "they were given a penalty", "gave penalty": "they gave away a penalty",
    "break": "they broke the line", "broken": "their line was broken",
    "sub": "they brought a player on", "their sub": "the other team brought a player on",
}
SET_STARTS = {
    "Scrum": "a scrum", "Penalty": "a penalty", "Set restart": "a set restart", "Error": "an error by the other team",
    "Handover": "a handover", "Kick return": "a kick return", "Drop-out": "a drop-out", "20 m tap": "a 20 m tap",
    "Kick-off": "a kick-off", "40/20": "a 40/20",
}

DEPTHS = (("deep", "deeper"), ("flat", "flatter"))


def _levels(first, more):
    """[(what is added to the cue's key, the cut-off)]. The first cut-off adds nothing."""
    return [("", first), *((f" {limit}", limit) for limit in more)]


# Left and right are always from the view of the team with the ball.
CUES = {
    # the last play
    "fast": "after a fast play-the-ball", "slow": "after a slow play-the-ball",
    **{f"fast {limit}": f"after a play-the-ball under {limit} seconds" for limit in MORE_FAST},
    **{f"slow {limit}": f"after a play-the-ball of {limit} seconds or more" for limit in MORE_SLOW},
    **{f"big gain {limit}": f"after a gain of {limit} m or more" for limit in MORE_BIG},
    **{f"small gain {limit}": f"after a gain under {limit} m" for limit in MORE_SMALL},
    **{f"went {side} {limit}": f"when the last play went {limit} m or more to the {side}" for side in SIDES for limit in MORE_WENT},
    "was left": "after a shift left", "was right": "after a shift right", "was close": "after a run close to the ruck",
    **{f"twice {way}": f"after two {words} in a row"
       for way, words in (("left", "shifts left"), ("right", "shifts right"), ("close", "runs close to the ruck"))},
    "was shift": "after a shift either way", "went wide": f"when the last play went {WENT} m or more to one side",
    **{f"went {side}": f"when the last play went {WENT} m or more to the {side}" for side in SIDES},
    "big gain": f"after a gain of {BIG_GAIN} m or more", "small gain": f"after a gain under {SMALL_GAIN} m",
    "broke": "after a line break", "offload": "after an offload", "lone tackler": "after a one-man tackle",
    "many tacklers": "after a tackle by three or more",
    "back tackled": "when a back was the one tackled",
    **{f"carried {key}": f"after the {name} was tackled" for key, (_, name) in MEN.items()},
    # the match
    **{f"from {start}": f"in a set from {words}" for start, words in SET_STARTS.items()},
    "ahead": f"when they lead by more than {LEAD}", "behind": f"when they trail by more than {LEAD}",
    "closing": f"in the last {CLOSING // 60} minutes of a half",
    **{f"{event} {limit}": f"in the {limit // 60} minutes after {words}" for event, words in RECENTLY.items() for limit in RECENT},
    "defended": "after defending two or more sets in a row", "again": "when they have had two or more sets in a row",
    **{f"last set {way}": f"when they shifted {way} in their last set" for way in SIDES},
    **{f"sub {key}": f"when a replacement is playing {name}" for key, (_, name) in MEN.items()},
    # who is where in the attack
    "other dummy": "when someone other than the usual dummy half is there",
    **{f"{key} {side}": f"when the {MEN[key][1]} stands to the {side} of the ruck" for key in FLOATERS for side in SIDES},
    **{f"{key} more {side}{level}": f"when the {name} stands {limit} m or more further {side} than usual"
       for key, (_, name) in MEN.items() for side in SIDES for level, limit in _levels(MOVED, MORE_MOVED)},
    **{f"{key} {how}{level}": f"when the {name} stands {limit} m or more {words} than usual"
       for key, (_, name) in MEN.items() for how, words in DEPTHS for level, limit in _levels(DEEPER, MORE_DEEPER)},
    **{f"{key} away": f"when the {name} is well out of place" for key, (_, name) in MEN.items()},
    **{f"{key} moved": f"when the {name} stands further to one side than usual, either way" for key, (_, name) in MEN.items()},
    # how the attackers stand together
    **{f"{one} {two} left": f"when the {MEN[one][1]} and {MEN[two][1]} both stand to the left of the ruck" for one, two in PAIRS},
    **{f"{one} {two} right": f"when the {MEN[one][1]} and {MEN[two][1]} both stand to the right of the ruck" for one, two in PAIRS},
    **{f"{one} {two} together": f"when the {MEN[one][1]} and {MEN[two][1]} stand on the same side of the ruck" for one, two in PAIRS},
    **{f"{one} {two} split": f"when the {MEN[one][1]} and {MEN[two][1]} stand on opposite sides of the ruck" for one, two in PAIRS},
    **{f"{one} {two} beside": f"when the {MEN[one][1]} and {MEN[two][1]} stand within {BESIDE} m of each other" for one, two in PAIRS},
    **{f"{unit} {how}{level}": f"when the {name} stand {limit} m or more {words} than usual"
       for unit, (name, _, _) in UNITS.items() for how, words in DEPTHS
       for level, limit in _levels(UNIT_DEEPER, MORE_UNIT_DEEPER)},
    **{f"{unit} {side}{level}": f"when the {words} stand {limit} m or more further {side} than usual"
       for unit, (words, _, _) in UNITS.items() for side in SIDES for level, limit in _levels(UNIT_MOVED, MORE_UNIT_MOVED)},
    **{f"{one} {two} {how}{level}": f"when the {MEN[one][1]} and {MEN[two][1]} stand {limit} m or more {words} than usual"
       for one, two in NEIGHBOURS for how, words in (("gap", "further apart"), ("close", "closer together"))
       for level, limit in _levels(SPACING, MORE_SPACING)},
    **{f"their {one} {two} {how}{level}": f"when the defence's own {MEN[one][1]} and {MEN[two][1]} stand {limit} m or more {words} than usual"
       for one, two in NEIGHBOURS for how, words in (("gap", "further apart"), ("close", "closer together"))
       for level, limit in _levels(SPACING, MORE_SPACING)},
    **{f"{unit} moved": f"when the {words} stand further to one side than usual, either way"
       for unit, (words, _, _) in UNITS.items()},
    **{f"{unit} {how}": f"when the {words} stand {'further apart' if how == 'apart' else 'closer together'} than usual"
       for unit, (words, _, close) in UNITS.items() if close for how in ("apart", "bunched")},
    **{f"near {side}": f"when the closest player to dummy half stands on the {side}" for side in SIDES},
    **{f"{side} edge {how}": f"when the {side} edge stands {'deeper' if how == 'deep' else 'flatter'} than usual"
       for side in SIDES for how in ("deep", "flat")},
    **{f"extra {side}": f"when more players than usual line up on the {side}" for side in SIDES},
    "extra": "when more players than usual line up on one side, either way",
    "crowd": "when more players than usual stand near the ruck", "no crowd": "when fewer players than usual stand near the ruck",
    "spread": "when the attack is spread wider than usual", "tight": "when the attack is tighter than usual",
    # the defence
    **{f"short {side}": f"when the defence is a man shorter than usual on the {side}" for side in SIDES},
    "short": "when the defence is a man shorter than usual on either side",
    "gap": "when there is a bigger gap than usual in the defence on either side",
    "their full moved": "when the defending fullback stands further to one side than usual, either way",
    **{f"gap {side}": f"when there is a bigger gap than usual in the defence on the {side}" for side in SIDES},
    "few markers": "when there are fewer than two markers",
    "line back": "when the defence stands further back than usual", "line up": "when the defence stands closer than usual",
    **{f"their full {side}": f"when the defending fullback stands further {side} than usual" for side in SIDES},
    "their full deep": "when the defending fullback stands deeper than usual",
    "their full up": "when the defending fullback stands closer than usual",
    **{f"{side} back {how}": f"when the last defender on the {side} {words}"
       for side in SIDES for how, words in (("deep", "drops back"), ("up", "comes up"))},
}
# {a cue that ignores the side: its two sided versions}
EITHER = {
    "was shift": ("was left", "was right"), "went wide": ("went left", "went right"), "extra": ("extra left", "extra right"),
    "short": ("short left", "short right"), "gap": ("gap left", "gap right"),
    "their full moved": ("their full left", "their full right"),
    **{f"{key} moved": (f"{key} more left", f"{key} more right") for key in MEN},
    **{f"{unit} moved": (f"{unit} left", f"{unit} right") for unit in UNITS},
    **{f"{one} {two} together": (f"{one} {two} left", f"{one} {two} right") for one, two in PAIRS},
}
# Cues about how players stand together. One about a single player is easier to watch for.
TOGETHER = ({f"{one} {two} {how}" for one, two in PAIRS for how in ("left", "right", "together", "split", "beside")}
            | {f"{one} {two} {how}{level}" for one, two in NEIGHBOURS for how in ("gap", "close")
               for level, _ in _levels(SPACING, MORE_SPACING)}
            | {cue for cue in CUES for unit in UNITS if cue.startswith(f"{unit} ")})
# Those about the whole line or a unit in it, which stand out when many players move.
WHOLE = ({cue for cue in CUES for unit in UNITS if cue.startswith(f"{unit} ")}
         | {"spread", "tight", "crowd", "no crowd", "extra", "extra left", "extra right"}
         | {f"{side} edge {how}" for side in SIDES for how in ("deep", "flat")})
TOGETHER |= WHOLE
BACKS = {1, 2, 3, 4, 5, 6, 7}


def plain(cue):
    """A cue without its cut-off, so that cues which differ only in their cut-off read the same."""
    return cue.rstrip("0123456789.").rstrip() if cue.rpartition(" ")[2].replace(".", "").isdigit() else cue


def who_moves(cue):
    """The places in the attack that a cue is about."""
    unit = next((unit for unit in UNITS if cue.startswith(unit)), None)
    if unit:
        return UNITS[unit][1]
    if cue.startswith(("their", "carried", "sub")):
        return ()
    return tuple(word for word in cue.split() if word in MEN)


def pack(men):
    """{jersey: (x, y)} as text, to the nearest half metre: '7,43.5,20 9,40,12'."""
    return " ".join(f"{jersey},{round(2 * x) / 2:g},{round(2 * y) / 2:g}" for jersey, (x, y) in sorted(men.items()))


def unpack(text):
    return {int(jersey): (float(x), float(y)) for jersey, x, y in (man.split(",") for man in (text or "").split())}


def call_of(y, actions):
    """What the attack did with the ball. `actions` are its own passes, runs and kicks in order."""
    if not actions or (actions[0]["kind"] not in ("Dummy half", "Dummy-half run")):
        return None
    kick = next((a for a in actions if a["type"] == "kick"), None)
    if kick:
        return "territory" if kick["kind"] in TERRITORY else "attack"
    if actions[0]["type"] == "run":
        return "dummy"
    ends = []  # where each pass went, up to the first offload
    for action in actions:
        if action["type"] == "pass":
            if action["kind"] == "Offload":
                break
            if action["end_y"] is not None:
                ends.append(action["end_y"])
    # Any pass beyond the first receiver is a shift, however short. So is one long pass.
    across = ends[-1] - ends[0] if len(ends) > 1 else ends[0] - y if ends and abs(ends[0] - y) >= WIDE else 0
    return "left" if across < 0 else "right" if across > 0 else "close"


def usual_dummy_half(passers):
    """Who is playing dummy half at each play, given who did in every play of a team's match, in order.

    A replacement hooker is listed as an interchange player, so positions alone would not say.
    """
    found = []
    for number in range(len(passers)):
        near = passers[max(0, number - NEARBY):number + NEARBY + 1]
        found.append(max(near, key=near.count))
    return found


def third(y):
    return min(2, max(0, int(y / THIRD)))


def _places(men, usual_spots):
    """{jersey: the jersey of the place he fills} for one team in one match.

    `men` is {jersey: [(metres back, metres from the ruck)]} and `usual_spots` the team's usual ones for 1 to 13.
    """
    filled = {}
    for jersey, spots in men.items():
        if jersey <= 13 or not usual_spots:
            filled[jersey] = jersey
            continue
        back, across = (median(values) for values in zip(*spots))
        filled[jersey] = min(usual_spots, key=lambda place: abs(usual_spots[place][0] - back) + abs(usual_spots[place][1] - across))
    return filled


def _measures(x, y, men, facing):
    """Where both teams stood, in metres from the ruck. `men` is by place, `facing` by jersey."""
    found = {}
    for key, (jersey, _) in MEN.items():
        if jersey in men:
            found[key, "across"], found[key, "back"] = men[jersey][1] - y, x - men[jersey][0]
    for unit, (_, members, _) in UNITS.items():
        there = [men[MEN[key][0]] for key in members if MEN[key][0] in men]
        if len(there) == len(members):
            found[unit, "across"] = sum(spot[1] for spot in there) / len(there) - y
            found[unit, "back"] = x - sum(spot[0] for spot in there) / len(there)
            found[unit, "width"] = max(spot[1] for spot in there) - min(spot[1] for spot in there)
    for one, two in NEIGHBOURS:
        for who, there in (("", men), ("their ", facing)):
            first, second = MEN[one][0], MEN[two][0]
            if first in there and second in there:
                found[f"{who}{one} {two}", "space"] = abs(there[first][1] - there[second][1])
    spots = list(men.values())
    for side, sign in (("left", -1), ("right", 1)):
        edge = [x - spot[0] for spot in spots if sign * (spot[1] - y) > 10]
        if edge:
            found[side, "back"] = sum(edge) / len(edge)
    found["extra", "across"] = sum((spot[1] > y + 3) - (spot[1] < y - 3) for spot in spots)
    found["near ruck", "men"] = sum(abs(spot[1] - y) <= 10 for spot in spots)
    found["line", "width"] = max(spot[1] for spot in spots) - min(spot[1] for spot in spots)
    beside = [spot[1] - y for spot in spots if 2 < abs(spot[1] - y)]
    if beside:
        found["nearest", "side"] = min(beside, key=abs)

    if len(facing) < 11:
        return found
    markers = [spot for spot in facing.values() if abs(spot[0] - x) <= MARKER and abs(spot[1] - y) <= MARKER + 1]
    found["markers", "men"] = len(markers)
    line = sorted((spot[1], spot[0] - x) for spot in facing.values() if MARKER < spot[0] - x <= IN_LINE)
    if len(line) >= 6:
        found["line up", "back"] = median(back for _, back in line)
        for side, sign in (("left", -1), ("right", 1)):
            there = [across for across, _ in line if sign * (across - y) > 0]
            ours = sum(sign * (spot[1] - y) > 3 for spot in spots)
            found[side, "short"] = ours - len(there)
            gaps = [after - before for before, after in zip(there, there[1:])]
            if gaps:
                found[side, "gap"] = max(gaps)
    for side, pick in (("left", min), ("right", max)):
        found[side, "winger"] = pick(facing.values(), key=lambda spot: spot[1])[0] - x
    if 1 in facing:
        found["their full", "across"], found["their full", "back"] = facing[1][1] - y, facing[1][0] - x
    return found


def _usual(pairs):
    """The usual measure for any ruck: a straight line through [(metres across the field, measure)].

    Its height is the median, so that something a team does a third of the time does not become its usual.
    """
    middle, average = (sum(values) / len(pairs) for values in zip(*pairs))
    spread = sum((y - middle) ** 2 for y, _ in pairs)
    slope = sum((y - middle) * (value - average) for y, value in pairs) / spread if spread else 0
    return median(value - slope * y for y, value in pairs), slope


def _position_cues(now, y, usual):
    def off(*key):
        """How far a measure is from this team's usual for a ruck here, or 0 when there is no usual."""
        if key not in now or key not in usual:
            return 0
        start, slope = usual[key]
        return now[key] - start - slope * y

    cues = set()

    def compare(amount, limit, more, less, *others):
        for level, cut in _levels(limit, others):
            if abs(amount) >= cut:
                cues.add((more if amount > 0 else less) + level)

    for key in MEN:
        if key in FLOATERS and abs(now.get((key, "across"), 0)) > ASIDE:
            cues.add(f"{key} {'left' if now[key, 'across'] < 0 else 'right'}")
        across, back = off(key, "across"), off(key, "back")
        compare(across, MOVED, f"{key} more right", f"{key} more left", *MORE_MOVED)
        compare(back, DEEPER, f"{key} deep", f"{key} flat", *MORE_DEEPER)
        if abs(across) >= FAR_ACROSS or abs(back) >= FAR_BACK:
            cues.add(f"{key} away")
    for one, two in PAIRS:
        if (one, "across") in now and (two, "across") in now:
            first, second = now[one, "across"], now[two, "across"]
            cues.add(f"{one} {two} {'left' if max(first, second) < 0 else 'right' if min(first, second) > 0 else 'split'}")
            if abs(first - second) <= BESIDE and abs(now[one, "back"] - now[two, "back"]) <= BESIDE:
                cues.add(f"{one} {two} beside")
    for unit, (_, _, close) in UNITS.items():
        compare(off(unit, "across"), UNIT_MOVED, f"{unit} right", f"{unit} left", *MORE_UNIT_MOVED)
        compare(off(unit, "back"), UNIT_DEEPER, f"{unit} deep", f"{unit} flat", *MORE_UNIT_DEEPER)
        if close:
            compare(off(unit, "width"), UNIT_WIDER, f"{unit} apart", f"{unit} bunched")
    for one, two in NEIGHBOURS:
        for pair in (f"{one} {two}", f"their {one} {two}"):
            compare(off(pair, "space"), SPACING, f"{pair} gap", f"{pair} close", *MORE_SPACING)
    if ("nearest", "side") in now:
        cues.add("near left" if now["nearest", "side"] < 0 else "near right")
    for side in SIDES:
        compare(off(side, "back"), EDGE_DEEPER, f"{side} edge deep", f"{side} edge flat")
        compare(off(side, "winger"), DROPPED, f"{side} back deep", f"{side} back up")
        if off(side, "short") >= 1:
            cues.add(f"short {side}")
        if off(side, "gap") >= GAP:
            cues.add(f"gap {side}")
    compare(off("extra", "across"), EXTRA_MEN, "extra right", "extra left")
    compare(off("near ruck", "men"), EXTRA_MEN, "crowd", "no crowd")
    compare(off("line", "width"), SPREAD, "spread", "tight")
    compare(off("line up", "back"), DEEPER, "line back", "line up")
    compare(off("their full", "across"), FAR_ACROSS, "their full right", "their full left")
    compare(off("their full", "back"), DROPPED, "their full deep", "their full up")
    if now.get(("markers", "men"), 2) < 2:
        cues.add("few markers")
    return cues


def add_looks(db):
    """Fill the looks table. Runs at the end of an import."""
    moves = defaultdict(list)
    for play_id, *move in db.execute(
            "SELECT a.play_id, a.type, a.kind, a.player_id, a.end_y FROM play_actions a JOIN plays p USING (play_id)"
            " WHERE a.team_id = p.team_id AND a.type IN ('pass', 'run', 'kick') ORDER BY a.play_id, a.number"):
        moves[play_id].append(dict(zip(("type", "kind", "player_id", "end_y"), move)))
    carried = dict(db.execute("SELECT play_id, player_id FROM play_actions WHERE type = 'ruck' ORDER BY number"))
    tacklers = dict(db.execute(
        "SELECT play_id, COUNT(*) FROM play_actions WHERE type = 'tackle' AND outcome = 'Made' GROUP BY play_id"))
    jerseys = {(match_id, player_id): jersey for match_id, player_id, jersey in db.execute(
        "SELECT match_id, player_id, jersey FROM player_match_stats")}
    stood = {play_id: (unpack(attack), unpack(defence))
             for play_id, attack, defence in db.execute("SELECT play_id, attack, defence FROM formations")}

    # Which place each man fills in each match, from where he stands.
    spots, team_spots = defaultdict(lambda: defaultdict(list)), defaultdict(lambda: defaultdict(list))
    for play_id, match_id, team_id, x, y in db.execute("SELECT play_id, match_id, team_id, x, y FROM plays"):
        for jersey, spot in stood.get(play_id, ({}, {}))[0].items() if x is not None and y is not None else ():
            spots[match_id, team_id][jersey].append((x - spot[0], spot[1] - y))
            if jersey <= 13:
                team_spots[team_id][jersey].append((x - spot[0], spot[1] - y))
    team_spots = {team_id: {jersey: tuple(median(values) for values in zip(*found)) for jersey, found in men.items()}
                  for team_id, men in team_spots.items()}
    places = {key: _places(men, team_spots.get(key[1])) for key, men in spots.items()}

    passers = defaultdict(list)  # {(match, team): [(play, who passed or ran from dummy half)]}
    for play_id, match_id, team_id in db.execute("SELECT play_id, match_id, team_id FROM plays ORDER BY match_id, number"):
        if moves[play_id] and moves[play_id][0]["kind"] in ("Dummy half", "Dummy-half run"):
            passers[match_id, team_id].append((play_id, moves[play_id][0]["player_id"]))
    stand_ins = set()
    for listed in passers.values():
        regulars = usual_dummy_half([player for _, player in listed])
        stand_ins |= {play_id for (play_id, player), regular in zip(listed, regulars) if player != regular}

    events, sets = _events(db), _sets(db, moves)
    looks, measured, before, last_call = [], {}, None, None
    for play in db.execute(
            "SELECT play_id, match_id, team_id, set_number, set_start, tackle, clock, score_for, score_against, x, y,"
            " end_x, end_y, line_break, ruck_before FROM plays ORDER BY match_id, number"):
        (play_id, match_id, team_id, set_number, set_start, tackle, clock, ahead, behind, x, y,
         end_x, end_y, line_break, ruck) = play
        actions, place = moves[play_id], places.get((match_id, team_id), {})
        this_set = match_id, set_number, team_id
        if not before or before["set"] != this_set:
            before = last_call = None
        call = call_of(y, actions) if y is not None else None
        if call and tackle is not None and x is not None:
            cues = {"other dummy"} if play_id in stand_ins else set()
            if ruck is not None:
                cues |= {"fast"} if ruck < FAST_RUCK else {"slow"} if ruck >= SLOW_RUCK else set()
                cues |= {f"fast {limit}" for limit in MORE_FAST if ruck < limit} | {f"slow {limit}" for limit in MORE_SLOW if ruck >= limit}
            if set_start in SET_STARTS:
                cues.add(f"from {set_start}")
            if ahead is not None and behind is not None and abs(ahead - behind) > LEAD:
                cues.add("ahead" if ahead > behind else "behind")
            for event, at in events[match_id]:
                if at > clock or event[1] != team_id:
                    continue
                cues |= {f"{event[0]} {limit}" for limit in RECENT if clock - at <= limit}
            cues |= sets[match_id, set_number, team_id]
            if clock % 2400 >= 2400 - CLOSING:
                cues.add("closing")
            if before:
                cues |= before["cues"]
                if before["call"] in ("left", "right", "close") and before["call"] == last_call:
                    cues.add(f"twice {last_call}")
            men, facing = stood.get(play_id, ({}, {}))
            if men:
                by_place = {}
                for jersey in sorted(men, reverse=True):  # a starter keeps his own place
                    by_place[place.get(jersey, jersey)] = men[jersey]
                filled = {place.get(jersey, jersey): jersey for jersey in sorted(men, reverse=True)}
                cues |= {f"sub {key}" for key, (jersey, _) in MEN.items() if filled.get(jersey, jersey) != jersey}
                measured[play_id] = (team_id, third(y)), y, _measures(x, y, by_place, facing)
            kick = next((a for a in actions if a["type"] == "kick"), None)
            side = None
            if kick and kick["end_y"] is not None:
                side = ("kick left", "kick middle", "kick right")[third(kick["end_y"])]
            looks.append((play_id, call, kick["kind"] if kick else None, side, cues))
        last_call = before and before["call"]
        before = {"set": this_set, "call": call, "cues": _after(
            call, None if end_x is None or x is None else end_x - x, None if end_y is None or y is None else end_y - y,
            line_break, any(action["kind"] == "Offload" for action in actions), tacklers.get(play_id),
            place.get(jerseys.get((match_id, carried.get(play_id))), jerseys.get((match_id, carried.get(play_id)))))}

    seen = defaultdict(lambda: defaultdict(list))
    for where, y, now in measured.values():
        for key, value in now.items():
            seen[where][key].append((y, value))
    usual = {where: {key: _usual(pairs) for key, pairs in found.items() if len(pairs) >= MIN_USUAL}
             for where, found in seen.items()}
    db.executemany("INSERT INTO looks VALUES (?, ?, ?, ?, ?)", [
        (play_id, call, kind, side, "|".join(sorted(_either(
            cues | (_position_cues(measured[play_id][2], measured[play_id][1], usual[measured[play_id][0]])
                    if play_id in measured else set())))))
        for play_id, call, kind, side, cues in looks])


def _events(db):
    """{match: [((what happened, which team it is a cue for), second)]}."""
    sides = {match_id: (home, away) for match_id, home, away in db.execute("SELECT match_id, home_team_id, away_team_id FROM matches")}
    events = defaultdict(list)

    def add(match_id, clock, team_id, ours, theirs):
        home, away = sides[match_id]
        events[match_id] += [((ours, team_id), clock), ((theirs, away if team_id == home else home), clock)]
    for match_id, team_id, clock, result, line_break in db.execute(
            "SELECT match_id, team_id, clock, result, line_break FROM plays WHERE result = 'Try' OR line_break"):
        if result == "Try":
            add(match_id, clock + 1, team_id, "scored", "conceded")
        if line_break:
            add(match_id, clock + 1, team_id, "break", "broken")
    for match_id, team_id, clock, kind in db.execute(
            "SELECT p.match_id, a.team_id, p.clock, a.type FROM play_actions a JOIN plays p USING (play_id)"
            " WHERE a.type IN ('error', 'penalty')"):
        add(match_id, clock + 1, team_id, *(("lost ball", "won ball") if kind == "error" else ("gave penalty", "won penalty")))
    for match_id, team_id, clock in db.execute(
            "SELECT s.match_id, t.team_id, s.seconds_on FROM spells s JOIN player_match_stats t USING (match_id, player_id)"
            " WHERE s.seconds_on > 0"):
        add(match_id, clock, team_id, "sub", "their sub")
    return events


def _sets(db, moves):
    """{(match, set, team): cues that hold for the whole set}, from the sets before it."""
    found, last, calls = defaultdict(set), {}, defaultdict(set)
    order = db.execute("SELECT match_id, set_number, team_id, y, play_id FROM plays ORDER BY match_id, number").fetchall()
    for match_id, number, team_id, y, play_id in order:
        this = match_id, number, team_id
        if this not in found:
            previous, runs = last.get(match_id, (None, 0))
            row = runs + 1 if previous == team_id else 1
            found[this] = {"again"} if row >= 2 else {"defended"} if previous != team_id and runs >= 2 else set()
            found[this] |= {f"last set {way}" for way in calls.pop((match_id, team_id), ())}
            last[match_id] = team_id, row
        call = call_of(y, moves[play_id]) if y is not None else None
        if call in SIDES:
            calls[match_id, team_id].add(call)
    return found


def _either(cues):
    """The cues, with those that ignore the side added."""
    return cues | {cue for cue, sided in EITHER.items() if not cues.isdisjoint(sided)}


def _after(call, gain, across, line_break, offload, tacklers, carrier):
    """The cues that a play leaves for the next one in the set."""
    cues = {f"was {call}"} if call in ("left", "right", "close") else set()
    if gain is not None:
        cues |= {"big gain"} if gain >= BIG_GAIN else {"small gain"} if gain < SMALL_GAIN else set()
        cues |= {f"big gain {limit}" for limit in MORE_BIG if gain >= limit}
        cues |= {f"small gain {limit}" for limit in MORE_SMALL if gain < limit}
    if across is not None:
        cues |= {f"went {'left' if across < 0 else 'right'}{level}" for level, limit in _levels(WENT, MORE_WENT) if abs(across) >= limit}
    if line_break:
        cues.add("broke")
    if offload:
        cues.add("offload")
    if tacklers:
        cues |= {"lone tackler"} if tacklers == 1 else {"many tacklers"} if tacklers >= 3 else set()
    if carrier in BACKS:
        cues.add("back tackled")
    return cues | {f"carried {key}" for key, (jersey, _) in MEN.items() if jersey == carrier}


def from_tracks(folder, data):
    """Rows for formations.csv, read from a match simulator or GPS export in `folder`/tracks.

    Each match is one .npz file: `positions` [frame, slot, x or y] in centimetres from the
    home team's view, `players` [frame, slot] as places in `player_ids`, and `hz`.
    """
    import numpy as np  # only needed here, so the website runs without it

    matches = {row["match_id"]: row for row in data["matches"]}
    jersey = {(row["match_id"], row["player_id"]): (row["team_id"], row["jersey"]) for row in data["player_match_stats"]}
    plays, first = defaultdict(list), {}
    for row in data["plays"]:
        plays[row["match_id"]].append(row)
    teams = {row["play_id"]: row["team_id"] for row in data["plays"]}
    for action in sorted(data["play_actions"], key=lambda row: row["number"]):
        if action["type"] in ("pass", "run", "kick") and action["team_id"] == teams.get(action["play_id"]):
            first.setdefault(action["play_id"], action)
    rows = []
    for match_id, found in plays.items():
        path = folder / "tracks" / f"{match_id}.npz"
        if not path.exists() or match_id not in matches:
            continue
        with np.load(path) as tracks:
            spots, slots, ids, hz = (tracks[name] for name in ("positions", "players", "player_ids", "hz"))
        for play in found:
            action = first.get(play["play_id"])
            if not action or action["clock"] is None or action["kind"] not in ("Dummy half", "Dummy-half run"):
                continue
            frame = min(max(0, round((action["clock"] - MOMENT) * int(hz))), len(spots) - 1)
            sides = {}
            for slot, (x, y) in enumerate(spots[frame].tolist()):
                if x == -32768:
                    continue
                team_id, number = jersey.get((match_id, str(ids[slots[frame, slot]])), (None, None))
                if number is None:
                    continue
                x, y = x / 100, y / 100
                if play["team_id"] != matches[match_id]["home_team_id"]:
                    x, y = 100 - x, 68 - y
                sides.setdefault(team_id == play["team_id"], {})[number] = x, y
            rows.append({"play_id": play["play_id"], "attack": pack(sides.get(True, {})),
                         "defence": pack(sides.get(False, {})), "_where": path.name})
    return rows
