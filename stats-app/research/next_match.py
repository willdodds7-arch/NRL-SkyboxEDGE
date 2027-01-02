"""When the app says something about a team, is it true in that team's very next match?

    python research/next_match.py nrl.db          # for a few limits on how sure a tip must be

Before each round of 2017 to 2023 it reads what the pages would have shown: from the season so far once 6 rounds are played, and from
the whole of the last season until then. In the app, those first rounds also count this season's matches so far, which this leaves out.

- said: how sure the app was, on average. Right: how often it was true.
- luck: how often teams the app said nothing about fell on the same side of the average.
"""

import sqlite3
import sys
from collections import defaultdict
from multiprocessing import Pool

import panel
from forecast import averages, shares
from nrlstats import nextmatch, queries
from nrlstats.brief import SIDES, Brief
from nrlstats.habits import Habits
from nrlstats.queries import Filters

LIMITS = (0.6, 0.65)
TOPICS = {"tackle_efficiency": "missed tackles"}


def season(job):
    path, year, limit = job
    nextmatch.SURE = limit
    db = sqlite3.connect(path)
    db.row_factory = sqlite3.Row
    rows, gaps = panel.load(path), {}  # {name: {(round, team): how far above the average}}
    for name, (part, whole) in (panel.HABITS | panel.SIDES | panel.SCORERS).items():
        data = shares(rows, part, whole)
        gap = data["part"] / data["whole"] - averages(data)
        gaps[name] = {(row["round"], row["team"]): each for row, each in zip(rows, gap) if row["season"] == year and each == each}
    against = {(row["round"], row["team"]): row["against"] for row in rows if row["season"] == year}
    before = next(row for row in queries.seasons(db) if row["season"] == year - 1)
    found, silent, teams = [], defaultdict(list), 0
    for number in range(1, max(each for each, _ in against) + 1):
        early = number < 7
        if number <= 1 or not early:
            filters = Filters(year - 1, before["first_round"], before["last_round"]) if early else Filters(year, 1, number - 1)
            habits, brief = Habits(db, filters), Brief(db, filters)
        for (each, team), other in against.items():
            if each != number:
                continue
            teams += 1
            said = {("habit", seen.habit.key, False): (seen.high, seen.chance) for seen in habits.of(team)}
            for strong in (True, False):
                for point in brief.sides(team, strong, advise=False, opponent=other):
                    key, allowed = next(key for key, side in SIDES.items() if point.headline == (side.strong if strong else side.weak))
                    topic = next(topic for topic in brief._standings if (topic.key, topic.against) == (key, allowed))
                    high = topic.high_is_good == strong
                    said["side", TOPICS.get(key, key), allowed] = high != (key in TOPICS), point.strength
            for allowed in (False, True):
                calls = brief.tries(team, allowed)
                if calls and calls[0][0] >= 2:
                    said["tries", f"tries by {calls[0][1]}", allowed] = True, 0
            for kind, names in (("habit", panel.HABITS), ("side", panel.SIDES | {"offloads": 0}), ("tries", panel.SCORERS)):
                for name in names:
                    for allowed in (False, True) if kind != "habit" else (False,):
                        gap = gaps[name].get((number, other if allowed else team))
                        if gap is None:
                            continue
                        if (kind, name, allowed) in said:
                            found.append(((kind, name, allowed), early, *said[kind, name, allowed], gap > 0))
                        else:
                            silent[kind, name, allowed].append(gap > 0)
    return limit, found, dict(silent), teams


if __name__ == "__main__":
    counts, silent, teams = defaultdict(list), defaultdict(list), defaultdict(int)
    with Pool() as pool:
        for limit, found, quiet, played in pool.imap(season, [(sys.argv[1], year, limit) for limit in LIMITS for year in panel.CHOOSE]):
            teams[limit] += played
            for what, *each in found:
                counts[limit, what].append(each)
            for what, each in quiet.items():
                silent[limit, what] += each

    def line(words, limit, whats, early=None):
        calls = [(each, what) for what in whats for each in counts[limit, what] if early in (None, each[0])]
        if calls:
            high = {what: sum(silent[limit, what]) / len(silent[limit, what]) for what in whats}
            sure, right, luck = (100 * sum(each) / len(calls) for each in zip(*(
                (chance, was_said == was, high[what] if was_said else 1 - high[what]) for (_, was_said, chance, was), what in calls)))
            print(f"{words:42} said {sure:3.0f}%  right {right:3.0f}%  luck {luck:3.0f}%  {len(calls)} times, {len(calls) / teams[limit]:.1f} a team")

    for limit in LIMITS:
        print(f"\nat least {limit:.0%} sure")
        for kind in ("habit", "side", "tries"):
            whats = sorted(what for each, what in list(counts) if each == limit and what[0] == kind)
            line(f"all {kind}", limit, whats)
            line(f"  rounds 1 to 6, {kind}", limit, whats, True)
            if limit == nextmatch.SURE:
                for what in whats:
                    line(f"  {what[1]}{' let in' if what[2] else ''}", limit, [what])
