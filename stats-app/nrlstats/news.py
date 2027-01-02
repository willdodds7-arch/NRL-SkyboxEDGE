"""What is known about today and what comes next: the draw, injuries, squads, coaches and State of Origin.

These are not tied to the season chosen on a page. Injuries and squads are as they stood when the data was fetched.
"""

from collections import namedtuple
from datetime import date, datetime, timezone

from .draw import start, sydney

# Days between Origin and the next club match. These bands are a first guess.
BACK_UP_DAYS = [("Up to 3 days", 0, 3), ("4 or 5 days", 4, 5), ("6 to 9 days", 6, 9)]
WORK = ["minutes", "run_metres", "tackles", "missed_tackles", "errors"]
FEWEST_OTHERS = 5  # other matches that season before a player has a usual

Next = namedtuple("Next", "fixture at_home opponent day rest")
Spell = namedtuple("Spell", "coach first last games won drawn lost points")
Trial = namedtuple("Trial", "row at_home opponent start timed players")
BackUp = namedtuple("BackUp", "label players sat_out figures")


def latest_season(db, team_id=None):
    """The newest season with a match, or the newest that a club has played in. They differ while round 1 is part played."""
    if team_id is None:
        return db.execute("SELECT MAX(season) FROM matches").fetchone()[0]
    return db.execute("SELECT MAX(season) FROM matches WHERE ? IN (home_team_id, away_team_id)", (team_id,)).fetchone()[0]


def coming_up(db, team_id, limit=6):
    """A team's next matches, with the days since the one before. A postponed match comes when it will be played, not in its round."""
    rows = db.execute(
        "SELECT * FROM fixtures WHERE ? IN (home_team_id, away_team_id) ORDER BY season, date IS NULL, date, round LIMIT ?", (team_id, limit)).fetchall()
    last = db.execute("SELECT MAX(date) AS day, season FROM matches WHERE ? IN (home_team_id, away_team_id)", (team_id,)).fetchone()
    found, before, season = [], last["day"], last["season"]
    for row in rows:
        day = row["date"]
        rest = (date.fromisoformat(day) - date.fromisoformat(before)).days if day and before and row["season"] == season else None
        at_home = row["home_team_id"] == team_id
        found.append(Next(row, at_home, row["away_team_id" if at_home else "home_team_id"], day and date.fromisoformat(day), rest))
        before, season = day, row["season"]
    return found


def trials(db, team_id):
    """A team's pre-season matches, until its season starts. `players` has its side, those who played longest first."""
    season = db.execute("SELECT MAX(season) FROM trials").fetchone()[0]
    if season is None or season <= (latest_season(db, team_id) or 0):
        return []
    found = []
    for row in db.execute("SELECT * FROM trials WHERE season = ? AND ? IN (home_team_id, away_team_id) ORDER BY date IS NULL, date, round", (season, team_id)).fetchall():
        at_home = row["home_team_id"] == team_id
        side = db.execute("SELECT * FROM trial_players WHERE trial_id = ? AND team_id = ? AND (minutes IS NULL OR minutes > 0)"
                          " ORDER BY minutes DESC, jersey IS NULL, jersey", (row["trial_id"], team_id)).fetchall()
        found.append(Trial(row, at_home, row["away_team_id" if at_home else "home_team_id"], *start(row), side))
    return found


def next_game(db, team_id, today):
    """A team's next match that is still to come, or None."""
    return next((game for game in coming_up(db, team_id, limit=40) if game.day is None or game.day >= today), None)


def next_meeting(db, us, them):
    return db.execute("SELECT * FROM fixtures WHERE home_team_id IN (?, ?) AND away_team_id IN (?, ?) ORDER BY season, date IS NULL, date, round",
                      (us, them, us, them)).fetchone()


def injuries(db, team_id):
    return db.execute("SELECT * FROM injuries WHERE team_id = ? ORDER BY name", (team_id,)).fetchall()


def sidelined(db, team_id):
    """The team's injured players who are not expected back for its next match."""
    coming = coming_up(db, team_id, limit=1)
    fixture = coming[0].fixture if coming else None
    return [row for row in injuries(db, team_id) if not _back_for(row["expected_return"], fixture, latest_season(db, team_id))]


def _back_for(words, fixture, season):
    if fixture is None:
        return False
    kind, _, number = words.partition(" ")
    if kind == "Round" and number.isdecimal():
        return int(number) <= fixture["round"]
    return words in ("Next Season", "Pre-Season Challenge") and (season is None or fixture["season"] > season)


def available(db, team_id):
    """The ids of the players who could play for a team next, or None when the data has no squad for it."""
    squad = {row["player_id"] for row in db.execute("SELECT player_id FROM squads WHERE team_id = ?", (team_id,))}
    return squad - {None} - {row["player_id"] for row in sidelined(db, team_id)} if squad else None


def moves(db, team_id):
    """(players who joined, players who left), against who took the field in its latest season."""
    if not db.execute("SELECT 1 FROM squads LIMIT 1").fetchone():
        return [], []
    # SQLite takes the other columns from the row that holds the MAX, which is each player's last match.
    played = """
        WITH newest AS (SELECT COALESCE(MAX(CASE WHEN ? IN (home_team_id, away_team_id) THEN season END), MAX(season)) AS season FROM matches),
        latest AS (SELECT s.player_id, s.team_id, m.season, MAX(m.date) FROM player_match_stats s JOIN matches m USING (match_id)
            WHERE s.player_id IN (SELECT player_id FROM squads WHERE team_id = ? UNION
                                  SELECT player_id FROM player_match_stats JOIN matches USING (match_id)
                                  WHERE team_id = ? AND season = (SELECT season FROM newest)) GROUP BY s.player_id),
        last AS (
            SELECT l.player_id, l.team_id, l.season = (SELECT season FROM newest) AS is_now,
                   (SELECT COUNT(*) FROM player_match_stats s JOIN matches m USING (match_id) WHERE s.player_id = l.player_id
                    AND s.team_id = l.team_id AND m.season = (SELECT season FROM newest)) AS games
            FROM latest l)
    """
    joined = db.execute(played + """
        SELECT q.player_id, q.name, l.team_id AS other, l.games FROM squads q LEFT JOIN last l ON l.player_id = q.player_id
        WHERE q.team_id = ? AND l.team_id IS NOT q.team_id AND q.player_id IS NOT NULL ORDER BY l.games DESC, q.name""", (team_id,) * 4).fetchall()
    left = db.execute(played + """
        SELECT l.player_id, p.name, (SELECT q.team_id FROM squads q WHERE q.player_id = l.player_id) AS other, l.games
        FROM last l JOIN players p USING (player_id)
        WHERE l.team_id = ? AND l.is_now AND NOT EXISTS (SELECT 1 FROM squads q WHERE q.player_id = l.player_id AND q.team_id = l.team_id)
          AND EXISTS (SELECT 1 FROM squads q WHERE q.team_id = l.team_id)
        ORDER BY l.games DESC, p.name""", (team_id,) * 4).fetchall()
    return joined, left


def missing(db):
    """{(team, player): why} for everyone who is hurt, or is no longer in that team's squad."""
    found = {}
    if db.execute("SELECT 1 FROM squads LIMIT 1").fetchone():
        for row in db.execute("""
                SELECT DISTINCT s.team_id, s.player_id, (SELECT q.team_id FROM squads q WHERE q.player_id = s.player_id) AS now
                FROM player_match_stats s JOIN matches m USING (match_id) WHERE m.season = (SELECT MAX(season) FROM matches)
                  AND s.team_id IN (SELECT team_id FROM squads)"""):
            if row["now"] != row["team_id"]:
                found[row["team_id"], row["player_id"]] = f"now {row['now']}" if row["now"] else "not in squad"
    for row in db.execute("SELECT * FROM injuries WHERE player_id IS NOT NULL"):
        found.setdefault((row["team_id"], row["player_id"]), f"{row['injury'].lower()}, back {_back(row['expected_return'])}")
    return found


def _back(words):
    return {"TBC": "date unknown", "Next Season": "next season"}.get(words, words[:1].lower() + words[1:])


def coaches(db, team_id):
    """Each coach's unbroken run in charge, newest first."""
    spells = []
    for row in db.execute("""
            SELECT c.coach, m.date, CASE WHEN m.home_team_id = c.team_id THEN m.home_score ELSE m.away_score END AS own,
                   CASE WHEN m.home_team_id = c.team_id THEN m.away_score ELSE m.home_score END AS other
            FROM team_match_stats c JOIN matches m USING (match_id) WHERE c.team_id = ? AND c.coach IS NOT NULL ORDER BY m.date""", (team_id,)):
        if not spells or spells[-1][0] != row["coach"]:
            spells.append([row["coach"], row["date"], row["date"], []])
        spells[-1][2] = row["date"]
        spells[-1][3].append(row["own"] - row["other"])
    return [Spell(coach, date.fromisoformat(first), date.fromisoformat(last), len(margins), sum(each > 0 for each in margins),
                  sum(each == 0 for each in margins), sum(each < 0 for each in margins), sum(margins) / len(margins))
            for coach, first, last, margins in reversed(spells)]


def after_origin(db):
    """How players went in the club match after State of Origin, against their other matches that season.

    Only a player's first club match within nine days counts. The usual is per match, from matches that
    did not follow Origin, so a player rested for part of a match shows as fewer minutes.
    """
    games, usual = {}, {}
    for row in db.execute(f"""
            SELECT s.player_id, s.team_id, m.season, m.date, {', '.join('s.' + key for key in WORK)}
            FROM player_match_stats s JOIN matches m USING (match_id)
            WHERE s.player_id IN (SELECT player_id FROM rep_games) ORDER BY m.date"""):
        games.setdefault((row["player_id"], row["season"]), []).append(row)
    club_days = {}
    for row in db.execute("SELECT date, home_team_id AS team FROM matches UNION SELECT date, away_team_id FROM matches ORDER BY 1"):
        club_days.setdefault(row["team"], []).append(row["date"])
    held, followed = {label: [] for label, _, _ in BACK_UP_DAYS}, set()
    sat_out = dict.fromkeys(held, 0)
    for rep in db.execute("SELECT player_id, date FROM rep_games WHERE minutes > 0"):
        played = games.get((rep["player_id"], int(rep["date"][:4])), [])
        earlier = [row for row in played if row["date"] < rep["date"]] or played
        if not earlier:
            continue
        day = next((each for each in club_days[earlier[-1]["team_id"]] if each > rep["date"]), None)
        gap = day and (date.fromisoformat(day) - date.fromisoformat(rep["date"])).days
        label = next((label for label, low, high in BACK_UP_DAYS if gap is not None and low <= gap <= high), None)
        if label is None:
            continue
        match = next((row for row in played if row["date"] == day), None)
        if match is None:
            sat_out[label] += 1
        else:
            held[label].append(match)
            followed.add((match["player_id"], match["date"]))
    for key, rows in games.items():
        others = [row for row in rows if (row["player_id"], row["date"]) not in followed]
        if len(others) >= FEWEST_OTHERS:
            usual[key] = {name: sum(row[name] or 0 for row in others) / len(others) for name in WORK}
    found = []
    for label, rows in held.items():
        pairs = [(row, usual[row["player_id"], row["season"]]) for row in rows if (row["player_id"], row["season"]) in usual]
        if pairs:
            found.append(BackUp(label, len(pairs), sat_out[label], {
                name: (sum(row[name] or 0 for row, _ in pairs) / len(pairs), sum(each[name] for _, each in pairs) / len(pairs))
                for name in WORK}))
    return found


def fetched_on(db):
    """The day in Sydney on which the source was last asked."""
    when = datetime.fromisoformat(db.execute("SELECT COALESCE(fetched_at, imported_at) FROM source").fetchone()[0])
    return sydney(when.astimezone(timezone.utc).replace(tzinfo=None)).date()
