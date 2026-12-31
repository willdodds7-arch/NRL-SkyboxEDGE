"""Real matches from NRL.com, with made-up answers in its format so that no test needs the network."""

import copy
import json
import sqlite3
import urllib.error
from contextlib import closing
from datetime import datetime, timezone

import pytest

from nrlstats import create_site, moments, news, nrlcom, preview, queries
from nrlstats.importer import import_folder
from nrlstats.queries import Filters
from nrlstats.stats import STATS

NAMES = dict.fromkeys(nrlcom.PLAYER_STATS.values(), 0)
PLACE = ["Fullback", "2nd Row", "Interchange", "Reserve"]


def called(player_id):
    """A name for a number. Names are matched by their letters alone."""
    return "Player" + str(player_id).translate(str.maketrans("0123456789", "abcdefghij"))


def line(player_id, minutes=80, **figures):
    return {**NAMES, "playerId": player_id, "minutesPlayed": minutes, "conversions": 0, "penaltyGoals": 0,
            "playTheBallAverageSpeed": 3.5, "allRuns": 10, "allRunMetres": 100, "tacklesMade": 20, "missedTackles": 2, **figures}


def side(team, first_id, score):
    return {"teamId": team, "nickName": "x", "score": score, "scoring": {"halfTimeScore": 4}, "coaches": [{"firstName": "Coach ", "lastName": f"Of{team}"}], "players": [
        {"playerId": first_id + n, "firstName": called(first_id + n), "lastName": "Name", "position": place, "number": n + 1}
        for n, place in enumerate(PLACE)]}


def answer(number, home, away, title=None, start="2026-03-06T09:00:00Z"):
    """The home side wins 10-4, with two tries and a conversion. The last try comes in golden point."""
    events = [
        ("GameTime", "KICK OFF", 0, 0, None), ("Error", "Error", 550, away, away * 10), ("Try", "Try", 600, home, home * 10),
        ("Goal", "Conversion-Made", 660, home, home * 10), ("Penalty", "Penalty - Late Tackle", 1000, home, home * 10 + 1),
        ("Try", "Try", 1300, away, away * 10), ("GoalMissed", "Conversion-Missed", 1360, away, away * 10),
        ("Try", "Try", 4900, home, home * 10), ("Interchange", "Interchange #1", 2000, home, home * 10 + 2)]
    return {
        "matchState": "FullTime", "roundNumber": number, "roundTitle": title or f"Round {number}", "startTime": start,
        "homeTeam": side(home, home * 10, 10), "awayTeam": side(away, away * 10, 4), "venue": "Suncorp Stadium", "venueCity": "Brisbane",
        "attendance": 30123, "weather": "Showers", "groundConditions": "Slippery",
        "officials": [{"firstName": "A", "lastName": "Judge", "position": "Touch Judge"},
                      {"firstName": "The", "lastName": "Ref", "position": "Referee"}],
        "timeline": [{"type": kind, "title": words, "gameSeconds": clock, "teamId": team, "playerId": who,
                      **({"offPlayerId": home * 10} if kind == "Interchange" else {})} for kind, words, clock, team, who in events],
        "stats": {"groups": [{"title": "All", "stats": [
            {"title": "Possession %", "homeValue": {"value": 55.0}, "awayValue": {"value": 45.0}},
            {"title": "Completion Rate", "homeValue": {"value": 80.0, "numerator": 32, "denominator": 40},
             "awayValue": {"value": 70.0, "numerator": 28, "denominator": 40}},
            {"title": "Average Play The Ball Speed", "homeValue": {"value": 3.4}, "awayValue": {"value": 3.6}},
            {"title": "Used", "homeValue": {"value": 8.0}, "awayValue": {"value": 8.0}}]}],
            "players": {
                "homeTeam": [line(home * 10, tries=2, conversions=1), line(home * 10 + 1), line(home * 10 + 2, 30), line(home * 10 + 3, 0)],
                "awayTeam": [line(away * 10, tries=1), line(away * 10 + 1), line(away * 10 + 2, 30, allRunMetres=-3),
                             line(away * 10 + 3, 0)]}},
    }


SEASON = {  # round: matches
    1: [answer(1, 500011, 500021), answer(1, 500014, 500001)],
    2: [answer(2, 500021, 500011)],
    3: [answer(3, 500011, 500014, "Finals Week 1")],
}


class Web:
    """Stands in for NRL.com and Open-Meteo, and counts what is asked for."""

    def __init__(self):
        self.asked = []

    def __call__(self, address):
        self.asked.append(address)
        if "competition=119" in address:
            raise urllib.error.HTTPError(address, 404, "Not found", {}, None)
        if "competition=116" in address:
            return json.dumps({"fixtures": [
                {"type": "Match", "matchState": "FullTime", "matchCentreUrl": f"/draw/state-of-origin/2026/game-{number}/a/"} for number in (1, 2, 3)]})
        if "/draw/data" in address:
            number = int(address.split("round=")[1])
            if "season=2027" in address:
                teams = {"homeTeam": {"teamId": 500021}, "awayTeam": {"teamId": 500947}}
                return json.dumps({"selectedRoundId": 1, "selectedSeasonId": 2027, "fixtures": [
                    {"type": "Match", "matchState": "Upcoming", "venue": "AAMI Park", "venueCity": "Melbourne", **teams,
                     "matchCentreUrl": "/draw/2027/round-1/named/",
                     "clock": {"kickOffTimeLong": "2027-03-05T09:00:00Z"}}]})
            return json.dumps({"selectedRoundId": number if number in SEASON else 1, "fixtures": [
                {"type": "Match", "matchState": "FullTime", "matchCentreUrl": f"/draw/round-{number}/match-{n}/"}
                for n, _ in enumerate(SEASON.get(number, []))]})
        if "open-meteo" in address:
            return json.dumps({"hourly": {
                "time": ["2026-03-06T09:00", "2026-03-06T10:00"], "temperature_2m": [21.0, 20.0], "relative_humidity_2m": [80, 82],
                "precipitation": [0.4, 0.8], "wind_speed_10m": [10.0, 14.0]}})
        if "state-of-origin" in address:
            number = int(address.split("game-")[1][0])
            return json.dumps({**answer(number, 500011, 500021, f"Game {number}", f"2026-0{number + 2}-0{number + 3}T09:00:00Z")})
        if "casualty-ward" in address:
            return json.dumps({"casualties": [
                {"firstName": "Playerfaaacba ", "lastName": "Name", "teamNickname": "Storm", "injury": "Knee", "expectedReturn": "Round 1"},
                {"firstName": "New", "lastName": "Person", "teamNickname": "Bears", "injury": "Shoulder", "expectedReturn": "TBC"}]})
        if "/players/data" in address:
            team = address.split("team=")[1]
            return json.dumps({"profileGroups": [{"profiles": [
                {"firstName": called(f"{team}0"), "lastName": "Name", "url": f"/players/{team}/"}] if team in ("500011", "500021") else
                [{"firstName": "Playerfaaabea", "lastName": "Name", "url": "/players/moved/"}] if team == "500947" else []}]})
        if "/players/500021" in address:
            raise urllib.error.HTTPError(address, 404, "Not found", {}, None)
        if "/players/" in address:
            return "<script>Height: 1 cm</script><p>Height:</p> <b>183 cm</b> Weight: 86 kg Date of Birth: 17 June 1996"
        if "/named/" in address:  # one side is out, the other is not
            return json.dumps({"homeTeam": side(500021, 5000210, None), "awayTeam": {"teamId": 500947, "players": None}})
        number, n = address.split("round-")[1].split("/")[0], address.split("match-")[1].split("/")[0]
        return json.dumps(SEASON[int(number)][int(n)])


@pytest.fixture(scope="module")
def loaded(tmp_path_factory):
    folder, web = tmp_path_factory.mktemp("nrlcom"), Web()
    nrlcom.fetch_season(2026, folder / "kept", web, 0, lambda _words: None)
    nrlcom.fetch_profiles(folder / "kept", web, 0, lambda _words: None)
    nrlcom.fetch_weather(folder / "kept", web, 0)
    nrlcom.fetch_origin(2026, folder / "kept", web, 0)
    nrlcom.fetch_ahead(2026, folder / "kept", web, 0, datetime(2027, 3, 2, tzinfo=timezone.utc))
    assert nrlcom.write_season([2026], folder / "kept", folder / "csv") == 4
    result = import_folder(folder / "csv", folder / "nrl.db")
    return folder, web, result


@pytest.fixture
def db(loaded):
    with closing(sqlite3.connect(loaded[0] / "nrl.db")) as db:
        db.row_factory = sqlite3.Row
        yield db


def test_it_imports_and_the_points_add_up(loaded):
    assert loaded[2]["warnings"] == []
    assert loaded[2]["counts"]["player_match_stats"] == 4 * 2 * 3  # the reserve who never played is left out


def test_sides_named_for_the_next_round(db):
    rows = [tuple(row) for row in db.execute("SELECT season, round, team_id, jersey, player_id FROM named_sides")]
    assert rows == [(2027, 1, "MEL", 1, "5000210"), (2027, 1, "MEL", 2, "5000211"), (2027, 1, "MEL", 3, "5000212"), (2027, 1, "MEL", 4, None)]


def test_only_new_matches_are_asked_for_again(loaded):
    folder, _, _ = loaded
    again = Web()
    nrlcom.fetch_season(2026, folder / "kept", again, 0, lambda _words: None)
    nrlcom.fetch_weather(folder / "kept", again, 0)
    assert all("/draw/data" in address for address in again.asked)


def test_what_a_match_row_holds(db):
    row = db.execute("SELECT * FROM matches WHERE match_id = '2026-r01-bri-mel'").fetchone()
    assert (row["home_score"], row["away_score"], row["attendance"], row["referee"]) == (10, 4, 30123, "The Ref")
    assert (row["temperature"], row["wind"], row["date"]) == (21.0, 14.0, "2026-03-06")
    assert db.execute("SELECT stage FROM matches WHERE round = 3").fetchone()[0] == "finals"


def test_player_figures(db):
    kicker = db.execute("SELECT * FROM player_match_stats WHERE player_id = '5000110' AND match_id = '2026-r01-bri-mel'").fetchone()
    assert (kicker["tries"], kicker["goals"], kicker["play_the_ball_seconds"]) == (2, 1, 3.5)
    assert {row[0] for row in db.execute("SELECT DISTINCT position FROM player_match_stats")} == {"Fullback", "Second row", "Interchange"}
    rows, _ = queries.leaderboard(db, Filters(2026, 1, 3), STATS["ruck_speed"], "total")
    assert rows[0]["value"] == 3.5


def test_profiles_are_matched_by_name_and_a_missing_page_is_blank(db):
    assert tuple(db.execute("SELECT height, weight, born FROM players WHERE player_id = '5000110'").fetchone()) == (183, 86, "1996-06-17")
    assert tuple(db.execute("SELECT height, weight, born FROM players WHERE player_id = '5000210'").fetchone()) == (None, None, None)


def test_what_led_to_each_try(db):
    found = moments.Moments(db, Filters(2026, 1, 1))
    causes = {row.label: row.tries for row in found.causes("MEL", conceded=True)}
    assert causes == {"Error by the side that conceded": 1, moments.OTHERWISE: 1}
    # The try at 1300 seconds came 300 seconds after the penalty, which is too long ago to be why.
    assert [row.label for row in found.causes("MEL", conceded=False)] == [moments.OTHERWISE]


def test_every_page_opens(loaded):
    client = create_site(loaded[0] / "nrl.db", loaded[0] / "tagged").test_client()
    home = client.get("/").text
    assert 'href="/conditions' in home and 'href="/plays' not in home
    match = client.get("/matches/2026-r01-bri-mel").text
    assert "30,123" in match and "The Ref" in match and "Completion rate" in match
    assert "183 cm" in client.get("/players/5000110").text
    team = client.get("/teams/MEL").text
    assert "When tries come" in team and "How they concede" in team
    assert "The Ref" in client.get("/conditions").text
    for address in ("/conditions?team=BRI", "/insights?team=BRI", "/matchup?us=BRI&them=MEL", "/leaderboards?stat=ruck_speed",
                    "/leaderboards?by=conceded", "/players"):
        assert client.get(address).status_code == 200, address


def test_the_data_stays_out_of_a_preview_unless_it_is_private(loaded, tmp_path):
    folder = tmp_path / "engine"
    folder.mkdir()
    for name in [*preview.ENGINE, "python_stdlib.zip"]:
        (folder / name).write_text("")
    with pytest.raises(ValueError, match="terms let the data be shared"):
        preview.write_preview(loaded[0] / "nrl.db", folder, tmp_path / "out")


def test_unfinished_matches_are_left_out(tmp_path):
    doc = copy.deepcopy(SEASON[1][0])
    doc["matchState"] = "Live"
    (tmp_path / "2026").mkdir()
    (tmp_path / "2026" / "r01-a.json").write_text(json.dumps(doc))
    with pytest.raises(ValueError, match="No finished matches"):
        nrlcom.write_season([2026], tmp_path, tmp_path / "csv")


def test_a_refusal_is_not_taken_for_a_missing_player_page(tmp_path):
    web = Web()

    def refusing(address):
        if "/players/500011" in address:
            raise urllib.error.HTTPError(address, 403, "Forbidden", {}, None)
        return web(address)
    with pytest.raises(urllib.error.HTTPError):
        nrlcom.fetch_profiles(tmp_path, refusing, 0, lambda _words: None)


def test_the_app_says_its_own_name(monkeypatch):
    asked = []

    class Answer:
        def __enter__(self):
            return self

        def __exit__(self, *_):
            pass

        def read(self):
            return b"fine"
    monkeypatch.setattr("urllib.request.urlopen", lambda request, timeout: asked.append(request) or Answer())
    assert nrlcom.ask("https://example.com") == "fine"
    assert asked[0].get_header("User-agent") == "nrl-stats-app/1.0"


def test_a_squad_list_without_its_players_is_asked_for_again(tmp_path):
    web, lists = Web(), []

    def forgetful(address):
        if "/players/data" in address and address.endswith("=500011"):
            lists.append(address)
            if len(lists) < 3:
                return json.dumps({"profileGroups": [{"title": ""}]})
        return web(address)
    nrlcom.fetch_profiles(tmp_path, forgetful, 0, lambda _words: None)
    assert len(lists) == 3
    assert "/players/500011/" in json.loads((tmp_path / "profiles.json").read_text())


def test_what_comes_next(db):
    row, = news.coming_up(db, "PER")
    assert (row.at_home, row.opponent, row.day.isoformat(), row.rest) == (False, "MEL", "2027-03-05", None)
    assert news.coming_up(db, "BRI") == []
    assert news.next_meeting(db, "PER", "MEL")["venue"] == "AAMI Park"


def test_injuries_and_squad_changes(db):
    assert [tuple(row) for row in news.injuries(db, "PER")] == [("PER", "New Person", None, "Shoulder", "TBC")]
    joined, left = news.moves(db, "PER")
    assert [(row["name"], row["other"], row["games"]) for row in joined] == [("Playerfaaabea Name", "PEN", 2)] and left == []
    missing = news.missing(db)
    assert missing["MEL", "5000210"] == "knee, back round 1"
    assert missing["BRI", "5000111"] == "not in squad"  # only one Bronco is still listed
    assert ("BRI", "5000110") not in missing
    assert ("PEN", "5000140") not in missing  # NRL.com sent no Panthers at all, which says nothing about them


def test_coaches_have_a_record(db):
    run, = news.coaches(db, "BRI")
    assert (run.coach, run.games, run.won, run.lost) == ("Coach Of500011", 3, 2, 1)


def test_origin_players_are_found_by_id(db):
    assert db.execute("SELECT COUNT(DISTINCT player_id), COUNT(*) FROM rep_games").fetchone()[:] == (6, 18)
    news.after_origin(db)  # too few matches to have a usual


def test_the_new_club_and_the_news_have_pages(loaded):
    client = create_site(loaded[0] / "nrl.db", loaded[0] / "tagged").test_client()
    bears = client.get("/teams/PER").text
    assert "Coming up" in bears and "New Person" in bears and "Squad changes" in bears
    assert "knee, back round 1" in client.get("/matchup?us=BRI&them=MEL").text
    for address in ("/", "/teams", "/matchup?us=PER&them=MEL", "/insights?team=PER", "/conditions?team=PER", "/leaderboards?by=teams", "/players?team=PER"):
        assert client.get(address).status_code == 200, address


def test_a_player_with_two_pages_keeps_a_size_when_they_agree():
    page = {"first": "Sam", "last": "Lane", "height": "180", "weight": "90", "born": None}
    pages = {"old": {**page, "team": 500011}, "new": {**page, "team": 500021}}
    assert nrlcom._profiles(pages, {"1": "Sam Lane"}, {"1": "WST"})["1"]["height"] == "180"


def test_an_old_match_with_only_points_is_loaded_as_a_result(tmp_path):
    doc = copy.deepcopy(SEASON[1][0])
    del doc["stats"]["groups"]
    for side_name, points in (("homeTeam", 16), ("awayTeam", 20)):
        doc[side_name]["score"] = 0
        for n, row in enumerate(doc["stats"]["players"][side_name]):
            row["points"] = points if n == 0 else 0
    (tmp_path / "2026").mkdir()
    for name, each in (("r01-a", doc), ("r02-b", SEASON[2][0])):
        (tmp_path / "2026" / f"{name}.json").write_text(json.dumps(each))
    nrlcom.write_season([2026], tmp_path, tmp_path / "csv")
    assert import_folder(tmp_path / "csv", tmp_path / "nrl.db")["warnings"] == []
    with closing(sqlite3.connect(tmp_path / "nrl.db")) as db:
        assert db.execute("SELECT home_score, away_score FROM matches WHERE round = 1").fetchone() == (16, 20)
        assert db.execute("SELECT COUNT(*) FROM player_match_stats WHERE match_id LIKE '2026-r01%'").fetchone()[0] == 0
    client = create_site(tmp_path / "nrl.db", tmp_path / "tagged").test_client()
    assert client.get("/matches/2026-r01-bri-mel").status_code == 200


def write_and_read(folder, doc, scores=None, season=2026):
    (folder / str(season)).mkdir()
    (folder / str(season) / "r01-a.json").write_text(json.dumps(doc))
    if scores:
        (folder / str(season) / "scores.json").write_text(json.dumps(scores))
    nrlcom.write_season([season], folder, folder / "csv")
    import_folder(folder / "csv", folder / "nrl.db")
    return sqlite3.connect(folder / "nrl.db")


def test_the_draw_has_the_last_word_on_the_score(tmp_path):
    with closing(write_and_read(tmp_path, SEASON[1][0], {"r01-a": [14, 4]})) as db:
        assert db.execute("SELECT home_score, away_score FROM matches").fetchone() == (14, 4)


def test_the_draws_scores_are_kept(tmp_path):
    web = Web()

    def scored(address):
        found = web(address)
        if "/draw/data" not in address or "season=2026" not in address:
            return found
        draw = json.loads(found)
        for each in draw["fixtures"]:
            each.update(homeTeam={"score": 12}, awayTeam={"score": 6})
        return json.dumps(draw)
    nrlcom.fetch_season(2026, tmp_path, scored, 0, lambda _words: None)
    assert json.loads((tmp_path / "2026" / "scores.json").read_text())["r02-match-0"] == [12, 6]


@pytest.mark.parametrize("total, players", [(310, 6), (900, 0)])
def test_players_whose_figures_stop_early_are_left_out(tmp_path, total, players):
    doc = copy.deepcopy(SEASON[1][0])
    for name in ("homeTeam", "awayTeam"):
        doc["stats"]["players"][name][3]["allRunMetres"] = 0
        doc["stats"]["players"][name][2]["allRunMetres"] = 100
    doc["stats"]["groups"][0]["stats"].append({"title": "All Run Metres", "homeValue": {"value": total}, "awayValue": {"value": total}})
    with closing(write_and_read(tmp_path, doc)) as db:
        assert db.execute("SELECT COUNT(*) FROM player_match_stats").fetchone()[0] == players
        assert db.execute("SELECT COUNT(*) FROM team_match_stats").fetchone()[0] == 2


def test_an_old_season_has_its_field_goals_but_no_ruck_infringements(tmp_path):
    doc = copy.deepcopy(SEASON[1][0])
    doc["stats"]["players"]["homeTeam"][0]["fieldGoals"] = 1
    with closing(write_and_read(tmp_path, doc, season=2019)) as db:
        assert db.execute("SELECT SUM(field_goals), COUNT(ruck_infringements) FROM player_match_stats").fetchone() == (1, 0)


def test_the_day_shown_is_when_it_was_fetched_and_not_imported(loaded, tmp_path):
    folder, _, _ = loaded
    assert nrlcom.write_season([2026], folder / "kept", tmp_path / "csv") == 4
    for fetched, day in (("2027-03-02T07:37:00+00:00", "2027-03-02"), ("2027-03-02T22:00:00+00:00", "2027-03-03")):  # the second is morning in Sydney
        source = json.loads((tmp_path / "csv" / "source.json").read_text())
        (tmp_path / "csv" / "source.json").write_text(json.dumps({**source, "fetched_at": fetched}))
        import_folder(tmp_path / "csv", tmp_path / "nrl.db")
        with closing(sqlite3.connect(tmp_path / "nrl.db")) as db:
            assert news.fetched_on(db).isoformat() == day
    assert source["fetched_at"] and json.loads((folder / "kept" / "ahead.json").read_text())["fetched"] == "2027-03-02T00:00:00+00:00"


@pytest.mark.parametrize("figures", [{"allRunMetres": 45}, {"allRuns": 1, "allRunMetres": 10, "tacklesMade": 0}])
def test_figures_that_stop_part_way_are_left_out(tmp_path, figures):
    doc = copy.deepcopy(answer(1, 500011, 500021))
    doc["stats"]["groups"][0]["stats"].append({"title": "Average Set Distance", "homeValue": {"value": 4.2}, "awayValue": {"value": 4.0}})
    for lines in doc["stats"]["players"].values():
        for each in lines:
            each.update(figures)
    with closing(write_and_read(tmp_path, doc)) as db:
        assert db.execute("SELECT COUNT(*) FROM player_match_stats").fetchone()[0] == 0
        assert [tuple(row) for row in db.execute("SELECT set_distance, possession FROM team_match_stats ORDER BY possession")] == [(None, 45.0), (None, 55.0)]
        assert db.execute("SELECT COUNT(*) FROM match_events").fetchone()[0] > 0


def test_a_timeline_that_stops_part_way_is_left_out(tmp_path):
    doc = copy.deepcopy(answer(1, 500011, 500021))
    doc["timeline"] = [event for event in doc["timeline"] if event["gameSeconds"] < 2400] + [{"type": "GameTime", "title": "FULL TIME", "gameSeconds": 4800}]
    with closing(write_and_read(tmp_path, doc)) as db:
        assert db.execute("SELECT COUNT(*) FROM match_events").fetchone()[0] == 0
        assert db.execute("SELECT COUNT(*) FROM player_match_stats").fetchone()[0] == 6
