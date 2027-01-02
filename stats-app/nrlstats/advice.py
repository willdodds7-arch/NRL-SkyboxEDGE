"""What a coach could try because of a trend. These are ideas to check on video, not findings:
the numbers say what happens, never what will work.

Each idea has two sides: for a team that is about to play them, and for the team itself.
"""

from .actions import ACTIONS
from .wording import people, situation

# (type, dimension of a share, or None for all of them): (when it happens more, when it happens less).
# Each is (to play them, if it is your team). {what} is the plays in words and {who} the position.
SHARES = {
    ("kick", "kind"): (("Rehearse defusing {what} in the week, with the players who will be under them.",
                        "Teams will prepare for {what}. Have a second kick from the same set-up."),
                       ("Expect fewer {what}, so place your back three for what they kick instead.",
                        "Teams can stop planning for {what}. A few would keep them guessing.")),
    ("run", "kind"): (("Set the defensive line for {what} first, and rehearse it at game speed.",
                       "Teams will load up for {what}. Practise the pass that comes off the same shape."),
                      ("Spend less of the week on {what}.", "Check whether {what} are left out on purpose.")),
    ("pass", "kind"): (("Decide who shuts down {what}, and rehearse it.", "Teams will look for {what}. Have a second option."),
                       ("Spend less of the week on {what}.", "Check whether {what} are left out on purpose.")),
    ("error", "kind"): (("Put pressure on where these happen. They come from {what}.",
                         "Train the skill at game speed and when tired, with the players below."),
                        ("Do not count on {what} to give you the ball.", "This is a strength. Keep doing what you do here.")),
    ("penalty", "kind"): (("Play fast and direct early, and see if they give the same penalties away.",
                           "Go through the plays below with the players who gave them away."),
                          ("Do not count on penalties {what}.", "This is a strength. Keep doing what you do here.")),
    ("error", "role"): (("Put pressure on {who}, by kicking to them and tackling hard.",
                         "Train catching and carrying at game speed with {who}."), None),
    ("penalty", "role"): (("Run at {who}, and see if they give penalties away.",
                           "Go through the plays below with {who}."), None),
    ("kick", "receiver"): (("Work with {who} under the high ball, as most kicks go to them.",
                            "Teams will have {who} ready. Kick somewhere else at times."),
                           ("They kick away from {who}, so have the others ready to catch.",
                            "Check whether this is on purpose.")),
    ("kick", "place"): (("Have your back three ready {what}.", "Vary where you kick, so teams cannot wait there."),
                        ("They rarely kick {what}, so cover the rest of the field first.",
                         "A few kicks there would hold their back three.")),
    ("kick", "contested"): (("Their chasers arrive with the ball, so put a second player at the catch.",
                             "This puts catchers under pressure. Practise winning the loose ball."),
                            ("Their chasers arrive late, so your catcher can run it back.",
                             "Longer hang time would let more chasers arrive.")),
    ("error", "place"): (("Put pressure on them {what}.", "Go through the plays below with the players in them."), None),
    ("penalty", "place"): (("Play fast {what}, and see if they give penalties away.",
                            "Go through the plays below with the players in them."), None),
    ("any", "tackle"): (("Be ready for it {what}.", "Teams will see it coming {what}. Vary when you do it."),
                        ("They rarely do this {what}. Plan for what they do instead.", "Check whether this is on purpose.")),
    ("any", "role"): (("Give {who} less time. Decide who pressures them on every play.",
                       "Teams will aim at {who}. Have someone else ready to do this job."),
                      ("Do not overcommit to {who}. The ball is going elsewhere.",
                       "Check whether {who} should be more involved.")),
    ("any", "place"): (("Expect it {what}. Have numbers there early, and rehearse against their shape.",
                        "Teams will load up there. Show the same shape and go the other way."),
                       ("They come here less, so your numbers can go elsewhere.",
                        "Teams can leave this part lightly guarded. A few plays there would hold them.")),
}
# How well it goes, by whether that is good for the team.
WINS = ("Regathered", "Try", "Forced drop-out", "40/20", "Knocked on by them")
GOES_WELL = ("This is where they hurt teams. Plan how to deny it.", "This works. Look for ways to get here more often.")
GOES_BADLY = ("Plan plays that put them here, and be ready for what comes from it.",
              "Start here in training. Go through the plays below with the players in them.")
STRENGTH = "This is a strength. Keep doing what you do here."
RESULTS = {  # (type, whether it goes well), where something plainer can be said
    ("error", False): ("Put them here more often, and be ready for the loose ball.", GOES_BADLY[1]),
    ("pass", False): ("Put them here more often, and be ready for the loose ball.", GOES_BADLY[1]),
    ("error", True): ("Do not count on a loose ball here.", STRENGTH),
    ("pass", True): ("Do not count on a loose ball here.", STRENGTH),
    ("tackle", False): ("Run at them here. This is where they miss.", GOES_BADLY[1]),
    ("tackle", True): ("They are hard to get past here. Attack them somewhere else.", STRENGTH),
    ("ruck", False): ("Expect slower ball here, so your line has time to set and move up.",
                      "Work on finding the front and getting up quickly, with the players below."),
    ("ruck", True): ("Expect quick ball here. Get your line back early and be ready to move.", STRENGTH),
}
# Averages where more is good for the team. The others are only a style.
MORE_IS_GOOD = {"gained", "after", "before", "room", "metres", "line_speed"}
_GO_WIDE = ("They move the ball wide here. Keep numbers on your edges.", "Teams will drift out early. Keep a runner coming back inside.")
_GO_CLOSE = ("They stay close to the ruck here. Load up in the middle.", "Teams will crowd the middle. Try the edges more.")
_WEAK_RUNS = ("Fewer tacklers can hold them here, so keep numbers in the line.", "Look at the plays below for depth, speed and support.")
_FEW_RESTS = ("They get little rest. Test them late in the game.", "Check how they hold up late in the game.")
_MORE_RESTS = ("Fresh legs come on early. Expect a lift then.", "Check that you have changes left for the end.")
AVERAGES = {  # (when it is higher, when it is lower)
    "gained": (GOES_WELL, _WEAK_RUNS), "after": (GOES_WELL, _WEAK_RUNS), "before": (GOES_WELL, _WEAK_RUNS),
    "metres": (GOES_WELL, _WEAK_RUNS),
    "room": (("They have time on the ball here. Get pressure there sooner.", "This is a strength. Keep doing what you do here."),
             ("They are crowded here. Rush up on them.", "Stand deeper here, or move the ball sooner.")),
    "wait": (("They take their time here. Get pressure on the kicker.", "Teams can reach your kicker. Practise a quicker one."),
             ("They kick quickly here. Have your back three set early.", "Teams will drop back early. Have a run ready instead.")),
    "tempo": (("They play slowly here, so your line has time to set.", "Practise getting to the next play sooner."),
              ("They play fast here. Get your line back early.", "Teams will try to slow you down. Be ready for it.")),
    "passes": (_GO_WIDE, _GO_CLOSE), "across": (_GO_WIDE, _GO_CLOSE),
    "line_speed": (("Stand deeper and use short passes, as their line comes up fast.", "This is a strength. Keep it late in games."),
                   ("You will have time on the ball. Pass earlier and wider.", "Work on coming up together, sooner.")),
    "line_width": (("Look for gaps close to the ruck, as their line spreads wide.", "Check the gaps near the ruck."),
                   ("Get the ball wide early, as their line is narrow.", "Check who covers the edges.")),
    "hang": (("Your catchers will have company, so put a second player at the ball.", "Send more chasers, as they have time to arrive."),
             ("The ball comes down early. Your catchers must be set sooner.", "Longer hang time would let more chasers arrive.")),
    "first": (_FEW_RESTS, _MORE_RESTS),
}
AGAINST = {  # for what other teams do in games against this team
    "well": ("Other teams do well at this against them. Copy it.", "Teams get this from you. Plan how to take it away."),
    "badly": ("Other teams struggle with this against them. Have another plan.", "This is a strength. Keep it."),
    "more": ("Other teams do more of this against them. Find out why on video, then decide if you should too.",
             "Teams choose this against you. Expect it, and rehearse it."),
    "less": ("Other teams do less of this against them. Find out why on video before you rely on it.",
             "Teams avoid this against you. Expect something else."),
}


def advise(finding, kind):
    """(to play them, if it is your team), or None when there is nothing useful to say: for an
    early sign, for all teams together, and for things that no idea here fits."""
    if finding.label == "Early sign" or not finding.team:
        return None
    up, good = finding.gap > 0, _is_good(finding, kind)
    if finding.against:
        if good is None and not (finding.is_share or finding.per) or finding.dimension == "start":
            return None
        return AGAINST[("more" if up else "less") if good is None else "well" if good else "badly"]
    if finding.average:
        return AVERAGES.get(finding.average.key, (None, None))[0 if up else 1]
    if good is not None and not finding.per:
        return RESULTS.get((kind, good), GOES_WELL if good else GOES_BADLY)
    if finding.of_sets:
        return None
    name, value = finding.dimension or "kind", finding.value
    if name == "contested":
        up, value = up == (value == "Contested"), "Contested"
    group = "role" if name in ("position", "receiver") else "place" if name in ("side", "area", "origin") else name
    ideas = next((SHARES[key] for key in ((kind, name), (kind, group), ("any", group)) if key in SHARES), (None, None))
    idea = ideas[0 if up else 1]
    what = situation(name, value) if value else ACTIONS[kind].label.lower()
    who = "the " + people(value.lower()) if group == "role" else ""
    return idea and tuple(words.format(what=what, who=who) for words in idea)


def _is_good(finding, kind):
    """Whether the gap is good for the players it is about, or None when it is only a choice."""
    up = finding.gap > 0
    if finding.average:
        return up if finding.average.key in MORE_IS_GOOD else None
    if finding.of_sets:
        return up == (finding.value == "Try") if finding.value in ("Try", "Error", "Touch") else None
    if finding.dimension == "outcome" and finding.is_share:
        # One way for it to end well. Fewer of those may only mean more of another.
        return True if up and kind == "kick" and finding.value in WINS else None
    if kind == "error" and not finding.is_share or kind == "penalty" and finding.per:
        return not up
    if finding.is_share or finding.per:
        return None
    return not up if kind == "ruck" else up == ACTIONS[kind].marked_is_good
