"""When the app says a team has a habit, does that team do it in its very next match?

    python research/next_match.py nrl.db

`manage.py check-habits` and `check-brief` ask whether a habit was still there over the rest of the season. This asks about one match,
which is what a coach is preparing for. Before each round of 2017 to 2023 it reads what the app would have shown from the rounds before it.
"Luck" is how often teams the app said nothing about fell on the same side of the average.
"""

import sqlite3
import sys
from collections import defaultdict
from multiprocessing import Pool

import panel
from forecast import averages, shares
from nrlstats.brief import SIDES, Brief
from nrlstats.habits import Habits
from nrlstats.queries import Filters


def season(job):
    path, year = job
    db = sqlite3.connect(path)
    db.row_factory = sqlite3.Row
    rows = panel.load(path)
    gaps = {}  # {name: {(round, team): how far above the average}}
    for name, (part, whole) in (panel.HABITS | panel.SIDES | panel.SCORERS).items():
        data = shares(rows, part, whole)
        gap = data["part"] / data["whole"] - averages(data)
        gaps[name] = {(row["round"], row["team"]): each for row, each in zip(rows, gap) if row["season"] == year and each == each}
    against = {(row["round"], row["team"]): row["against"] for row in rows if row["season"] == year}
    found = []  # (what, whether the app said high, whether it was)
    silent = defaultdict(list)
    for number in range(7, max(each for each, _ in against) + 1):
        filters = Filters(year, 1, number - 1)
        habits, brief = Habits(db, filters), Brief(db, filters)
        for (each, team), other in against.items():
            if each != number:
                continue
            said = {("habit", seen.habit.key, False): seen.strength > 0 for seen in habits.of(team)}
            for strong in (True, False):
                for point in brief.sides(team, strong, advise=False):
                    key, allowed = next(key for key, side in SIDES.items() if point.headline == (side.strong if strong else side.weak))
                    name = {"tackle_efficiency": "missed tackles"}.get(key, key)
                    topic = next(topic for topic in brief._standings if (topic.key, topic.against) == (key, allowed))
                    good_is_high = topic.high_is_good and key != "tackle_efficiency"
                    said["side", name, allowed] = strong == good_is_high
            for allowed in (False, True):
                calls = brief.tries(team, allowed)
                if calls and calls[0][0] >= 2:
                    said["tries", f"tries by {calls[0][1]}", allowed] = True
            for kind, name, allowed in [("habit", name, False) for name in panel.HABITS] + [
                    ("side", name, allowed) for name in panel.SIDES for allowed in (False, True)] + [
                    ("tries", name, allowed) for name in panel.SCORERS for allowed in (False, True)]:
                gap = gaps[name].get((number, other if allowed else team))
                if gap is None:
                    continue
                if (kind, name, allowed) in said:
                    found.append(((kind, name, allowed), said[kind, name, allowed], gap > 0))
                else:
                    silent[kind, name, allowed].append(gap > 0)
    return found, dict(silent)


if __name__ == "__main__":
    counts, silent = defaultdict(list), defaultdict(list)
    with Pool() as pool:
        for found, quiet in pool.imap(season, [(sys.argv[1], year) for year in panel.CHOOSE]):
            for what, said, was in found:
                counts[what].append((said, was))
            for what, each in quiet.items():
                silent[what] += each
    totals = defaultdict(lambda: [0, 0, 0.0])
    for what, pairs in sorted(counts.items()):
        high = sum(silent[what]) / len(silent[what])
        right, luck = sum(said == was for said, was in pairs), sum(high if said else 1 - high for said, _ in pairs)
        print(f"{what[0]:6} {what[1] + (' let in' if what[2] else ''):32} right {100 * right / len(pairs):3.0f}%  luck {100 * luck / len(pairs):3.0f}%  said {len(pairs)}")
        totals[what[0]] = [a + b for a, b in zip(totals[what[0]], (right, len(pairs), luck))]
    for kind, (right, said, luck) in totals.items():
        print(f"all {kind}: right {100 * right / said:.0f}%, luck {100 * luck / said:.0f}%, said {said}")
