"""The few things worth knowing before a match, in plain words.

The home page is built from these. Each tip says how often tips like it are true in the very next match, counted on 2017 to 2023 (see
research/README.md):

- what a team is good and bad at: each has its own chance, from nextmatch.py, and is shown at nextmatch.SURE or more
- a mismatch between two players, and who scores more tries than usual: the figures in HOLDS

Who scores was hardly better than luck, so it is never one of the main tips, and says nothing in the first weeks of a season. Which ten
minutes of a match a team concedes in was no better than luck, so it is left out. No tip has been shown to win matches.
"""

from collections import Counter
from dataclasses import dataclass, field
from functools import cached_property
from math import sqrt
from statistics import fmean as mean

from . import insights, lineups, matchup, news, nextmatch, queries
from .queries import Filters
from .stats import STATS, format_value

STANDS_OUT = 2.0  # how many times the size that luck usually makes a gap in tries
OWN = 0.55  # the smallest chance of it against an average opponent
FEWEST_GAMES = 6  # before anything is said about a team
SHOWN = 3
REGULAR = 10  # games in a season before a player coming or going is news
GOOD_RUNNER, POOR_TACKLER = 60, 40  # ratings out of 100 that both halves of a mismatch need
# Times in 10 in the next match: read from the season so far, and from last season. Luck is 5 for a mismatch and 3 for tries.
HOLDS = {"duel": (7, 6), "tries": (4, None)}
WEAK = {"errors"}  # statistics that say too little about the next match to be a tip. They were right less than 6 times in 10

GROUPS = {  # who scores: (positions, jerseys)
    "fullback": (["Fullback"], [1]), "wingers": (["Winger"], [2, 5]), "centres": (["Centre"], [3, 4]),
    "halves": (["Five-eighth", "Halfback"], [6, 7]), "second-rowers": (["Second row"], [11, 12]),
    "props and lock": (["Prop", "Lock"], [8, 10, 13]), "hooker": (["Hooker"], [9]), "bench players": (["Interchange"], [14, 15, 16, 17]),
}


@dataclass(frozen=True)
class Side:
    """How to talk about one topic from insights.py. The advice is for the team playing them."""
    fact: str  # with the number for {}
    weak: str
    attack: str
    strong: str
    careful: str
    less: str  # when the number has gone down lately
    more: str
    family: str  # only one of a family is shown, because they say nearly the same


SIDES = {
    ("completion", False): Side(
        "They finish {} of their sets", "They don't finish their sets", "Make them play long sets",
        "They finish their sets", "Don't wait for them to drop the ball",
        "They're finishing fewer sets", "They're finishing more sets", "ball"),
    ("errors", False): Side(
        "They make {} errors a game", "They make a lot of errors", "Be patient and let them make the mistake",
        "They make few errors", "Don't wait for them to make mistakes",
        "They're making fewer errors", "They're making more errors", "ball"),
    ("play_the_ball_seconds", False): Side(
        "They take {} seconds to play the ball", "They're slow to play the ball", "Get numbers in the tackle, then set your line",
        "They play the ball fast", "Slow down their play-the-ball",
        "They're playing the ball faster", "They're playing the ball slower", "ruck"),
    ("play_the_ball_seconds", True): Side(
        "Teams take {} seconds to play the ball against them", "They let teams play the ball fast", "Play the ball fast and run from dummy half",
        "They slow teams down in the tackle", "Win your tackles, because they'll slow you down",
        "They're letting teams play faster", "They're slowing teams down more", "their ruck"),
    ("set_distance", False): Side(
        "They make {} metres a set", "They don't get far in a set", "Kick long and pin them in their own half",
        "They make a lot of ground each set", "Hit them hard in the first three tackles",
        "They're making less ground each set", "They're making more ground each set", "metres"),
    ("run_metres", False): Side(
        "They run {} metres a game", "They don't make many metres", "Kick long and make them run it out",
        "They make a lot of metres", "Win the first three tackles of each set",
        "They're running for fewer metres", "They're running for more metres", "metres"),
    ("post_contact_metres", False): Side(
        "They make {} metres a game after contact", "They don't push on after contact", "Tackle one-on-one and keep your line wide",
        "They keep going after contact", "Get a second tackler in early",
        "They're making fewer metres after contact", "They're making more metres after contact", "contact"),
    ("run_metres", True): Side(
        "Teams run {} metres a game against them", "Teams run over the top of them", "Send your forwards straight at them",
        "They don't give up many metres", "Don't expect easy metres, so kick well",
        "Teams are making fewer metres against them", "Teams are making more metres against them", "their metres"),
    ("line_breaks", False): Side(
        "They break the line {} times a game", "They don't break the line much", "Hold your line and don't rush up",
        "They break the line a lot", "Keep your line together",
        "They're breaking the line less", "They're breaking the line more", "breaks"),
    ("line_breaks", True): Side(
        "Teams break their line {} times a game", "Teams break their line a lot", "Back your set plays",
        "Their line is hard to break", "Build pressure and don't chase the big play",
        "Teams are breaking their line less", "Teams are breaking their line more", "their line"),
    ("tackle_efficiency", False): Side(
        "They make {} of their tackles", "They miss a lot of tackles", "Run at them one-on-one",
        "They don't miss many tackles", "Pass late and send support runners",
        "They're missing more tackles", "They're missing fewer tackles", "their line"),
    ("offloads", False): Side(
        "They offload {} times a game", "They hardly offload", "Finish the tackle and get back in line",
        "They offload a lot", "Wrap up the ball in every tackle",
        "They're offloading less", "They're offloading more", "offloads"),
    ("offloads", True): Side(
        "Teams offload {} times a game against them", "They let teams offload", "Look for the offload",
        "They shut down offloads", "Take the tackle and don't force the offload",
        "They're letting fewer offloads go", "They're letting more offloads go", "their offloads"),
    ("penalties_conceded", False): Side(
        "They give away {} penalties a game", "They give away a lot of penalties", "Play fast and draw the penalty",
        "They give away few penalties", "Don't count on penalties to get you up the field",
        "They're giving away fewer penalties", "They're giving away more penalties", "penalties"),
    ("points", False): Side("They score {} points a game", "", "", "", "", "They're scoring less", "They're scoring more", "points"),
    ("points", True): Side("They let in {} points a game", "", "", "", "", "They're letting in fewer points", "They're letting in more points", "their points"),
}


NUMBERS = [  # the head to head, in the order shown: (topic, against, label)
    ("points", False, "Points scored"), ("points", True, "Points let in"), ("run_metres", False, "Run metres"), ("run_metres", True, "Metres let in"),
    ("line_breaks", False, "Line breaks"), ("line_breaks", True, "Line breaks let in"), ("tackle_efficiency", False, "Tackles made"),
    ("post_contact_metres", False, "Metres after contact"), ("offloads", False, "Offloads"), ("errors", False, "Errors"),
    ("completion", False, "Sets finished"), ("play_the_ball_seconds", False, "Play-the-ball, seconds"), ("penalties_conceded", False, "Penalties given away"),
]


@dataclass(frozen=True)
class Number:
    """One statistic for every team. A spot is how far along from the worst team, 0, to the best, 100."""
    label: str
    values: dict  # {team: words}
    spots: dict  # {team: spot}
    places: dict  # {team: place}, where 1 is best


@dataclass(frozen=True)
class Point:
    kind: str  # tries, duel, side or change
    headline: str
    reason: str
    holds: int | None  # times in 10 that points like this are true in the next match
    strength: float
    picture: dict = field(default_factory=dict)
    good: bool = False  # for the team it is about


def nth(place):
    ending = "th" if 10 <= place % 100 <= 20 else {1: "st", 2: "nd", 3: "rd"}.get(place % 10, "th")
    return f"{place}{ending}"


def figure(topic, value):
    """A number with no more decimals than anyone would say out loud."""
    if value >= 100 or topic.stat.scale == 100:
        return f"{value:,.0f}{topic.stat.suffix}"
    return format_value(topic.stat, value, "game")


def possessive(name):
    return f"{name}'" if name.endswith("s") else f"{name}'s"


def place_words(place, teams):
    """Counted from whichever end is nearer: "2nd best of 17", "Worst of 17"."""
    end, number = ("best", place) if place <= (teams + 1) / 2 else ("worst", teams + 1 - place)
    return f"{end.capitalize() if number == 1 else f'{nth(number)} {end}'} of {teams}"


def spots(values, high_is_good=True):
    """{key: value} as {key: spot from the worst, 0, to the best, 100}."""
    low, high = min(values.values()), max(values.values())
    along = {key: 100 * (value - low) / (high - low) if high > low else 50 for key, value in values.items()}
    return {key: round(spot if high_is_good else 100 - spot, 1) for key, spot in along.items()}


def settled(db, seasons, team_id):
    """The seasons, newest first, in which a team has played enough games to say something about it."""
    return [season["season"] for season in seasons
            if len(queries.matches(db, Filters(season["season"], season["first_round"], season["last_round"]), team_id)) >= FEWEST_GAMES]


def latest(db, seasons, *team_ids):
    """The newest season in which every one of the teams has played enough games. So a plan stays on last season for
    the first weeks of a new one. A team without enough games in any season, such as a new club, has no say."""
    enough = [each for each in (settled(db, seasons, team_id) for team_id in team_ids) if each]
    for season in seasons:
        if enough and all(season["season"] in each for each in enough):
            return Filters(season["season"], season["first_round"], season["last_round"])
    return Filters(seasons[0]["season"], seasons[0]["first_round"], seasons[0]["last_round"])


class Brief:
    """`ahead` is for the next match: players who are injured or have left are not mentioned, and new ones are."""

    def __init__(self, db, filters, ahead=False):
        self.db, self.filters, self.ahead = db, filters.only_rounds(), ahead
        self._squads, self._line_ups, self._tackling = {}, {}, {}

    @cached_property
    def season(self):
        return insights.Season(self.db, self.filters)

    @cached_property
    def names(self):
        return {row["team_id"]: row["name"] for row in queries.teams(self.db)}

    def squad(self, team_id):
        """The ids of who could play next, or None when that is not known or not asked for."""
        if team_id not in self._squads:
            self._squads[team_id] = news.available(self.db, team_id) if self.ahead else None
        return self._squads[team_id]

    def line_up(self, team_id):
        """The team's likely or named side for its next match, or {} when that is not known or not asked for."""
        if team_id not in self._line_ups:
            self._line_ups[team_id] = lineups.expected(self.db, team_id) if self.ahead else {}
        return self._line_ups[team_id]

    # --- strengths and weaknesses ---

    @cached_property
    def _standings(self):
        """{topic: {team: (average, league average, place)}}"""
        found = {}
        for topic in self.season.topics():
            if (topic.key, topic.against) not in SIDES:
                continue
            points = {team: self.season.points(team, topic) for team in self.season.games}
            points = {team: values for team, values in points.items() if len(values) >= FEWEST_GAMES}
            if len(points) < 2:
                continue
            averages = {team: mean(value for _, value, _ in values) for team, values in points.items()}
            usual, sign = mean(averages.values()), 1 if topic.high_is_good else -1
            found[topic] = {team: (average, usual, 1 + sum(sign * other > sign * average for other in averages.values())) for team, average in averages.items()}
        return found

    @cached_property
    def numbers(self):
        """The statistics worth comparing two teams on, for every team with enough games."""
        topics = {(topic.key, topic.against): topic for topic in self._standings}
        found = []
        for key, against, label in NUMBERS:
            if topic := topics.get((key, against)):
                teams = self._standings[topic]
                found.append(Number(label, {team: figure(topic, row[0]).removesuffix("s") for team, row in teams.items()},
                                    spots({team: row[0] for team, row in teams.items()}, topic.high_is_good), {team: row[2] for team, row in teams.items()}))
        return found

    @cached_property
    def _outlooks(self):
        """{statistic: how likely each team is to be above the average in its next match}"""
        keys = sorted({topic.key for topic in self._standings})
        now, last = ([] if span is None else queries.team_games(self.db, span, keys) for span in nextmatch.spans(self.db, self.filters))
        return {key: nextmatch.Outlook(*([(row["team_id"], row["opponent_id"], row[key], 1) for row in rows] for rows in (now, last))) for key in keys}

    def chance(self, topic, team_id, opponent=None):
        """The chance that a topic is above the average in the team's next match, against an opponent if one is given."""
        does, lets = (opponent, team_id) if topic.against else (team_id, opponent)
        return self._outlooks[topic.key].chance(does, lets)

    def _holds(self, kind):
        return HOLDS[kind][nextmatch.from_last_season(self.db, self.filters)]

    def sides(self, team_id, strong, advise=True, opponent=None):
        """What a team is likely to be good at, or bad at, in its next match, surest first. The headline is what to do
        about it, or with `advise` off, what it is."""
        found, families = [], set()
        for topic, teams in self._standings.items():
            if team_id not in teams or topic.key == "points" or topic.key in WEAK:
                continue
            value, usual, place = teams[team_id]
            chance, alone = (each if topic.high_is_good == strong else 1 - each
                             for each in (self.chance(topic, team_id, opponent), self.chance(topic, team_id)))
            # Being likely is not enough: it must come from this team and not only from its opponent, and "a lot" should mean
            # near the end of the table too.
            near_end = place <= len(teams) / 3 if strong else place > 2 * len(teams) / 3
            if chance >= nextmatch.SURE and alone >= OWN and near_end:
                found.append((chance, topic, value, usual, place, len(teams)))
        points = []
        for chance, topic, value, usual, place, teams in sorted(found, key=lambda each: -each[0]):
            side = SIDES[topic.key, topic.against]
            if side.family in families:
                continue
            families.add(side.family)
            what, action = (side.strong, side.careful) if strong else (side.weak, side.attack)
            reason = f"{side.fact.format(figure(topic, value))}. The average is {figure(topic, usual)}."
            points.append(Point(
                "side", action if advise else what, reason,
                nextmatch.in_ten(chance), chance, {"kind": "place", "spots": self._spots(topic), "spot": self._spots(topic)[team_id], "place": place, "teams": teams, "words": place_words(place, teams)}, strong))
        return points

    def _spots(self, topic):
        return spots({team: row[0] for team, row in self._standings[topic].items()}, topic.high_is_good)

    # --- who scores the tries ---

    @cached_property
    def _tries(self):
        """({(team, group): tries scored}, {(team, group): tries let in}, {(team, group): {(player id, name): tries}})"""
        group_of = {position: name for name, (positions, *_) in GROUPS.items() for position in positions}
        scored, allowed, scorers = Counter(), Counter(), {}
        for row in self.db.execute(
            f"SELECT s.team_id, {queries.OPPONENT} AS opponent_id, s.position, s.player_id, p.name, SUM(s.tries) AS tries"
            f" {queries.FROM} JOIN players p USING (player_id) WHERE m.season = ? AND m.round BETWEEN ? AND ? AND s.tries > 0"
            " GROUP BY 1, 2, 3, s.player_id", [self.filters.season, self.filters.first_round, self.filters.last_round]):
            group = group_of.get(row["position"])
            if group:
                scored[row["team_id"], group] += row["tries"]
                allowed[row["opponent_id"], group] += row["tries"]
                scorers.setdefault((row["team_id"], group), Counter())[row["player_id"], row["name"]] += row["tries"]
        return scored, allowed, scorers

    def _gone(self, team_id, group):
        """Tries scored for the team by players who can't play for it next."""
        squad = self.squad(team_id)
        scorers = self._tries[2].get((team_id, group), {})
        return 0 if squad is None else sum(count for (player_id, _), count in scorers.items() if player_id not in squad)

    def tries(self, team_id, allowed):
        """[(strength, group, tries, what an average team would have)], most out of the ordinary first."""
        counts, games = self._tries[1 if allowed else 0], {team: len(played) for team, played in self.season.games.items()}
        others = sum(games.values()) - games.get(team_id, 0)
        found = []
        for group in GROUPS:
            elsewhere = sum(count for (team, each), count in counts.items() if each == group and team != team_id)
            usual = elsewhere / others * games.get(team_id, 0) if others else 0
            if usual:
                own = counts[team_id, group] - (0 if allowed else self._gone(team_id, group))
                found.append(((own - usual) / sqrt(usual), group, own, usual))
        return sorted(found, reverse=True)

    def tries_let_in(self, team_id):
        """[(who scored them, tries, what an average team lets in)], most first. Tries by anyone not in GROUPS are left out."""
        return [(f"{group[0].upper()}{group[1:]}", own, usual)
                for _, group, own, usual in sorted(self.tries(team_id, allowed=True), key=lambda each: -each[2])]

    def try_point(self, team_id, allowed):
        """Who gets more tries against a team than usual, or for it. None when nobody clearly does, or when it is all from last season."""
        found, holds = self.tries(team_id, allowed), self._holds("tries")
        if not holds or not found or found[0][0] < STANDS_OUT or len(self.season.games.get(team_id, [])) < FEWEST_GAMES:
            return None
        strength, group, own, usual = found[0]
        _, jerseys = GROUPS[group]
        one = len(jerseys) == 1
        if allowed:
            headline = f"They let {group if not one else f'the other {group}'} score"
            reason = f"They've let in {own} tries by {group if not one else f'the other {group}'}. An average team lets in {usual:.0f}."
        else:
            headline = f"Their {group} score{'s' if one else ''} a lot"
            gone = self._gone(team_id, group)
            squad = self.squad(team_id)
            (_, best), most = next(each for each in self._tries[2][team_id, group].most_common() if squad is None or each[0][0] in squad)
            by = f", {most} of them by {best}" if most > 1 and most < own else ""
            but = f", not counting {gone} by players who are injured or have left" if gone else ""
            reason = f"Their {group} {'has' if one else 'have'} scored {own} tries{by}{but}. An average team's {'has' if one else 'have'} {usual:.0f}."
        return Point("tries", headline, reason, holds, strength, {"kind": "team", "lit": jerseys, "own": own, "usual": usual, "for": team_id, "words": f"{own} tries, average {usual:.0f}"}, not allowed)

    # --- one player against another ---

    def duels(self, us, them):
        """(our mismatches, theirs), biggest first and each player once. Fullbacks are left out: they rarely mark each other."""
        *_, ours, theirs = matchup.compare(self.db, self.filters, us, them, insights.MIN_GAMES,
                                               {team_id: self.line_up(team_id) for team_id in (us, them)})
        return [self._duel(pair, us, them, True) for pair in _each_once(ours)], [self._duel(pair, us, them, False) for pair in _each_once(theirs)]

    def _tacklers(self, position):
        """Everyone who has played enough in a position, as spots by how many of their tackles they make."""
        if position not in self._tackling:
            rated = queries.position_ratings(self.db, self.filters, position, [matchup.DEFENCE], insights.MIN_GAMES)
            self._tackling[position] = spots({player: row[matchup.DEFENCE][0] for player, row in rated.items() if matchup.DEFENCE in row})
        return self._tackling[position]

    def _news(self, player, team_id):
        """Sentences about a player who is coming back from injury, or whose matches this season were for another team."""
        last = self.db.execute(
            "SELECT s.team_id FROM player_match_stats s JOIN matches m USING (match_id) WHERE s.player_id = ? AND m.season = ?"
            " ORDER BY m.date DESC LIMIT 1", (player.player_id, self.filters.season)).fetchone()[0]
        hurt = any(row["player_id"] == player.player_id for row in news.injuries(self.db, team_id))
        return (("" if last == team_id else f" {player.name} has just joined from the {self.names[last]}.")
                + (f" {player.name} is coming back from injury, so check they're playing." if hurt else ""))

    def _duel(self, pair, us, them, mine):
        attacker, defender, position = pair.attacker, pair.defender, pair.attacker.position.lower()
        made = format_value(STATS[matchup.DEFENCE], defender.stats[matchup.DEFENCE][0], "game")
        headline = f"Run {attacker.name} at {defender.name}" if mine else f"Give {defender.name} help against {attacker.name}"
        reason = (f"With the ball, {attacker.name} is better than {_in_ten(attacker.attack)} other {plural(position)}. "
                  f"{defender.name} makes {made} of tackles, worse than {_in_ten(100 - defender.defence)}.")
        others = self._tacklers(pair.defender.position)
        if self.ahead:
            reason += self._news(attacker, us if mine else them) + self._news(defender, them if mine else us)
        return Point("duel", headline, reason, self._holds("duel"), pair.score, {
            "kind": "duel", "runner": attacker.name, "tackler": defender.name, "runs_for": us if mine else them, "made": made,
            "spots": others, "spot": others[defender.player_id],
            "tackles_for": them if mine else us, "words": f"{attacker.position} against {position}"}, mine)

    # --- what is different lately ---

    def changes(self, team_id, limit=1):
        points = []
        for change in self.season.changes(team_id):
            side = SIDES.get((change.topic.key, change.topic.against))
            if side and len(points) < limit:
                points.append(self.change_point(change))
        return points

    @staticmethod
    def change_point(change):
        side = SIDES[change.topic.key, change.topic.against]
        before, after = (figure(change.topic, value) for value in (change.before, change.after))
        return Point(
            "change", side.more if change.after > change.before else side.less,
            f"{side.fact.format(after)}, over the last {change.after_games} games. Before that it was {before}.",
            None, change.strength, {"kind": "change", "before": before, "after": after, "sizes": (change.before, change.after),
                                    "games": change.after_games, "words": f"{before}, then {after}"}, change.good)

    # --- a match-up ---

    def match_up(self, us, them):
        """(what to do, what to watch), at most SHOWN of each and surest first: a mismatch, and what kind of team they are
        likely to be against us. A second mismatch only fills a gap."""
        lists = []
        for duels, strong in zip(self.duels(us, them), (False, True)):
            first = [*duels[:1], *self.sides(them, strong, opponent=us)]
            points = sorted(first, key=lambda point: -point.holds)[:SHOWN]
            lists.append([*points, *duels[1:]][:SHOWN])
        return lists


def _each_once(pairs):
    kept, used = [], set()
    for pair in pairs:
        players = {pair.attacker.player_id, pair.defender.player_id}
        lopsided = pair.attacker.attack >= GOOD_RUNNER and pair.defender.defence <= POOR_TACKLER
        if lopsided and pair.attacker.position != "Fullback" and not players & used:
            used |= players
            kept.append(pair)
    return kept


def _in_ten(rating):
    return "nearly all" if rating >= 95 else f"{max(1, min(9, round(rating / 10)))} in 10"


def plural(position):
    return {"halfback": "halfbacks", "five-eighth": "five-eighths", "second row": "second-rowers"}.get(position, f"{position}s")


# --- players and matches ---

PLAYER_WORDS = {  # (when good, when poor), after "one of the best wingers at" or "below most wingers for"
    "tries": ("scoring tries", "tries"),
    "try_assists": ("setting up tries", "setting up tries"),
    "line_breaks": ("breaking the line", "line breaks"),
    "tackle_breaks": ("beating tacklers", "beating tacklers"),
    "run_metres": ("making metres", "metres"),
    "tackles": ("getting through tackles", "number of tackles"),
    "tackle_efficiency": ("making tackles stick", "tackles that stick"),
    "errors": ("holding onto the ball", "holding onto the ball"),
}
DID = {  # what a team did in one match
    "completion": "finished {} of their sets", "errors": "made {} errors", "play_the_ball_seconds": "took {} seconds to play the ball",
    "set_distance": "made {} metres a set", "run_metres": "ran {} metres", "post_contact_metres": "made {} metres after contact",
    "line_breaks": "broke the line {} times", "tackle_efficiency": "made {} of their tackles", "offloads": "offloaded {} times",
    "penalties_conceded": "gave away {} penalties", "kick_metres": "kicked {} metres",
}
TOP, BOTTOM = 80, 20  # ratings out of 100


def player_points(profile, position):
    """What a player is among the best or worst at, for the position: [(words, good)]."""
    rated = sorted(((rating, key) for key, (_, rating) in profile.items() if key in PLAYER_WORDS), reverse=True)
    best = [PLAYER_WORDS[key][0] for rating, key in rated if rating >= TOP][:3]
    worst = [PLAYER_WORDS[key][1] for rating, key in rated[::-1] if rating <= BOTTOM][:2]
    others = plural(position.lower())
    return [*[(f"One of the best {others} at {words}", True) for words in best],
            *[(f"Below most {others} for {words}", False) for words in worst]]


def match_points(season, match_id, winner, loser):
    """What stood out in a match: the winner's best and the loser's worst against their own usual, furthest
    first, as [(team id, words, usual value, whether it is usual against the other team)]. Points are left out, because the score already says them."""
    found = []
    for team, good in ((winner, True), (loser, False)):
        for item in season.breakdown(match_id, team, at_least=len(SIDES)):
            topic = item["topic"]
            if topic.key in DID and item["good"] == good and item["distance"] >= 1:
                # What one side did is the same fact as what the other let it do.
                doer = team if not topic.against else loser if team == winner else winner
                found.append((item["distance"], doer, topic, item))
    points, seen = [], set()
    for _, doer, topic, item in sorted(found, key=lambda each: -each[0]):
        family = doer, SIDES[topic.key, False].family if (topic.key, False) in SIDES else topic.key
        if family not in seen:
            seen.add(family)
            value = figure(topic, item["value"]) if topic.stat.is_rate else f"{item['value']:,.0f}"
            points.append((doer, DID[topic.key].format(value), figure(topic, item["normal"]), topic.against))
    return points[:SHOWN]

