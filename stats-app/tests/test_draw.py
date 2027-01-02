"""The draw, and the times and grounds of matches still to be played."""

import sqlite3
from contextlib import closing
from datetime import datetime

import pytest

from nrlstats import brief, create_app, draw
from nrlstats.importer import import_folder
from nrlstats.queries import seasons
from nrlstats.web import lean_words


@pytest.mark.parametrize("utc, words", [
    ("2027-03-04T09:00:00Z", "Thursday 4 March, 8:00pm"), ("2027-02-28T02:15:00Z", "Sunday 28 February, 1:15pm"),
    ("2027-05-06T09:50:00Z", "Thursday 6 May, 7:50pm"),
    ("2027-04-03T15:59:00Z", "Sunday 4 April, 2:59am"), ("2027-04-03T16:00:00Z", "Sunday 4 April, 2:00am"),
    ("2027-10-02T15:59:00Z", "Sunday 3 October, 1:59am"), ("2027-10-02T16:00:00Z", "Sunday 3 October, 3:00am")])
def test_times_are_those_on_a_clock_in_sydney(utc, words):
    assert draw.start_words({"kick_off": utc, "date": None}) == words


def test_a_fixture_without_a_time_or_a_day():
    assert draw.start_words({"kick_off": None, "date": "2027-03-04"}) == "Thursday 4 March"
    assert draw.start_words({"kick_off": None, "date": None}) == ""
    assert draw.start({"kick_off": None, "date": "2027-03-04"}) == (datetime(2027, 3, 4), False)


@pytest.fixture
def drawn(sample, tmp_path):
    """The sample with the next season's draw, one match of which has been played."""
    path = tmp_path / "draw.db"
    path.write_bytes(sample["db"].read_bytes())
    with closing(sqlite3.connect(path)) as db:
        db.row_factory = sqlite3.Row
        year = seasons(db)[0]["season"] + 1
        columns = [row["name"] for row in db.execute("PRAGMA table_info(matches)")]
        played = dict(db.execute("SELECT * FROM matches WHERE home_team_id = 'ash' LIMIT 1").fetchone(),
                      match_id="next-1", season=year, round=1, stage="regular", date=f"{year}-03-01")
        db.execute(f"INSERT INTO matches VALUES ({', '.join('?' * len(columns))})", [played[name] for name in columns])
        db.executemany("INSERT INTO fixtures (season, round, home_team_id, away_team_id, date, kick_off, venue, city) VALUES (?, ?, ?, ?, ?, ?, ?, ?)", [
            (year, 1, "bnk", "cbc", f"{year}-03-02", f"{year}-03-02T09:00:00Z", "Old Park", "Oldtown"),
            (year, 3, "bnk", "ash", None, None, None, None)])
        db.commit()
        yield path, db, year, played


def test_the_draw_by_round_and_by_team(drawn):
    path, _, year, played = drawn
    client = create_app(path).test_client()
    page = client.get("/draw").text
    assert f"{year} draw, round 1" in page and "/matches/next-1" in page and "8:00pm" in page and "Old Park" in page
    assert "Day not set" in client.get("/draw?round=3").text
    page = client.get("/draw?team=ash").text
    assert "Round 2: no game" in page and "them=bnk" in page
    assert client.get("/draw?round=99&team=nobody").status_code == 200


def test_there_is_no_draw_page_without_a_draw(client):
    assert client.get("/draw").status_code == 404 and 'href="/draw"' not in client.get("/").text


def test_plans_and_teams_stay_on_last_season_until_there_are_enough_games(drawn):
    path, db, year, played = drawn
    assert brief.latest(db, seasons(db), "ash", "bnk").season == year - 1
    page = create_app(path).test_client().get("/teams/ash").text
    assert f"Only 1 game in {year} so far, so this is from {year - 1}." in page


def test_a_neutral_ground_is_neither_sides(drawn):
    _, db, year, _ = drawn
    ground = db.execute("SELECT venue, city FROM matches WHERE home_team_id = 'bnk' GROUP BY venue ORDER BY COUNT(*) DESC").fetchone()
    fixture = {"season": year, "round": 5, "home_team_id": "bnk", "away_team_id": "ash", "venue": "Far Park", "city": "Far Away"}
    assert draw.at_home(db, fixture, "bnk") is None
    if ground["venue"]:
        own = {**fixture, **dict(ground)}
        assert draw.at_home(db, own, "bnk") is True and draw.at_home(db, own, "ash") is False


def test_a_lean_is_never_a_verdict():
    assert lean_words(0.64, "Us", "Them") == "Us more likely, 64%"
    assert lean_words(0.3, "Us", "Them") == "Them more likely, 70%"
    assert lean_words(0.51, "Us", "Them") == "Too close to call"


def test_a_player_listed_at_two_clubs_goes_to_the_new_one(sample, tmp_path):
    folder = tmp_path / "csv"
    folder.mkdir()
    for path in sample["csv"].iterdir():
        if path.is_file():
            (folder / path.name).write_bytes(path.read_bytes())
    with closing(sqlite3.connect(sample["db"])) as db:
        last = dict(db.execute("SELECT s.player_id, s.team_id FROM player_match_stats s JOIN matches m USING (match_id) ORDER BY m.date"))
    one, two = [player for player, team in last.items() if team == "ash"][:2]
    (folder / "squads.csv").write_text("team_id,name,player_id\n" + "".join(
        f"{team},{name},{name}\n" for name, teams in ((one, ("ash", "bnk")), (two, ("ash", "bnk", "cbc"))) for team in teams))
    import_folder(folder, tmp_path / "two.db")
    with closing(sqlite3.connect(tmp_path / "two.db")) as db:
        assert db.execute("SELECT team_id, player_id FROM squads").fetchall() == [("bnk", one)]


def test_pages_say_when_a_season_is_too_young(drawn):
    path, _, year, _ = drawn
    client = create_app(path).test_client()
    assert "too early in" in client.get(f"/insights?season={year}").text
    assert f'<option selected>{year - 1}</option>' in client.get("/matchup?us=ash&them=bnk").text or f"Season {year - 1}" in client.get("/matchup?us=ash&them=bnk").text
