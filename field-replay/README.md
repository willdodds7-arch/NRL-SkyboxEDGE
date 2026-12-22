# Field replay prototype

A 2D replayer for rugby league plays. It shows 26 players and the ball moving on a marked field, with play, pause, scrub, step and speed controls. It is meant for clubs reviewing their own plays and their opponents'.

**Every play included here is a made-up sample.** None comes from a real match, and the two teams are invented.

## Run it

Open `index.html` in a browser. There is nothing to install or build.

"Open a play file" loads any JSON file in the format below. Try it with one of the files in `samples/`.

## Draw your own plays

"Draw a new play" starts from a play-the-ball on halfway. "Edit a copy" starts from the play on screen and leaves the original alone.

- **Draw a run.** Drag from a player along their line. The run starts at the time on the slider and replaces whatever that player did after it.
- **Move the ball.** Set the slider, then tap a player to pass or tap the grass to kick. It warns when a pass goes forward.
- **Set start spots.** Drag players to where they begin.

Undo and redo cover every drawing step. Plays save automatically in the browser they were drawn in. Nobody else can see them there, and clearing the browser's data removes them. "Save to a file" writes a play that "Open a play file" can read on another computer. Sharing plays across a club needs logins and a server, which this prototype does not have.

## Files

| File | What it does |
| --- | --- |
| `index.html`, `style.css`, `app.js` | The page, the field drawing and the controls |
| `replay-core.js` | Checks a play file and works out positions at any moment |
| `editor-core.js` | Changes a play when someone draws on it |
| `samples/make-samples.mjs` | The hand-written waypoints behind the samples |
| `samples/*.json` | The three sample plays |
| `samples/samples.js` | The same plays as a script, because a page opened from disk can't fetch JSON |
| `replay.test.mjs`, `editor.test.mjs` | Tests |

After changing a sample, run `node samples/make-samples.mjs`, then `node --test`, both from this folder.

## Play format, version 1

One JSON object per play. Distances are in metres and times are in seconds from the start of the play.

```json
{
  "format": "nrl-replay",
  "version": 1,
  "sample": true,
  "id": "right-edge-shift",
  "taggedPlays": ["match-12-play-87", "match-12-play-88"],
  "title": "Right-edge shift for a try",
  "description": "Optional sentence shown under the title.",
  "source": "Optional note on where the data came from.",
  "field": { "length": 100, "width": 68, "inGoal": 8 },
  "teams": {
    "home": { "name": "Sample Golds", "color": "#ffd02e" },
    "away": { "name": "Sample Blues", "color": "#16306b" }
  },
  "duration": 14,
  "players": [
    { "id": "H7", "team": "home", "number": 7, "position": "Halfback",
      "track": [[0, 64, 37], [0.1, 64, 37]] }
  ],
  "ball": [[0, 69, 26, 0.1], [0.05, 69, 26, 0.1]],
  "possession": [[0, null], [0.8, "H9"]],
  "events": [{ "t": 13, "type": "try", "player": "H2", "text": "Try in the right corner" }]
}
```

- **Axes.** `x` runs from the home team's own goal line (0) to the away goal line (100). In-goal is below 0 and above 100. `y` runs from the touch line on the home team's left (0) to the one on its right (68).
- **Direction.** The home team always attacks towards larger `x`. Flip second-half data before saving it.
- **`track`** entries are `[t, x, y]`. Times must increase but need not be evenly spaced, so sparse hand-tagged points work as well as 10 Hz tracking. The replayer draws straight lines between samples.
- **`ball`** entries are `[t, x, y, z]`, where `z` is height. Leave `ball` out if you only have `possession`, and the ball then sits with the carrier and disappears when nobody holds it.
- **`possession`** entries are `[t, player id]`, or `null` when the ball is loose.
- **`id`** is optional and names this replay.
- **`taggedPlays`** is optional. It lists the ids of the scouting plays this replay covers, so a scouting result can open it. It is a list because one replay can run over several tackles. Match, tackle number, zone and clip times stay in the scouting record. The replayer does not use this field yet.
- **`sample`** set to `true` shows the sample label on the page and on the field.

## Data a real version needs

An earlier look for this project found no public NRL data with player positions, so real plays need licensed or club data. For a club there are two separate cases:

- **Reviewing itself.** A club that tracks its players could export its own 13. The opposition and the ball would still be missing.
- **Preparing for an opponent.** This needs the opponent's positions, which a club's own trackers do not record. They would have to come from the league, a supplier that tracks both teams, or hand tagging from video. We have not confirmed that clubs can get each other's positions.

| Need | Why |
| --- | --- |
| `x`, `y` for all 26 players, about 10 times a second | Draws the play. Catapult mentions 10 Hz sensor data in its [NRL case study](https://www.catapult.com/?p=1750). |
| Both teams in one file, on one clock | One club's own data shows only 13 of the 26 players. |
| Ball position, and height for kicks | The case study does not mention ball tracking. Without it, the ball has to come from possession events or hand tagging. |
| Timed events | Play-the-balls, passes, kicks and tackles, matched to the tracking clock, are what let someone jump to a moment. |
| Pitch reference | GPS positions must be turned into metres from a corner of each ground. |
| Player, jersey and interchange list | Links each tracker to a number and shows who is on the field. |
| Permission to show it | Player tracking is personal performance data, and this repository is public, so never commit real club data here. The licence must cover the clubs using the app, including use of opponents' data. |

The case study says NRL clubs share their tracking data with the league, so the league, its supplier or a club are the likely places to ask. Whether any of them would license it is not known.

Without tracking, someone could hand-tag short plays from video in this same format. Accuracy would depend on the camera angle.

## What is checked and what is guessed

Checked: the 100 m by 68 m field, 10 m lines, red 40 m lines, broken lines 10 m and 20 m in from touch, and posts 5.5 m apart. Sources are the [WA sports dimensions guide](https://www.cits.wa.gov.au/sport-and-recreation/sports-dimensions-guide/rugby) and [Wikipedia](https://en.wikipedia.org/wiki/Rugby_league_playing_field).

Guessed:

- In-goal is 8 m deep, as in the WA guide. Grounds vary from 6 m to 11 m, so the format sets it for each play.
- The distance numbers sit 6 m in from touch.
- Player speeds, running lines and kick flight times are estimates. Tests keep every player under 10 m/s, passes from going forward, and defenders back 10 m.
- In drawn plays, passes travel at 16 m/s and kicks at about 15 m/s along the ground. The jog, run and sprint speeds are 4, 6 and 8 m/s.
- Players wear 1 to 13 in their usual positions. Interchange is not covered.
