"""The limits and luck tests behind every trend, for match statistics and for plays.

They follow the project spec's section "What counts as a trend". A page makes hundreds
of comparisons, so luck may pass only 1 in 1,000 of them.
"""

from math import sqrt
from random import Random

CHANCE, Z_FOR_CHANCE = 0.001, 3.2905  # and its normal quantile, two-sided
# The smallest gap between two rates that matters: part of the higher rate, within limits.
PART_OF_RATE, FEWEST_POINTS, MIN_POINTS = 1 / 3, 0.02, 0.10
CHANGE_GAMES = 6  # games needed on each side of a change
SHORT_RUNS = (4, 5)  # newer changes than that can only be early signs
LATER_GAMES = 4  # a strong trend was already one before these games, and they show it too
SHUFFLES = 5000


def needed_t(freedom, z=Z_FOR_CHANCE):
    """The t value that luck beats 1 time in 1,000, or as often as `z` says (Cornish-Fisher expansion)."""
    return (z + (z**3 + z) / (4 * freedom) + (5 * z**5 + 16 * z**3 + 3 * z) / (96 * freedom**2)
            + (3 * z**7 + 19 * z**5 + 17 * z**3 - 15 * z) / (384 * freedom**3))


def best_start(games, cuts=None, min_plays=20):
    """(strength of evidence, where the recent games begin) for the start that divides
    the games most clearly, or None. `games` is a list of (total, plays), oldest first.
    `cuts` limits which starts are tried. Match statistics count one "play" per game.

    Running sums make each start cheap to try, because the luck test does it thousands of times.
    """
    sums, running = [(0, 0, 0, 0, 0)], (0, 0, 0, 0, 0)
    for total, n in games:
        a, b, c, d, e = running
        running = a + total, b + n, c + total * total, d + total * n, e + n * n
        sums.append(running)
    best = None
    for cut in cuts or range(CHANGE_GAMES, len(games) - CHANGE_GAMES + 1):
        rates, error = [], 0
        for count, (total, n, squares, crossed, plays_squared) in (
                (cut, sums[cut]), (len(games) - cut, [end - start for end, start in zip(running, sums[cut])])):
            if n < min_plays:
                break
            rate = total / n
            rates.append(rate)
            error += max(0, squares - 2 * rate * crossed + rate * rate * plays_squared) / (n * n) * count / (count - 1)
        if len(rates) == 2:
            gap = abs(rates[1] - rates[0])
            evidence = gap / sqrt(error) if error > 1e-18 else float("inf") if gap > 1e-9 else 0
            if best is None or evidence > best[0]:
                best = evidence, cut
    return best


def beats_shuffles(games, evidence, min_plays=20):
    """Whether the best start in shuffled games is almost never as clear as `evidence`."""
    rng, games = Random(0), list(games)
    allowed = SHUFFLES * CHANCE
    for _ in range(SHUFFLES):
        rng.shuffle(games)
        found = best_start(games, min_plays=min_plays)
        if found and found[0] >= evidence:
            allowed -= 1
            if allowed <= 0:
                return False  # no need to finish: luck already does it too often
    return True
