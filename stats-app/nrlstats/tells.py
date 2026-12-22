"""Finds tells: things seen before the ball moves that give away what a team does next.

THE RULES follow the project spec's section "Tells and anti-strat".

- A cue must make one choice MORE likely, in matched situations: the same tackle, part of
  the field and side of the field. So a cue that is only common on the last tackle does not
  look like a sign of a kick.
- The shift must be the team's own. If the cue moves the other teams' choice about as much,
  it is how the game works, and it is left out.
- A POSSIBLE TELL has MIN_PLAYS plays with and without the cue, in MIN_GAMES games each, and
  a shift that is big enough and that luck would rarely produce. The choice must also follow
  the cue at least MIN_RATE of the time.
- A TELL also has TREND_PLAYS plays each way and TELL_GAMES games, passes a much harder luck test because so many
  cues are tried, and keeps its direction whichever single game is removed.
- A PROVEN TELL already stood out in the first two thirds of the rounds. In the later rounds,
  betting on it came off more often than the team's usual rate, by more than luck.

- A STOPPED TELL was a tell, but from some round on the cue has been rare or has told little.
  It is ranked below live tells and comes with no response.

- A tell may START partway through a season. It is then judged on the games since, and dated.

Each tell is named by the situation that explains it best: if a cue says little outside
tackles 3 to 5, the page says tackles 3 to 5. When a cue points to both kinds of kick, it is one tell, for a kick.

When a cue points the same way on either side of the ruck, it is one tell for both sides.

When several cues say about as much, the card leads with the easiest to spot: a group of players when
three or more of them move, and one player when it is only one or two. A cue that
says little once the plays with a surer cue are set aside is only an echo of it, and is left out.

Whole games are the unit for judging luck, because plays in one game are alike.
Cues that appear together and point to the same choice are one tell, told once.
"""

import json
from collections import Counter, defaultdict
from dataclasses import asdict, dataclass, field, replace
from math import sqrt

from .findings import MIN_PLAYS, TREND_PLAYS, smallest_gap
from .insights import MIN_GAMES
from .looks import CALLS, CUES, EITHER, KICK_SIDES, TOGETHER, WHOLE, plain, third, who_moves

LUCK_POSSIBLE = 3.0902  # normal quantile for 1 in 500, both ways
LUCK_TELL = 4.4172  # for 1 in 100,000, because the search makes about 27,000 comparisons for each team
LUCK_EARLY = 3.4808  # for 1 in 2,000, on part of a season, once the whole of it has shown the tell
LUCK_LATER = 1.6449  # for 1 in 20, one way, on the single tell being checked
MIN_RATE = 0.10  # a choice rarer than this after the cue is not worth a defender's bet
TELL_GAMES = 10  # fewer than this and luck cannot be judged well enough to call it a tell
MIN_CALLS = 20  # later plays with the cue before a tell can be proven
EARLY_PART = 2 / 3  # of the rounds
OVERLAP = 0.5  # of the smaller group of plays, for two cues to be one tell
LEAST_LIVE, LEAST_QUIET = 6, 4  # games with the tell and without it, for a tell that started or stopped
LUCK_CHANGED = 3.4808  # for 1 in 2,000, because several rounds are tried
FADED = 0.25  # of its old strength or old frequency: the most a stopped tell, or one outside its situation, can keep
LUCK_NARROW = 2.5758  # for 1 in 100, that a cue says more inside a situation than outside
# With team names shuffled between games, so that nothing found is real.
SIMPLER = 0.75  # of the strength of the surest cue, for a simpler one to be named instead
MANY = 3  # players moving together, for a cue about the group to be easier to spot
ECHO = 0.5  # of its shift: what a cue must keep without the plays that show a surer one
FALSE_TELLS = "420 team seasons gave 6 false tells and 4 false stopped tells"
LABELS = ["Proven tell", "Tell", "Stopped tell", "Possible tell"]
LIVE = LABELS[:2]

SITUATIONS = {
    "any": ("on any tackle", lambda play: True),
    "early": ("on tackles 1 to 3", lambda play: play.tackle <= 3),
    "middle": ("on tackles 3 and 4", lambda play: play.tackle in (3, 4)),
    "late": ("on tackles 4 and 5", lambda play: play.tackle in (4, 5)),
    "last": ("on the last tackle", lambda play: play.tackle == 6),
    "own half": ("in their own half", lambda play: play.x < 50),
    "their half": ("in the other half", lambda play: play.x >= 50),
    "close": ("within 20 m of the line", lambda play: play.x >= 80),
}
KICK_KINDS = {"Bomb": "bomb", "Grubber": "grubber", "Crossfield": "crossfield kick", "Chip": "chip",
              "Clearing": "clearing kick", "40/20 attempt": "40/20 attempt"}
# What is being chosen: every play, then the kind and the direction of a kick once they do kick.
KICKS = {"attack", "territory"}
SEARCHED = list(SITUATIONS)
# Every run of tackles, to name the ones a tell is found on. Those that are searched keep their names.
RUNS = {("early", 1, 3): "early", ("middle", 3, 4): "middle", ("late", 4, 5): "late", ("last", 6, 6): "last", ("any", 1, 6): "any"}
RUNS = {(first, last): name for (_, first, last), name in RUNS.items()}
for first in range(1, 7):
    for last in range(first, 7):
        if (first, last) not in RUNS:
            RUNS[first, last] = f"{first}-{last}"
            words = f"on tackle {first}" if first == last else f"on tackles {first} {'and' if last == first + 1 else 'to'} {last}"
            SITUATIONS[f"{first}-{last}"] = words, lambda play, first=first, last=last: first <= play.tackle <= last
QUESTIONS = {"call": {**CALLS, "kick": "kick"}, "kind": KICK_KINDS, "side": KICK_SIDES}


@dataclass(slots=True)
class Play:
    play_id: str
    match_id: str
    round: int
    team: str
    tackle: int
    x: float
    y: float
    worth: float | None  # points gained or lost by the play
    cues: frozenset
    call: str
    kind: str | None
    side: str | None
    place: tuple = ()

    def __post_init__(self):
        self.place = self.tackle, 0 if self.x < 30 else 1 if self.x < 60 else 2 if self.x < 80 else 3, third(self.y)


@dataclass(frozen=True)
class Tell:
    team: str
    question: str
    situation: str
    cue: str
    choice: str
    seen: tuple  # (times it was followed by the choice, plays, games) with the cue
    usual: tuple  # the same without it, in the same situations
    rate: float
    usual_rate: float  # without the cue, weighted to the situations the cue was seen in
    strength: float  # how far past luck, in standard errors
    others: tuple | None  # the other teams' two rates
    label: str
    started: int | None = None  # the first round it was seen in, if that was partway through
    stopped: int | None = None  # the first round of the games since it stopped
    later: tuple | None = None  # (times right, plays, times expected at the usual rate, times right by guessing the usual play)
    also: tuple = field(default=())  # other cues that go with it

    @property
    def shift(self):
        return self.rate - self.usual_rate

    @property
    def key(self):
        return self.situation, self.cue, self.choice


def load(db, season, first_round, last_round):
    return [Play(play_id, match_id, round_, team, tackle, x, y, None if after is None or worth is None else after - worth,
                 frozenset(filter(None, cues.split("|"))), call, kind, side)
            for play_id, match_id, round_, team, tackle, x, y, worth, after, cues, call, kind, side in db.execute(
                "SELECT p.play_id, p.match_id, m.round, p.team_id, p.tackle, p.x, p.y, p.worth, p.worth_after,"
                " l.cues, l.call, l.kick_kind, l.kick_side"
                " FROM looks l JOIN plays p USING (play_id) JOIN matches m USING (match_id)"
                " WHERE m.season = ? AND m.round BETWEEN ? AND ? ORDER BY m.round, p.match_id, p.number",
                [season, first_round, last_round])]


def _needed(z, freedom):
    """The t quantile that matches a normal quantile, by Hill's expansion."""
    if freedom < 3:
        return float("inf")
    return z + (z ** 3 + z) / (4 * freedom) + (5 * z ** 5 + 16 * z ** 3 + 3 * z) / (96 * freedom ** 2) \
        + (3 * z ** 7 + 19 * z ** 5 + 17 * z ** 3 - 15 * z) / (384 * freedom ** 3)


def _names(choice):
    """What a choice counts as: an attacking kick is also a kick."""
    return (choice, "kick") if choice in KICKS else (choice,)


def _parts(choice):
    return KICKS if choice == "kick" else (choice,)


def is_choice(made, choice):
    """Whether what they did counts as this choice."""
    return choice in _names(made)


def _by_place(plays):
    places = defaultdict(list)
    for play in plays:
        places[play.place].append(play)
    return places


class _Group:
    """Plays with and without one cue, in matched situations. It answers for every choice at once."""

    def __init__(self, plays, cue, question, places=None, seen=None):
        """`places` and `seen` can be given when many cues are tried on the same plays."""
        places = places or _by_place(plays)
        self.places = []
        for place, seen in _by_place(seen if seen is not None else [play for play in plays if cue in play.cues]).items():
            if len(places[place]) > len(seen):
                self.places.append(([play for play in places[place] if cue not in play.cues], seen))
        self.with_cue = [play for _, seen in self.places for play in seen]
        self.without = [play for rest, _ in self.places for play in rest]
        self.question = question

    def enough(self, plays):
        return all(len(group) >= plays and len({play.match_id for play in group}) >= MIN_GAMES
                   for group in (self.with_cue, self.without))

    def test(self, choices):
        """{choice: result}, comparing how often each was made."""
        question = self.question
        spread = 0  # how much the plays can tell us
        shares = defaultdict(float)  # {(game, choice): what the game adds to the difference}
        usual = defaultdict(float)
        for rest, seen in self.places:
            n, m = len(rest), len(seen)
            share = m / (n + m)
            spread += n * share
            made, balance = defaultdict(int), defaultdict(float)
            for group, weight, is_seen in ((rest, -share, False), (seen, 1 - share, True)):
                for play in group:
                    choice = getattr(play, question)
                    for name in _names(choice):
                        made[name, is_seen] += 1
                        shares[play.match_id, name] += weight
                    balance[play.match_id] += weight
            for choice in choices:
                without = made.get((choice, False), 0)
                rate = (without + made.get((choice, True), 0)) / (n + m)
                usual[choice] += m * without / n
                if rate:
                    for match_id, amount in balance.items():
                        shares[match_id, choice] -= rate * amount
        parts = defaultdict(list)
        for (_, choice), amount in shares.items():
            parts[choice].append(amount)
        games = len({play.match_id for play in self.with_cue} | {play.match_id for play in self.without})
        found = {}
        for choice in choices:
            each = parts.get(choice)
            if not each or games < 2:
                continue
            each += [0.0] * (games - len(each))
            total = sum(each)
            error = sqrt(sum((part - total / games) ** 2 for part in each) * games / (games - 1))
            holds = all(total - part > 0 for part in each)
            found[choice] = {"shift": total / spread, "error": error / spread, "games": games, "holds": holds,
                             "usual": usual[choice] / len(self.with_cue)}
        return found

    def count(self, group, choice):
        parts = _parts(choice)
        return (sum(getattr(play, self.question) in parts for play in group), len(group),
                len({play.match_id for play in group}))


def _gaps(made, seen, question, choices):
    """{choice: (rate with the cue, usual rate)}, from what was `made` in every place and the plays `seen` with the cue."""
    hits, usual, n = Counter(), Counter(), 0
    for place, plays in _by_place(seen).items():
        rest = sum(made[place].values()) - len(plays)
        if not rest:
            continue
        here = Counter(getattr(play, question) for play in plays)
        n += len(plays)
        hits.update(here)
        for choice, times in made[place].items():
            usual[choice] += len(plays) * (times - here[choice]) / rest
    return {choice: (sum(hits[part] for part in _parts(choice)) / n, sum(usual[part] for part in _parts(choice)) / n)
            for choice in choices} if n else {}


def _big_enough(rate, usual):
    return rate >= MIN_RATE and rate - usual >= smallest_gap(rate)


def _average(games):
    """(what each play added, its error) for games of (round, plays, amount), judged by whole games."""
    plays = sum(line[1] for line in games)
    if not plays:
        return 0.0, 0.0
    average = sum(line[2] for line in games) / plays
    spread = sum((line[2] - average * line[1]) ** 2 for line in games) * len(games) / (len(games) - 1)
    return average, sqrt(spread) / plays


def _both_sides(found):
    """The tells, without the one-sided versions of those that work just as surely on either side."""
    best = {}  # {(cue, choice): place of its surest label}
    for tell in found:
        key = tell.cue, _family(tell.choice)
        best[key] = min(best.get(key, len(LABELS)), LABELS.index(tell.label))
    drop = set()
    for (cue, choice), label in best.items():
        sides = [(side, choice) for side in EITHER.get(cue, ())]
        if sides and all(side in best and label <= best[side] for side in sides):
            drop.update(sides)
    return [tell for tell in found if (tell.cue, _family(tell.choice)) not in drop]


class Search:
    """Looks for one team's tells in a list of plays that holds every team's."""

    def __init__(self, plays, part=False):
        """`part` is for part of a season, to see whether something found in all of it was there already."""
        self.plays = plays
        self.luck, self.games = (LUCK_EARLY, MIN_GAMES) if part else (LUCK_TELL, TELL_GAMES)
        self.tried = 0
        self._cut = defaultdict(dict)
        self._rest = {}
        rounds = sorted({play.round for play in plays})
        self.last_early = rounds[max(0, round(len(rounds) * EARLY_PART) - 1)] if rounds else 0

    def tells(self, team):
        """Every tell of the team, surest first."""
        ours = [play for play in self.plays if play.team == team]
        self.tried = 0
        return self._grouped(ours, [self._checked(ours, tell) for tell in self._find(ours)])

    def _checked(self, ours, tell):
        """The tell with its record in later rounds, and the round it started or stopped."""
        early = [play for play in ours if play.round <= self.last_early]
        late = [play for play in ours if play.round > self.last_early]
        if tell.label == "Tell" and late:
            record = self._record(late, tell)
            if record and self._was_known(early, tell):
                faded = record[0] - record[2] <= FADED * tell.shift * record[1] and record[1] >= MIN_CALLS
                label = "Proven tell" if record[4] else "Stopped tell" if faded else tell.label
                tell = replace(tell, later=record[:4], label=label,
                               stopped=min(play.round for play in late) if label == "Stopped tell" else None)
        return self._dated(ours, tell)

    def _dated(self, ours, tell):
        """The tell marked as started or stopped, if there is a round when it clearly did."""
        games = self._by_game(ours, tell)
        best = None
        for start in range(LEAST_QUIET, len(games) - LEAST_QUIET + 1):
            before, after = games[:start], games[start:]
            for stopped, live, quiet in ((True, before, after), (False, after, before)):
                if len(live) < LEAST_LIVE:
                    continue
                often = [[(0, 1, line[1]) for line in part] for part in (live, quiet)]
                for one, other in ((live, quiet), often):
                    (was, was_error), (now, now_error) = _average(one), _average(other)
                    error = sqrt(was_error ** 2 + now_error ** 2)
                    if was > 0 and now <= FADED * was and error and (best is None or (was - now) / error > best[0]):
                        best = (was - now) / error, stopped, games[start][0]
        if best is None or best[0] < _needed(LUCK_CHANGED, len(games) - 2):
            return tell
        _, stopped, change = best
        if tell.label not in LIVE:  # it may have been a clear tell while it lasted
            live = [play for play in ours if (play.round < change) == stopped]
            search = Search([play for play in self.plays if (play.round < change) == stopped], part=stopped)
            if len(live) < 2 * TREND_PLAYS or not any(found.choice == tell.choice and found.label == "Tell" for found in
                                                      search._find(live, (tell.question, tell.situation, tell.cue))):
                return tell
        if stopped:
            return replace(tell, label="Stopped tell", stopped=change)
        return replace(tell, label=tell.label if tell.label in LIVE else "Tell", started=change, stopped=None)

    @staticmethod
    def _by_game(ours, tell):
        """[[round, plays with the cue, times the choice followed beyond the usual]] for every game."""
        games, without = {}, defaultdict(lambda: [0, 0])
        for play in ours:
            games.setdefault(play.match_id, [play.round, 0, 0.0])
        plays = [play for play in ours if fits(play, tell)]
        for play in plays:
            if tell.cue not in play.cues:
                without[play.place][0] += came_off(play, tell)
                without[play.place][1] += 1
        for play in plays:
            hits, n = without[play.place]
            if tell.cue in play.cues and n:
                games[play.match_id][1] += 1
                games[play.match_id][2] += came_off(play, tell) - hits / n
        return list(games.values())

    def _find(self, ours, only=None):
        found = []
        for question, choices in QUESTIONS.items():
            asked = ours if question == "call" else [play for play in ours if play.kind and getattr(play, question)]
            for situation in SEARCHED if question == "call" else ["any"]:
                if only and only[:2] != (question, situation):
                    continue
                plays = [play for play in asked if SITUATIONS[situation][1](play)]
                if len(plays) < 2 * MIN_PLAYS:
                    continue
                places, seen = _by_place(plays), defaultdict(list)
                made = {place: Counter(getattr(play, question) for play in there) for place, there in places.items()}
                for play in plays:
                    for cue in play.cues:
                        seen[cue].append(play)
                for cue in CUES:
                    if (only and only[2] != cue) or not MIN_PLAYS <= len(seen[cue]) <= len(plays) - MIN_PLAYS:
                        continue
                    self.tried += len(choices)
                    # Most choices fail on size alone, which is quick to see. Only the rest are tested against luck.
                    rates = _gaps(made, seen[cue], question, choices)
                    big = [choice for choice, (rate, usual) in rates.items() if _big_enough(rate, usual)]
                    group = _Group(plays, cue, question, places, seen[cue]) if big else None
                    if not big or not group.enough(MIN_PLAYS):
                        continue
                    for choice, result in group.test(big).items():
                        tell = self._judge(ours[0].team, question, situation, cue, choice, group, result)
                        if tell:
                            found.append(tell)
        return found

    def _judge(self, team, question, situation, cue, choice, group, result):
        seen = group.count(group.with_cue, choice)
        rate, usual = seen[0] / seen[1], result["usual"]
        if not _big_enough(rate, usual) or result["shift"] <= 0 or not result["error"]:
            return None
        strength = result["shift"] / result["error"]
        if strength < _needed(LUCK_POSSIBLE, result["games"] - 1):
            return None
        solid = (group.enough(TREND_PLAYS) and result["games"] >= self.games and result["holds"]
                 and strength >= _needed(self.luck, result["games"] - 1))
        theirs, others = self._others(team, question, situation, cue, choice), None
        if theirs:
            others = theirs["rate"], theirs["usual"]
            extra = (rate - usual) - (others[0] - others[1])
            if extra < smallest_gap(max(rate, others[0])):
                return None
            apart = (result["shift"] - theirs["shift"]) / sqrt(result["error"] ** 2 + theirs["error"] ** 2)
            freedom = result["games"] - 1
            if apart < _needed(LUCK_POSSIBLE, freedom):
                return None
            solid = solid and apart >= _needed(self.luck, freedom)
        return Tell(team, question, situation, cue, choice, seen, group.count(group.without, choice), rate, usual,
                    strength, others, "Tell" if solid else "Possible tell")

    def _others(self, team, question, situation, cue, choice):
        """How the same cue shifts everybody else, or None when there is too little to say."""
        key = question, situation, cue
        cache = self._cut[team]
        if key not in cache:
            applies = SITUATIONS[situation][1]
            if (team, question, situation) not in self._rest:
                rest = [play for play in self.plays if play.team != team and applies(play) and getattr(play, question)]
                self._rest[team, question, situation] = rest, _by_place(rest)
            rest, places = self._rest[team, question, situation]
            group = _Group(rest, cue, question, places)
            results = {}
            if group.enough(MIN_PLAYS):
                results = group.test(QUESTIONS[question])
                for name, result in results.items():
                    hits, n, _ = group.count(group.with_cue, name)
                    result["rate"] = hits / n
            cache[key] = results
        return cache[key].get(choice)

    def _was_known(self, early, tell):
        """Whether the early rounds alone would have shown it as a tell."""
        if len(early) < 2 * TREND_PLAYS:
            return False
        search = Search([play for play in self.plays if play.round <= self.last_early], part=True)
        return any(found.choice == tell.choice and found.label == "Tell"
                   for found in search._find(early, (tell.question, tell.situation, tell.cue)))

    def _record(self, late, tell):
        """How betting on the tell went in the later rounds, against the usual rate in the early ones."""
        plays = [play for play in self.plays if play.team == tell.team and getattr(play, tell.question)
                 and SITUATIONS[tell.situation][1](play)]
        usual = defaultdict(lambda: defaultdict(int))
        whole = defaultdict(int)
        for play in plays:
            if play.round <= self.last_early:
                usual[play.place][getattr(play, tell.question)] += 1
                if tell.cue not in play.cues:
                    whole[play.place, is_choice(getattr(play, tell.question), tell.choice)] += 1
        hits = expected = guessed = calls = 0
        parts = defaultdict(float)
        for play in plays:
            place = play.place
            known = whole[place, True] + whole[place, False]
            if play.round <= self.last_early or tell.cue not in play.cues or not known:
                continue
            choice, rate = getattr(play, tell.question), whole[place, True] / known
            calls += 1
            hits += is_choice(choice, tell.choice)
            expected += rate
            guessed += choice == max(usual[place], key=usual[place].get)
            parts[play.match_id] += is_choice(choice, tell.choice) - rate
        if not calls:
            return None
        games = len(parts)
        proven = False
        if calls >= MIN_CALLS and games >= MIN_GAMES:
            average = sum(parts.values()) / games
            error = sqrt(sum((part - average) ** 2 for part in parts.values()) / (games - 1) / games)
            proven = average > 0 and average >= _needed(LUCK_LATER, games - 1) * error
        return hits, calls, expected, guessed, proven

    def _grouped(self, ours, found):
        """One card for each tell: cues seen on the same plays and pointing the same way go together."""
        found = _both_sides(found)
        found.sort(key=lambda tell: (LABELS.index(tell.label), -tell.strength))
        kept = []
        for tell in found:
            plays = {play.play_id for play in ours if tell.cue in play.cues}
            for leaders, theirs in kept:
                leader = leaders[0]
                shared = len(plays & theirs) / min(len(plays), len(theirs))
                if _family(leader.choice) == _family(tell.choice) and (tell.cue == leader.cue or shared >= OVERLAP):
                    leaders.append(tell)
                    break
            else:
                kept.append(([tell], plays))
        groups = []
        for leaders, _ in kept:
            if not any(self._echoes(ours, leaders[0], surer) for surer in groups):
                groups.append(leaders)
        cards = []
        for leaders in groups:
            first = leaders[0]
            alike = [tell for tell in leaders if tell.label == first.label and tell.strength >= SIMPLER * first.strength]
            movers = {who_moves(tell.cue) for tell in alike if len(who_moves(tell.cue)) == 1}
            as_group = len(movers) >= MANY
            if as_group != (first.cue in TOGETHER) or as_group:
                easy = [tell for tell in alike if (tell.cue in WHOLE if as_group else tell.cue not in TOGETHER)]
                if easy:
                    leaders.remove(easy[0])
                    leaders.insert(0, easy[0])
            for tell in alike:  # the usual cut-off, unless another is clearly better
                if tell.cue == plain(leaders[0].cue) != leaders[0].cue:
                    leaders.remove(tell)
                    leaders.insert(0, tell)
                    break
            same = [tell for tell in leaders if tell.cue == leaders[0].cue]
            tell = self._tackles(ours, self._narrowest(ours, self._kick(same), same))
            also = {}  # each cue once, at its surest cut-off
            for other in leaders:
                if plain(other.cue) != plain(tell.cue):
                    also.setdefault(plain(other.cue), other.cue)
            cards.append(replace(tell, also=tuple(also.values())))
        return sorted(cards, key=lambda tell: (LABELS.index(tell.label), -tell.strength))

    @staticmethod
    def _echoes(ours, tell, leaders):
        """Whether the tell is mostly the other side of a surer one, such as the plays that lack its cue."""
        surer = {leader.cue for leader in leaders if leader.label == leaders[0].label}
        group = _Group([play for play in ours if fits(play, tell) and surer.isdisjoint(play.cues)], tell.cue, tell.question)
        if not group.enough(MIN_PLAYS):  # it is hardly ever seen, or hardly ever missing, on its own
            return True
        result = group.test([tell.choice]).get(tell.choice)
        return not result or result["shift"] < ECHO * tell.shift

    @staticmethod
    def _kick(same):
        """The surest tell for one cue. It is for a kick of any kind only if the cue points to both kinds."""
        leader, kinds = same[0], {tell.choice for tell in same} & KICKS
        if _family(leader.choice) != "kick":
            return leader
        wanted = {"kick"} if len(kinds) == 2 or not kinds else kinds
        return next((tell for tell in same if tell.choice in wanted and tell.label == leader.label), leader)

    def _narrowest(self, ours, leader, same):
        """The same tell in the smallest situation that holds nearly all of it."""
        if leader.label in LIVE:  # start from the widest one that is as sure
            leader = max((tell for tell in same if tell.choice == leader.choice and tell.label == leader.label),
                         key=lambda tell: tell.seen[1])
        best, size = leader, leader.seen[1]
        plays = [play for play in ours if fits(play, leader)]
        for tell in same:
            if tell.choice != leader.choice or tell.label not in LIVE or leader.label not in LIVE or tell.seen[1] >= size:
                continue
            inside = _Group([play for play in plays if fits(play, tell)], tell.cue, tell.question).test([tell.choice])
            rest = _Group([play for play in plays if not fits(play, tell)], tell.cue, tell.question)
            if not rest.enough(MIN_PLAYS) or tell.choice not in inside:
                continue
            inside, outside = inside[tell.choice], rest.test([tell.choice]).get(tell.choice, {"shift": 0.0, "error": 0.0})
            apart = inside["shift"] - outside["shift"]
            if (outside["shift"] <= FADED * inside["shift"]
                    and apart >= LUCK_NARROW * sqrt(inside["error"] ** 2 + outside["error"] ** 2)):
                best, size = tell, tell.seen[1]
        return best

    def _tackles(self, ours, tell):
        """The same tell on the run of tackles that explains it best."""
        run = next((run for run, name in RUNS.items() if name == tell.situation), None)
        if run is None or tell.label not in LIVE or tell.question != "call":
            return tell
        each = {}
        for tackle in range(1, 7):
            group = _Group([play for play in ours if play.tackle == tackle], tell.cue, tell.question)
            result = group.test([tell.choice]).get(tell.choice) if group.enough(MIN_PLAYS // 2) else None
            if result and result["error"]:
                each[tackle] = result["shift"], 1 / result["error"] ** 2

        def explained(first, last):
            inside = [each[tackle] for tackle in each if first <= tackle <= last]
            weight = sum(weight for _, weight in inside)
            total = sum(shift * weight for shift, weight in inside)
            return total ** 2 / weight if weight and total > 0 else 0
        best = max(RUNS, key=lambda run: (explained(*run), run[1] - run[0]))
        if explained(*best) - explained(*run) < LUCK_NARROW ** 2:
            return tell
        plays = [play for play in ours if SITUATIONS[RUNS[best]][1](play)]
        group = _Group(plays, tell.cue, tell.question)
        result = group.test([tell.choice]).get(tell.choice) if group.enough(MIN_PLAYS) else None
        named = result and self._judge(tell.team, tell.question, RUNS[best], tell.cue, tell.choice, group, result)
        if not named:
            return tell
        named = self._checked(ours, named)
        return named if named.label in LIVE else tell


def _family(choice):
    return "kick" if choice in KICKS else choice


def fits(play, tell):
    return SITUATIONS[tell.situation][1](play) and getattr(play, tell.question) is not None


def seen(plays, tell):
    """The team's plays that showed the cue, newest first."""
    return [play for play in reversed(plays) if play.team == tell.team and tell.cue in play.cues and fits(play, tell)]


def came_off(play, tell):
    return is_choice(getattr(play, tell.question), tell.choice)


def by_game(plays, tell):
    """[(match id, round, times right, times seen)] for every game, oldest first."""
    games = {}
    for play in plays:
        if play.team == tell.team:
            line = games.setdefault(play.match_id, [play.match_id, play.round, 0, 0])
            if tell.cue in play.cues and fits(play, tell):
                line[2] += came_off(play, tell)
                line[3] += 1
    return [tuple(line) for line in games.values()]


def most_likely(plays, tell):
    """(the commonest choice after the cue, its share). Often this is not the choice the cue points to."""
    made = [getattr(play, tell.question) for play in seen(plays, tell)]
    best = max(QUESTIONS[tell.question], key=made.count)
    return best, made.count(best) / len(made)


def instead(plays, tell):
    """What the team did when the cue appeared and the choice did not follow: [(choice, times, points a play)]."""
    others = defaultdict(list)
    for play in seen(plays, tell):
        if not came_off(play, tell):
            others[getattr(play, tell.question)].append(play.worth)
    found = []
    for choice, worths in others.items():
        known = [worth for worth in worths if worth is not None]
        found.append((choice, len(worths), sum(known) / len(known) if known else None))
    return sorted(found, key=lambda line: -line[1])


def usual_plays(plays, team):
    """{(tackle, part of the field): (most common call, its share, plays, the other teams' share)}."""
    ours, rest = defaultdict(list), defaultdict(list)
    for play in plays:
        (ours if play.team == team else rest)[min(max(play.tackle, 1), 6), play.place[1]].append(play.call)
    found = {}
    for place, calls in ours.items():
        best = max(CALLS, key=calls.count)
        theirs = rest.get(place, [])
        found[place] = (best, calls.count(best) / len(calls), len(calls),
                        theirs.count(best) / len(theirs) if len(theirs) >= MIN_PLAYS else None)
    return found


def add_tells(db):
    """Find every team's tells over each whole season, at the end of an import, so that pages open quickly."""
    for season, first, last in db.execute("SELECT season, MIN(round), MAX(round) FROM matches GROUP BY season").fetchall():
        plays = load(db, season, first, last)
        for team in sorted({play.team for play in plays}):
            search = Search(plays)
            found = json.dumps([asdict(tell) for tell in search.tells(team)])
            db.execute("INSERT INTO tells VALUES (?, ?, ?, ?, ?, ?, ?)",
                       [season, first, last, team, found, search.tried, search.last_early])


def stored(db, season, first, last, team):
    """(the team's tells, comparisons made, last early round) as add_tells left them, or None for other rounds."""
    row = db.execute("SELECT found, tried, last_early FROM tells WHERE season = ? AND first_round = ? AND last_round = ?"
                     " AND team_id = ?", [season, first, last, team]).fetchone()
    if row is None:
        return None
    found = [Tell(**{name: tuple(value) if isinstance(value, list) else value for name, value in tell.items()})
             for tell in json.loads(row[0])]
    return found, row[1], row[2]
