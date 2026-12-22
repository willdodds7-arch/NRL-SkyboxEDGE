import html
import json
import re
import shutil
import sqlite3
import subprocess
from contextlib import closing
from pathlib import Path

import pytest

from nrlstats import create_app, motion, practice
from nrlstats.importer import import_folder
from nrlstats.sample_plays import write_play_sample

HERE = Path(__file__).parent


def test_the_run_and_the_marks():
    """What practice.js does is tested in JavaScript."""
    node = shutil.which("node")
    if not node:
        pytest.skip("needs Node.js")
    ran = subprocess.run([node, "--test", str(HERE / "practice.test.js")], capture_output=True, text=True)
    assert ran.returncode == 0, ran.stdout + ran.stderr


@pytest.fixture(scope="module")
def plays(tmp_path_factory):
    folder = tmp_path_factory.mktemp("practice")
    write_play_sample(folder / "csv")
    import_folder(folder / "csv", folder / "nrl.db")
    with closing(sqlite3.connect(folder / "nrl.db")) as db:
        db.row_factory = sqlite3.Row
        yield db


def one(db, where):
    return db.execute(
        "SELECT p.play_id, a.* FROM formations f JOIN plays p USING (play_id) JOIN play_actions a USING (play_id)"
        f" WHERE {where} ORDER BY p.play_id LIMIT 1").fetchone()


def test_a_play_is_rebuilt_when_nobody_tracked_it(plays):
    tackle = one(plays, "p.result = 'Tackle' AND a.type = 'tackle' AND a.outcome = 'Made'")
    play = practice.scenario(plays, tackle["play_id"])
    assert not play["recorded"]
    assert len(play["attack"]) == len(play["defence"]) == 13
    frames = len(play["ball"])
    assert len(play["holder"]) == frames
    assert all(len(man["path"]) == frames for side in ("attack", "defence") for man in play[side].values())
    # Everyone waits until the ball leaves.
    still = round(play["lead"] * play["hz"])
    assert all(man["path"][0] == man["path"][still] for man in play["defence"].values())
    assert json.loads(json.dumps(play))["you"] in play["defence"]


def test_whoever_has_the_ball_is_where_the_ball_is(plays):
    ids = [row[0] for row in plays.execute("SELECT play_id FROM formations ORDER BY play_id LIMIT 200")]
    seen = 0
    for play in filter(None, (practice.scenario(plays, play_id) for play_id in ids)):
        for n, jersey in enumerate(play["holder"]):
            if jersey > 0:
                at, ball = play["attack"][jersey]["path"][n], play["ball"][n]
                assert abs(at[0] - ball[0]) < 1.5 and abs(at[1] - ball[1]) < 1.5, (play["play_id"], n)
                seen += 1
    assert seen > 500


def test_you_are_given_the_job_that_mattered(plays):
    caught = one(plays, "a.type = 'kick' AND a.outcome = 'Caught' AND a.other_player_id IS NOT NULL")
    play = practice.scenario(plays, caught["play_id"])
    catcher = plays.execute("SELECT jersey FROM player_match_stats s JOIN plays p USING (match_id)"
                            " WHERE p.play_id = ? AND s.player_id = ?", [caught["play_id"], caught["other_player_id"]]).fetchone()[0]
    assert play["you"] == catcher
    kicked, lands, *spot = play["kick"]
    assert 0 <= kicked < lands
    there = play["defence"][catcher]["path"][round((lands + play["lead"]) * play["hz"])]
    assert abs(there[0] - spot[0]) < 1.5 and abs(there[1] - spot[1]) < 1.5


def test_plays_that_did_not_start_from_dummy_half_are_left_out(plays):
    assert practice.scenario(plays, "nothing") is None
    other = plays.execute("SELECT play_id FROM plays WHERE play_id NOT IN (SELECT play_id FROM formations) LIMIT 1").fetchone()[0]
    assert practice.scenario(plays, other) is None


def test_packing_gives_the_same_places_back():
    paths = {7: [[381, 385, 402], [260, 255, 251]], -13: [[500, 480, 460], [340, 340, 341]]}
    moves = motion._unpack(motion._pack(paths, [[400, 380, 385], [340, 300, 255], [0, 12, 10]], [9, 0, 7]))
    assert moves.attack == {7: [(38.1, 26.0), (38.5, 25.5), (40.2, 25.1)]}
    assert moves.defence == {13: [(50.0, 34.0), (48.0, 34.0), (46.0, 34.1)]}
    assert moves.ball == [(40.0, 34.0, 0.0), (38.0, 30.0, 1.2), (38.5, 25.5, 1.0)]
    assert moves.holder == [9, 0, 7]


def tracked(folder, matches=("m1",)):
    """A match where the away team (jersey 9 passes to 7) meets one defender, at 10 frames a second."""
    np = pytest.importorskip("numpy")
    (folder / "tracks").mkdir(parents=True)
    data = {name: [] for name in ("matches", "player_match_stats", "plays", "play_actions")}
    for match_id in matches:
        data["matches"].append({"match_id": match_id, "home_team_id": "H", "away_team_id": "A"})
        data["player_match_stats"] += [{"match_id": match_id, "player_id": player, "team_id": team, "jersey": jersey}
                                       for player, team, jersey in (("h1", "H", 1), ("a9", "A", 9), ("a7", "A", 7))]
        data["plays"].append({"play_id": f"{match_id}-1", "match_id": match_id, "team_id": "A"})
        same = {"play_id": f"{match_id}-1", "team_id": "A"}
        data["play_actions"] += [{**same, "number": 1, "type": "pass", "kind": "Dummy half", "clock": 5.0, "seconds": 0.5},
                                 {**same, "number": 2, "type": "run", "kind": "Hit-up", "clock": 5.5, "seconds": 1.5}]
        spots = np.full((100, 4, 2), motion.ABSENT, dtype=np.int16)
        spots[:, 0] = [3000, 1000]  # the home fullback
        spots[:, 1], spots[:, 2] = [6000, 3400], [6200, 2400]
        spots[:60, 3] = [6200, 4400]  # goes off during the play
        holder = np.full(100, -1, dtype=np.int8)
        holder[40:50], holder[55:70] = 1, 2
        np.savez(folder / "tracks" / f"{match_id}.npz", positions=spots, players=np.tile(np.array([0, 1, 2, 1], dtype=np.int8), (100, 1)),
                 player_ids=np.array(["h1", "a9", "a7"]), hz=np.array(10), holder=holder,
                 ball=np.tile(np.array([6000, 3400, 100], dtype=np.int16), (100, 1)))
    return data


def test_movement_is_read_from_tracking_data(tmp_path):
    data = tracked(tmp_path)
    assert motion.save(tmp_path, data, tmp_path / "nrl.db") == 1
    moves = motion.recorded(tmp_path / "nrl.db", "m1-1")
    # Turned around, because the away team had the ball.
    assert moves.attack == {9: [(40.0, 34.0)] * len(moves.ball), 7: [(38.0, 44.0)] * len(moves.ball)}
    assert moves.defence == {1: [(70.0, 58.0)] * len(moves.ball)}
    assert moves.ball[0] == (40.0, 34.0, 1.0)
    assert moves.seconds == pytest.approx(motion.LEAD + 2 + motion.AFTER)
    left = round(moves.left * motion.HZ)
    assert moves.holder[left - 5:left + 1] == [9, 9, 9, 9, 9, 0]
    assert 7 in moves.holder


def test_adding_a_match_keeps_the_movement_of_others(tmp_path):
    db = tmp_path / "nrl.db"
    motion.save(tmp_path / "one", tracked(tmp_path / "one"), db)
    both = tracked(tmp_path / "two", ["m2"])
    assert motion.save(tmp_path / "two", both, db, add=True) == 2
    # Added again without tracking data, a match loses movement that may no longer be right.
    assert motion.save(tmp_path / "none", both, db, add=True) == 1
    assert motion.recorded(db, "m1-1") and not motion.recorded(db, "m2-1")
    # A new import starts again.
    assert motion.save(tmp_path / "none", both, db) == 0
    assert not motion.beside(db).exists()


@pytest.fixture(scope="module")
def site(plays):
    return create_app(plays.execute("PRAGMA database_list").fetchone()[2]).test_client()


def read(page):
    return json.loads(html.unescape(re.search(r'data-practice="([^"]*)"', page)[1]))


def test_ten_plays_are_dealt_one_at_a_time(site, plays):
    address = "/antistrat/practice?us=dragons&them=raiders"
    first = site.get(address).text
    assert "Play 1 of 10." in first and read(first) == read(site.get(address).text)
    onward = html.unescape(re.search(r'data-onward="([^"]+)"', first)[1])
    second = site.get(f"{onward}yn").text
    assert "Play 2 of 10. You got there on 1 of 1 so far" in second
    team = "SELECT team_id FROM plays WHERE play_id = ?"
    dealt = [read(page)["play_id"] for page in (first, second)]
    assert len(set(dealt)) == 2 and all(plays.execute(team, [play_id]).fetchone()[0] == "raiders" for play_id in dealt)


def test_the_end_counts_only_plays_that_were_tried(site):
    address = "/antistrat/practice?us=dragons&them=raiders&done="
    page = site.get(address + ".".join(["yn", "ny", "y-", *["--"] * 7])).text
    assert "You got there on 2 of 3" in page and "1 of the 2 plays" in page and "data-practice" not in page
    assert "Play 1 of 10" in site.get(address + "rubbish.<b>.yyy").text


def test_any_play_from_dummy_half_can_be_defended(site, plays):
    ran = one(plays, "p.result = 'Tackle'")["play_id"]
    assert f'/plays/{ran}/practice"' in site.get(f"/plays/{ran}").text
    page = site.get(f"/plays/{ran}/practice").text
    assert read(page)["play_id"] == ran and "Nobody tracked this play" in page
    assert site.get("/plays/nothing/practice").status_code == 404


def test_the_page_offers_every_defender_and_hides_the_answer(site, plays):
    page = site.get(f"/plays/{one(plays, 'p.tackle = 3')['play_id']}/practice").text
    assert page.count("<option value=") == 13 + 2
    assert "<div data-after hidden>" in page
