"""The weekly update, on a made-up season served as it would look at different times."""

import json
import sqlite3
import urllib.error
from contextlib import closing
from datetime import datetime, timedelta, timezone

import pytest
from test_nrlcom import Web, answer

from nrlstats import create_app, news, nrlcom, weekly

START = datetime(2027, 3, 5, 9, tzinfo=timezone.utc)
STORM, BRONCOS, PANTHERS, ROOSTERS = 500021, 500011, 500014, 500001


def at(days):
    return (START + timedelta(days=days)).strftime("%Y-%m-%dT%H:%M:%SZ")


class Season(Web):
    """2026 is over. In 2027 round 1 is played over a week, and round 2 follows."""

    def __init__(self):
        super().__init__()
        self.now, self.fails_after, self.late = START, None, set()
        self.old = answer(1, STORM, BRONCOS)
        self.trials = {"t": answer(1, STORM, PANTHERS, start=at(-21))}
        self.new = {(1, "a"): answer(1, STORM, BRONCOS, start=at(0)), (1, "b"): answer(1, PANTHERS, ROOSTERS, start=at(6)),
                    (2, "c"): answer(2, BRONCOS, PANTHERS, start=at(13)), (2, "d"): answer(2, ROOSTERS, STORM, start=at(14))}

    def is_over(self, doc):
        return self.now > nrlcom._when(doc["startTime"]) + timedelta(hours=2)

    def __call__(self, address):
        self.asked.append(address)
        if self.fails_after is not None and len(self.asked) > self.fails_after:
            raise TimeoutError
        if "competition=119" in address:
            if "season=2027&round=1" not in address or not self.trials:
                raise urllib.error.HTTPError(address, 404, "Not found", {}, None)
            return json.dumps({"selectedRoundId": 1, "selectedSeasonId": 2027, "fixtures": [
                {"type": "Match", "matchState": "FullTime" if self.is_over(doc) else "Upcoming", "venue": doc["venue"], "venueCity": doc["venueCity"],
                 "matchCentreUrl": f"/draw/pre-season-trials/20272/round-1/{key}/", "clock": {"kickOffTimeLong": doc["startTime"]},
                 **{side: {"teamId": doc[side]["teamId"]} for side in ("homeTeam", "awayTeam")}} for key, doc in self.trials.items()]})
        if "/pre-season-trials/" in address:
            doc = self.trials[address.split("/")[-2]]
            return json.dumps(doc if self.is_over(doc) else {**doc, "matchState": "Upcoming", "stats": None})
        if "competition=111&season" in address:
            season, number = int(address.split("season=")[1][:4]), int(address.split("round=")[1])
            shown = {("x"): self.old} if (season, number) == (2026, 1) else {
                key: doc for (each, key), doc in self.new.items() if (season, each) == (2027, number)}
            if season > 2027:
                raise urllib.error.HTTPError(address, 404, "Not found", {}, None)  # as NRL.com does for a draw that is not out
            if not shown:
                return json.dumps({"selectedRoundId": 99, "fixtures": []})
            return json.dumps({"selectedRoundId": number, "selectedSeasonId": season, "fixtures": [
                {"type": "Match", "matchState": "FullTime" if self.is_over(doc) else "Upcoming", "matchCentreUrl": f"/draw/{season}/match/{key}/",
                 "homeTeam": {"teamId": doc["homeTeam"]["teamId"]}, "awayTeam": {"teamId": doc["awayTeam"]["teamId"]},
                 "clock": {"kickOffTimeLong": doc["startTime"]}, "venue": doc["venue"], "venueCity": doc["venueCity"]} for key, doc in shown.items()]})
        if "/match/" in address:
            key = address.split("/match/")[1].split("/")[0]
            doc = self.old if key == "x" else next(doc for (_, each), doc in self.new.items() if each == key)
            if not self.is_over(doc):
                return json.dumps({**doc, "matchState": "Upcoming", "stats": None})
            return json.dumps({**doc, "stats": None} if key in self.late else doc)
        if "competition=116" in address:
            raise urllib.error.HTTPError(address, 404, "Not found", {}, None)
        if "open-meteo" in address:
            assert address.split("end_date=")[1][:10] <= self.now.date().isoformat(), "the source refuses days to come"
            return json.dumps({"hourly": {name: [] for name in (
                "time", "temperature_2m", "relative_humidity_2m", "precipitation", "wind_speed_10m")}})
        return super().__call__(address)


@pytest.fixture
def week(tmp_path):
    """Runs the update some days after the first match of 2027, and returns (its lines, the site)."""
    web, kept = Season(), tmp_path / "kept"
    nrlcom.fetch_season(2026, kept, web, 0, lambda _words: None, START)

    def run(days):
        web.now, web.asked = START + timedelta(days=days), []
        return weekly.update(kept, tmp_path / "csv", tmp_path / "nrl.db", web, 0, web.now)
    run.web, run.kept, run.db = web, kept, tmp_path / "nrl.db"
    return run


def rows(week, query, *values):
    with closing(sqlite3.connect(week.db)) as db:
        return db.execute(query, values).fetchall()


def counts(week):
    return tuple(rows(week, f"SELECT COUNT(*) FROM {table} WHERE season = 2027")[0][0] for table in ("matches", "fixtures"))


def test_each_match_moves_from_the_draw_to_the_results(week):
    week(-10)
    assert counts(week) == (0, 4)
    assert "New matches: 1" in week(1)
    assert counts(week) == (1, 3)
    week(8)
    assert counts(week) == (2, 2)
    week(16)
    assert counts(week) == (4, 0)


def test_running_it_twice_changes_nothing(week):
    week(1)
    before = rows(week, "SELECT * FROM player_match_stats ORDER BY match_id, player_id")
    lines = week(1)
    assert "New matches: 0" in lines and not any(line.startswith("Corrected") for line in lines)
    assert rows(week, "SELECT * FROM player_match_stats ORDER BY match_id, player_id") == before


def test_stopping_part_way_leaves_the_site_alone_and_the_next_run_catches_up(week):
    week(1)
    for stop in range(1, 40, 6):
        week.web.fails_after = stop
        with pytest.raises(TimeoutError):
            week(16)
        assert counts(week) == (1, 3)
    week.web.fails_after = None
    week(16)
    assert counts(week) == (4, 0)


def test_a_correction_in_the_first_days_is_picked_up_and_then_left_alone(week):
    week(1)
    week.web.new[1, "a"]["stats"]["players"]["homeTeam"][0]["allRunMetres"] = 140
    assert "Corrected since last time: 1" in week(5)
    assert rows(week, "SELECT MAX(run_metres) FROM player_match_stats") == [(140,)]
    week(5.1)
    assert not any("/2027/match/a/" in address for address in week.web.asked)


def test_a_match_waits_in_the_draw_until_its_statistics_are_out(week):
    week.web.late = {"a"}
    lines = week(1)
    assert counts(week) == (0, 4) and any("not out yet" in line for line in lines)
    week.web.late = set()
    week(2)
    assert counts(week) == (1, 3)


def test_a_postponed_match_is_reported_and_comes_in_date_order(week):
    week(1)
    week.web.new[1, "b"]["startTime"] = at(20)
    lines = week(2)
    assert any("Moved in the draw: 1" in line for line in lines)
    with closing(sqlite3.connect(week.db)) as db:
        db.row_factory = sqlite3.Row
        assert [game.fixture["round"] for game in news.coming_up(db, "PEN")] == [2, 1]


def test_a_club_yet_to_play_is_still_in_its_last_season(week):
    week(1)
    with closing(sqlite3.connect(week.db)) as db:
        db.row_factory = sqlite3.Row
        assert (news.latest_season(db), news.latest_season(db, "MEL"), news.latest_season(db, "PEN")) == (2027, 2027, None)


def test_data_that_lost_matches_is_refused(week):
    week(1)
    next((week.kept / "2026").glob("r*.json")).unlink()
    (week.kept / "2025").mkdir()
    week.web.old["startTime"] = at(100)  # as if the site no longer had it
    with pytest.raises(ValueError, match="1 matches that the site shows now are missing"):
        week(2)
    assert rows(week, "SELECT COUNT(*) FROM matches") == [(2,)]


def test_it_needs_a_season_to_start_from(tmp_path):
    with pytest.raises(ValueError, match="season command"):
        weekly.update(tmp_path, tmp_path / "csv", tmp_path / "nrl.db")


def test_each_page_of_the_draw_is_asked_for_once(week):
    week(1)
    draws = [address for address in week.web.asked if "/draw/data" in address]
    assert draws and len(draws) == len(set(draws))


def test_trials_are_shown_until_the_season_starts_and_count_for_nothing(week):
    week(-60)
    assert not [address for address in week.web.asked if "/pre-season-trials/" in address], "the draw says enough until sides are named"
    assert rows(week, "SELECT trial_id, venue FROM trials") == [("2027-trial1-mel-pen", "Suncorp Stadium")]
    week(-22)
    assert rows(week, "SELECT trial_id, date, home_score FROM trials") == [("2027-trial1-mel-pen", "2027-02-12", None)]
    assert {row[0] for row in rows(week, "SELECT minutes FROM trial_players")} == {None}
    before = rows(week, "SELECT * FROM player_strengths"), rows(week, "SELECT * FROM club_strengths"), rows(week, "SELECT * FROM player_match_stats")
    week(-20)
    assert rows(week, "SELECT home_score, away_score FROM trials") == [(10, 4)]
    assert (rows(week, "SELECT * FROM player_strengths"), rows(week, "SELECT * FROM club_strengths"), rows(week, "SELECT * FROM player_match_stats")) == before
    with closing(sqlite3.connect(week.db)) as db:
        db.row_factory = sqlite3.Row
        (trial,) = news.trials(db, "PEN")
        assert (trial.at_home, trial.opponent) == (False, "MEL")
        assert [player["minutes"] for player in trial.players] == sorted((player["minutes"] for player in trial.players), reverse=True)
        assert trial.players and all(player["minutes"] > 0 for player in trial.players)
        assert news.trials(db, "SYD") == []
    page = create_app(week.db).test_client().get("/teams/PEN").text
    assert "Pre-season trials" in page and "4–10" in page
    week(1)
    with closing(sqlite3.connect(week.db)) as db:
        db.row_factory = sqlite3.Row
        assert news.trials(db, "MEL") == [], "its season has started"
        assert news.trials(db, "PEN"), "its season has not"


def test_a_settled_trial_is_not_read_again_and_a_cancelled_one_goes(week):
    week(-20)
    week(-10)
    week(-9)
    assert not [address for address in week.web.asked if "/pre-season-trials/" in address]
    week.web.trials = {"u": answer(1, STORM, BRONCOS, start=at(-8))}
    week(-9)
    assert rows(week, "SELECT trial_id FROM trials") == [("2027-trial1-mel-bri",)]
