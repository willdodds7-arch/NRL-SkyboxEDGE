"""The season's draw: what is still to be played, joined with what has been."""

from collections import namedtuple
from datetime import date, datetime, timedelta

OWN_GROUND = 0.25  # share of a team's home matches at a ground before it counts as its own
SHARED = 3  # matches at one ground in a round, such as Magic Round

Game = namedtuple("Game", "round home away start timed venue city match")  # `match` is the row of a match already played


def season_of(db):
    """The season the draw is for, or None when there is no draw."""
    return db.execute("SELECT MAX(season) FROM fixtures").fetchone()[0]


def sydney(moment):
    """A time in UTC as the clock in Sydney shows it. Not every machine that runs this has a list of time zones."""
    def first_sunday(month):  # the clocks change at 16:00 UTC the day before
        first = date(moment.year, month, 1)
        return datetime(moment.year, month, 1 + (6 - first.weekday()) % 7) - timedelta(hours=8)
    return moment + timedelta(hours=10 if first_sunday(4) <= moment < first_sunday(10) else 11)


def start(row):
    """(when a match or fixture starts in Sydney, whether the time of day is known), or (None, False)."""
    if row["kick_off"]:
        return sydney(datetime.fromisoformat(row["kick_off"].replace("Z", "+00:00")).replace(tzinfo=None)), True
    return (datetime.fromisoformat(row["date"]), False) if row["date"] else (None, False)


def start_words(row):
    """Such as "Thursday 4 March, 8:00pm". Empty when the day is not set."""
    when, timed = start(row)
    if when is None:
        return ""
    return f"{when:%A} {when.day} {when:%B}" + (f", {clock(when)}" if timed else "")


def clock(when):
    return f"{when.hour % 12 or 12}:{when:%M}{'am' if when.hour < 12 else 'pm'}"


def games(db, season):
    """Every match of a season, played or not, in order."""
    played = db.execute("SELECT * FROM matches WHERE season = ? AND stage = 'regular'", (season,)).fetchall()
    coming = db.execute("SELECT * FROM fixtures WHERE season = ?", (season,)).fetchall()
    done = {(row["round"], row["home_team_id"]) for row in played}
    found = [Game(row["round"], row["home_team_id"], row["away_team_id"], *start(row), row["venue"], row["city"], row if row in played else None)
             for row in [*played, *(row for row in coming if (row["round"], row["home_team_id"]) not in done)]]
    return sorted(found, key=lambda game: (game.round, game.start or datetime.max, game.home))


def at_home(db, fixture, team_id):
    """Whether a match is at this team's ground, or None for neither side's, such as Las Vegas or Magic Round."""
    home = fixture["home_team_id"]
    hosted, here, in_city = db.execute(
        "SELECT COUNT(*), TOTAL(venue = ?), TOTAL(city = ?) FROM matches WHERE home_team_id = ?", (fixture["venue"], fixture["city"], home)).fetchone()
    shared = db.execute("SELECT COUNT(*) FROM fixtures WHERE season = ? AND round = ? AND venue = ?",
                        (fixture["season"], fixture["round"], fixture["venue"])).fetchone()[0]
    if hosted and here / hosted < OWN_GROUND and (shared >= SHARED or not in_city):
        return None
    return home == team_id
