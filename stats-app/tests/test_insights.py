import random
import sqlite3

import pytest

from nrlstats import insights
from nrlstats.evidence import needed_t
from nrlstats.insights import TOPICS, Season
from nrlstats.queries import Filters
from nrlstats.sample import LATE_FORM

BLANK = dict.fromkeys(topic.key for topic in TOPICS)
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
            row = {**BLANK, "match_id": str(number), "round": number + 1, "team_id": team,
                   "opponent_id": opponent, "scored": 10, "conceded": 8, "run_metres": value}
            result.games.setdefault(team, []).append(row)
            result.by_match[row["match_id"], team] = row
    return result


def change(own):
    """The run metres change found in these games, if any."""
    return next((c for c in made_up(own).changes("a") if c.topic is RUN_METRES), None)


STEADY = [1500, 1520, 1480, 1510, 1490, 1505, 1495, 1515]
HIGHER = [1800, 1810, 1790, 1805, 1795, 1815]


def test_a_clear_change_is_found_with_its_start_and_numbers():
    found = change(STEADY + HIGHER)
    assert (found.before_games, found.after_games, found.percent, found.good) == (8, 6, 20, True)
    assert found.label == "Trend" and found.likely[0] < 300 < found.likely[1]
    assert [value for _, _, value, recent in found.values if recent] == HIGHER


def test_a_change_that_goes_on_is_a_strong_trend():
    assert change(STEADY + HIGHER + [1800, 1790, 1810, 1805]).label == "Strong trend"
    assert change(STEADY + HIGHER + [1500, 1490, 1510, 1505]).label != "Strong trend"


def test_a_short_run_is_only_an_early_sign():
    assert change(STEADY + HIGHER[:5]).label == "Early sign"
    assert change(STEADY + HIGHER[:1]) is None


def test_noise_and_small_changes_are_not_trends():
    found = change([1200, 1800, 1300, 1700, 1250, 1750, 1500, 1900, 1400, 1850, 1600, 1300, 1700])
    assert found is None or not found.is_trend
    assert change(STEADY + [metres - 200 for metres in HIGHER]) is None  # clear, but under 10%


def test_one_game_cannot_make_a_trend():
    found = change([*STEADY, 1500, 1505, 1495, 1500, 1500, 3500])
    assert found is None or not found.is_trend


def test_luck_rarely_makes_a_trend_even_with_every_start_tried():
    rng = random.Random(1)
    # Noise wide enough that size never rules a change out.
    seasons = [[max(1, rng.gauss(1500, 900)) for _ in range(24)] for _ in range(2000)]
    assert sum(bool(found and found.is_trend) for found in map(change, seasons)) <= 6  # 2 expected at 1 in 1,000


def test_the_luck_limit_for_two_fixed_groups():
    assert needed_t(24) == pytest.approx(3.745, abs=0.01)  # from printed tables
    assert needed_t(8) == pytest.approx(5.041, abs=0.05)


def test_changes_planted_in_the_sample_are_found(season):
    found = {(team, change.topic.key) for team in season.games for change in season.changes(team)
             if change.is_trend and not change.topic.against}
    assert {("cbc", "tackle_efficiency"), ("gum", "run_metres"), ("lon", "post_contact_metres")} <= found


def test_miss_rates_are_judged_on_the_rarer_side():
    tackling = next(topic for topic in TOPICS if topic.key == "tackle_efficiency")
    assert insights.smallest_gap(tackling, 91, 85) == pytest.approx(5)
    assert insights.smallest_gap(tackling, 99, 98) == 2


def test_a_winning_pattern_every_team_shares_is_left_out():
    """Team "a" gains 400 more metres when it wins. That is only its own if others do not."""
    def pattern(others_gain):
        result = Season.__new__(Season)
        result.games, result.by_match, result._allowances = {}, {}, {}
        for team, gain in (("a", 400), ("b", others_gain), ("c", others_gain)):
            for number in range(20):
                won = number % 2
                row = {**BLANK, "match_id": f"{team}{number}", "round": number + 1, "team_id": team, "opponent_id": f"x{number}",
                       "scored": 20 * won, "conceded": 10, "run_metres": 1400 + gain * won + 10 * (number % 7)}
                result.games.setdefault(team, []).append(row)
                result.by_match[row["match_id"], team] = row
        return [c.label for c in result.winning_pattern("a") if c.topic is RUN_METRES]
    assert pattern(400) == []
    assert pattern(0) == ["Trend"]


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
