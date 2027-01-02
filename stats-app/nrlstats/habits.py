"""How a team plays and who does it, from match statistics alone: the Anti-strat page when nobody has recorded plays.

A source such as NRL.com says how often a team bombs, and who kicked, but not where anyone stood. So this can't say what
a team gives away just before the ball moves. For that, matches have to be tagged from video (see tells.py).

Every figure for how sure something is means the next match, not the rest of the season. They come from 2017 to 2023: see
research/README.md. A habit carries its own chance, from nextmatch.py. Players' jobs and the bench use the figures in JOBS and
BENCH_HOLDS. Nothing here has been shown to win matches: what to try is an idea.

These were tried and left out, because they were no better than a coin or close to it: who comes off for a bench player, who offloads
most, dropping the other side's bombs, bombing more when ahead or behind, captain's challenges, and kicking for goal from penalties.
"""

from collections import defaultdict
from dataclasses import dataclass
from functools import cached_property
from statistics import median, quantiles

from . import nextmatch, queries
from .brief import FEWEST_GAMES, place_words, spots
from .queries import Filters

# Times in 10 in the next match: read from the season so far, and from last season.
BENCH_HOLDS = 7, 6
CLOSE = 5  # minutes either side of when a bench player usually comes on
MAIN = 0.4  # of a job before one player is the one to watch


@dataclass(frozen=True)
class Way:
    """One end of a habit: what it is, what the other side can try, and what the team itself can do about it."""
    headline: str
    answer: str
    fix: str


@dataclass(frozen=True)
class Habit:
    key: str
    part: str  # SQL for what is counted
    whole: str  # and for what it is a share of
    fact: str
    family: str  # only the surest of a family is shown
    much: Way
    little: Way | None
    show: str = "{:.0%}"


HABITS = [
    Habit("bombs", "bombs", "kicks", "{} of their kicks are bombs", "kicks",
          Way("They bomb a lot", "Get your best catchers under the ball early, with someone close by for the loose one.",
              "Mix in low kicks and runs on the last, so their back three can't sit and wait."),
          Way("They don't bomb much", "On the last tackle, expect a low kick or a run. Keep your line up and square.",
              "Put up an early bomb or two, so their back three have to drop off.")),
    Habit("grubbers", "grubbers", "kicks", "{} of their kicks are grubbers", "kicks",
          Way("They like a low kick", "Turn a defender early near your line, and keep your fullback close in behind.",
              "Show the grubber and run it, or go high to the other side."),
          Way("They don't kick low much", "Near your line, look for the high ball or a run.",
              "Slip in a grubber when their fullback starts to hang back.")),
    Habit("kick length", "kick_metres", "kicks", "Their average kick goes {} metres", "kicks",
          Way("They kick long", "Drop your back three deeper before the last tackle, and set up the return.",
              "Kick early in the count now and then, before they drop back."),
          Way("They kick short", "Keep your wingers up and ready to contest, not deep.",
              "Send one long when their wingers creep up."), "{:.0f}"),
    Habit("dummy half", "dummy_half_runs", "runs", "{} of their runs are from dummy half", "dummy half",
          Way("They run from dummy half a lot", "Markers stay square, and don't leave early to chase the pass.",
              "Markers will be waiting for it. Fake the run and pass."),
          Way("They don't run much from dummy half", "Your markers can get off the mark early and chase the pass.",
              "Have your hooker run once or twice early, to hold their markers."), "{:.1%}"),
    Habit("offloads", "offloads", "runs", "They offload on {} of their runs", "offloads",
          Way("They offload a lot", "Wrap up the ball in the tackle, and have someone cover behind.",
              "They'll go for the ball. Run hard and win a quick play-the-ball instead."),
          Way("They don't offload much", "Once they're held, get back in line. The ball rarely comes out.",
              "Pick your moment for an offload when their line has already started to retreat."), "{:.1%}"),
    Habit("passes", "passes", "runs", "They pass {} times for every run", "width",
          Way("They pass a lot before they run", "Edge defenders hold their width, and don't jump in on the first runner.",
              "Send a hard runner off the first pass when their edges sit wide."),
          Way("They run it without passing much", "Pack the middle and meet them early.",
              "Go one pass wider when their middle packs in."), "{:.2f}"),
    Habit("hit-ups", "hit_ups", "runs", "{} of their runs are hit-ups", "width",
          Way("They hit it up a lot", "Put two in each tackle through the middle, and keep fresh forwards on.",
              "Use the hit-up as a decoy and play out the back."),
          Way("They don't hit it up much", "Expect them to go wide early. Get your edges up and talking.",
              "Take a couple of hard hit-ups first, to pull their middle in.")),
    Habit("ruck", "ruck_infringements", "tackles", "{} of their tackles end in a ruck infringement", "ruck",
          Way("They get caught slowing the ruck", "Get up and play the ball fast. It can win you a fresh set.",
              "Roll away sooner. Teams will play fast to win the restart."), None, "{:.1%}"),
]


@dataclass(frozen=True)
class Job:
    label: str
    column: str
    words: str
    holds: tuple  # like BENCH_HOLDS, for the main player doing it most again


JOBS = [
    Job("Kicks", "kicks", "of their kicks", (8, 7)),
    Job("Bombs", "bombs", "of their bombs", (8, 7)),
    Job("Grubbers", "grubbers", "of their grubbers", (7, 7)),
    Job("Dummy-half runs", "dummy_half_runs", "of their runs from dummy half", (9, 9)),
]
COLUMNS = ["kicks", "bombs", "grubbers", "kick_metres", "runs", "dummy_half_runs", "offloads", "passes", "hit_ups", "tackles", "ruck_infringements"]


@dataclass(frozen=True)
class Seen:
    """A habit that one team has."""
    habit: Habit
    way: Way
    value: str
    usual: str
    high: bool  # whether they do it more than other teams
    chance: float  # that they are on the same side of the average in their next match
    picture: dict

    @property
    def holds(self):
        return nextmatch.in_ten(self.chance)

    @property
    def reason(self):
        return f"{self.habit.fact.format(self.value)}. The average is {self.usual}."


def _games(db, filters):
    """{team: [{column: total}]}, a dictionary for each match, oldest first"""
    teams = {}
    for row in db.execute(f"SELECT s.team_id, s.match_id, m.date, {queries.OPPONENT} AS opponent_id, {', '.join(f'SUM(s.{name}) AS {name}' for name in COLUMNS)}"
                          f" {queries.FROM} WHERE m.season = ? AND m.round BETWEEN ? AND ? GROUP BY 1, 2 ORDER BY m.date, 2",
                          [filters.season, filters.first_round, filters.last_round]):
        teams.setdefault(row["team_id"], []).append(row)
    return teams


class Habits:
    def __init__(self, db, filters):
        self.db, self.filters = db, filters.only_rounds()
        self.games = _games(db, self.filters)
        self._now, self._last = nextmatch.spans(db, self.filters)
        self.late = 1 if self._last == self.filters else 0  # which of the two figures in BENCH_HOLDS and JOBS applies
        self.standings = {habit: self._compare(habit) for habit in HABITS}

    @cached_property
    def outlooks(self):
        """{habit: how likely each team is to show it in its next match}"""
        now, last = ([] if span is None else [game for games in (self.games if span == self.filters else _games(self.db, span)).values() for game in games]
                     for span in (self._now, self._last))
        now, last = (sorted(games, key=lambda game: (game["date"], game["match_id"])) for games in (now, last))
        return {habit: nextmatch.Outlook(*([(game["team_id"], game["opponent_id"], game[habit.part], game[habit.whole]) for game in games] for games in (now, last)))
                for habit in HABITS}

    def _compare(self, habit):
        """{team: its share}, for teams with enough games, and {None: everyone's}"""
        teams = {team: [(game[habit.part], game[habit.whole]) for game in games if game[habit.part] is not None and game[habit.whole]]
                 for team, games in self.games.items()}
        teams = {team: pairs for team, pairs in teams.items() if len(pairs) >= FEWEST_GAMES}
        if len(teams) < 2:
            return {}
        return {team: sum(part for part, _ in pairs) / sum(each for _, each in pairs)
                for team, pairs in {**teams, None: [pair for pairs in teams.values() for pair in pairs]}.items()}

    def of(self, team_id):
        """[Seen], surest first. Only habits near one end of the table that the team is likely to show in its next match."""
        found = []
        for habit, teams in self.standings.items():
            if team_id not in teams:
                continue
            usual = teams[None]
            teams = {team: share for team, share in teams.items() if team}
            share = teams[team_id]
            place, high = 1 + sum(other > share for other in teams.values()), share > usual
            way = habit.much if high else habit.little
            chance = self.outlooks[habit].chance(team_id)
            chance = chance if high else 1 - chance
            near_end = place <= len(teams) / 3 or place > 2 * len(teams) / 3
            if way and chance >= nextmatch.SURE and near_end:
                along = spots(teams)
                words = place_words(place, len(teams)).replace("best", "highest").replace("Best", "Highest").replace("worst", "lowest").replace("Worst", "Lowest")
                found.append(Seen(habit, way, habit.show.format(share), habit.show.format(usual), high, chance,
                                  {"kind": "place", "spots": along, "spot": along[team_id], "words": words}))
        first = {}
        for each in sorted(found, key=lambda each: -each.chance):
            first.setdefault(each.habit.family, each)
        return list(first.values())

    def players(self, team_id):
        """[(Job, [(player id, name, share)])] with the three who did each job most."""
        found = []
        for job in JOBS:
            rows = self.db.execute(
                f"SELECT s.player_id, p.name, SUM(s.{job.column}) AS times {queries.FROM} JOIN players p USING (player_id)"
                " WHERE s.team_id = ? AND m.season = ? AND m.round BETWEEN ? AND ? GROUP BY 1, 2 HAVING times > 0 ORDER BY times DESC, p.name",
                [team_id, self.filters.season, self.filters.first_round, self.filters.last_round]).fetchall()
            total = sum(row["times"] for row in rows)
            if rows and rows[0]["times"] >= MAIN * total:
                found.append((job, [(row["player_id"], row["name"], row["times"] / total) for row in rows[:3]]))
        return found

    def bench(self, team_id):
        """[(player id, name, games, usual minute, early, late)] for bench players who come on at much the same time each
        match, earliest first. Early and late hold the middle half of the matches."""
        first = {}
        for row in self.db.execute(
                "SELECT e.match_id, e.player_id, p.name, e.clock, e.detail FROM match_events e JOIN matches m USING (match_id)"
                " JOIN player_match_stats s ON s.match_id = e.match_id AND s.player_id = e.player_id JOIN players p ON p.player_id = e.player_id"
                " WHERE e.type = 'Interchange' AND e.team_id = ? AND s.position = 'Interchange' AND m.season = ? AND m.round BETWEEN ? AND ?"
                " ORDER BY e.match_id, e.clock, e.number", [team_id, self.filters.season, self.filters.first_round, self.filters.last_round]):
            first.setdefault((row["match_id"], row["player_id"]), row)
        minutes, names = defaultdict(list), {}
        for (_, player_id), row in first.items():
            if (row["detail"] or "").startswith("Interchange #"):  # the others were forced, by a head knock or a sin bin
                minutes[player_id].append(row["clock"] / 60)
                names[player_id] = row["name"]
        found = []
        for player_id, each in minutes.items():
            if len(each) >= FEWEST_GAMES:
                early, _, late = quantiles(each, n=4)
                if late - early <= 2 * CLOSE:
                    found.append((player_id, names[player_id], len(each), median(each), early, late))
        return sorted(found, key=lambda each: each[3])

