import csv
import html
import re
import shutil
import sqlite3
from contextlib import closing
from dataclasses import replace

import pytest

from nrlstats import antistrat_pages, create_app, looks, tells
from nrlstats.importer import ImportFailed, import_folder
from nrlstats.looks import (CUES, _after, _either, _measures, _places, _position_cues, _usual, call_of, pack, unpack,
                            usual_dummy_half)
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


def test_a_tell_is_named_by_the_tackles_it_covers(plays):
    """The Raiders' cue, made to matter on tackles 2 to 4 only."""
    def some_tackles(play):
        if play.team != "raiders" or "half more right" not in play.cues:
            return play
        return replace(play, call="right" if play.tackle in (2, 3, 4) else "close")
    live = [tell for tell in tells.Search([some_tackles(play) for play in plays]).tells("raiders") if tell.label in tells.LIVE]
    named = [tell for tell in live if tell.choice == "right"]
    assert [(tell.cue, tells.SITUATIONS[tell.situation][0]) for tell in named] == [("half more right", "on tackles 2 to 4")]


def test_a_tell_that_starts_late_is_dated(plays):
    """The Raiders' cue, made to give nothing away in the first rounds."""
    def not_yet(play):
        early = play.team == "raiders" and play.round <= 5 and "half more right" in play.cues
        return replace(play, call="close") if early and play.call == "right" else play
    late = [not_yet(play) for play in plays]
    long = late + [replace(play, play_id=f"{play.play_id}-b", match_id=f"{play.match_id}-b", round=play.round + 12)
                   for play in plays]
    tell = next(tell for tell in tells.Search(long).tells("raiders") if tell.cue == "half more right")
    assert tell.label in tells.LIVE and tell.started in (5, 6, 7)  # it says "about"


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


def test_the_usual_place_allows_for_the_ruck_and_ignores_a_common_habit():
    # A man who follows the ruck half way across, and stands 8 m wider a third of the time.
    pairs = [(y, 0.5 * y + (8 if y % 3 == 0 else 0)) for y in range(60)]
    start, slope = _usual(pairs)
    assert slope == pytest.approx(0.5, abs=0.02) and start == pytest.approx(0, abs=0.5)


def test_a_replacement_fills_the_place_he_stands_in():
    usual = {8: (7, -7), 9: (0, 0), 10: (7, 7)}
    assert _places({9: [(0, 0)], 14: [(1, 1), (0, 0)], 15: [(7, 6)]}, usual) == {9: 9, 14: 9, 15: 10}


def test_cues_from_the_last_play():
    assert _after("left", 14, -9, 1, True, 3, 7) == {
        "was left", "big gain", "went left", "broke", "offload", "many tacklers", "back tackled", "carried half", "big gain 8"}
    assert _after(None, None, None, None, False, None, None) == set()


def test_the_defence_is_a_cue_too():
    attack = {jersey: (40, 5 * jersey) for jersey in range(1, 14)}
    line = {jersey: (60, 5 * jersey) for jersey in range(3, 14)} | {1: (75, 34), 2: (62, 8)}
    usual = {key: (value, 0) for key, value in _measures(50, 34, attack, line).items()}
    assert not {cue for cue in _position_cues(_measures(50, 34, attack, line), 34, usual) if "than usual" in CUES[cue]}
    moved = line | {1: (75, 50), 11: (75, 55)}
    cues = _position_cues(_measures(50, 34, attack, moved), 34, usual)
    assert {"their full right", "short right", "gap right"} <= cues


def test_cues_that_ignore_the_side():
    assert _either({"half more left"}) == {"half more left", "half moved"}
    assert _either({"slow"}) == {"slow"}


def test_players_who_move_together_are_seen_as_a_group():
    attack = {jersey: (40, 5 * jersey) for jersey in range(1, 14)}
    usual = {key: (value, 0) for key, value in _measures(50, 34, attack, {}).items()}
    moved = attack | {jersey: (44, 5 * jersey) for jersey in (8, 10, 13)}
    cues = _position_cues(_measures(50, 34, moved, {}), 34, usual)
    assert "middles flat" in cues and "centres flat" not in cues


def test_a_tell_that_works_on_either_side_is_told_once(plays):
    def either(play):
        if play.team != "tigers" or play.play_id[-1] not in "0123":
            return play
        side = "half more left" if play.play_id[-1] in "01" else "half more right"
        call = "dummy" if play.play_id[-2] in "01234" else play.call
        return replace(play, cues=play.cues | {side, "half moved"}, call=call)
    live = [tell for tell in tells.Search([either(play) for play in plays]).tells("tigers") if tell.label in tells.LIVE]
    assert [(tell.cue, tell.choice) for tell in live] == [("half moved", "dummy")]


def test_tells_stored_at_import_are_the_ones_a_search_finds(data, plays):
    with closing(sqlite3.connect(data / "nrl.db")) as db:
        for team in ("raiders", "tigers"):
            search = tells.Search(plays)
            assert tells.stored(db, SEASON, 1, 12, team) == (search.tells(team), search.tried, search.last_early)
        assert tells.stored(db, SEASON, 2, 12, "raiders") is None


def test_every_cue_and_choice_can_be_put_into_words(plays):
    assert {cue for play in plays for cue in play.cues} <= set(CUES)
    for choice in tells.QUESTIONS["call"]:
        assert choice in antistrat_pages.DOES and choice in antistrat_pages.RESPONSES
    assert {*tells.KICK_KINDS, *tells.QUESTIONS["side"]} <= set(antistrat_pages.RESPONSES)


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
    page = site.get("/antistrat?us=dragons&them=raiders&from=1&to=8").text  # too few games for more than a possible tell
    folded = "".join(re.findall(r'<details class="early">.*?</details>', page, re.S))
    assert "Possible tell" in folded and "What to try" not in folded and "What to change" not in folded
    everything = site.get("/antistrat?us=dragons&them=raiders").text
    assert "What to try" in everything and "What to change" in everything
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
    assert "Who do you want to read?" in client.get("/antistrat").text
    assert "There are no plays in this data yet" in client.get("/antistrat/tell").text
    assert "Read your next opponent" not in client.get("/season").text


def test_the_section_is_on_the_home_and_match_up_pages(site):
    assert "Read your next opponent" in site.get("/season").text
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


def test_the_game_sheet_holds_only_tells_to_act_on(site):
    page = site.get("/antistrat/sheet?us=dragons&them=raiders").text
    assert "When the halfback stands" in page and "Who calls it" in page and "times a game" in page
    assert "Possible tell" not in page and "Vary them, or use them as decoys" in page
    assert "No clear tells in these rounds" in site.get("/antistrat/sheet?us=dragons&them=tigers").text


@pytest.mark.parametrize("cue, who", [
    ("half more right 2", "Your halves"), ("lcentre deep", "Your edge defenders"), ("other dummy", "Your markers"),
    ("right edge deep", "Your fullback"), ("full half left", "Your fullback"), ("their lrow five gap", "Your captain"),
    ("gap left", "Your captain"), ("slow 3.6", "Everyone"), ("sub 180", "Everyone"), ("carried hooker", "Everyone")])
def test_who_calls_a_cue(cue, who):
    assert antistrat_pages.caller(cue).startswith(who)


def test_how_often_in_words():
    assert [antistrat_pages.how_often(times) for times in (8.2, 1, 0.3)] == [
        "about 8 times a game", "about once a game", "about once every 3 games"]


def test_every_cue_has_someone_to_call_it():
    assert all(antistrat_pages.caller(cue) for cue in looks.CUES)
    assert looks.plain("half more right 2") == "half more right" and looks.plain("carried prop8") == "carried prop8"


def test_the_first_tell_is_on_the_field_and_marked_in_the_list(site):
    page = site.get("/antistrat?us=dragons&them=raiders").text
    assert 'aria-label="Where both teams stood' in page and 'class="watch"' in page
    assert page.count('class="pick" href=') >= page.count('aria-current="true"') == 1
    none = site.get("/antistrat?us=dragons&them=tigers&from=1&to=2").text
    assert "No clear tells for Tigers" in none and 'class="went"' not in none


def test_every_play_with_a_cue_can_be_stepped_through(site):
    page = site.get("/antistrat?us=dragons&them=raiders").text
    address = html.unescape(re.search(r'class="pick" href="([^"]+)"', page)[1])
    first = site.get(address).text
    here, total = map(int, re.search(r"Play (\d+) of (\d+)\.", first).groups())
    onward = html.unescape(re.search(r'<a href="([^"]+)" data-key="ArrowRight"', first)[1])
    second = site.get(onward).text
    assert f"Play {here + 1} of {total}." in second
    assert "The read was right" in first and 'data-key="ArrowLeft"' in second
