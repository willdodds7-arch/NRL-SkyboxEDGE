"""Chooses the settings of nrlstats/nextmatch.py on 2017 to 2023, and tests them once on 2024 to 2026.

    python research/settings.py nrl.db
    python research/settings.py nrl.db --final

"loss" is the usual score for a forecast given as a chance: lower is better, and always saying a half gets 0.6931.
"""

import sys
from itertools import product
from math import log
from multiprocessing import Pool

import panel
from nrlstats.nextmatch import HALF_LIFE, LAST, PRIOR, Outlook

NAMES = panel.HABITS | panel.SIDES


def forecasts(job):
    """[(statistic, chance from the team alone, chance with the opponent, whether it was above average)] for one season"""
    path, year, settings = job
    rows = [row for row in panel.load(path) if row["season"] in (year - 1, year)]
    found = []
    for name, (part, whole) in NAMES.items():
        table = {year - 1: [], year: []}
        for row in rows:
            table[row["season"]].append((row["round"], row["team"], row["against"], row[part], 1 if whole is None else row[whole]))
        last = [each[1:] for each in table[year - 1]]
        for number in range(1, max(each[0] for each in table[year]) + 1):
            outlook = Outlook([each[1:] for each in table[year] if each[0] < number], last, *settings)
            for when, team, other, did, out_of in table[year]:
                if when == number and outlook.known and did is not None and out_of:
                    found.append((name, outlook.chance(team), outlook.chance(team, other), did / out_of > outlook.average))
    return settings, found


def loss(pairs):
    return -sum(log(min(max(chance if was else 1 - chance, 0.001), 1)) for chance, was in pairs) / len(pairs)


def table(found):
    for which, words in ((1, "the team alone"), (2, "with the opponent")):
        print(f"\n{words}: loss {loss([(each[which], each[3]) for each in found]):.4f}")
        for low, high in ((0.5, 0.55), (0.55, 0.6), (0.6, 0.65), (0.65, 0.7), (0.7, 0.8), (0.8, 1.01)):
            sure = [(max(each[which], 1 - each[which]), (each[which] > 0.5) == each[3]) for each in found]
            sure = [each for each in sure if low <= each[0] < high]
            print(f"  said {low:.0%} to {min(high, 1):.0%}: on average {sum(each[0] for each in sure) / len(sure):.0%}, right {sum(each[1] for each in sure) / len(sure):.0%} of {len(sure)}")


if __name__ == "__main__":
    path = sys.argv[1]
    with Pool() as pool:
        if "--final" in sys.argv:
            table([each for _, found in pool.map(forecasts, [(path, year, (PRIOR, LAST, HALF_LIFE)) for year in panel.FINAL]) for each in found])
            sys.exit()
        grid, scores = list(product((4, 8, 12), (0.4, 0.6, 0.8), (8, 12, 24))), {}
        for settings, found in pool.imap(forecasts, [(path, year, settings) for settings in grid for year in panel.CHOOSE]):
            scores.setdefault(settings, []).append(found)
    ranked = sorted((loss([(each[2], each[3]) for found in years for each in found]), settings) for settings, years in scores.items())
    for score, settings in ranked[:5] + ranked[-1:]:
        print(f"loss {score:.4f}: prior {settings[0]}, last {settings[1]}, half-life {settings[2]}")
    table([each for found in scores[ranked[0][1]] for each in found])
