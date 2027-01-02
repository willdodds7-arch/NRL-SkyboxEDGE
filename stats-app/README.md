# NRL stats app

A web app for clubs to study opponents and themselves: player pages, team pages
with a scouting view, a section on opponents' tells, a match-up page for two teams, leaderboards and match pages, all filtered by season and
round, and by team and position where that makes sense.

**It loads every real NRL match of a season**, finals included, from [NRL.com](https://www.nrl.com): about 30 statistics for
every player, the minute of every try, error, penalty and interchange, crowds, referees and the weather. It is for your own,
non-commercial use, as described under "Where the data comes from". Where on the field things happened, and how players moved, is not
public, so the pages about single plays are hidden. To see plays from real matches, tag them from video, which is described
below. Made-up data that fills every page is still there for trying things out, and a banner says which one you are looking at.

## Run it

You need Python 3.11 or newer.

```sh
cd stats-app
python3 -m venv .venv
source .venv/bin/activate        # Windows: .venv\Scripts\activate
pip install -r requirements.txt
python manage.py season 2026     # fetches every real match. The first time takes about 20 minutes
python manage.py run             # then open http://127.0.0.1:5000
```

Name every season you want each time, such as `season 2024 2025 2026`. What was fetched is kept in `data/nrlcom`, so it is only
fetched once.

### After each round

```sh
python manage.py week            # about two minutes
```

It adds the new results and statistics to every season held, brings injuries, squads, the draw and the named sides up to date, and
lists what changed. From February it starts on the new season by itself. Tuesday evening is the best time: the round is over and the
next sides are out.

- Run it whenever you like, even part way through a round or twice. If it is stopped or something is wrong, the site keeps last week's data.
- A match read within 4 days of kick-off is read again next time, because NRL.com corrects its statistics.
- It refuses new data that has lost a match the site already shows.

NRL.com has the same depth of statistics back to 2016, so `season 2016 2017` and so on works too, at about five minutes a season.

The command tells NRL.com that it is `nrl-stats-app/1.0`, because the site refuses Python's default name, and waits between requests.
If NRL.com refuses it with an error 403, stop and ask the NRL. What is already in `data/nrlcom` stays there.

### Where the data comes from

| Source | What it gives | What its terms allow (read December 2026) |
| --- | --- | --- |
| [NRL.com](https://www.nrl.com/terms-of-use) | Player and team statistics, events by the minute, crowds, referees, player heights, weights and ages | Personal, non-commercial use. Anything else needs the NRL's written consent |
| [Open-Meteo](https://open-meteo.com/en/terms) | Temperature, humidity, rain and wind at kick-off | Non-commercial use, with a credit (CC BY 4.0). Commercial use needs its paid plan |
| [TheSportsDB](https://www.thesportsdb.com/docs_terms_of_use.php) | Scores, dates and grounds | Storing it while you develop an app. An app store needs its paid plan |

So get the NRL's consent, or buy a licensed feed, before showing this data to clubs or anyone else. For something you can share in the
meantime, `python manage.py results 2026` loads scores alone from TheSportsDB, and the app hides the pages that need more.

`python manage.py sample` loads made-up player statistics instead. To try the play explorer, run `python manage.py sample-plays`. It
loads made-up plays for four clubs. Their names are real, as placeholders, but every
player, play and result is invented. It is only for testing the code, and `python manage.py preview` refuses it.

With a full season of plays, run `python manage.py save-findings` after each import. It takes
a few minutes, and then the main play explorer pages open quickly. Pages with other filters
still work out what stands out when you open them. Run it again after changing the trend rules.

## Tag real matches

Open **More** at the top of any page and choose **Tag matches from video** (**Real matches** with made-up data), add a match, and choose its video. That can be a file on
your computer, a YouTube link, or a clock to use beside a TV. The video is never copied or uploaded.

At each tackle, press the place on the field and type the ball carrier's number. Everything else is optional:
passes, kicks with where they landed and who caught them, errors with a reason, tacklers, penalties, tries and interchanges.
Press **B** as each ball is played, and the app times the ruck. Every key is shown on its button.

Every other page then works on those matches, at addresses that start with `/real`. They have their own database, so
real and made-up plays never mix. Your tags are in `data/real/tagged.db`: back that file up, because nothing else has them.

The `results` command also fills in the form for you: choose any real result from the list. The list is `data/real/fixtures.csv`,
with the columns `strSeason, intRound, dateEventLocal, strHomeTeam, strAwayTeam, intHomeScore, intAwayScore`.

Tagging does not record where the other players stood, so practice mode, the quiz, line speed and pressure stay
empty for these matches. A detail nobody tagged is shown as blank and never as zero.

## Notes on running it

On a Mac, port 5000 may be taken by AirPlay. Use `python manage.py run --port 5050`.

To share it without a server, save it as a folder of files. The app then runs inside the
visitor's browser, using [Pyodide](https://pyodide.org), and every filter works:

```sh
npm pack pyodide@314.0.8 && tar xzf pyodide-314.0.8.tgz
python manage.py preview package     # writes data/preview
```

The folder holds the whole database, so the command refuses real data unless `source.json` has `"may_share": true`. Add `--private` to make one anyway, for a page that only you can open. It does include `data/real/fixtures.csv` if there is one.
Matches tagged in a preview are kept only where its host gives the page a database, as Claude artifacts do. Elsewhere the page warns that they will be lost.

## Make the Android app

```sh
sudo apt install aapt zipalign apksigner openjdk-21-jdk-headless   # once, on Ubuntu 24.04
python manage.py preview package --private
python manage.py apk --key path/to/apk-key.p12                     # writes data/nrl-match-prep.apk
```

The APK shows `data/preview` in Android's web viewer, so it has the same pages and works without the internet. It needs Android 10
or newer, and `data/nrlcom` as `season` and `week` leave it. The first build downloads about 190 MB of build tools to `data/android-tools`.

- **It holds the whole database.** Anyone who gets the file has the data, so the source's terms decide who may have it.
- **It keeps itself up to date.** When it is opened, and at most every 15 minutes, it asks NRL.com for new results, sides, injuries, squads and
  the draw, and adds them to its own copy of the data. It does this only while it is open. `nrlstats/phone.py` decides what to ask, and
  goes easy on the site: one question every 0.6 seconds, no season before the current one, and nothing for a day if NRL.com refuses.
  Every phone with the app asks NRL.com itself.
- **A new APK is only needed when the app itself changes.** Install it over the old one. The team you picked and the matches you
  tagged stay on the phone. The data starts again from the APK's and then catches up.
- **Keep the key file, and never commit it.** A phone refuses an update signed with another key, so losing it means
  uninstalling the app first. The command makes a new key if the file is not there.

Run the tests with `pip install -r requirements-dev.txt` and then `pytest`. GitHub also uses the Android app on emulators for every pull request, on made-up data: see `.github/workflows/android.yml` and `tests/phone/`.

## How far to trust the win prediction

`python manage.py check-prediction` goes through every match since 2016 in order, guessing each from what came before it.
The method was chosen on 2017 to 2024. In 2025 and 2026, which played no part in that, it picked:

| Way of picking | Winners picked, of 425 |
| --- | --- |
| The app, from the likely sides | 62.4% |
| The app, from the sides that played | 63.1% |
| Whoever is higher on the ladder | 59.1% |
| Always the home side | 55.3% |

- The lead over the ladder is about 3 matches in 100, which could still be luck over two seasons.
- The chances themselves hold up: where it said about 65%, that side won 63% of the time.
- The likely side has about 9 of 13 starters right in round 1 and 11 after that. Old injury lists and squads were
  never published. So for past first rounds it was told who played for the club at some point that year.
- It says nothing about a club that has never played, such as the Bears before their first match.

## Why this stack

Python with Flask, a SQLite database, and pages rendered on the server.

- There is one package to install, no build step, and no database server.
- Python is where most sports analysis happens, so models and reports can reuse this code.
- Every page is a plain address, so an analyst can send a filtered view as a link.

## Before it is hosted

It is already a web app, and Python and Flask can stay. Two things have to change first:

- **Move the database to PostgreSQL** before anyone else logs in. SQLite is one file on one
  server, which is a poor fit for several clubs with private data. The queries are in
  `queries.py`, and some use SQLite-only features such as `GROUP_CONCAT` and sums of comparisons.
- **Keep replay and GPS data out of the database.** One match is about 1.3 million positions
  (26 players and the ball, 10 times a second, for 80 minutes). Store each match as compressed
  files in object storage, list them in the database, and let the browser load the part it plays.

It also needs logins, each club's data kept separate, a production web server and backups.

## How it fits together

| File | Job |
| --- | --- |
| `nrlstats/importer.py` | Checks a folder of CSV files and loads it into the database |
| `nrlstats/thesportsdb.py` | Fetches a season's real results and writes them in that format |
| `nrlstats/nrlcom.py` | Fetches seasons from NRL.com, with the weather, and writes them in that format |
| `nrlstats/weekly.py` | Brings the data up to date after a round, and says what changed |
| `nrlstats/news.py` | Injuries, squad changes, the draw, coaches and how players go after State of Origin |
| `nrlstats/lineups.py` | Each team's likely side, from its squad, its injuries and who has been starting where |
| `nrlstats/prediction.py` | The chance of winning the next match, why, and how often such chances have been right |
| `nrlstats/moments.py` | When tries come and what led to them, from the minute of each event |
| `nrlstats/conditions.py` | How matches differ with the weather, the crowd and the referee |
| `nrlstats/habits.py` | The Anti-strat page from match statistics alone: how a team plays, who does it, and when its bench comes on. |
| `nrlstats/nextmatch.py` | How likely a team is to do something in its next match, from the matches before it. `research/README.md` says how often it was right |
| `nrlstats/brief.py` | The home page: the few things to do and to watch in a match-up, in plain words, with how often such tips are true in the next match |
| `nrlstats/form.py` | A team's record at home, away, in close games and so on, from results alone |
| `nrlstats/sample.py` | Writes made-up data in that same CSV format |
| `nrlstats/schema.sql` | Tables. Statistics are stored per player per match |
| `nrlstats/stats.py` | The list of positions and statistics, and how each is worked out |
| `nrlstats/queries.py` | Every database query |
| `nrlstats/evidence.py` | The limits and luck tests behind every trend |
| `nrlstats/insights.py` | Finds trends, winning patterns and unusual games, with the rules at the top |
| `nrlstats/actions.py` | The list of play types and the ways to filter and split them |
| `nrlstats/explorer.py` | The play explorer's queries |
| `nrlstats/findings.py` | Finds what stands out in any set of plays, with the rules at the top |
| `nrlstats/games.py` | The same for whole sets and games: how sets start and end, tempo, the bench and movement |
| `nrlstats/tracks.py` | Turns player positions into line speed, line depth and other measures of each play |
| `nrlstats/saved.py` | Saves the findings of the main pages, so they open quickly |
| `nrlstats/behind.py` | Shows what is behind a trend: game by game, where on the field and which plays |
| `nrlstats/advice.py` | Ideas for a coach that go with each trend |
| `nrlstats/wording.py` | Puts plays and findings into sentences |
| `nrlstats/play_pages.py` | The play explorer's pages |
| `nrlstats/sample_plays.py` | Writes made-up play-by-play data for four clubs |
| `nrlstats/tagged.py` | Keeps the matches tagged from video, and turns them into the same CSV files as any other source |
| `nrlstats/tag_pages.py` | The tagging pages. `static/tagging.js` holds the rules, such as who has the ball next, and `static/tagging_page.js` runs the page |
| `nrlstats/matchup.py` | Finds player mismatches between two teams |
| `nrlstats/value.py` | Works out what each play was worth in points, as part of an import |
| `nrlstats/decisions.py` | Compares running and kicking on the last tackle |
| `nrlstats/kicking.py` | Rates kickers, allowing for how hard their kicks were |
| `nrlstats/pressure.py` | Pressure ratings, and forced and unforced errors |
| `nrlstats/flow.py` | Who was on top through a match |
| `nrlstats/analysis_pages.py` | The Analysis pages, which show those five |
| `nrlstats/looks.py` | Notes what could be seen just before each ball left dummy half, as part of an import |
| `nrlstats/tells.py` | Finds the cues that give away what a team does next, with the rules at the top |
| `nrlstats/antistrat_pages.py` | The Anti-strat pages, game sheet and quiz, with what to try against each tell and who calls it |
| `nrlstats/search.py` | Finds plays from plain words, with the list of words it knows |
| `nrlstats/similar.py` | Finds the plays that unfolded most like one play |
| `nrlstats/search_pages.py` | The search and similar-plays pages |
| `nrlstats/playbook.py` | The club's saved plays, kept in `data/playbook.db` so that an import does not remove them |
| `nrlstats/playbook_pages.py` | The playbook pages |
| `nrlstats/motion.py` | How everyone moved in each play, read from tracking data into `data/nrl-motion.db`, or rebuilt roughly without it |
| `nrlstats/practice.py` | Gathers an opponent's play for practice mode |
| `nrlstats/static/practice.js` | Runs that play, moves the defender you control and marks what you did |
| `nrlstats/practice_pages.py` | The practice pages: ten of an opponent's plays, or any one play. `static/practice_page.js` draws them |
| `nrlstats/web.py` | Filters and pages |
| `nrlstats/static/style.css` | The shared look. Every colour is set once at the top, for light and dark |
| `nrlstats/templates/_field.html` | Draws the field that the pages share |
| `nrlstats/preview.py` | Saves the site as files that run in a browser, with `preview.js` and `preview_worker.js` |
| `nrlstats/phone.py` | Updates the Android app's data on the phone, with `android/phone_data.js` |
| `nrlstats/apk.py` | Wraps that folder in an Android app, with the screen in `android/` |
| `nrlstats/packing.py` | Makes the database and code small for the preview, and gets the database ready in the browser |
| `nrlstats/preview_compile.mjs` | Compiles the preview's Python ahead of time, so that it starts about three times faster |

## Following a match while it's being played

`/live` lists the matches that are on, about to be or just over. `/live/fixtures/2027/1/MEL` follows one: the kind
(`fixtures` or `trials`), the season, the round and the home team. It answers in JSON:

- `problem`: `null`, `"unavailable"` (no connection, or a page that makes no sense) or `"refused"` (NRL.com said no, so the app stops asking for a day)
- `next`: seconds until it's worth asking again, or `null` for never. A screen should wait this long
- `reading`: the latest that is known, or `null`. It stays when there is a problem

A reading has:

- `state`: `upcoming`, `live` or `over`. Also `half_time`, `golden_point`, `clock` (match seconds), `start` (UTC), `season`, `round`, `venue`, `updated` (when NRL.com changed it)
- `home` and `away`: `team`, `score` (`null` before the match), `counts` of each type of event so far, `figures` for the team, and `players`
  with `jersey`, `position`, `on_field` (`null` when it isn't known) and their own `figures`
- `events`, oldest first: `clock`, `team`, `type`, `detail`, `player`, `player_id`, `off` and `off_id` (who came off, for an interchange), and
  `score` as `[home, away]` when it changed. An error or a penalty is against the team named
- `figures_as_of`: `"now"`, `"full time"`, or `null` when there are none
- `replayed`: whether this is a past match

`live.replay(page, clock)` gives the same for a past match at any moment. NRL.com only keeps the last statistics, so a replay has
no `figures` until full time. The score, the events and the `counts` are right throughout.

NRL.com is only asked while a screen asks, for one match, at most once a minute, and not at all more than two hours before kick-off.
Whether its page gives statistics during a match, and how quickly, can't be known before the trials on 7 February 2027.

## Add a real data source

First check the source's terms. The [NRL's terms](https://nrl.com/terms-of-use)
(read December 2026) limit its site to personal, non-commercial use and forbid copying without
written consent, so its pages are not a source for a club product. The NRL's official
data provider is [Stats Perform](https://www.statsperform.com/team-performance/rugby-league/).

Then write a small script that turns the source into the files below, and run
`python manage.py import path/to/folder`. Nothing else changes. An import replaces
all the data, and only when every row is valid.

Each week, put the new round in a folder of its own and add it:
`python manage.py import path/to/round --add`. It needs `source.json` with the same
name, plus only the files that have something new. Adding a match again replaces
it, so corrections are safe to load. Real data can never be added to sample data.

Keep licensed files and keys out of
git: `data/` and `.env` are already ignored.

- `source.json`: `{"name": "...", "is_sample": false, "terms_url": "https://...", "terms_checked": true}`. It can also say when the data was fetched, as `fetched_at`
- `teams.csv`: `team_id, name, abbreviation, colour` (colour like `#1f4e79`)
- `players.csv`: `player_id, name`, and `height` (cm), `weight` (kg) and `born` if known
- `matches.csv`: `match_id, season, round, stage, date, home_team_id, away_team_id, home_score, away_score`, and if known
  `venue, city, kick_off, attendance, conditions, ground, referee, temperature, humidity, rain, wind`
  (stage is `regular` or `finals`; finals carry on the round numbers)
- `byes.csv`: `season, round, team_id`
- `player_match_stats.csv`: `match_id, player_id, team_id, position, jersey`, then the
  statistics in `RAW_STATS` in `stats.py`

More optional files are for a source that has them:

- `team_match_stats.csv`: `match_id, team_id`, then possession, completion and the other columns in `schema.sql`
- `match_events.csv`: `match_id, number, clock, type, detail, team_id, player_id, other_player_id`, where `clock` is match seconds
- `fixtures.csv`: `season, round, home_team_id, away_team_id, date, kick_off, venue, city, page`, for matches still to be played
- `injuries.csv`: `team_id, name, player_id, injury, expected_return`, and `squads.csv`: `team_id, name, player_id`, as they stand today
- `rep_games.csv`: `player_id, date, game, side, minutes`, for State of Origin
- `trials.csv` and `trial_players.csv`: pre-season matches and who played in them. No average, rating or tip counts them. The columns are in `schema.sql`

Three more fill the play explorer:

- `plays.csv`: one row per tackle. `play_id, match_id, number, team_id, clock, score_for, score_against,
  set_number, set_start, tackle, x, y, end_x, end_y, result, line_break, clip_start, clip_end`
- `play_actions.csv`: what happened inside each play, in order. `play_id, number, type, kind, team_id,
  player_id, other_player_id, x, y, end_x, end_y, outcome, clock, seconds, defenders, contact, reason, reason_by, closest, closest_player_id`
- `spells.csv`: when each player was on the field. `match_id, player_id, seconds_on, seconds_off`

One more file lets the Anti-strat pages see where players stand:

- `formations.csv`: `play_id, attack, defence`, half a second before the ball left dummy half. Each side is
  `jersey,x,y` for every player, with spaces between players, such as `7,18,45.5 9,24,34`.

Without it, the import works these out from tracking data in a `tracks` folder, one `<match_id>.npz` file per
match in the match simulator's format. That needs `pip install numpy`, which nothing else here does. With neither, tells use
only cues such as the speed of the last play-the-ball.

The same tracking data gives practice mode every player's real movement. A season of it takes about 40 MB. Without it, practice
mode rebuilds each play from `formations.csv` and what happened in the play, and does not say what the real defender did.

`clock` is match seconds from 0 to 4800. Positions are metres from the view of the team with the
ball: `x` from its own try line, `y` from its left touchline. `seconds` is the play-the-ball time or
the time a kick is in the air. `closest` is the metres to the nearest defender when the ball was passed,
kicked or lost, and `closest_player_id` is that defender. The allowed types, kinds and outcomes are in `actions.py`.

Leave a statistic blank, or leave out its column, when the source does not have it.
The app shows "–" instead of zero.

## Assumptions to confirm

- Position means the position played in that match, so a bench player counts as Interchange.
- Averages leave out players with few games, and rates such as tackle efficiency
  need a minimum number of attempts. The leaderboard page states the minimum used.
- A fast play-the-ball is under 3 seconds and a slow one 4 or more. Heavy recent work is 8 or more tackles
  and runs in 10 minutes. These limits, in `actions.py`, are guesses for coaches to correct.
- Line speed, line depth, line width and attack depth need player positions. `python manage.py add-tracks FOLDER NEW_FOLDER`
  works them out from the folder's `tracks` files, and needs `pip install numpy`. Then import the new folder.
- A kick is "won" when the kicking team scores, gets the ball back, or forces a drop-out, an error or a 40/20.
- For a tagged match, a ruck longer than 15 seconds counts as a stoppage and is left blank. The match clock runs with the video from the
  kick-off, so it drifts by any time off until someone sets it again. Run metres are straight up the field between the two places marked.
- A play's value uses only the tackle, the distance to the line and who has the ball. It ignores the side of the
  field, the score, the time left and the players. A try counts as 5.5 points to allow for conversions.
- The last-tackle guide compares averages. Teams often run because they already see a chance, so some of what
  makes running look good is the chance and not the choice.
- Pressure is contact within 1 m, close within 3 m and near within 6 m, and the weights are the AFL's. An error
  is forced if a defender was close or in contact, unless whoever tagged the play said otherwise.
- The match flow line lets a play fade over about four minutes. That is a choice of look, not a finding.
- A tell compares plays with and without a cue on the same tackle and in the same part of the field, and must shift this team
  more than others. The search was tuned on one simulated season. With team names shuffled, 420 team seasons gave
  6 false tells (3 of them marked as proven) and 4 false stopped tells. Tells for whole seasons are found at import, which
  takes under a minute for a full season; other round ranges are searched when a page asks. It does not yet allow for the score or time left.
- A shift is any play with a pass beyond the first receiver, or one pass of 12 m or more. The usual dummy half is whoever
  did it most in the ten plays either side. Both are first guesses for coaches to correct.
- In a search, "then" means the very next play of the same set. A shift, and a run close to the ruck, mean what they mean
  for tells. Words that are not understood are listed on the page and left out.
- Similar plays have the same call, from a ruck within 20 m up or down the field and 12 m across. They are ranked by the path
  of the ball and where the attackers stood. No coach has yet checked that the ranking matches what they would call alike.
- In practice mode the attack follows the path it took on the day and does not react to you. You take over one second before the
  ball leaves dummy half. Getting there means within 1.5 m of whoever kicked or last carried the ball, or 2 m of where a kick lands.
  Of 1,500 simulated plays, the real defender got there on 88% of runs, and someone who stood still on 16%. No coach has checked the limits.
- The response shown for each tell, and who is said to call it, are a first version for coaches to correct. Nothing has tested whether it works.
- A trend must be big enough to matter and so clear that luck would produce it in fewer than 1 in 1,000 comparisons.
  A change can start at any game with 6 on each side. Weaker differences are early signs. The 10% limit for metres,
  and the advice shown with each trend, are guesses for coaches to correct.
- A try is put down to the last error, penalty, set restart or drop-out in the 90 seconds before it. Both the list and the 90 seconds are guesses.
- A match counts as wet if NRL.com calls the weather rain or showers, or the ground slippery, wet, heavy or muddy.
- The 2016 ladder counts every match, so Parramatta sit higher than they finished: the NRL took 12 points and their for and against from rounds 1 to 9 for breaking the salary cap.
- Where NRL.com's match page and its draw disagree on a score, the draw is used. It was right in all five cases found.
- Players' figures are left out of a match when their run metres are more than 10% away from the team's own total, because they stopped part of the way through.
- A player missing from every squad NRL.com lists is shown as "not in squad". The list can lag behind a signing.
- The first club match after State of Origin counts if it is within nine days, and a player who missed it may have been hurt and not rested.
- A mismatch is a strong runner facing a poor tackler in the same position. The exact rule is at the
  top of `matchup.py` and is a guess until coaches have said what matters to them.
- The ladder gives 2 points for a win or a bye and 1 for a draw, then uses points difference.
- The sample generator's averages are rough guesses at realistic shapes. Do not draw conclusions from them.

## Not built yet

There are no logins, so run it on your own computer only.
