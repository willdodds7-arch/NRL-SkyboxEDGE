"""Do teams do better when they do what a tip says, against the opponents it is meant for?

    python research/advice_pays.py nrl.db            # 2017 to 2023
    python research/advice_pays.py nrl.db --final    # 2024 to 2026, only to confirm what stood out above

A tip says "do X, because they are Y". So X should help more against teams that are more Y, and that is what is measured: the extra
points of margin when X and Y are each one standard deviation up, beyond what X and Y go with alone. The margin is compared with
what both sides' earlier matches and the home ground led us to expect, and Y is forecast from earlier matches.

- on the day: X is what the team did, compared with its own usual. A team that is winning plays differently, so this shows a link, not a cause.
- by style: X is only what the team usually does, known before the match. The score can't have caused it, but it isn't a choice made for this opponent.

Only tips whose action leaves a mark in the statistics can be tested. The rest are listed in UNTESTED.
"""

import sys
from math import erf, sqrt

import numpy as np

import panel
from forecast import Way, averages, forecast, shares

WAY = Way(8, 0.5, 12)
FURTHEST = 3
RUNS = {group: f"runs by {group}" for group in panel.GROUPS}
TIPS = [  # (what the opponent is, forecast from: (statistic, let in), what the tip says, statistic for the action, 1 for more or -1 for less)
    ("don't make many metres", "run_metres", False, -1, "kick long", "kick length", 1),
    ("don't get far in a set", "set_distance", False, -1, "kick long", "kick length", 1),
    ("let in a lot of metres", "run_metres", True, 1, "send forwards straight at them", "hit-ups", 1),
    ("let teams play the ball fast", "play_the_ball_seconds", True, -1, "run from dummy half", "dummy half", 1),
    ("let teams play the ball fast", "play_the_ball_seconds", True, -1, "play the ball fast", "play_the_ball_seconds", -1),
    ("give away a lot of penalties", "penalties_conceded", False, 1, "play the ball fast", "play_the_ball_seconds", -1),
    ("get caught slowing the ruck", "ruck", False, 1, "play the ball fast", "play_the_ball_seconds", -1),
    ("miss a lot of tackles", "missed tackles", False, 1, "run at them", "hit-ups", 1),
    ("don't miss many tackles", "missed tackles", False, -1, "send support runners", "offloads", 1),
    ("let teams offload", "offloads", True, 1, "look for the offload", "offloads", 1),
    ("let in a lot of line breaks", "line_breaks", True, 1, "back your set plays", "passes", 1),
    ("bomb a lot", "bombs", False, 1, "get your best catchers under it", "kick_defusal", 1),
] + [(f"let in tries by {group}", f"tries by {group}", True, 1, "get them the ball", RUNS[group], 1) for group in panel.GROUPS]
UNTESTED = ["make them play long sets", "be patient", "get numbers in the tackle", "win the first three tackles", "tackle one-on-one", "hold your line",
            "markers stay square", "wrap up the ball", "edges hold their width", "drop your back three deeper", "slow down their play-the-ball"]


def ordinary(values):
    """In standard deviations, none beyond FURTHEST, so that no single odd match decides the answer."""
    middle, spread = np.median(values), np.subtract(*np.percentile(values, [75, 25])) / 1.349
    values = np.clip((values - middle) / spread, -FURTHEST, FURTHEST)
    return (values - values.mean()) / values.std()


def fit(margin, action, trait, match):
    """(points, standard error) of the action and the trait together. The two rows of a match count as one."""
    use = ~np.isnan(margin + action + trait)
    y, x, z, match = margin[use], action[use], trait[use], match[use]
    x, z = ordinary(x), ordinary(z)
    table = np.column_stack([np.ones(len(y)), x, z, x * z])
    inverse = np.linalg.inv(table.T @ table)
    worth = inverse @ table.T @ y
    _, group = np.unique(match, return_inverse=True)
    pull = np.zeros((group.max() + 1, 4))
    np.add.at(pull, group, table * (y - table @ worth)[:, None])
    return worth[3], sqrt((inverse @ pull.T @ pull @ inverse)[3, 3])


if __name__ == "__main__":
    path, seasons = sys.argv[1], panel.FINAL if "--final" in sys.argv else panel.CHOOSE
    rows = panel.load(path)
    db = panel.sqlite3.connect(path)
    group_of = {position: group for group, (positions, *_) in panel.GROUPS.items() for position in positions}
    for row in rows:
        row.update(dict.fromkeys(RUNS.values(), 0))
    where = {(row["match"], row["team"]): row for row in rows}
    for match, team, position, runs in db.execute("SELECT match_id, team_id, position, SUM(runs) FROM player_match_stats GROUP BY 1, 2, 3"):
        if position in group_of:
            where[match, team][RUNS[group_of[position]]] += runs or 0
    names = panel.HABITS | panel.SIDES | panel.SCORERS | {each: (each, "runs") for each in RUNS.values()} | {
        "kick_defusal": ("kick_defusal", None), "margin": ("margin", None)}
    partner = {(row["match"], row["team"]): number for number, row in enumerate(rows)}
    other = np.array([partner[row["match"], row["against"]] for row in rows])
    use = np.isin([row["season"] for row in rows], list(seasons))
    match = np.array([row["match"] for row in rows])[use]
    home = np.array([row["home"] for row in rows])
    told = {}

    def about(name):
        """(share on the day above the average, forecast of the team, forecast of what is let in by its opponent)"""
        if name not in told:
            data = shares(rows, *names[name])
            usual = averages(data)
            told[name] = data["part"] / data["whole"] - usual, forecast(data, usual, WAY), forecast(data, usual, WAY, "against")
        return told[name]

    margin, strength, _ = about("margin")
    known = np.column_stack([strength, strength[other], home])[use]
    known = np.column_stack([np.ones(len(known)), known])
    surprise = margin[use] - known @ np.linalg.lstsq(known, margin[use], rcond=None)[0]
    print(f"{use.sum() // 2} matches. Extra points, give or take two standard errors, and the chance of luck alone doing it")
    print(f"{'They ...':38}{'so ...':34}{'on the day':>22}{'by style':>22}")
    for trait, topic, let_in, end, tip, action, more in TIPS:
        did, usually, _ = about(action)
        theirs = end * (about(topic)[2] if let_in else about(topic)[1][other])[use]
        line = ""
        for each in (did - usually, usually):
            points, error = fit(surprise, more * each[use], theirs, match)
            line += f"{points:+9.2f} ±{2 * error:4.2f} {1 - erf(abs(points / error) / sqrt(2)):6.3f}"
        print(f"{trait:38}{tip:34}{line}")
    print(f"{2 * len(TIPS)} tests, so about {0.1 * len(TIPS):.0f} would fall below 0.05 by luck alone.")
