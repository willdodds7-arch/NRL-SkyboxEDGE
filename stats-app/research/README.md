# How accurate is the anti-strat advice?

Tests on real NRL.com matches. The scripts are not part of the app and need `numpy` (in `requirements-dev.txt`). Each takes the path of the database.

| Script | Question |
| --- | --- |
| `next_match.py` | When the app says a team has a habit, does the team do it in its very next match? |
| `forecast.py` | How well can the next match be forecast, and can we do better than the app does now? |
| `settings.py` | Which settings should the app's own forecast, `nrlstats/nextmatch.py`, use, and can its chances be believed? |
| `advice_pays.py` | Do teams get better results when they do what a tip says, against the teams it is meant for? |

Settings are chosen on 2017 to 2023. **2024 to 2026 are kept for one final test, which has not been run yet**, so every figure below is from the
seasons the settings were chosen on. The app's own rules, and which habits it shows, were picked earlier with all seasons in view.

## Found on 2017 to 2023

**What the app says about an opponent, in the very next match** (`next_match.py`). Luck gets 50% for the first two rows and 32% for the last.

| What the app says | True in the next match | Times said |
| --- | --- | --- |
| Habits | 70% | 4,440 |
| Strengths and weaknesses | 65% | 4,650 |
| Who scores the tries, and who lets them in | 40% | 1,604 |

- The "8 times in 10" on the pages is about the rest of a season, not one match. It should not be read as the chance for Saturday.
- Surest habits: dummy-half runs, passes, hit-ups, offloads. Weakest: ruck infringements, kicking for goal, bombs.

**Forecasting the next match** (`forecast.py`). Raw season averages, as the app uses now, are often further from the next match than simply guessing the
league average. Pulling a team towards the average, keeping about half of last season, and counting recent matches more fixes that for almost every
statistic. Adding what the opponent usually lets teams do helps most for metres, line breaks, missed tackles and play-the-ball speed.

**The app's own forecast** (`settings.py`). `nrlstats/nextmatch.py` does this with one group of settings for every statistic and gives a chance. Its chances
can be believed: when it said 65% to 70% it was right 68% of the time, and when it said 70% to 80%, 75%. No page uses it yet.

**Whether the advice pays** (`advice_pays.py`). 20 tips, each tested two ways on 1,387 matches. No tip was shown to win extra points.

- One stood out the wrong way: giving props and locks more of the runs against teams that let in tries by them went with a worse result (p = 0.001 before
  allowing for 40 tests). A losing side may simply play more through the middle, so this doesn't show that the tip hurts.
- The tests would usually miss anything worth less than about a point, for a team and an opponent that are each one standard deviation from average.
- Eleven other tips leave no mark in the statistics, so they can't be tested. They are listed in the script.

So the page can say what an opponent tends to do, and how often that is right. It can't say that a tip has been shown to win matches.

## What the data can't answer

There are no field positions, sides or set plays. Past matches show what went together, not what caused what. And the Bears have no matches as a club.

NRL.com has no usable player figures for ten or so matches of 2016 to 2021, and timelines that stop early for four. They are left out: see
`panel.py` and the importer. None are in 2024 to 2026.
