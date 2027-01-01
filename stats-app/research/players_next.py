"""Are the lines about players true in the very next match? Who kicks, when a bench player comes on, and one player against another.

    python research/players_next.py nrl.db

It reads what the app would have said before each match of 2017 to 2023: from the season so far once 6 rounds are played, and from
the whole of the last season until then. A player who didn't play in the next match is not counted.

- jobs: whether the main player did the job most again. "Luck" has no fair figure here, so the player's share of the job is given instead.
- bench: whether the player came on within 5 minutes of the usual minute. "Luck" is guessing the league's usual minute for everybody.
- duels: both players started opposite each other. Whether the runner was in the better half of runners in that position, the tackler in the
  worse half of tacklers, and the two together were lopsided the way the app said. "Luck" is every other such pair of starters.
"""

import sqlite3
import sys
from bisect import bisect_left, bisect_right
from collections import Counter, defaultdict
from multiprocessing import Pool
from statistics import fmean, median

import panel
from nrlstats import matchup, queries
from nrlstats.brief import _each_once
from nrlstats.habits import CLOSE, JOBS, Habits
from nrlstats.insights import MIN_GAMES
from nrlstats.queries import Filters
from nrlstats.stats import STATS

KEYS = [*matchup.ATTACK, matchup.DEFENCE]
PER_GAME = {key: f"{queries.aggregate_sql(STATS[key], 'game')} AS {key}" for key in KEYS}


def season(job):
    path, year = job
    db = sqlite3.connect(path)
    db.row_factory = sqlite3.Row
    counts = defaultdict(list)  # {(kind, name, when): [true or a share]}
    whole = {row["season"]: Filters(row["season"], row["first_round"], row["last_round"]) for row in queries.seasons(db)}
    games = [(row["round"], row["match_id"], row["home_team_id"], row["away_team_id"]) for row in db.execute("SELECT * FROM matches WHERE season = ?", [year])]
    figures = defaultdict(dict)
    for row in db.execute("SELECT s.* FROM player_match_stats s JOIN matches USING (match_id) WHERE season = ? AND s.minutes > 0", [year]):
        if row["match_id"] not in panel.NO_FIGURES and row["kicks"] is not None:
            figures[row["match_id"], row["team_id"]][row["player_id"]] = row
    came_on = {}
    for row in db.execute("SELECT e.* FROM match_events e JOIN matches USING (match_id) WHERE season = ? AND type = 'Interchange' ORDER BY match_id, clock, number", [year]):
        if row["match_id"] not in panel.NO_TIMELINE:
            came_on.setdefault((row["match_id"], row["player_id"]), row)
    ordinary = {key: row["clock"] / 60 for key, row in came_on.items() if (row["detail"] or "").startswith("Interchange #")}
    ordinary = {key: minute for key, minute in ordinary.items()
                if any((side.get(key[1]) or {"position": ""})["position"] == "Interchange" for (match, _), side in figures.items() if match == key[0])}
    usual_minute = median(ordinary.values())

    # one match of a starter, as a rating from 0 to 100 among all single matches of starters in that position
    single = {key: defaultdict(list) for key in KEYS}
    made = {}
    for row in db.execute(f"SELECT s.match_id, s.player_id, s.position, {', '.join(PER_GAME[key] for key in KEYS)}"
                          f" {queries.FROM} WHERE m.season = ? AND s.minutes >= 40 GROUP BY s.match_id, s.player_id", [year]):
        if row["position"] in matchup.STARTERS and all(row[key] is not None for key in KEYS):
            made[row["match_id"], row["player_id"]] = row
            for key in KEYS:
                single[key][row["position"]].append(row[key])
    for each in single.values():
        for values in each.values():
            values.sort()

    def rating(row, key):
        values = single[key][row["position"]]
        return 50 * (bisect_left(values, row[key]) + bisect_right(values, row[key])) / len(values)

    for number in range(1, max(each for each, *_ in games) + 1):
        when = "season so far" if number >= 7 else "last season"
        filters = Filters(year, 1, number - 1) if number >= 7 else whole[year - 1]
        habits = Habits(db, filters)
        for _, match, home, away in (each for each in games if each[0] == number):
            for us, them in ((home, away), (away, home)):
                side = figures.get((match, us), {})
                for job, ((main, _, share), *_) in habits.players(us):
                    times = Counter({player: row[job.column] or 0 for player, row in side.items()})
                    if main in side and sum(times.values()):
                        counts["job", job.label, when].append(times[main] == max(times.values()))
                        counts["share", job.label, when].append(times[main] / sum(times.values()))
                for player, _, _, minute, *_ in habits.bench(us):
                    if (match, player) in ordinary:
                        counts["bench", "", when].append(abs(ordinary[match, player] - minute) <= CLOSE)
                        counts["bench luck", "", when].append(abs(ordinary[match, player] - usual_minute) <= CLOSE)
                ours, theirs, pairs, _ = matchup.compare(db, filters, us, them, MIN_GAMES)
                said = {(pair.attacker.player_id, pair.defender.player_id) for pair in _each_once(pairs)[:1]}
                for position in matchup.STARTERS:
                    if position == "Fullback":
                        continue
                    for runner in ours[position]:
                        for tackler in theirs[position]:
                            one, two = made.get((match, runner.player_id)), made.get((match, tackler.player_id))
                            if not one or not two or not one["position"] == two["position"] == position:
                                continue
                            attack, defence = fmean(rating(one, key) for key in matchup.ATTACK), rating(two, matchup.DEFENCE)
                            kind = "duel" if (runner.player_id, tackler.player_id) in said else "other pair"
                            for what, true in (("runner better than most", attack > 50), ("tackler worse than most", defence < 50), ("lopsided as said", attack > defence)):
                                counts[kind, what, when].append(true)
    return dict(counts)


if __name__ == "__main__":
    total = defaultdict(list)
    with Pool() as pool:
        for counts in pool.imap(season, [(sys.argv[1], year) for year in panel.CHOOSE]):
            for key, each in counts.items():
                total[key] += each
    for (kind, name, when), each in sorted(total.items()):
        print(f"{kind:12}{name:26}{when:15}{100 * fmean(each):4.0f}% of {len(each)}")
