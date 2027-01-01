"""What a team is likely to do in its next match."""

import sqlite3

import pytest

from nrlstats.nextmatch import Outlook, in_ten, spans
from nrlstats.queries import Filters


def season(high="A", games=20):
    """Four teams, one of which does the thing far more often than the others."""
    return [(team, other, (8 if team == high else 4) + number % 2, 10) for number in range(games)
            for team, other in (("A", "B"), ("B", "A"), ("C", "D"), ("D", "C"))]


def test_a_team_that_does_it_more_is_likely_to_again():
    outlook = Outlook(season(), [])
    assert outlook.chance("A") > 0.8 > 0.5 > outlook.chance("C")


def test_last_season_counts_for_less_as_this_one_goes_on():
    before, early, late = (Outlook(season("C", games), season("A")).chance("A") for games in (0, 3, 20))
    assert before > early > late and before > 0.5 > late


def test_the_opponent_matters():
    outlook = Outlook(season(), [])
    assert outlook.chance("C", "B") > outlook.chance("C", "D")  # B lets A do it a lot


@pytest.mark.parametrize("now, last", [([], []), ([("A", "B", None, 10)], []), ([("A", "B", 0, 0)], [])])
def test_nothing_to_go_on_gives_a_half(now, last):
    assert Outlook(now, last).chance("A", "B") == 0.5


def test_a_new_club_counts_as_average():
    outlook = Outlook([], season())
    assert outlook.chance("Bears") == 0.5
    assert outlook.chance("A", "Bears") == outlook.chance("A") > 0.5 and outlook.chance("Bears", "B") > 0.5


def test_which_matches_come_before_the_next_one():
    db = sqlite3.connect(":memory:")
    db.row_factory = sqlite3.Row
    db.execute("CREATE TABLE matches (season, round)")
    db.execute("CREATE TABLE fixtures (season)")
    db.executemany("INSERT INTO matches VALUES (?, ?)", [(year, number) for year in (2025, 2026) for number in range(1, 32)])
    last, whole = Filters(2025, 1, 31), Filters(2026, 1, 31)
    assert spans(db, Filters(2026, 1, 9)) == (Filters(2026, 1, 9), last)
    assert spans(db, whole) == (whole, last)
    db.execute("INSERT INTO fixtures VALUES (2027)")
    assert spans(db, whole) == (None, whole)
    db.execute("INSERT INTO matches VALUES (2027, 1)")
    assert spans(db, whole) == (Filters(2027, 1, 1), whole)  # a page still on last season counts the new matches too
    assert spans(db, last) == (last, None)


def test_nothing_is_certain():
    assert [in_ten(chance) for chance in (0.6, 0.66, 0.99)] == [6, 7, 9]
