"""The real results from TheSportsDB, with a made-up answer in its format so that no test needs the network."""

import base64
import gzip
import json
import sqlite3
import zipfile
from contextlib import closing

import pytest

from nrlstats import create_site, form, preview, queries, thesportsdb
from nrlstats.importer import import_folder
from nrlstats.queries import Filters
from nrlstats.tagged import CLUBS, fixtures


def event(home, away, score, day, start=None, status="FT"):
    return {"strHomeTeam": CLUBS[home][3], "strAwayTeam": CLUBS[away][3], "intHomeScore": str(score[0]), "intAwayScore": str(score[1]),
            "dateEventLocal": day, "strTimestamp": start or f"{day}T08:00:00", "strStatus": status, "strVenue": "A ground"}


ROUNDS = {
    1: [event("PEN", "SYD", (30, 10), "2026-03-06"), event("NEW", "CBR", (12, 12), "2026-03-07")],
    2: [event("SYD", "NEW", (20, 18), "2026-03-13")],
    3: [event("PEN", "CBR", (14, 16), "2026-01-01", "2026-03-22T04:00:00"), event("NEW", "SYD", (1, 2), "2026-03-22", status="NS")],
    125: [event("PEN", "NEW", (8, 10), "2026-09-12")],
    150: [event("SYD", "NEW", (8, 10), "2026-09-19")],
    180: [event("SYD", "CBR", (8, 10), "2026-09-26")],
    200: [event("SYD", "NEW", (19, 18), "2026-10-04")],
}


@pytest.fixture(scope="module")
def matches():
    return thesportsdb.read_season(2026, get=lambda season, number: ROUNDS.get(number, []), pause=0)


@pytest.fixture(scope="module")
def site(matches, tmp_path_factory):
    folder = tmp_path_factory.mktemp("real")
    thesportsdb.write_season(2026, folder / "csv", matches)
    thesportsdb.write_fixtures(2026, folder / "tagged" / "fixtures.csv", matches)
    import_folder(folder / "csv", folder / "nrl.db")
    return folder, create_site(folder / "nrl.db", folder / "tagged").test_client()


def test_finals_carry_on_the_rounds_and_unplayed_matches_are_left_out(matches):
    assert [(number, stage) for number, stage, _ in matches] == [
        (1, "regular"), (1, "regular"), (2, "regular"), (3, "regular"), (4, "finals"), (5, "finals"), (6, "finals"), (7, "finals")]


def test_a_stand_in_date_is_replaced_by_the_day_it_started():
    assert thesportsdb.played_on(ROUNDS[3][0]).isoformat() == "2026-03-22"
    # Las Vegas is a day behind UTC, and that is right.
    assert thesportsdb.played_on(event("NEW", "NQL", (1, 2), "2026-02-28", "2026-03-01T02:15:00")).isoformat() == "2026-02-28"


def test_a_club_yet_to_play_the_latest_round_has_no_bye(matches, tmp_path):
    thesportsdb.write_season(2026, tmp_path, [each for each in matches if each[0] <= 2])
    assert (tmp_path / "byes.csv").read_text().split() == ["season,round,team_id"]


def test_an_unknown_club_or_an_empty_season_stops_the_import(tmp_path):
    stranger = {**ROUNDS[1][0], "strHomeTeam": "Hobart Devils"}
    with pytest.raises(ValueError, match="Hobart Devils"):
        thesportsdb.write_season(2027, tmp_path, [(1, "regular", stranger)])
    with pytest.raises(ValueError, match="no finished matches"):
        thesportsdb.write_season(2027, tmp_path, [])


def test_every_page_works_on_results_alone(site):
    _, client = site
    home = client.get("/").text
    assert "Real results." in home and "Sample data." not in home and "Grand final result<" in home
    assert 'href="/players' not in home and 'href="/plays' not in home and "Tag matches from video" in home
    match = client.get("/matches/2026-r07-syd-new").text
    assert "Grand final, season 2026, played 2026-10-04 at A ground" in match and "Run metres" not in match
    assert "Finals week 1," in client.get("/matches/2026-r04-pen-new").text
    for address in ("/teams", "/teams/SYD", "/teams/BRI", "/insights", "/insights?team=NEW", "/matchup?us=SYD&them=NEW", "/matchup?us=BRI&them=NEW"):
        assert client.get(address).status_code == 200, address
    for address in ("/players", "/players/someone", "/leaderboards"):
        assert "has results only" in client.get(address).text
    for address in ("/plays", "/search", "/antistrat"):
        assert "There are no plays in this data yet" in client.get(address).text
    assert "18–19" not in client.get("/teams/SYD").text  # scores read from the team's own side


def test_records_come_from_the_scores(site):
    folder, _ = site
    with closing(sqlite3.connect(folder / "nrl.db")) as db:
        db.row_factory = sqlite3.Row
        found = {each.label: each for each in form.Form(db, Filters(2026, 1, 7)).records("NEW")}
        points = {(row["team_id"], row["round"]): row["points"] for row in queries.team_games(db, Filters(2026, 1, 7), ["points"])}
        assert [row["round"] for row in queries.meetings(db, "SYD", "NEW")] == [7, 5, 2]
    everything = found["All games"]
    assert (everything.games, everything.won, everything.drawn, everything.lost) == (5, 2, 1, 2)
    assert found["Within 6 points"].games == 5 and found["Home"].games == 1
    assert found["After a bye"].games == 1  # no match in round 3
    assert points["SYD", 7] == 19 and points["NEW", 7] == 18


def test_the_tagging_form_offers_every_result(site, matches):
    folder, _ = site
    assert len(fixtures(folder / "tagged" / "fixtures.csv")) == len(matches)
    thesportsdb.write_fixtures(2025, folder / "tagged" / "fixtures.csv", matches[:1])
    assert [row["season"] for row in fixtures(folder / "tagged" / "fixtures.csv")] == [2026] * len(matches) + [2025]


@pytest.mark.filterwarnings("ignore:Node.js is not installed")
def test_a_preview_takes_data_that_may_be_shared(site, tmp_path, monkeypatch):
    monkeypatch.setattr(preview.shutil, "which", lambda _name: None)
    folder, _ = site
    engine = tmp_path / "engine"
    engine.mkdir()
    for name in preview.ENGINE:
        (engine / name).write_text("{}")
    with zipfile.ZipFile(engine / "python_stdlib.zip", "w"):
        pass
    preview.write_preview(folder / "nrl.db", engine, tmp_path / "out")
    assert b"TheSportsDB" in gzip.decompress(base64.b64decode(json.loads((tmp_path / "out" / "data.json").read_text())))
