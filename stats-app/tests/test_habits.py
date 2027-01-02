"""Anti-strat without recorded plays: habits, who does them and when the bench comes on, from match statistics."""

import shutil
import sqlite3
from html import unescape

import pytest

from nrlstats import create_app, habits
from nrlstats.queries import Filters


@pytest.fixture
def path(sample, tmp_path):
    """The sample, in which one team suddenly bombs nearly every time, and its number 7 takes all its kicks."""
    copy = tmp_path / "nrl.db"
    shutil.copyfile(sample["db"], copy)
    with sqlite3.connect(copy) as db:
        db.execute("UPDATE player_match_stats SET kicks = 0, bombs = 0, grubbers = 0")
        turn = "(SELECT round FROM matches m WHERE m.match_id = player_match_stats.match_id)"  # so that no two matches are quite alike
        db.execute(f"UPDATE player_match_stats SET kicks = 10 + {turn} % 3, bombs = 3 + {turn} % 2, grubbers = 1 WHERE jersey = 7")
        db.execute("UPDATE player_match_stats SET bombs = kicks - 1 WHERE jersey = 7 AND team_id = 'ash'")
        sub = db.execute("SELECT player_id FROM player_match_stats WHERE team_id = 'ash' AND position = 'Interchange' GROUP BY 1 ORDER BY COUNT(*) DESC").fetchone()[0]
        for number, (match_id,) in enumerate(db.execute("SELECT match_id FROM player_match_stats WHERE player_id = ?", [sub]).fetchall()):
            db.execute("INSERT INTO match_events (match_id, number, clock, type, detail, team_id, player_id) VALUES (?, 900, ?, 'Interchange', ?, 'ash', ?)",
                       [match_id, 1500 + 60 * (number % 3), "Interchange #1", sub])
    return copy, sub


@pytest.fixture
def found(path):
    with sqlite3.connect(path[0]) as db:
        db.row_factory = sqlite3.Row
        season, first, last = db.execute("SELECT season, MIN(round), MAX(round) FROM matches GROUP BY season ORDER BY season DESC").fetchone()
        yield habits.Habits(db, Filters(season, first, last))


def test_a_team_that_bombs_far_more_has_that_habit(found):
    seen = {each.habit.key: each for each in found.of("ash")}
    assert seen["bombs"].way.headline == "They bomb a lot"
    assert seen["bombs"].picture["spot"] == 100 and seen["bombs"].picture["words"] == "Highest of 17"
    assert seen["bombs"].high and 6 <= seen["bombs"].holds <= 9
    for team in found.games:
        shown = [each.habit.family for each in found.of(team)]
        assert len(shown) == len(set(shown))  # one of each family


def test_who_does_a_job_adds_up(found):
    jobs = {job.label: players for job, players in found.players("ash")}
    assert jobs["Bombs"][0][2] >= habits.MAIN
    assert sum(share for *_, share in jobs["Kicks"]) <= 1.0001


def test_the_bench_shows_only_regular_times(found, path):
    (player_id, _, games, usual, early, late), = found.bench("ash")
    assert player_id == path[1] and games >= 6 and 25 <= early <= usual <= late <= 27


def test_the_pages(path):
    client = create_app(path[0]).test_client()
    assert "Who do you want to read?" in client.get("/antistrat").text
    page = client.get("/antistrat?them=ash").text
    assert "They bomb a lot" in page and "Try this" in page and "What this can't tell you" in page
    own = client.get("/antistrat?us=ash").text
    assert "Mix it up" in own and "What opponents will notice" in own and "Try this" not in own
    assert "There are no plays in this data yet" in client.get("/antistrat/quiz").text


def test_a_new_club_has_nothing_to_read(path):
    with sqlite3.connect(path[0]) as db:
        db.execute("INSERT INTO teams SELECT 'NEW1', 'Bears', 'BEA', colour FROM teams LIMIT 1")
    page = unescape(create_app(path[0]).test_client().get("/antistrat?them=NEW1").text)
    assert "Bears haven't played yet" in page
