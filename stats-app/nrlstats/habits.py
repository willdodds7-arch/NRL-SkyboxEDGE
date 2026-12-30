"""How a team plays and who does it, from match statistics alone: the Anti-strat page when nobody has recorded plays.

A source such as NRL.com says how often a team bombs, and who kicked, but not where anyone stood. So this can't say what
a team gives away just before the ball moves. For that, matches have to be tagged from video (see tells.py).

Like brief.py, it only says what `manage.py check-habits` found to last. In 2016 to 2026, from the first half of a season to
the second, and from one season to the next:

- a habit, at STANDS_OUT or more: still true 8 times in 10 in both
- who does a job most: see JOBS
- when a player comes off the bench: within CLOSE minutes 8 times in 10

These were tried and left out, because they were no better than a coin or close to it: who comes off for a bench player (4 times
in 10), who offloads most (5), dropping the other side's bombs (5), bombing more when ahead or behind (6), and captain's challenges (6).
"""

from collections import Counter, defaultdict
from dataclasses import dataclass
from math import sqrt
from statistics import median, quantiles

from . import queries
from .brief import FEWEST_GAMES, STANDS_OUT, place_words, spots
from .queries import Filters

HOLDS, BENCH_HOLDS = 8, 8  # times in 10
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
    Habit("two points", "two_points", "penalties_won", "They kick for goal from {} of the penalties they win", "two points",
          Way("They take the two", "Give away nothing within kicking range. A penalty there usually costs you points.",
              "Take a quick tap when their line is slow to set."),
          Way("They don't take the two much", "After a penalty, set your line straight away. They'll come at you again.",
              "In a close game, take the points.")),
    Habit("ruck", "ruck_infringements", "tackles", "{} of their tackles end in a ruck infringement", "ruck",
          Way("They get caught slowing the ruck", "Get up and play the ball fast. It can win you a fresh set.",
              "Roll away sooner. Teams will play fast to win the restart."), None, "{:.1%}"),
]


@dataclass(frozen=True)
class Job:
    label: str
    column: str
    words: str
    holds: int  # times in 10 that the main player still was one, the lower of the two checks


JOBS = [
    Job("Kicks", "kicks", "of their kicks", 7),
    Job("Bombs", "bombs", "of their bombs", 7),
    Job("Grubbers", "grubbers", "of their grubbers", 7),
    Job("Dummy-half runs", "dummy_half_runs", "of their runs from dummy half", 9),
]
COLUMNS = ["kicks", "bombs", "grubbers", "kick_metres", "runs", "dummy_half_runs", "offloads", "passes", "hit_ups", "tackles", "ruck_infringements"]


@dataclass(frozen=True)
class Seen:
    """A habit that one team has."""
    habit: Habit
    way: Way
    value: str
    usual: str
    strength: float  # above zero for more than other teams
    picture: dict

    @property
    def reason(self):
        return f"{self.habit.fact.format(self.value)}. The average is {self.usual}."


class Habits:
    def __init__(self, db, filters):
        self.db, self.filters = db, filters.only_rounds()
        chosen = "m.season = ? AND m.round BETWEEN ? AND ?"
        values = [filters.season, filters.first_round, filters.last_round]
        self.games = {}  # {team: {match: {column: total}}}
        for row in db.execute(f"SELECT s.team_id, s.match_id, {', '.join(f'SUM(s.{name}) AS {name}' for name in COLUMNS)}"
                              f" {queries.FROM} WHERE {chosen} GROUP BY 1, 2", values):
            self.games.setdefault(row["team_id"], {})[row["match_id"]] = dict(row) | {"two_points": 0, "penalties_won": 0}
        for row in db.execute(
                "SELECT e.match_id, e.team_id, e.type, COALESCE(e.detail, '') AS detail, CASE WHEN e.team_id = m.home_team_id THEN m.away_team_id"
                f" ELSE m.home_team_id END AS other FROM match_events e JOIN matches m USING (match_id) WHERE {chosen}"
                " AND e.type IN ('Penalty', 'Goal', 'Missed goal')", values):
            team, name = (row["other"], "penalties_won") if row["type"] == "Penalty" else (row["team_id"], "two_points")
            if (name == "penalties_won" or row["detail"].startswith("Penalty")) and row["match_id"] in self.games.get(team, {}):
                self.games[team][row["match_id"]][name] += 1
        self.standings = {habit: self._compare(habit) for habit in HABITS}

    def _compare(self, habit):
        """{team: (its share, everyone's share, strength)}. A strength counts how many times bigger than luck the gap is."""
        teams = {team: [(game[habit.part], game[habit.whole]) for game in games.values() if game[habit.part] is not None and game[habit.whole]]
                 for team, games in self.games.items()}
        teams = {team: pairs for team, pairs in teams.items() if len(pairs) >= FEWEST_GAMES}
        whole = sum(each for pairs in teams.values() for _, each in pairs)
        if len(teams) < 2 or not whole:
            return {}
        usual, found = sum(part for pairs in teams.values() for part, _ in pairs) / whole, {}
        for team, pairs in teams.items():
            total = sum(each for _, each in pairs)
            share = sum(part for part, _ in pairs) / total
            error = sqrt(sum((part - share * each) ** 2 for part, each in pairs) * len(pairs) / (len(pairs) - 1)) / total
            found[team] = share, usual, (share - usual) / error if error else 0
        return found

    def of(self, team_id):
        """[Seen], surest first. Only habits that are clearly out of the ordinary, and near one end of the table."""
        found = []
        for habit, teams in self.standings.items():
            if team_id not in teams:
                continue
            share, usual, strength = teams[team_id]
            place = 1 + sum(other > share for other, *_ in teams.values())
            way = habit.much if strength > 0 else habit.little
            near_end = place <= len(teams) / 3 or place > 2 * len(teams) / 3
            if way and abs(strength) >= STANDS_OUT and near_end:
                along = spots({team: row[0] for team, row in teams.items()})
                words = place_words(place, len(teams)).replace("best", "highest").replace("Best", "Highest").replace("worst", "lowest").replace("Worst", "Lowest")
                found.append(Seen(habit, way, habit.show.format(share), habit.show.format(usual), strength,
                                  {"kind": "place", "spots": along, "spot": along[team_id], "words": words}))
        first = {}
        for each in sorted(found, key=lambda each: -abs(each.strength)):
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


def check(db):
    """[(words, {what: (times it was still true, times it was said)})], for the later half of a season and for the next season."""
    halves, years = [], []
    seasons = {row["season"]: row for row in queries.seasons(db)}
    whole = {year: Habits(db, Filters(year, row["first_round"], row["last_round"])) for year, row in seasons.items()}
    for year, row in seasons.items():
        middle = (row["first_round"] + row["last_round"]) // 2
        halves.append((Habits(db, Filters(year, row["first_round"], middle)), Habits(db, Filters(year, middle + 1, row["last_round"]))))
        if year + 1 in whole:
            years.append((whole[year], whole[year + 1]))
    return [("later in the season", _count(halves)), ("in the next season", _count(years))]


def _count(pairs):
    held = defaultdict(lambda: [0, 0])

    def count(what, still):
        held[what][0] += bool(still)
        held[what][1] += 1
    for early, late in pairs:
        for team in early.games:
            for seen in early.of(team):
                if team in late.standings[seen.habit]:
                    count("habits", (late.standings[seen.habit][team][2] > 0) == (seen.strength > 0))
            if team not in late.games:
                continue
            for job, (main, *_) in early.players(team):
                after = _times(late, team, job.column)
                if after[main[0]]:  # someone who left no longer does the job, and the page says so
                    count(job.label, after.most_common(1)[0][0] == main[0])
            after = {player_id: minute for player_id, _, _, minute, *_ in late.bench(team)}
            for player_id, _, _, minute, *_ in early.bench(team):
                if player_id in after:
                    count("bench", abs(after[player_id] - minute) <= CLOSE)
    return {what: tuple(numbers) for what, numbers in held.items()}


def _times(habits, team_id, column):
    return Counter(dict(habits.db.execute(
        f"SELECT s.player_id, SUM(s.{column}) {queries.FROM} WHERE s.team_id = ? AND m.season = ? AND m.round BETWEEN ? AND ? GROUP BY 1",
        [team_id, habits.filters.season, habits.filters.first_round, habits.filters.last_round]).fetchall()))
