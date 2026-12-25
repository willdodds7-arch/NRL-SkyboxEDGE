"""Finds plays from a line of plain words, such as "Raiders shift left then kick".

The line is read from left to right against a fixed list of words, so the same words
always mean the same thing. The page shows how the line was read, and any words that
were not understood are listed, never guessed at.

"then" means the next play of the same set. Everything before it is about one play.
Every value from the line is bound to the SQL, and the SQL itself is only what is written here.
"""

import re
from dataclasses import dataclass, field
from difflib import get_close_matches

from .actions import FAST_RUCK, SLOW_RUCK
from .looks import TERRITORY
from .stats import POSITIONS
from .value import LAST_TACKLE

LONGEST = 200  # characters
MOST_STEPS = 4
THIRD = 68 / 3
SIDE_SQL = {"left": f"< {THIRD}", "middle": f"BETWEEN {THIRD} AND {2 * THIRD}", "right": f"> {2 * THIRD}"}
MARGIN = "({p}.score_for - {p}.score_against)"
NUMBERS = {word: number for number, words in enumerate(
    ["one first 1st", "two second 2nd", "three third 3rd", "four fourth 4th", "five fifth 5th", "six sixth 6th"], start=1)
    for word in words.split()}
NUMBER = rf"(\d|{'|'.join(NUMBERS)})"
METRES = r"\s*(?:m|metres?|meters?)\b"


@dataclass
class Term:
    """One thing asked of a play. `play` is SQL about the play {p} or its look {l}. `act` is
    SQL about one action `a` inside it, and `who` is the column holding the player who did it."""
    words: str
    play: str = ""
    values: tuple = ()
    act: str = ""
    act_values: tuple = ()
    who: str = "a.player_id"
    takes: str = ""  # "kick" or "shift", when a side can follow it
    absent: bool = False
    by: "Person | None" = None

    def label(self):
        return f"{'no ' if self.absent else ''}{self.words}{f' by {self.by.words}' if self.by else ''}"

    def sql(self):
        """(clause, values)"""
        clauses, values = [], []
        if self.play:
            clauses.append(self.play)
            values += self.values
        if self.act and (self.by or not self.play):
            inner = self.act
            if self.by:
                inner += f" AND {self.by.sql(self.who)}"
            # The plus signs stop SQLite from reading every action of that type for each play.
            inner = inner.replace("a.type ", "+a.type ")
            clauses.append(f"EXISTS (SELECT 1 FROM play_actions a WHERE a.play_id = {{p}}.play_id AND {inner})")
            values += [*self.act_values, *(self.by.values if self.by else ())]
        clause = " AND ".join(clauses)
        # Something not recorded did not visibly happen, so it counts as absent.
        return (f"NOT COALESCE(({clause}), 0)" if self.absent else f"({clause})"), values


@dataclass
class Person:
    words: str
    values: tuple
    by_position: bool = False

    def sql(self, column):
        if self.by_position:
            return (f"{column} IN (SELECT s.player_id FROM player_match_stats s WHERE s.match_id = {{p}}.match_id"
                    " AND s.position = ?)")
        return f"{column} IN ({', '.join('?' * len(self.values))})"

    def involved(self):
        """For a player named with nothing they did."""
        return Term(f"{self.words} involved", act=f"({self.sql('a.player_id')} OR {self.sql('a.other_player_id')})",
                    act_values=self.values * 2)


@dataclass
class Query:
    text: str
    steps: list = field(default_factory=list)  # one list of terms for each play
    unknown: list = field(default_factory=list)
    hints: list = field(default_factory=list)
    suggestion: str | None = None

    @property
    def is_empty(self):
        return not any(self.steps)


def _kick(words, extra="", values=()):
    return Term(words, act=f"a.type = 'kick'{extra}", act_values=tuple(values), takes="kick")


def _done(words, type_, extra="", values=(), **more):
    return Term(words, act=f"a.type = '{type_}'{extra}", act_values=tuple(values), **more)


def _call(words, *calls, **more):
    return Term(words, play=f"{{l}}.call IN ({', '.join('?' * len(calls))})", values=calls, **more)


def _x(words, low, high):
    return Term(words, play="{p}.x >= ? AND {p}.x <= ?", values=(low, high))


def _start(words, value):
    return Term(f"set started from: {words}", play="{p}.set_start = ?", values=(value,))


MARKS = ", ".join("?" * len(TERRITORY))
IS = "a.kind = ?"
SHIFT = r"(?:shifts?|shifted|shifting|spreads?|spread it)"
SIDE = r"(left|right|middle)(?:[ -](?:hand side|side|edge|third))?"
LINE = r"(?:the |their )?(?:try |goal )?line"
SET_STARTS = {"kick[ -]?offs?": "Kick-off", "kick returns?": "Kick return", "hand[ -]?overs?": "Handover",
              "turnovers?": "Handover", "errors?": "Error", "penalt(?:y|ies)": "Penalty", "drop[ -]?outs?": "Drop-out",
              "20 ?m(?:etres?)? taps?": "20 m tap", "scrums?": "Scrum", "40[/ -]20s?": "40/20",
              "set restarts?": "Set restart", "six agains?": "Set restart"}

ALONE = {"20 m tap", "Scrum", "Set restart"}  # these are never anything but the start of a set


def _tackles(low, high):
    low, high = sorted((NUMBERS.get(low) or int(low), NUMBERS.get(high) or int(high)))
    return Term(f"tackle {low}" if low == high else f"tackles {low} to {high}",
                play="{p}.tackle BETWEEN ? AND ?", values=(low, high))


def _score(found):
    lead = found[1] in ("leading", "winning", "ahead", "in front")
    by = int(found[2]) if found[2] else 1
    return Term(f"{'leading' if lead else 'trailing'}{f' by {by} or more' if found[2] else ''}",
                play=f"{MARGIN} {'>=' if lead else '<='} ?", values=(by if lead else -by,))


def _minutes(words, low, high):
    return Term(words, play="{p}.clock >= ? AND {p}.clock < ?", values=(low * 60, high * 60))


def _rounds(low, high):
    low, high = sorted((int(low), int(high)))
    return Term(f"round {low}" if low == high else f"rounds {low} to {high}",
                play="m.round BETWEEN ? AND ?", values=(low, high))


# (pattern, what it means). Earlier lines win, so the longer wording of a thing comes first.
PATTERNS = [(re.compile(pattern + r"(?![\w/])"), build) for pattern, build in [
    # when in the match and the set
    (rf"(?:on |the )*tackles? {NUMBER} ?(?:to|-|–|and) ?{NUMBER}", lambda f: _tackles(f[1], f[2])),
    (rf"(?:on |the )*(?:tackle|play) {NUMBER}", lambda f: _tackles(f[1], f[1])),
    (rf"(?:on |the )*{NUMBER} tackles?", lambda f: _tackles(f[1], f[1])),
    (r"(?:on |the )*(?:last|final) (?:tackle|play)|on the last(?! \d)", lambda f: Term(
        "last tackle", play="{p}.tackle = ?", values=(LAST_TACKLE,))),
    (r"rounds? (\d+) ?(?:to|-|–) ?(\d+)", lambda f: _rounds(f[1], f[2])),
    (r"round (\d+)", lambda f: _rounds(f[1], f[1])),
    (r"(?:in )?(?:the )?first half", lambda f: _minutes("first half", 0, 40)),
    (r"(?:in )?(?:the )?second half", lambda f: _minutes("second half", 40, 1000)),
    (r"(?:in )?(?:the )?first (\d+) min(?:ute)?s?", lambda f: _minutes(f"first {f[1]} minutes", 0, int(f[1]))),
    (r"(?:in )?(?:the )?last (\d+) min(?:ute)?s?", lambda f: _minutes(f"last {f[1]} minutes", 80 - int(f[1]), 1000)),
    (r"after (?:the )?(\d+)(?:st|nd|rd|th)? min(?:ute)?s?", lambda f: _minutes(f"after {f[1]} minutes", int(f[1]), 1000)),
    (r"before (?:the )?(\d+)(?:st|nd|rd|th)? min(?:ute)?s?", lambda f: _minutes(f"before {f[1]} minutes", 0, int(f[1]))),
    (r"min(?:ute)?s? (\d+) ?(?:to|-|–) ?(\d+)", lambda f: _minutes(f"minutes {f[1]} to {f[2]}", int(f[1]), int(f[2]))),
    (r"(leading|winning|ahead|in front|trailing|losing|behind)(?: by (\d+)(?: or more|\+)?(?: points?)?)?", _score),
    (r"(?:scores? )?(?:level|tied)", lambda f: Term("scores level", play=f"{MARGIN} = 0")),
    *[(rf"(?:sets? )?(?:start(?:s|ed|ing)? )?(?:after|from|off){'?' if value in ALONE else ''} ?(?:an? |the |their )?{words}",
       lambda f, value=value: _start(value if value[0].isdigit() else value.lower(), value))
      for words, value in SET_STARTS.items()],
    # the play-the-ball before
    (r"(?:after |off |from )?(?:an? )?(?:fast|quick) (?:play[ -]the[ -]balls?|rucks?|ptb|ball)",
     lambda f: Term("after a fast play-the-ball", play=f"{{p}}.ruck_before < {FAST_RUCK}")),
    (r"(?:after |off |from )?(?:an? )?slow (?:play[ -]the[ -]balls?|rucks?|ptb|ball)",
     lambda f: Term("after a slow play-the-ball", play=f"{{p}}.ruck_before >= {SLOW_RUCK}")),
    # where it started
    (r"(?:in |inside |from |within )*(?:their |our )?own half", lambda f: _x("from their own half", -20, 50)),
    (r"(?:in |inside |from )*(?:the )?(?:their|opposition|opponents?|attacking) half", lambda f: _x("in the attacking half", 50, 120)),
    (rf"(?:in |inside |from |within )*(?:their |our )?own (\d+)(?:{METRES})?",
     lambda f: _x(f"inside their own {f[1]} m", -20, int(f[1]))),
    (rf"(?:within |inside )?(\d+){METRES} (?:from|of|off|out from) {LINE}",
     lambda f: _x(f"within {f[1]} m of the try line", 100 - int(f[1]), 120)),
    (rf"(?:from )?(\d+){METRES} out", lambda f: _x(f"about {f[1]} m out", 95 - int(f[1]), 105 - int(f[1]))),
    (rf"(?:in|inside|within) (?:the |their |last )*(\d+)(?:{METRES})?",
     lambda f: _x(f"within {f[1]} m of the try line", 100 - int(f[1]), 120)),
    (r"(?:in )?(?:the )?(?:red zone|good ball)", lambda f: _x("within 20 m of the try line", 80, 120)),
    (rf"(?:near|close to|next to|on) {LINE}", lambda f: _x("within 10 m of the try line", 90, 120)),
    (r"(?:at |around |near )?(?:halfway|midfield)", lambda f: _x("between the 40 metre lines", 40, 60)),
    # kicks
    (r"40[/ -]20(?: attempts?| kicks?)?", lambda f: _kick("40/20 attempt", f" AND {IS}", ["40/20 attempt"])),
    (r"(?:bombs?|high (?:balls?|kicks?))", lambda f: _kick("bomb", f" AND {IS}", ["Bomb"])),
    (r"grubbers?(?: kicks?)?", lambda f: _kick("grubber", f" AND {IS}", ["Grubber"])),
    (r"cross[ -]?field(?: kicks?)?", lambda f: _kick("crossfield kick", f" AND {IS}", ["Crossfield"])),
    (r"chips?(?: kicks?)?", lambda f: _kick("chip", f" AND {IS}", ["Chip"])),
    (r"(?:clearing|long|clearance) kicks?", lambda f: _kick("clearing kick", f" AND {IS}", ["Clearing"])),
    (r"attacking kicks?", lambda f: _kick("attacking kick", f" AND a.kind NOT IN ({MARKS})", sorted(TERRITORY))),
    (r"(?:kicks? )?(?:regathered|regathers?|won back)", lambda f: _done(
        "kick regathered", "kick", " AND a.outcome = 'Regathered'", who="a.other_player_id")),
    (r"(?:kicks? )?charged? downs?", lambda f: _done("kick charged down", "kick", " AND a.outcome = 'Charged down'")),
    (r"forced? (?:an? |the )?(?:goal[ -]line )?drop[ -]?outs?|repeat sets?", lambda f: _done(
        "forced drop-out", "kick", " AND a.outcome = 'Forced drop-out'")),
    (r"kick returns?", lambda f: _done("kick return", "run", f" AND {IS}", ["Kick return"])),
    (r"kicks?|kicked|kicking", lambda f: _kick("kick")),
    # with the ball in hand
    (rf"(left|right)(?:[ -](?:side|edge))? {SHIFT}", lambda f: _call(f"shift {f[1]}", f[1])),
    (SHIFT, lambda f: _call("shift", "left", "right", takes="shift")),
    (r"(?:runs? )?close (?:to the ruck|runs?)|one[ -]out(?: runs?)?", lambda f: _call("run close to the ruck", "close")),
    (r"(?:dummy[ -]half runs?|runs? from dummy[ -]half|scoots?)", lambda f: _done(
        "dummy-half run", "run", f" AND {IS}", ["Dummy-half run"])),
    (r"hit[ -]?ups?", lambda f: _done("hit-up", "run", f" AND {IS}", ["Hit-up"])),
    (r"edge runs?", lambda f: _done("edge run", "run", f" AND {IS}", ["Edge run"])),
    (r"support runs?", lambda f: _done("support run", "run", f" AND {IS}", ["Support run"])),
    (r"(?:clean |line[ -]?)breaks?|broke the line", lambda f: Term(
        "line break", play="{p}.line_break = 1", act="a.type = 'run' AND a.outcome IN ('Line break', 'Try')")),
    (r"off[ -]?loads?", lambda f: _done("offload", "pass", f" AND {IS}", ["Offload"])),
    (r"cut[ -]?outs?(?: pass(?:es)?)?", lambda f: _done("cut-out pass", "pass", f" AND {IS}", ["Cut-out"])),
    (r"long (?:pass(?:es)?|balls?)", lambda f: _done("long pass", "pass", f" AND {IS}", ["Long"])),
    (r"short (?:pass(?:es)?|balls?)", lambda f: _done("short pass", "pass", f" AND {IS}", ["Short"])),
    (r"forward pass(?:es)?", lambda f: _done("forward pass", "pass", " AND a.outcome = 'Forward'")),
    (r"intercept(?:s|ed|ions?)?", lambda f: _done("intercepted pass", "pass", " AND a.outcome = 'Intercepted'")),
    (r"dropped(?: (?:balls?|pass(?:es)?))?", lambda f: _done(
        "dropped pass", "pass", " AND a.outcome = 'Dropped'", who="a.other_player_id")),
    (r"pass(?:es|ed)?", lambda f: _done("pass beyond dummy half", "pass", f" AND a.kind <> ?", ["Dummy half"])),
    (rf"gain(?:s|ed|ing)?(?: of)?(?: over| more than| at least)? (\d+)\+?(?:{METRES})?(?: or more)?",
     lambda f: Term(f"gained {f[1]} m or more", play="{p}.end_x - {p}.x >= ? AND {p}.result <> 'Kick'", values=(int(f[1]),))),
    # how it ended
    (r"tr(?:y|ies)|scored?", lambda f: Term(
        "try", play="{p}.result = 'Try'", act="a.outcome = 'Try'",
        who="CASE WHEN a.type = 'kick' THEN a.other_player_id ELSE a.player_id END")),
    (r"knock(?:s|ed)?[ -]?ons?", lambda f: _done("knock-on", "error", " AND a.kind LIKE 'Knock-on%'")),
    (r"errors?|mistakes?", lambda f: Term("error", play="{p}.result = 'Error'", act="a.type = 'error'")),
    (r"high tackles?", lambda f: _done("high tackle penalty", "penalty", f" AND {IS}", ["High tackle"])),
    (r"off[ -]?sides?", lambda f: _done("offside penalty", "penalty", f" AND {IS}", ["Offside"])),
    (r"holding down", lambda f: _done("penalty for holding down", "penalty", f" AND {IS}", ["Holding down"])),
    (r"ruck infringements?", lambda f: _done("ruck infringement", "penalty", f" AND {IS}", ["Ruck infringement"])),
    (r"penalt(?:y|ies)|penalised", lambda f: Term("penalty", play="{p}.result = 'Penalty'", act="a.type = 'penalty'")),
    (r"into touch", lambda f: Term("into touch", play="{p}.result = 'Touch'")),
    (r"(?:missed tackles?|tackle breaks?|broken tackles?)", lambda f: _done("missed tackle", "tackle", " AND a.outcome = 'Missed'")),
    (r"tackles? made|tackles?(?= by )", lambda f: _done("tackle", "tackle", " AND a.outcome = 'Made'")),
    (r"runs?|ran|running", lambda f: _done("run", "run")),
]]
THEN = re.compile(r"(?:and )?then(?: next)?\b|followed by\b|next play\b|>")
NOT = re.compile(r"(?:but |and |with )?(?:not|no|without|never)\b(?: an?\b| the\b)?")
AGAINST = re.compile(r"(?:against|versus|vs?|facing)\b(?: the\b)?")
WHERE = re.compile(rf"(?P<how>on |from |in |to |down )?(?:the |their )?{SIDE}\b(?: of the field)?")
FILLER = set("a an the with in on of to at by from for and when where play plays every all any find show me their team teams"
             " does do goes go is was were that who which they it set sets ball out during while his her its near".split())
HINTS = {
    "or": "A search cannot use “or” yet. Try one search for each.",
    "after": "For one play after another, write the first play, then the word “then”, then the second.",
    "before": "For one play before another, write the first play, then the word “then”, then the second.",
}
WORDS = """against attacking behind bomb break chip clearing close crossfield dropped dummy error error fast field first forced
 forward gained grubber half halfway holding inside intercept kick knock last leading left level line metres middle minutes missed
 offload offside pass penalty quick regathered restart return right round ruck scoot score scrum second shift short slow spread
 support tackle then touch trailing winning within without""".split()  # for spotting misspelt words
EXAMPLES = ["{team} shift left then kick", "{team} last tackle bomb inside 20", "line break after a fast play-the-ball",
            "{team} own half shift then error", "grubber try", "halfback run second half trailing"]


class Names:
    """The teams, players and positions a search can name."""

    def __init__(self, db):
        self.teams, players = {}, {}
        rows = db.execute("SELECT team_id, name, abbreviation FROM teams").fetchall()
        for team_id, name, short in rows:
            for words in (name, short):
                self.teams[plain(words)] = team_id, name
            if name.endswith("s"):  # "a Raider kick", and "Raider's"
                self.teams.setdefault(plain(name)[:-1], (team_id, name))
        for team_id, name, _ in rows:  # "Storm" for "Melbourne Storm", when no other team has it
            last = plain(name).split()[-1]
            if sum(plain(other[1]).split()[-1] == last for other in rows) == 1:
                self.teams.setdefault(last, (team_id, name))
        self.full, surnames = {}, {}
        for player_id, name in db.execute("SELECT player_id, name FROM players"):
            self.full.setdefault(plain(name), (name, []))[1].append(player_id)
            surnames.setdefault(plain(name).split()[-1], []).append((player_id, name))
        self.surnames = {word: (found[0][1] if len(found) == 1 else f"{word.capitalize()} ({len(found)} players)",
                                [player_id for player_id, _ in found]) for word, found in surnames.items()}
        self.positions = {plain(name): name for name in POSITIONS}
        self._team, self._full, self._surname, self._position = (
            _any(names) for names in (self.teams, self.full, self.surnames, self.positions))

    def team(self, text, at):
        found = self._team.match(text, at)
        return (found, *self.teams[found[1]]) if found else None

    def person(self, text, at, surname=False):
        if surname:
            found = self._surname.match(text, at)
            words, ids = self.surnames[found[1]] if found else (None, None)
        else:
            found = self._full.match(text, at)
            words, ids = self.full[found[1]] if found else (None, None)
        return (found, Person(words, tuple(ids))) if found else None

    def position(self, text, at):
        found = self._position.match(text, at)
        name = found and self.positions[found[1]]
        return (found, Person(f"the {name.lower()}", (name,), by_position=True)) if found else None

    def all(self):
        return [*self.teams, *self.surnames, *self.positions]


def _any(names):
    """A pattern for any of these names, longest first. With no names it matches nothing."""
    words = "|".join(re.escape(name) for name in sorted(names, key=len, reverse=True)) or r"(?!)"
    return re.compile(rf"({words})s?(?!\w)")


def plain(text):
    """Lower case, without possessives or punctuation that carries no meaning."""
    text = re.sub(r"['’]s?\b|['’]", "", text.lower())
    return " ".join(re.sub(r"[^\w/\-–+> ]", " ", text).split())


def read(text, names):
    """The line as a Query."""
    text = plain(text[:LONGEST])
    query, terms, waiting = Query(text), [], None  # waiting: a player whose action has not been read yet
    at, absent = 0, False

    def finish():
        nonlocal waiting
        if waiting:
            free = next((term for term in reversed(terms) if term.act and not term.by and not term.absent), None)
            if free:
                free.by = waiting
            else:
                terms.append(waiting.involved())
            waiting = None
        query.steps.append(terms)

    def add(term):
        nonlocal absent, waiting
        term.absent, absent = absent, False
        if waiting and term.act and not term.absent:
            term.by, waiting = waiting, None
        terms.append(term)

    def name(person, position):
        nonlocal waiting, absent
        last = terms[-1] if terms else None
        if absent:
            add(person.involved())
        elif re.search(r"\bby (?:the )?$", text[:position]) and last and last.act and not last.by:
            last.by = person
        else:
            if waiting:
                terms.append(waiting.involved())
            waiting = person

    while at < len(text):
        if text[at] in " -–+/":
            at += 1
            continue
        if found := THEN.match(text, at):
            finish()
            terms, at = [], found.end()
            continue
        if found := AGAINST.match(text, at):
            rest = found.end() + 1
            if team := names.team(text, rest):
                add(Term(f"against {team[2]}", play="{p}.team_id <> ? AND ? IN (m.home_team_id, m.away_team_id)",
                         values=(team[1], team[1])))
                at = team[0].end()
                continue
        if person := names.person(text, at):
            name(person[1], at)
            at = person[0].end()
            continue
        if team := names.team(text, at):
            add(Term(team[2], play="{p}.team_id = ?", values=(team[1],)))
            at = team[0].end()
            continue
        if person := names.position(text, at):
            name(person[1], at)
            at = person[0].end()
            continue
        meaning = next(((found, build) for pattern, build in PATTERNS if (found := pattern.match(text, at))), None)
        if meaning:
            add(meaning[1](meaning[0]))
            at = meaning[0].end()
            continue
        if found := WHERE.match(text, at):
            _place(terms, add, found["how"], found[2], absent)
            at = found.end()
            continue
        if found := NOT.match(text, at):
            if absent:
                query.unknown.append("not")
            absent, at = True, found.end()
            continue
        if person := names.person(text, at, surname=True):
            name(person[1], at)
            at = person[0].end()
            continue
        word = re.compile(r"[^\s]+").match(text, at)
        if word[0] not in FILLER:
            query.unknown.append(word[0])
        at = word.end()
    finish()
    if absent:
        query.unknown.append("not")
    # An empty step at either end is a stray "then". One in the middle is any play at all.
    while query.steps and not query.steps[-1]:
        query.steps.pop()
    while query.steps and not query.steps[0]:
        query.steps.pop(0)
    if len(query.steps) > MOST_STEPS:
        query.hints.append(f"Only the first {MOST_STEPS} plays were used.")
        query.steps = query.steps[:MOST_STEPS]
    query.hints += [HINTS[word] for word in dict.fromkeys(query.unknown) if word in HINTS]
    query.suggestion = _suggest(query, names)
    return query


def _place(terms, add, how, side, absent):
    """A side says where a kick or shift went, if it follows one, or else where the play started."""
    last = terms[-1] if terms else None
    if last and last.takes and not absent and how != "from ":
        if last.takes == "kick":
            last.act += f" AND a.end_y {SIDE_SQL[side]}"
            last.words += f" to the {side}"
            last.takes = ""
            return
        if side != "middle" and how not in ("on ", "in "):
            last.words, last.values, last.play, last.takes = f"shift {side}", (side,), "{l}.call IN (?)", ""
            return
    add(Term(f"from the {side} of the field", play=f"{{p}}.y {SIDE_SQL[side]}"))


def _suggest(query, names):
    """The line with misspelt words put right, or None."""
    better = query.text
    for word in query.unknown:
        close = get_close_matches(word, [*WORDS, *names.all()], 1, 0.8) if len(word) > 3 else []
        if close:
            better = re.sub(rf"(?<!\w){re.escape(word)}(?!\w)", close[0], better)
    return better if better != query.text else None


# --- running it --------------------------------------------------------------

def _sql(steps, filters):
    """(FROM and WHERE, values). Plays of a sequence are s0, s1 and so on, and their looks l0, l1."""
    joins = "FROM plays s0 JOIN matches m ON m.match_id = s0.match_id"
    clauses, values = ["m.season = ?", "m.round BETWEEN ? AND ?"], [filters.season, filters.first_round, filters.last_round]
    for number, terms in enumerate(steps):
        if number:
            joins += (f" JOIN plays s{number} ON s{number}.match_id = s0.match_id AND s{number}.number = s0.number + {number}"
                      f" AND s{number}.set_number = s0.set_number AND s{number}.team_id = s0.team_id")
        joins += f" LEFT JOIN looks l{number} ON l{number}.play_id = s{number}.play_id"
        for term in terms:
            clause, bound = term.sql()
            clauses.append(clause.replace("{p}", f"s{number}").replace("{l}", f"l{number}"))
            values += bound
    return f"{joins} WHERE {' AND '.join(clauses)}", values


def count(db, steps, filters):
    sql, values = _sql(steps, filters)
    return db.execute(f"SELECT COUNT(*) {sql}", values).fetchone()[0]


def results(db, steps, filters, limit, offset=0):
    """Newest first, as rows with the ids of each play in the sequence as play_0, play_1 and so on."""
    sql, values = _sql(steps, filters)
    ids = ", ".join(f"s{number}.play_id AS play_{number}" for number in range(len(steps)))
    last = len(steps) - 1
    return db.execute(
        f"SELECT {ids}, s0.team_id, s0.match_id, s0.clock, s0.tackle, m.round, s{last}.result, s{last}.line_break,"
        " CASE WHEN m.home_team_id = s0.team_id THEN m.away_team_id ELSE m.home_team_id END AS opponent_id"
        f" {sql} ORDER BY m.round DESC, m.match_id, s0.number LIMIT ? OFFSET ?", [*values, limit, offset]).fetchall()


def by_team(db, steps, filters):
    sql, values = _sql(steps, filters)
    return db.execute(f"SELECT s0.team_id, COUNT(*) AS n, COUNT(DISTINCT s0.match_id) AS games {sql}"
                      " GROUP BY 1 ORDER BY n DESC, 1", values).fetchall()


def endings(db, steps, filters):
    """How the last play of the sequence ended."""
    sql, values = _sql(steps, filters)
    last = f"s{len(steps) - 1}"
    return db.execute(
        f"SELECT CASE WHEN {last}.result = 'Tackle' AND {last}.line_break = 1 THEN 'Line break, then tackled'"
        f" ELSE COALESCE({last}.result, 'Not recorded') END AS result, COUNT(*) AS n {sql} GROUP BY 1 ORDER BY n DESC, 1",
        values).fetchall()


def follow_rate(db, steps, filters):
    """(times the last play followed, times any play followed in the set), or None for a single play."""
    if len(steps) < 2:
        return None
    return count(db, steps, filters), count(db, [*steps[:-1], []], filters)
