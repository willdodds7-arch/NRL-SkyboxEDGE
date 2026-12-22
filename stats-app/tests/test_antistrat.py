import csv
import re
import shutil
import sqlite3
from dataclasses import replace

import pytest

from nrlstats import antistrat_pages, create_app, tells
from nrlstats.importer import ImportFailed, import_folder
from nrlstats.looks import call_of, pack, unpack, usual_dummy_half
from nrlstats.sample_plays import SEASON, write_play_sample
from test_pages import Links


@pytest.fixture(scope="module")
def data(tmp_path_factory):
    folder = tmp_path_factory.mktemp("antistrat")
    write_play_sample(folder / "csv")
    import_folder(folder / "csv", folder / "nrl.db")
    return folder


@pytest.fixture(scope="module")
def plays(data):
    connection = sqlite3.connect(data / "nrl.db")
    connection.row_factory = sqlite3.Row
    return tells.load(connection, SEASON, 1, 12)


@pytest.fixture
def site(data):
    return create_app(data / "nrl.db").test_client()


def found(plays, team):
    return [(tell.cue, tell.choice) for tell in tells.Search(plays).tells(team) if tell.label in tells.LIVE]


def test_finds_the_planted_tells_and_no_others(plays):
    assert found(plays, "raiders") == [("half more right", "right")]
    assert found(plays, "dragons") == [("five deep", "attack")]
    assert found(plays, "tigers") == []


def test_a_cue_every_team_shows_is_not_a_tell(plays):
    """The front rower stands wider before a right shift in every team."""
    for team in ("raiders", "dragons", "eels", "tigers"):
        assert not [cue for cue, choice in found(plays, team) if cue.startswith("extra")]


def test_a_proven_tell_was_there_early_and_kept_working(plays):
    tell = next(tell for tell in tells.Search(plays).tells("raiders") if tell.label == "Proven tell")
    right, times, expected, _ = tell.later
    assert right > 2 * expected and times >= tells.MIN_CALLS
    games = tells.by_game(plays, tell)
    assert (sum(game[2] for game in games), sum(game[3] for game in games)) == tell.seen[:2]


def test_a_tell_that_stops_is_dated_and_ranked_below_live_ones(plays):
    """The Eels' fullback gives away a left shift until round 7 only."""
    tell = next(tell for tell in tells.Search(plays).tells("eels") if tell.label == "Stopped tell")
    assert (tell.cue, tell.choice) == ("full more left", "left")
    assert 7 <= tell.stopped <= 9
    for team in ("eels", "raiders"):
        order = [tells.LABELS.index(tell.label) for tell in tells.Search(plays).tells(team)]
        assert order == sorted(order)


def test_a_tell_is_named_by_the_narrowest_situation(plays):
    """With the Raiders' shifts right after the cue left only on tackles 3 and 4."""
    def only_middle(play):
        elsewhere = play.team == "raiders" and play.tackle not in (3, 4) and "half more right" in play.cues
        return replace(play, call="close") if elsewhere and play.call == "right" else play
    live = [tell for tell in tells.Search([only_middle(play) for play in plays]).tells("raiders") if tell.label in tells.LIVE]
    assert [tell.key for tell in live if tell.choice == "right"] == [("middle", "half more right", "right")]


def test_a_cue_for_both_kinds_of_kick_is_one_tell(plays):
    def kicks(play):
        if play.team != "tigers" or "fast" not in play.cues or int(play.play_id[-1]) % 2:
            return play
        return replace(play, call="territory" if play.x < 50 else "attack")
    live = [tell for tell in tells.Search([kicks(play) for play in plays]).tells("tigers") if tell.label in tells.LIVE]
    assert [(tell.cue, tell.choice) for tell in live] == [("fast", "kick")]


def test_numbers_on_a_tell_match_the_plays(plays):
    for tell in tells.Search(plays).tells("raiders"):
        seen = tells.seen(plays, tell)
        right = sum(tells.came_off(play, tell) for play in seen)
        # The rates leave out the few plays with nothing to compare them with.
        assert right - 5 <= tell.seen[0] <= right and len(seen) - 5 <= tell.seen[1] <= len(seen)
        assert right + sum(line[1] for line in tells.instead(plays, tell)) == len(seen)
        assert tell.rate == pytest.approx(tell.seen[0] / tell.seen[1])


def test_formations_survive_packing():
    spots = {7: (12.5, 40.0), 1: (3.0, 33.5)}
    assert unpack(pack(spots)) == spots
    assert unpack(None) == {}


def test_a_play_with_nothing_from_dummy_half_has_no_call():
    assert call_of(34, []) is None


def test_a_short_shift_is_still_a_shift():
    def passes(*ends):
        return [{"type": "pass", "kind": "Pass" if number else "Dummy half", "end_y": end} for number, end in enumerate(ends)]
    assert call_of(34, passes(38)) == "close"
    assert call_of(34, passes(47)) == "right"
    assert call_of(34, passes(38, 43)) == "right"
    assert call_of(34, passes(30, 26, 24)) == "left"


def test_a_replacement_hooker_is_the_usual_dummy_half_while_on():
    usual = usual_dummy_half([*["hooker"] * 20, "prop", *["bench"] * 20])
    assert (usual[5], usual[35]) == ("hooker", "bench")
    assert usual[20] != "prop"


def test_every_antistrat_page_and_link_works(site):
    waiting, seen = ["/antistrat?us=dragons&them=raiders", "/antistrat/quiz?us=dragons&them=raiders"], set()
    while waiting and len(seen) < 60:
        address = waiting.pop(0)
        if address in seen:
            continue
        seen.add(address)
        page = site.get(address)
        assert page.status_code == 200, address
        assert "Sample data." in page.text
        waiting += sorted(link for link in Links(page.text).found if link.startswith("/antistrat"))
    assert any("/antistrat/tell" in address for address in seen)


def test_possible_tells_give_no_advice(site):
    page = site.get("/antistrat?us=dragons&them=raiders").text
    folded = "".join(re.findall(r'<details class="early">.*?</details>', page, re.S))
    assert "Possible tell" in folded and "What to try" not in folded and "What to change" not in folded
    assert "What to try" in page and "What to change" in page
    assert "Possible tell" not in re.sub(r'<details class="early">.*?</details>', "", page, flags=re.S).split("What we give away")[0]


def test_the_page_says_what_is_still_most_likely(site):
    assert "Tells that have stopped" in site.get("/antistrat?us=dragons&them=eels").text
    page = site.get("/antistrat?us=dragons&them=raiders").text
    assert "look to" not in page and "more often than usual" in page


def test_unknown_tells_and_teams(site):
    assert site.get("/antistrat/tell?us=dragons&them=raiders&team=raiders&situation=any&cue=x&choice=right").status_code == 404
    assert site.get("/antistrat/tell?us=dragons&them=raiders&team=eels").status_code == 404
    assert site.get("/antistrat?us=raiders&them=raiders").status_code == 200
    assert site.get("/antistrat/quiz?answers=x.left.zz&look=1&game=-4").status_code == 200


def test_every_player_is_inside_the_picture(data, plays):
    app = create_app(data / "nrl.db")
    near = [play for play in plays if play.x > 90][:20] + [play for play in plays if play.x < 8][:20]
    with app.test_request_context("/antistrat"):
        app.preprocess_request()
        for play in near:
            drawn = antistrat_pages.scene(play)
            assert len(drawn["defence"]) == 13
            for man in drawn["attack"] + drawn["defence"]:
                assert drawn["left"] <= man["x"] <= drawn["left"] + 60


def test_sample_defenders_line_up_opposite_the_ruck(data, plays):
    ruck = {play.play_id: play.y for play in plays}
    with (data / "csv" / "formations.csv").open(newline="") as handle:
        for line in csv.DictReader(handle):
            y = ruck[line["play_id"]]
            near = [jersey for jersey, spot in unpack(line["defence"]).items() if abs(spot[1] - y) <= 14]
            assert len(near) >= 5, line["play_id"]


def test_the_quiz_hides_the_answer_until_you_pick(site):
    address = "/antistrat/quiz?us=dragons&them=raiders"
    asked = site.get(address).text
    assert 'class="went"' not in asked and "Open the whole play" not in asked
    pick = next(link for link in sorted(Links(asked).found) if "answers=left" in link)
    answer = site.get(pick).text
    assert 'class="went"' in answer and "this is what they did" in answer
    done = site.get(address + "&answers=" + ".".join(["close"] * 10)).text
    right = int(re.search(r"You read (\d+) of 10", done)[1])
    assert 0 <= right <= 10


def test_match_statistics_alone_lead_to_an_explanation(client):
    assert "There are no plays in this data yet" in client.get("/antistrat").text
    assert "Read your next opponent" not in client.get("/").text


def test_the_section_is_on_the_home_and_match_up_pages(site):
    assert "Read your next opponent" in site.get("/").text
    assert "/antistrat?" in site.get("/matchup?us=dragons&them=raiders").text


def test_positions_are_optional(data, tmp_path):
    folder = shutil.copytree(data / "csv", tmp_path / "csv")
    (folder / "formations.csv").unlink()
    import_folder(folder, tmp_path / "nrl.db")
    site = create_app(tmp_path / "nrl.db").test_client()
    assert "This data has no player positions" in site.get("/antistrat").text
    assert "The quiz needs player positions" in site.get("/antistrat/quiz").text


@pytest.mark.parametrize("column, value", [("attack", "7,here,3"), ("play_id", "nothing")])
def test_bad_formations_are_refused(data, tmp_path, column, value):
    folder = shutil.copytree(data / "csv", tmp_path / "csv")
    with (folder / "formations.csv").open(newline="") as handle:
        lines = list(csv.DictReader(handle))
    lines[3][column] = value
    with (folder / "formations.csv").open("w", newline="") as handle:
        writer = csv.DictWriter(handle, lines[0])
        writer.writeheader()
        writer.writerows(lines)
    with pytest.raises(ImportFailed, match="formations.csv"):
        import_folder(folder, tmp_path / "nrl.db")
