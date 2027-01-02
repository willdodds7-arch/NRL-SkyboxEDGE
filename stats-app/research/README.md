# How accurate is the anti-strat advice?

Tests on real NRL.com matches. The scripts are not part of the app and need `numpy` (in `requirements-dev.txt`). Each takes the path of the database.

| Script | Question |
| --- | --- |
| `next_match.py` | When the app says something about a team, is it true in that team's very next match? |
| `players_next.py` | The same for who kicks, when the bench comes on, and one player against another |
| `forecast.py` | How well can the next match be forecast, and can we do better than the app does now? |
| `settings.py` | Which settings should the app's own forecast, `nrlstats/nextmatch.py`, use, and can its chances be believed? |
| `advice_pays.py` | Do teams get better results when they do what a tip says, against the teams it is meant for? |

Settings are chosen on 2017 to 2023. **2024 to 2026 are kept for one final test, which has not been run yet**, so every figure below is from the
seasons the settings were chosen on. The app's own rules, and which habits it shows, were picked earlier with all seasons in view.

## Found on 2017 to 2023

**What the app says about an opponent, in the very next match** (`next_match.py`). "Before" is what the app showed until January 2027, when it asked
only whether a team was clearly different so far. That count starts at round 7. "Now" is at least 60% sure, for every round.

| What the app says | Before | Now | Luck | Shown now |
| --- | --- | --- | --- | --- |
| Habits | 70% | 70% | 50% | 2.1 a team |
| Strengths and weaknesses | 65% | 69% | 50% | 3.2 a team |
| Who scores the tries, and who lets them in | 40% | 40%, after round 6 | 32% | background only |

- What the app now says can be believed on average: it said 67% for habits and 69% for strengths and weaknesses.
- When all it has is last season, habits were right 65% of the time and strengths and weaknesses 64%, a little less than it says. In the app, every new
  round counts at once, which this test leaves out. Try scorers were right 31% of the time then, no better than luck, so they are not shown.
- Kicking for goal from penalties, and a team's number of errors, were right less than 60% of the time even when the forecast was surest, so they are not tips.
- An older check asked what was still true over the rest of a season. That gave "8 times in 10", which says nothing about one match.

**Players, in the very next match** (`players_next.py`), if they played in it:

| What the app says | From the season so far | From last season | Luck |
| --- | --- | --- | --- |
| The main kicker kicks most again | 83% | 75% | |
| The same for bombs | 79% | 73% | |
| The same for grubbers | 73% | 74% | |
| The same for dummy-half runs | 89% | 94% | |
| A bench player comes on within 5 minutes of the usual minute | 71% | 64% | 45% to 52% |
| A mismatch between two players is lopsided the way it said | 71% | 64% | 47% to 50% |

**Forecasting the next match** (`forecast.py`). Raw season averages, as the app used before, are often further from the next match than simply guessing the
league average. Pulling a team towards the average, keeping about half of last season, and counting recent matches more fixes that for almost every
statistic. Adding what the opponent usually lets teams do helps most for metres, line breaks, missed tackles and play-the-ball speed.

**The app's own forecast** (`settings.py`). `nrlstats/nextmatch.py` does this with one group of settings for every statistic and gives a chance. Its chances
can be believed: when it said 65% to 70% it was right 68% of the time, and when it said 70% to 80%, 75%. Keeping 0.8 of last season did very slightly better overall than 0.6,
but was too sure of itself in the first three rounds, so the app keeps 0.6.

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
