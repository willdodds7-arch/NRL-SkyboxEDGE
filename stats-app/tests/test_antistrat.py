import csv
import re
import shutil
import sqlite3
from dataclasses import replace

import pytest

from nrlstats import create_app, tells
from nrlstats.importer import ImportFailed, import_folder
from nrlstats.looks import call_of, pack, unpack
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
    return [(tell.cue, tell.choice) for tell in tells.Search(plays).tells(team) if tell.label != "Possible tell"]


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
    assert not tells.gone_quiet(plays, tell)
    # The same team without the cue in its last few games.
    last = {game[0] for game in games[-tells.LATELY:]}
    stopped = [replace(play, cues=play.cues - {tell.cue}) if play.match_id in last else play for play in plays]
    assert tells.gone_quiet(stopped, tell)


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


def test_unknown_tells_and_teams(site):
    assert site.get("/antistrat/tell?us=dragons&them=raiders&team=raiders&situation=any&cue=x&choice=right").status_code == 404
    assert site.get("/antistrat/tell?us=dragons&them=raiders&team=eels").status_code == 404
    assert site.get("/antistrat?us=raiders&them=raiders").status_code == 200
    assert site.get("/antistrat/quiz?answers=x.left.zz&look=1&game=-4").status_code == 200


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
