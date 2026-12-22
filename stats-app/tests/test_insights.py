import random
import sqlite3

import pytest

from nrlstats import insights
from nrlstats.insights import RECENT, TOPICS, Season, needed_t
from nrlstats.queries import Filters
from nrlstats.sample import LATE_FORM

RUN_METRES = next(topic for topic in TOPICS if topic.key == "run_metres" and not topic.against)


@pytest.fixture
def season(sample):
    db = sqlite3.connect(sample["db"])
    db.row_factory = sqlite3.Row
    yield Season(db, Filters(2026, 1, 27))
    db.close()


def made_up(own):
    """A Season holding team "a" with these run metres, against a different team each week."""
    result = Season.__new__(Season)
    result.games, result.by_match, result._allowances = {}, {}, {}
    for number, metres in enumerate(own):
        for team, opponent, value in (("a", f"o{number}", metres), (f"o{number}", "a", 1500)):
            row = {"match_id": str(number), "round": number + 1, "team_id": team,
                   "opponent_id": opponent, "scored": 10, "conceded": 8, "run_metres": value}
            result.games.setdefault(team, []).append(row)
            result.by_match[row["match_id"], team] = row
    return result


def recent(own):
    return made_up(own).compare("a", RUN_METRES, lambda number, _game: number >= len(own) - RECENT)


def test_a_clear_change_is_found_with_its_numbers():
    change = recent([1500, 1520, 1480, 1510, 1490, 1500, 1800, 1810, 1790, 1805, 1795])
    assert (change.before, change.after) == (1500, 1800)
    assert change.is_trend and change.likely[0] < 300 < change.likely[1]
    assert (change.before_games, change.after_games, change.percent, change.good) == (6, 5, 20, True)


def test_noise_small_changes_and_short_seasons_are_not_trends():
    assert recent([1200, 1800, 1300, 1700, 1250, 1750, 1500, 1900, 1400, 1850, 1600]) is None
    assert recent([1500, 1501, 1499, 1500, 1502, 1498, 1550, 1551, 1549, 1550, 1550]) is None
    assert recent([1500, 1510, 1490, 1800, 1810, 1790, 1805, 1795]) is None


def test_luck_passes_about_one_time_in_a_hundred():
    rng = random.Random(1)
    passed = 0
    for _ in range(4000):
        values = [rng.gauss(0, 1) for _ in range(26)]
        passed += abs(insights._t(values[:-RECENT], values[-RECENT:])) > needed_t(24)
    assert 20 <= passed <= 60


def test_changes_planted_in_the_sample_are_found(season):
    found = {(team, change.topic.key) for team in season.games for change in season.recent_changes(team)
             if not change.topic.against}
    planted = {(team, "tackle_efficiency" if stat == "missed_tackles" else stat)
               for team, stats in LATE_FORM.items() for stat in stats}
    assert planted <= found


def test_the_league_view_only_has_trends(season):
    for team in season.games:
        everything = season.recent_changes(team)
        assert season.recent_changes(team, trends_only=True) == [c for c in everything if c.is_trend]


def test_one_game_cannot_make_a_trend():
    change = recent([1500, 1510, 1490, 1505, 1495, 1500, 1500, 1505, 1495, 1500, 3500])
    assert change is None or not change.is_trend


def test_the_likely_range_surrounds_the_change():
    low, high = insights.likely_range([10, 11, 12, 9, 10], [15, 14, 16, 15, 17])
    assert 0 < low < 15.4 - 10.4 < high


def test_unusual_games_are_far_from_normal(season):
    total = 0
    for match_id, team_id in season.by_match:
        for item in season.breakdown(match_id, team_id, at_least=0):
            total += 1
            assert item["distance"] >= insights.UNUSUAL
            assert item["good"] == ((item["value"] > item["normal"]) == item["topic"].high_is_good)
    assert 0 < total / (len(season.by_match) * len(TOPICS)) < 0.08
