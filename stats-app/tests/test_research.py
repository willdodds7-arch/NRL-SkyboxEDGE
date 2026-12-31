"""The forecasts in research/ must never see the match they forecast, or any after it."""

import sys
from pathlib import Path

import pytest

np = pytest.importorskip("numpy")
sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "research"))
from forecast import Way, as_now, averages, forecast  # noqa: E402


def season(changed_from=None):
    """Two seasons in which 4 teams play 20 rounds, two matches a day. From `changed_from` on, every figure is different."""
    rows = [(year, f"{year}-{day:02}", team, (team + 1 + 2 * (team % 2 == 0)) % 4) for year in (2020, 2021) for day in range(1, 21) for team in range(4)]
    part = np.random.default_rng(1).normal(10, 3, len(rows))
    dates = np.array([date for _, date, *_ in rows])
    if changed_from:
        part[dates >= changed_from] += 50 * np.random.default_rng(2).normal(size=(dates >= changed_from).sum())
    return {"part": part, "whole": np.full(len(rows), 1.0), "season": np.array([year for year, *_ in rows]), "date": dates,
            "team": np.array([team for *_, team, _ in rows]), "against": np.array([other for *_, other in rows]), "teams": 4}


@pytest.mark.parametrize("day", ["2020-07", "2021-01", "2021-09"])
def test_a_forecast_only_knows_earlier_dates(day):
    one, two = season(), season(day)
    known = one["date"] <= day
    for guess in (lambda data: averages(data), lambda data: as_now(data, np.full(160, 10.0), data["team"]),
                  lambda data: forecast(data, np.full(160, 10.0), Way(8, 0.5, 12)), lambda data: forecast(data, np.full(160, 10.0), Way(8, 0.5, 12), "against")):
        before, after = guess(one), guess(two)
        assert np.array_equal(before[known], after[known], equal_nan=True)
        assert not np.array_equal(before[~known], after[~known], equal_nan=True)
