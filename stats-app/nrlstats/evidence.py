"""The limits and luck tests behind every trend, for match statistics and for plays.

They follow the project spec's section "What counts as a trend". A page makes hundreds
of comparisons, so luck may pass only 1 in 1,000 of them.
"""

from functools import lru_cache
from heapq import heapreplace
from itertools import accumulate, islice
from math import erfc, exp, sqrt
from operator import itemgetter
from random import Random

CHANCE, Z_FOR_CHANCE = 0.001, 3.2905  # and its normal quantile, two-sided
# The smallest gap between two rates that matters: part of the higher rate, within limits.
PART_OF_RATE, FEWEST_POINTS, MIN_POINTS = 1 / 3, 0.02, 0.10
CHANGE_GAMES = 6  # games needed on each side of a change
SHORT_RUNS = (4, 5)  # newer changes than that can only be early signs
LATER_GAMES = 4  # a strong trend was already one before these games, and they show it too
SHUFFLES = 5000
START_FIT = 4  # how much worse than the best start another may fit and still be likely


def needed_t(freedom, z=Z_FOR_CHANCE):
    """The t value that luck beats 1 time in 1,000, or as often as `z` says (Cornish-Fisher expansion)."""
    return (z + (z**3 + z) / (4 * freedom) + (5 * z**5 + 16 * z**3 + 3 * z) / (96 * freedom**2)
            + (3 * z**7 + 19 * z**5 + 17 * z**3 - 15 * z) / (384 * freedom**3))


def chance_of(t, freedom):
    """How often luck alone gives a t value at least this big, either way."""
    low, high = 0, 12
    for _ in range(40):
        middle = (low + high) / 2
        low, high = (middle, high) if needed_t(freedom, middle) < t else (low, middle)
    return erfc(low / sqrt(2))


def _starts(games, cuts, min_plays):
    """(sum of squares that a change from each start explains, start), and the sum of squares in all."""
    plays = sum(n for _, n in games)
    rate = sum(total for total, _ in games) / plays if plays else 0
    found, ahead, before, spread = [], 0, 0, 0
    last = len(games) - CHANGE_GAMES
    for start, (total, n) in enumerate(games, 1):
        ahead += total - rate * n
        before += n
        spread += (total - rate * n) ** 2 / n if n else 0
        if (start in cuts if cuts else CHANGE_GAMES <= start <= last) and min(before, plays - before) >= min_plays:
            found.append((ahead * ahead * plays / (before * (plays - before)), start))
    return found, spread


def best_start(games, cuts=None, min_plays=20):
    """(strength of evidence, where the recent games begin) for the start that divides
    the games most clearly, or None. `games` is a list of (total, plays), oldest first.
    `cuts` limits which starts are tried. Match statistics count one "play" per game.

    This is the start that leaves the least spread inside the two groups, taken together.
    Judging each group by its own spread instead would favour a start that happens to
    leave a few steady games on one side, and so date a change rounds too late.
    """
    found, spread = _starts(games, cuts, min_plays)
    if not found:
        return None
    explained, start = max(found, key=lambda each: each[0])
    left = spread - explained
    if left <= 1e-12 * max(1, spread):
        return (float("inf") if explained > 1e-12 else 0), start
    return sqrt(explained * (len(games) - 2) / left), start


def likely_starts(games, min_plays=20):
    """The first and last start that fit nearly as well as the best one. In made-up seasons
    with a known change, the true start was between them 9 times in 10."""
    found, spread = _starts(games, None, min_plays)
    left = [(max(0, spread - explained), start) for explained, start in found]
    limit = min(left)[0] * exp(START_FIT / len(games)) + 1e-12
    fits = [start for rest, start in left if rest <= limit]
    return min(fits), max(fits)


@lru_cache(maxsize=32)
def _orders(size):
    """SHUFFLES random orders of a list of that size. They are always the same ones, so a page
    shows the same findings each time and many comparisons can share them."""
    rng, order, found = Random(0), list(range(size)), []
    for _ in range(SHUFFLES):
        rng.shuffle(order)
        found.append(itemgetter(*order))
    return found


def shuffled_bar(games, evidence, min_plays=20):
    """The strength of evidence that the best start reaches in 1 of 1,000 shuffles of the
    games, or None if that is more than `evidence`."""
    games = list(games)
    plays = sum(n for _, n in games)
    if not plays or len(games) < 2 * CHANGE_GAMES:
        return 0
    rate = sum(total for total, _ in games) / plays
    ahead, sizes = [total - rate * n for total, n in games], [n for _, n in games]
    # The spread in all is the same in any order, so the more a start explains the stronger it is.
    spread = sum(gap * gap / n for gap, n in zip(ahead, sizes) if n)
    first, last = CHANGE_GAMES - 1, len(games) - CHANGE_GAMES
    best = [0] * round(SHUFFLES * CHANCE)

    def strength(explained):
        left = spread - explained
        if left <= 1e-12 * max(1, spread):
            return float("inf") if explained > 1e-12 else 0
        return sqrt(explained * (len(games) - 2) / left)
    for order in _orders(len(games)):
        sums, before = accumulate(order(ahead)), accumulate(order(sizes))
        found = max([gap * gap / (n * (plays - n)) for gap, n in islice(zip(sums, before), first, last)
                     if min_plays <= n <= plays - min_plays], default=0) * plays
        if found > best[0]:
            heapreplace(best, found)
            if strength(best[0]) >= evidence:
                return None  # no need to finish: luck already does it too often
    return strength(best[0])


def beats_shuffles(games, evidence, min_plays=20):
    """Whether the best start in shuffled games is almost never as clear as `evidence`."""
    return shuffled_bar(games, evidence, min_plays) is not None
