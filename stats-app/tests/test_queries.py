"""Checks the SQL against the same sums done by hand on the CSV files."""

import csv
import sqlite3
from collections import defaultdict

import pytest

from nrlstats import queries
from nrlstats.queries import Filters
from nrlstats.stats import STATS


@pytest.fixture
def db(sample):
    connection = sqlite3.connect(sample["db"])
    connection.row_factory = sqlite3.Row
    yield connection
    connection.close()


@pytest.fixture(scope="module")
def lines(sample):
    def read(name):
        with (sample["csv"] / f"{name}.csv").open(newline="") as handle:
            return list(csv.DictReader(handle))
    matches = {row["match_id"]: row for row in read("matches")}
    rows = read("player_match_stats")
    for row in rows:
        row["season"] = int(matches[row["match_id"]]["season"])
        row["round"] = int(matches[row["match_id"]]["round"])
    return rows


def expected(lines, filters, column):
    totals, minutes, games = defaultdict(int), defaultdict(int), defaultdict(int)
    for row in lines:
        if (row["season"] == filters.season
                and filters.first_round <= row["round"] <= filters.last_round
                and filters.team in (None, row["team_id"])
                and filters.position in (None, row["position"])):
            totals[row["player_id"]] += int(row[column])
            minutes[row["player_id"]] += int(row["minutes"])
            games[row["player_id"]] += 1
    return totals, minutes, games


@pytest.mark.parametrize("filters", [
    Filters(2026, 1, 27),
    Filters(2025, 5, 9),
    Filters(2026, 1, 27, team="ash"),
    Filters(2026, 1, 27, position="Halfback"),
    Filters(2026, 3, 20, team="qua", position="Interchange"),
])
def test_leaderboard_matches_the_files(db, lines, filters):
    totals, minutes, games = expected(lines, filters, "run_metres")
    for mode, sums in {
        "total": dict(totals),
        "game": {p: totals[p] / games[p] for p in totals},
        "80": {p: 80 * totals[p] / minutes[p] for p in totals},
    }.items():
        rows, count = queries.leaderboard(db, filters, STATS["run_metres"], mode, limit=1000)
        assert count == len(sums) > 0
        assert {row["id"]: row["value"] for row in rows} == pytest.approx(sums)
        values = [row["value"] for row in rows]
        assert values == sorted(values, reverse=True)


def test_minimum_games_and_attempts_apply(db):
    filters = Filters(2026, 1, 27)
    rows, _ = queries.leaderboard(db, filters, STATS["tries"], "game", min_games=10, limit=1000)
    assert rows and all(row["games"] >= 10 for row in rows)
    kickers, _ = queries.leaderboard(db, filters, STATS["goal_percentage"], "total", limit=1000)
    assert 0 < len(kickers) < 60
    assert all(0 <= row["value"] <= 100 for row in kickers)


def test_equal_values_share_a_rank(db):
    rows, _ = queries.leaderboard(db, Filters(2026, 1, 1), STATS["tries"], "total", limit=1000)
    by_value = defaultdict(set)
    for row in rows:
        by_value[row["value"]].add(row["rank"])
    assert all(len(ranks) == 1 for ranks in by_value.values())


def test_team_points_equal_match_scores(db):
    filters = Filters(2026, 1, 27)
    rows, _ = queries.leaderboard(db, filters, STATS["points"], "total", by="teams")
    ladder = {row["team_id"]: row["scored"] for row in queries.ladder(db, filters)}
    assert {row["id"]: row["value"] for row in rows} == ladder


def test_conceded_is_the_other_side_of_the_same_matches(db):
    filters = Filters(2026, 1, 27)
    rows, _ = queries.leaderboard(db, filters, STATS["points"], "total", by="conceded")
    ladder = {row["team_id"]: row["conceded"] for row in queries.ladder(db, filters)}
    assert {row["id"]: row["value"] for row in rows} == ladder


def test_team_ranks_put_the_best_team_first(db):
    filters = Filters(2026, 1, 27)
    teams = [row["team_id"] for row in queries.teams(db)]
    results = {team: queries.team_ranks(db, filters, team, ["tries", "errors"]) for team in teams}
    for number, best_own, best_against in ((0, max, min), (1, min, max)):
        for side, best in ((1, best_own), (2, best_against)):
            top = best(teams, key=lambda team: results[team][number][side][0])
            assert results[top][number][side][1] == 1


def test_conceded_by_position_adds_up(db, lines):
    filters = Filters(2026, 1, 10)
    conceded = queries.by_position(db, filters, "ash", ["run_metres"], conceded=True)
    in_range = [row for row in lines if row["season"] == 2026 and row["round"] <= 10]
    games = {row["match_id"] for row in in_range if row["team_id"] == "ash"}
    wingers = [row for row in in_range if row["position"] == "Winger"]
    against = sum(int(r["run_metres"]) for r in wingers if r["match_id"] in games and r["team_id"] != "ash")
    average = sum(int(r["run_metres"]) for r in wingers) / len({(r["match_id"], r["team_id"]) for r in wingers})
    value, change, _ = conceded["Winger"]["run_metres"]
    assert value == pytest.approx(against / len(games))
    assert change == round(100 * (value / average - 1))


def test_rare_events_are_not_called_a_pattern(db):
    seen = set()
    for team in queries.teams(db):
        for cells in queries.by_position(db, Filters(2026, 1, 27), team["team_id"], ["tries"]).values():
            value, change, stands_out = cells["tries"]
            seen.add(stands_out)
            if stands_out:
                assert change >= 15 and value * 26 > 10
    assert seen == {True, False}


def test_ladder_adds_up(db):
    rows = queries.ladder(db, Filters(2026, 1, 27))
    assert len(rows) == 17
    assert sum(row["won"] for row in rows) == sum(row["lost"] for row in rows)
    assert sum(row["difference"] for row in rows) == 0
    assert all(row["played"] + row["byes"] == 27 for row in rows)
    assert sum(row["points"] for row in rows) == 27 * 9 * 2


def test_percentiles_turn_around_low_is_good_stats(db):
    filters = Filters(2026, 1, 27, position="Prop")
    rows, _ = queries.leaderboard(db, filters, STATS["errors"], "game", min_games=3, limit=1000)
    worst, best = rows[0]["id"], rows[-1]["id"]
    worst_result, size = queries.percentiles(db, filters, worst, "Prop", ["errors"], 3)
    best_result, _ = queries.percentiles(db, filters, best, "Prop", ["errors"], 3)
    assert size == len(rows)
    assert worst_result["errors"][1] < 5 < 95 < best_result["errors"][1]
