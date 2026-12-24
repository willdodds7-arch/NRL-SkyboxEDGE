"""The plain-words tips on the home page and at the top of other pages."""

import sqlite3
from contextlib import closing

import pytest

from nrlstats import brief
from nrlstats.queries import Filters, seasons


@pytest.fixture
def found(sample):
    with closing(sqlite3.connect(sample["db"])) as db:
        db.row_factory = sqlite3.Row
        season = seasons(db)[0]
        yield brief.Brief(db, Filters(season["season"], season["first_round"], season["last_round"]))


def test_home_asks_for_your_team_then_theirs_then_answers(client):
    first = client.get("/").text
    assert "Who&#39;s your team?" in first and "/?us=ash" in first
    second = client.get("/?us=ash").text
    assert "Who are you playing?" in second and "them=ash" not in second
    them = second.split("them=")[1].split('"')[0]
    answer = client.get(f"/?us=ash&them={them}").text
    assert "How to beat the" in answer and "Do this" in answer and "Watch out for this" in answer


def test_every_tip_passes_its_limit_and_has_words_and_a_picture(found):
    teams = list(found.season.games)
    for them in teams[1:]:
        for points, dangerous in zip(found.match_up(teams[0], them), (False, True)):
            assert len(points) <= brief.SHOWN
            for point in points:
                assert point.headline and point.reason.endswith(".") and point.picture["words"]
                assert point.holds == brief.HOLDS[point.kind]
                assert point.kind == "duel" or point.strength >= brief.STANDS_OUT
                assert "{" not in point.reason
                if point.kind == "side":
                    assert point.good == dangerous


def test_tries_are_compared_with_the_other_teams(found):
    team = next(iter(found.season.games))
    scored, allowed, _ = found._tries
    for strength, group, own, usual in found.tries(team, allowed=True):
        assert own == allowed[team, group] and (strength > 0) == (own > usual)
    assert sum(scored.values()) == sum(allowed.values())


def test_a_mismatch_needs_a_good_runner_and_a_poor_tackler(found):
    teams = list(found.season.games)
    for us in teams:
        for point in found.duels(us, teams[0] if us != teams[0] else teams[1])[0]:
            assert point.picture["runs_for"] == us and point.headline.startswith("Run ")


def test_the_words_cover_every_topic_that_can_be_shown(found):
    for topic in found.season.topics():
        if topic.key not in ("kick_metres",) and (topic.key, topic.against) != ("errors", True):
            assert (topic.key, topic.against) in brief.SIDES
    assert {topic.key for topic in found.season.topics()} - {"points"} <= set(brief.DID)


@pytest.mark.parametrize("place, words", [(1, "Best of 17"), (2, "2nd best of 17"), (17, "Worst of 17"), (15, "3rd worst of 17")])
def test_places_are_counted_from_the_nearer_end(place, words):
    assert brief.place_words(place, 17) == words


def test_the_check_counts_what_was_said_and_what_held(found):
    for held, said in brief.check(found.db).values():
        assert 0 <= held <= said


def test_a_new_season_with_few_games_uses_the_one_before(tmp_path):
    with closing(sqlite3.connect(tmp_path / "two.db")) as db:
        db.row_factory = sqlite3.Row
        db.execute("CREATE TABLE matches (match_id, season, round, date, home_team_id, away_team_id)")
        db.executemany("INSERT INTO matches VALUES (?, ?, ?, '', 'A', 'B')",
                       [(f"{year}-{n}", year, n) for year, games in ((2026, 8), (2027, 2)) for n in range(1, games + 1)])
        assert brief.latest(db, seasons(db), "A", "B").season == 2026
