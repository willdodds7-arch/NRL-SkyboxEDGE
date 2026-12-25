"""Likely sides and win chances, on a small made-up competition."""

import sqlite3
from contextlib import closing
from pathlib import Path

import pytest

from nrlstats import lineups, prediction
from nrlstats.importer import _settle_squads

PLACES = {**lineups.STARTERS, **dict.fromkeys(lineups.BENCH, "Interchange")}
TEAMS = {"AAA": "Ants", "BBB": "Bats", "CCC": "Cats", "NEW": "Newts"}
SCHEMA = Path(prediction.__file__).with_name("schema.sql").read_text(encoding="utf-8")


def play(db, season, number, home, away, scores, changes=None):
    """A match where each side names its usual players: AAA1 to AAA17. `changes` is {usual player: who played instead}."""
    match_id = f"{season}-{number}-{home}"
    db.execute("INSERT INTO matches (match_id, season, round, stage, date, home_team_id, away_team_id, home_score, away_score)"
               " VALUES (?, ?, ?, 'regular', ?, ?, ?, ?, ?)", (match_id, season, number, f"{season}-03-{number:02}", home, away, *scores))
    for team in (home, away):
        for jersey, position in PLACES.items():
            player = (changes or {}).get(f"{team}{jersey}", f"{team}{jersey}")
            db.execute("INSERT OR IGNORE INTO players (player_id, name) VALUES (?, ?)", (player, f"Player {player}"))
            db.execute("INSERT INTO player_match_stats (match_id, player_id, team_id, position, minutes) VALUES (?, ?, ?, ?, 80)",
                       (match_id, player, team, position))


@pytest.fixture
def db():
    with closing(sqlite3.connect(":memory:")) as db:
        db.row_factory = sqlite3.Row
        db.executescript(SCHEMA)
        db.executemany("INSERT INTO teams (team_id, name, abbreviation, colour) VALUES (?, ?, ?, '#123456')", [(team, name, team) for team, name in TEAMS.items()])
        for season in (2024, 2025):
            for number in range(1, 16):  # the Ants beat everyone, wherever it is played
                pair = [("AAA", "BBB", (30, 10)), ("CCC", "AAA", (6, 24)), ("BBB", "CCC", (16, 14))][number % 3]
                play(db, season, number, *pair)
        for team in ("AAA", "BBB", "CCC"):
            db.executemany("INSERT INTO squads (team_id, name, player_id) VALUES (?, ?, ?)",
                           [(team, f"Player {team}{jersey}", f"{team}{jersey}") for jersey in PLACES])
        db.execute("INSERT INTO fixtures (season, round, home_team_id, away_team_id) VALUES (2026, 1, 'BBB', 'AAA')")
        yield db


@pytest.fixture
def enough(monkeypatch):
    monkeypatch.setattr(prediction, "FEWEST_MATCHES", 10)


def test_the_usual_side_is_the_likely_one(db):
    side = lineups.expected(db, "AAA")
    assert all(PLACES[int(player[3:])] == position for player, _, position, _ in side.values())
    assert len(side) == 17 and all(why is None for *_, why in side.values())


def test_a_regular_who_missed_the_last_match_of_the_season_is_still_first_choice(db):
    play(db, 2025, 20, "AAA", "CCC", (20, 10), {"AAA7": "SPARE"})
    db.execute("INSERT INTO squads (team_id, name, player_id) VALUES ('AAA', 'Player SPARE', 'SPARE')")
    assert lineups.expected(db, "AAA")[7][0] == "AAA7"


def test_an_injured_player_gives_way_and_a_doubtful_one_says_why(db):
    db.execute("INSERT INTO squads (team_id, name, player_id) VALUES ('AAA', 'Player CCC7', 'CCC7')")
    db.execute("INSERT INTO injuries (team_id, name, player_id, injury, expected_return) VALUES ('AAA', 'Player AAA7', 'AAA7', 'Leg', 'TBC')")
    db.execute("INSERT INTO injuries (team_id, name, player_id, injury, expected_return) VALUES ('AAA', 'Player AAA9', 'AAA9', 'Knee', 'Round 1')")
    side = lineups.expected(db, "AAA")
    assert side[7] == ("CCC7", "Player CCC7", "Halfback", "new to the club")
    assert side[9] == ("AAA9", "Player AAA9", "Hooker", "back from injury: knee")
    assert lineups.expected(db, "AAA", also={"AAA7"})[7][0] == "AAA7"


def test_a_named_side_is_used_as_it_is(db):
    db.executemany("INSERT INTO named_sides VALUES (2026, 1, 'AAA', ?, ?, ?)", [(j, f"N{j}", None if j == 3 else f"BBB{j}") for j in PLACES])
    side = lineups.expected(db, "AAA")
    assert side[7] == ("BBB7", "N7", "Halfback", None) and side[3][0] is None


def test_too_little_known_gives_no_side(db):
    assert lineups.expected(db, "NEW") == {}
    db.execute("DELETE FROM squads WHERE team_id = 'AAA' AND player_id != 'AAA1'")
    assert lineups.expected(db, "AAA") == {}


def test_the_better_side_is_favoured_and_the_two_views_agree(db, enough):
    prediction.add_strengths(db)
    ours, theirs = prediction.for_match(db, "AAA", "BBB", False), prediction.for_match(db, "BBB", "AAA", True)
    assert ours.chance > 0.5 and ours.margin > 0
    assert ours.chance + theirs.chance == pytest.approx(1) and ours.margin == pytest.approx(-theirs.margin)
    assert ours.reasons == theirs.reasons and "The Ants have the stronger side" in ours.reasons[0]
    assert "The Bats are at home, worth about 2 points" in ours.reasons
    neutral = prediction.for_match(db, "AAA", "BBB", None)
    assert neutral.margin == pytest.approx(ours.margin + prediction.LIKELY.home)
    assert not any("at home" in words for words in neutral.reasons)


def test_the_record_counts_only_later_seasons(db, enough):
    prediction.add_strengths(db)
    row, = db.execute("SELECT * FROM prediction_record").fetchall()
    assert (row["season"], row["matches"], row["home_right"]) == (2025, 15, 10)
    found = prediction.for_match(db, "AAA", "BBB", True)
    assert found.matches == 15 and found.right == row["likely_right"] / 15


def test_a_missing_star_is_a_reason(db, enough):
    prediction.add_strengths(db)
    db.execute("UPDATE player_strengths SET strength = 4 WHERE player_id = 'AAA7'")
    db.execute("INSERT INTO players (player_id, name) VALUES ('SPARE', 'Player SPARE')")
    play(db, 2023, 1, "AAA", "CCC", (20, 10), {"AAA7": "SPARE"})
    db.execute("INSERT INTO squads (team_id, name, player_id) VALUES ('AAA', 'Player SPARE', 'SPARE')")
    before = prediction.for_match(db, "AAA", "BBB", True)
    db.execute("INSERT INTO injuries (team_id, name, player_id, injury, expected_return) VALUES ('AAA', 'Player AAA7', 'AAA7', 'Leg', 'TBC')")
    after = prediction.for_match(db, "AAA", "BBB", True)
    assert after.chance < before.chance
    assert any(words.startswith("The Ants may be without Player AAA7, worth about ") for words in after.reasons)


def test_nothing_is_said_without_a_record_or_a_past(db, enough, monkeypatch):
    prediction.add_strengths(db)
    assert prediction.for_match(db, "NEW", "AAA", True) is None
    monkeypatch.setattr(prediction, "FEWEST_MATCHES", 1000)
    assert prediction.for_match(db, "AAA", "BBB", True) is None


def test_no_match_is_guessed_with_what_came_after_it(db):
    """Changing a later result must leave every earlier guess alone."""
    before = prediction.replay(db)[2]
    db.execute("UPDATE matches SET home_score = 0, away_score = 60 WHERE season = 2025 AND round = 15")
    after = prediction.replay(db)[2]
    assert before[:-1] == after[:-1]
    assert (before[-1].likely, before[-1].named, before[-1].ladder) == (after[-1].likely, after[-1].named, after[-1].ladder)


def test_the_report_names_every_season(db):
    lines = "\n".join(prediction.report(db))
    assert "2024 " in lines and "After 2024" in lines and "of 13" in lines


def test_a_player_listed_at_two_clubs_stays_at_the_one_that_fits_the_time_of_year(db):
    def clubs():
        return [row[0] for row in db.execute("SELECT team_id FROM squads WHERE player_id = 'AAA7'")]
    listed = "INSERT INTO squads (team_id, name, player_id) VALUES (?, 'Player AAA7', 'AAA7')"
    db.execute(listed, ("BBB",))
    _settle_squads(db)
    assert clubs() == ["BBB"]  # between seasons the old club goes
    play(db, 2026, 1, "BBB", "CCC", (20, 10), {"BBB7": "AAA7"})
    db.execute(listed, ("AAA",))
    _settle_squads(db)
    assert clubs() == ["BBB"]  # once he has played for the new one, that stays
