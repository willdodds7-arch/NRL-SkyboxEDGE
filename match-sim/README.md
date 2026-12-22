# Match simulator

Simulates full rugby league matches: 26 players moving for 80 minutes, and every pass, kick, run, tackle, missed tackle, error, penalty and play-the-ball that comes out of it.

**None of this is real.** Club names are placeholders. Every player, score and event is invented, and the differences between clubs say nothing about the real ones.

## Run it

You need Python 3.11 or newer.

```sh
cd match-sim
pip install -r requirements.txt
python simulate.py season --out out/season            # Raiders, Dragons, Eels and Tigers, 12 matches
python simulate.py check out/season                   # does it agree with itself, and with real averages?
python simulate.py view out/season 2026-r01-cbr-sgi   # prepare one match for the viewer
python -m http.server -d viewer 8000                  # then open http://127.0.0.1:8000
```

- `season --fixtures fixtures.csv` plays a real or made-up draw. The file needs `round, date, home_team, away_team`.
- `match --home CBR --away PAR --out out/one` plays one match.
- `replay --first 10 --last 12 --out clip.json` writes a few plays for `field-replay/`. There is one in `sample/`.
- `--patterns patterns.json` plants your own patterns in place of the ones in `nrlsim/clubs.py`, and `--answers` moves the answer key out of the season folder. Anyone can read the built-in patterns, so keep the file and the seed out of this repository until the test it is for has been scored. `Traits` in `nrlsim/clubs.py` lists what can be planted. For example, `{"PAR": {"offloads": 1.5, "starts": {"offloads": 12}}, "WST": {}}`.
- The same file can plant tells: cues a defender can see before the ball is played that change what the team does next. For example, `{"PAR": {"tells": [{"cue": "slow play-the-ball", "choice": "kick", "chance": 0.3, "tackles": [3, 4], "zone": [50, 100], "rounds": [1, 12]}]}}`. `chance` is how often the cue decides the choice. The last three are optional. `CUES` and `CHOICES` in `nrlsim/engine.py` list what can be used, and `"ALL"` in place of a team gives every team the same tell.
- `--seed` changes everything that happens. The same seed gives the same season, but only with the same version of this code.

A match takes about 7 seconds on one core. Its positions take about 4 MB. `out/` is ignored by git, so commit the generator and not its output.

Run the tests with `pip install -r requirements-dev.txt` and then `pytest`.

## How it works

The match runs ten times a second. Every player steers towards a target within limits on speed and acceleration. Passes, tackles and tries are decided from where players are at that moment, so an action cannot disagree with the tracks. `check` proves it from the finished files.

A defender close to the ball player makes passes go wrong more often, and makes kicks shorter and wilder. Better kickers kick further and straighter. The sizes are constants at the top of `engine.py`, and are copied into the answer key.

Tiredness builds up from running and collisions. It slows players and makes missed tackles, slow play-the-balls and handling errors more likely.

| File | Job |
| --- | --- |
| `nrlsim/clubs.py` | Clubs, invented squads and planted patterns |
| `nrlsim/engine.py` | Movement, tiredness and everything that happens in a match |
| `nrlsim/export.py` | Writes the files below |
| `nrlsim/check.py` | Checks the files, and holds the real averages with their sources |
| `nrlsim/measure.py` | Measures each planted pattern and tell in the finished files |
| `nrlsim/viewer.py`, `viewer/` | The match viewer |

## Files

`data/` follows the stats app's import format, so `python manage.py import path/to/out/season/data` loads it. The app ignores the extra columns.

- `plays.csv`, `play_actions.csv`: positions are from the view of the team with the ball. It attacks towards x = 100, and y = 0 is its left touchline.
- `tracks/<match_id>.npz`: one file a match, read with `numpy.load`.
  - `positions` [frame, slot, x or y] and `ball` [frame, x, y or height], in centimetres. -32768 means nobody is in that slot, as in a sin bin.
  - `players` [frame, slot]: which entry of `player_ids` is in each slot. Slots 0 to 12 are home.
  - `holder` [frame]: the slot with the ball, or -1. `half_time`: the first frame of the second half. `hz`: 10.
  - Tracks use one fixed view: the home team attacks towards x = 100 in both halves. For the away team's plays, use 100 - x and 68 - y.
- **Clock.** `clock` is seconds from kick-off, and frame = clock x 10. It has no half-time gap. The first half runs a few seconds past 2,400, because play stops at the next dead ball. `half_time` in `matches.csv` gives the exact second.
- Extra action columns:
  - `end_clock`.
  - `catch_x`, `catch_y` and `catch_clock`: where a bouncing kick was gathered.
  - `contested`.
  - `contact_x`: where a run met the first tackler.
  - `restart`: 1 for a six again.
  - `closest` and `closest_player_id`: the nearest opponent in front of the ball player.

`answers/` is the answer key. **Do not load it into the app.** It lists the planted patterns with their size measured in the finished files, each club's and player's hidden settings, the true cause of every error and missed tackle, and everyone's tiredness. Use it to test whether the insights find what is really there and stay quiet otherwise.

## How close it is to real rugby league

`check` prints simulated averages beside published ones. Several real figures come from a single 2026 match, so treat them as a guide.

Known gaps and simplifications:

- Passes, tackles and high-speed metres are a little higher than the real figures used as a guide.
- The clock never stops, and level matches stay drawn because there is no golden point.
- There are no injuries, captain's challenges, video referee checks or short drop-outs.
- Players have no plays or structures by name. Shapes come from simple spacing rules.
- `reason` on an error is what a video tagger could guess. "Unclear" is used when tiredness was the true cause.
