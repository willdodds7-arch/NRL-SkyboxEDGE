import json
import re
import shutil
import sqlite3
import subprocess
from contextlib import closing
from html import unescape
from pathlib import Path

import pytest

from nrlstats import create_app, create_site
from nrlstats.importer import ImportFailed, import_folder
from nrlstats.tag_pages import CHOICES
from nrlstats.tagged import MOST_BYTES, Store, build, check, fixtures, new_match

HERE = Path(__file__).parent


LINKS_OF_A_KIND = 4


def play(kind="run", team="home", **more):
    return {"half": 1, "team": team, "tackle": None, "start": None, "from": None, "clock": 0, "kind": kind, **more}


def match(*plays, **more):
    return {**new_match("m1", "WST", "PAR", 2026, 1, "2026-03-08", (22, 20)), "plays": list(plays), **more}


def rows(tmp_path, doc, sql):
    build([doc], tmp_path / "nrl.db")
    with closing(sqlite3.connect(tmp_path / "nrl.db")) as db:
        return db.execute(sql).fetchall()


def whole_match(match_id="m1", home="WST", away="PAR", number=1):
    """Eighty minutes of sets, with a little of everything that can be tagged."""
    plays, clock, video = [], 0, 10.0
    sides = {"home": "away", "away": "home"}

    def add(kind, team, gap=25, **more):
        nonlocal clock, video
        plays.append(play(kind, team, half=half, clock=clock, t=video, end=video + 5, **more))
        clock, video = min(clock + gap, half * 2400 - 1), video + 8

    for half in (1, 2):
        clock, team, sets = (half - 1) * 2400, "away" if half == 1 else "home", 0
        add("restart", sides[team], **{"from": [50, 34]}, to=[90, 30], result="Kick",
            kick={"type": "Kick-off", "by": 7, "other": 1, "outcome": "Caught", "t": video, "landed": video + 4})
        while clock < half * 2400 - 200:
            sets += 1
            right = (team == "home") == (half == 1)
            at = lambda x, y=34: [x, y] if right else [100 - x, 68 - y]  # noqa: E731
            for tackle in range(1, 6):
                start = "Kick return" if tackle == 1 else None
                passes = [{"by": 9, "to": 7, "type": "Dummy half", "t": video}, {"by": 7, "to": 11, "at": at(8 + tackle * 10, 12)}][:tackle % 3]
                add("run", team, tackle=tackle, start=start, **{"from": at(10 + tackle * 10)}, to=at(20 + tackle * 10, 20 + sets % 30),
                    passes=passes, runner=8 + tackle, tacklers=[9, 10], missed=[7] if tackle == 3 else [], result="Tackle",
                    broke=tackle == 4 and sets % 3 == 0, restart=tackle == 2 and sets % 5 == 0)
            if sets % 4 == 0:
                add("run", team, tackle=6, **{"from": at(80)}, to=at(103, 10), runner=4, result="Try", passes=[{"by": 9, "to": 4}])
                add("goal", team, goal={"type": "Conversion", "by": 7, "outcome": "Goal"}, **{"from": at(103, 10)})
                add("restart", sides[team], result="Kick", **{"from": [50, 34]}, to=at(12), kick={"type": "Kick-off", "by": 7, "outcome": "Caught"})
                continue
            if sets % 4 == 1:
                add("run", team, tackle=6, **{"from": at(70)}, to=at(75), result="Error", error={"type": "Knock-on from a pass", "by": 3, "reason": "Bad pass"},
                    passes=[{"by": 9, "to": 3}])
            elif sets % 4 == 2:
                add("run", team, tackle=6, **{"from": at(70)}, to=at(75), runner=2, result="Penalty", penalty={"team": team, "type": CHOICES["penalty"][0], "by": 2})
            else:
                add("kick", team, tackle=6, **{"from": at(70)}, to=at(94, 12), result="Kick",
                    kick={"type": "Bomb", "by": 7, "other": 1, "outcome": "Caught", "t": video, "landed": video + 4.2, "contested": True})
            team = sides[team]
    doc = {**new_match(match_id, home, away, 2026, number, f"2026-03-{number + 7:02d}", (22, 20)), "plays": plays, "done": True}
    doc["changes"] = [{"team": "home", "off": 8, "on": 14, "clock": 1500}]
    doc["names"]["home"] = {"7": "Someone Tagged"}
    return doc


def test_the_rules_of_the_tagging_page():
    """What tagging.js does is tested in JavaScript."""
    node = shutil.which("node")
    if not node:
        pytest.skip("needs Node.js")
    ran = subprocess.run([node, "--test", str(HERE / "tagging.test.js")], capture_output=True, text=True)
    assert ran.returncode == 0, ran.stdout + ran.stderr


def test_places_turn_round_so_the_attack_always_goes_to_the_right(tmp_path):
    spots = {"from": [30, 10], "to": [40, 20]}
    doc = match(play(team="home", result="Tackle", **spots), play(team="away", result="Tackle", clock=1, **spots),
                play(team="home", half=2, result="Tackle", clock=2500, **spots))
    assert rows(tmp_path, doc, "SELECT x, y, end_x, end_y FROM plays ORDER BY number") == [
        (30, 10, 40, 20), (70, 58, 60, 48), (70, 58, 60, 48)]
    doc["right"] = {"1": "home", "2": "home"}  # swapped by hand
    assert rows(tmp_path, doc, "SELECT x FROM plays ORDER BY number") == [(30,), (70,), (30,)]


def test_the_ruck_is_timed_from_the_tackle_to_the_ball_being_played(tmp_path):
    def after(gap, **more):
        return match(play(tackle=1, start="Kick return", result="Tackle", t=10, end=14), play(tackle=2, result="Tackle", t=14 + gap, end=30, clock=9, **more))
    ruck = "SELECT seconds FROM play_actions WHERE type = 'ruck'"
    assert rows(tmp_path, after(3.4), ruck) == [(3.4,)]
    assert rows(tmp_path, after(40), ruck) == [(None,)]  # a stoppage
    assert rows(tmp_path, after(3, team="away"), ruck) == []


def test_sets_and_the_score_before_each_play(tmp_path):
    doc = match(play("restart", result="Kick", kick={"type": "Kick-off", "outcome": "Caught"}),
                play(team="away", tackle=1, start="Kick-off", result="Tackle"), play(team="away", tackle=1, start="Set restart", result="Tackle"),
                play(team="away", tackle=2, result="Try"), play("goal", "away", goal={"type": "Conversion", "outcome": "Goal"}),
                play("restart", result="Kick", kick={"type": "Kick-off", "outcome": "Regathered"}), play(tackle=1, start="Kick-off", result="Tackle"))
    assert rows(tmp_path, doc, "SELECT set_number, set_start, score_for, score_against FROM plays ORDER BY number") == [
        (1, None, 0, 0), (2, "Kick-off", 0, 0), (2, "Set restart", 0, 0), (2, "Set restart", 0, 0), (2, None, 4, 0), (3, None, 0, 6), (4, "Kick-off", 0, 6)]


def test_a_detail_nobody_tagged_is_blank_and_not_zero(tmp_path):
    stats = "SELECT runs, run_metres, tackles, offloads, minutes FROM player_match_stats"
    plain = match(play(runner=8, result="Tackle", **{"from": [10, 30]}, to=[22, 30]))
    assert rows(tmp_path, plain, stats) == [(1, 12, None, None, None)]
    plain["plays"][0]["tacklers"] = [9]
    assert sorted(rows(tmp_path, plain, stats)) == [(0, 0, 1, None, None), (1, 12, 0, None, None)]


def test_a_dropped_pass_is_not_a_run(tmp_path):
    doc = match(play(result="Error", to=[40, 30], passes=[{"by": 9, "to": 3, "outcome": "Dropped"}], error={"type": "Knock-on from a pass", "by": 3}))
    assert rows(tmp_path, doc, "SELECT type, kind, outcome FROM play_actions ORDER BY number") == [
        ("pass", "Dummy half", "Dropped"), ("error", "Knock-on from a pass", None)]


@pytest.mark.parametrize("change, words", [
    ({"home": "PAR"}, "two different clubs"), ({"id": "../x"}, "no id"), ({"round": 0}, "round"), ({"plays": [{"kind": "run"}]}, "not in a form"),
    ({"date": ""}, "isoformat"), ({"video": "x" * MOST_BYTES}, "too big")])
def test_what_cannot_be_kept_is_refused(change, words):
    with pytest.raises(ValueError, match=words):
        check({**match(), **change})


def test_everything_the_page_offers_can_be_imported(tmp_path):
    plays = [play(result="Tackle", run=kind, passes=[{"by": 9, "to": 8, "type": way}]) for kind, way in zip(CHOICES["run"], CHOICES["pass"] * 9)]
    plays += [play(result="Tackle", passes=[{"by": 9, "type": way}]) for way in CHOICES["pass"]]
    plays += [play(result="Error", error={"type": kind, "by": 2}) for kind in CHOICES["error"]]
    plays += [play(result="Error", error={"type": CHOICES["error"][0], "reason": reason}) for reason in CHOICES["reason"]]
    plays += [play(result="Error", error={"type": CHOICES["error"][0], "contact": contact}) for contact in CHOICES["contact"]]
    plays += [play(result="Penalty", penalty={"team": "away", "type": kind}) for kind in CHOICES["penalty"]]
    plays += [play("kick", result="Kick", kick={"type": kind, "outcome": "Goal" if kind == "Field goal" else "Caught"}) for kind in CHOICES["kick"]]
    plays += [play("kick", result="Kick", kick={"type": "Bomb", "outcome": outcome}) for outcome in CHOICES["kick_outcome"]]
    plays += [play("restart", result="Kick", kick={"type": kind, "outcome": outcome}) for kind in ("Kick-off", "Drop-out", "Touch finder")
              for outcome in ("Caught", "Regathered", "Knocked on by them", "Touch", "Dead")]
    plays += [play("goal", goal={"type": kind, "outcome": outcome}) for kind in ("Conversion", "Penalty goal") for outcome in ("Goal", "Missed")]
    plays += [play(result="Tackle", start=start, tackle=1) for start in CHOICES["start"]] + [play(result="Touch")]
    assert rows(tmp_path, match(*plays), "SELECT COUNT(*) FROM plays") == [(len(plays),)]


def test_only_own_work_needs_no_terms(sample, tmp_path):
    shutil.copytree(sample["csv"], tmp_path / "csv")
    about = {"name": "Mine", "is_sample": False}
    (tmp_path / "csv" / "source.json").write_text(json.dumps(about))
    with pytest.raises(ImportFailed, match="terms_url"):
        import_folder(tmp_path / "csv", tmp_path / "nrl.db")
    (tmp_path / "csv" / "source.json").write_text(json.dumps({**about, "own_work": True}))
    import_folder(tmp_path / "csv", tmp_path / "nrl.db")


def test_results_that_cannot_be_read_are_left_out(tmp_path):
    head = "strSeason,intRound,dateEventLocal,strHomeTeam,strAwayTeam,intHomeScore,intAwayScore\n"
    (tmp_path / "f.csv").write_text(head + "2026,3,2026-03-20,Wests Tigers,Parramatta Eels,22,20\n2026,4,2026-03-27,Nobody,Parramatta Eels,1,2\n2026,5,2026-04-03,Wests Tigers,Parramatta Eels,,\n")
    assert [(each["home"], each["home_score"]) for each in fixtures(tmp_path / "f.csv")] == [("WST", 22)]
    assert fixtures(tmp_path / "none.csv") == []


# --- the pages

@pytest.fixture
def site(sample, tmp_path):
    return create_site(sample["db"], tmp_path / "real")


NEW = {"home": "WST", "away": "PAR", "season": "2026", "round": "3", "date": "2026-03-20", "home_score": "", "away_score": ""}


def test_from_adding_a_match_to_deleting_it(site):
    client = site.test_client()
    assert "No matches yet" in client.get("/real/tag").text
    assert client.get("/real/", follow_redirects=True).status_code == 503
    assert "two different clubs" in client.post("/real/tag", data={**NEW, "away": "WST"}).text
    page = client.post("/real/tag", data=NEW, follow_redirects=True)
    address = page.request.root_path + page.request.path
    assert address.startswith("/real/tag/2026-r03-wst-par-") and "Tigers v Eels, round 3" in page.text
    assert "already have this match" in client.post("/real/tag", data=NEW).text

    name = address.rsplit("/", 1)[1]
    doc = match(play(tackle=1, start="Kick return", runner=8, result="Tackle", t=5, end=9, **{"from": [10, 30]}, to=[22, 30]), id=name, video={"kind": "file"})
    assert client.post(f"{address}/save", json={**doc, "id": "other"}).status_code == 400
    assert client.post(f"{address}/save", json={**doc, "plays": 3}).json["problem"]
    assert client.post(f"{address}/save", json=doc).json == {"saved": True}
    page = client.get(f"/real/matches/{name}")
    assert page.status_code == 200 and "Tigers no. 8" in page.text and "Real matches, tagged by you" in page.text
    assert f"/real/tag/{name}?at=5" in client.get(f"/real/plays/{name}-001").text
    # The made-up season does not change, and the two sides link to each other.
    assert client.get(f"/matches/{name}").status_code == 404 and client.get("/tag").status_code == 404
    assert 'href="/real/tag"' in client.get("/").text

    assert "No matches yet" in client.post(f"{address}/remove", follow_redirects=True).text
    assert client.get("/real/", follow_redirects=True).status_code == 503


def test_a_play_the_app_cannot_read_is_explained(site):
    store = site.extensions["tagged"].extensions["store"]
    store.put(match(play(result="Flying")))
    page = site.test_client().get("/real/insights")
    assert page.status_code == 500 and "Flying" in page.text


def test_the_app_without_real_matches_does_not_offer_them(sample):
    assert "/real/" not in create_app(sample["db"]).test_client().get("/").text


@pytest.mark.parametrize("docs", [
    [match(play(result="Tackle"))],  # as little as can be tagged
    [whole_match(), whole_match("m2", "CBR", "WST", 2)],
], ids=["one play", "two matches"])
def test_every_kind_of_page_opens_on_tagged_matches(tmp_path, docs):
    """Follows the links from page to page, a few of each kind. None may fail for want of data."""
    store = Store(tmp_path)
    for doc in docs:
        store.put(doc)
    app = create_app(store.db_path, store)
    client, seen, waiting, tried = app.test_client(), set(), ["/", "/tag", "/plays/m1-001"], {}
    while waiting:
        address = waiting.pop(0)
        path = address.split("?")[0]
        kind = app.url_map.bind("").match(path)[0] if path.startswith("/") else None
        if address in seen or tried.get(kind, 0) >= LINKS_OF_A_KIND or path.startswith("/static"):
            continue
        seen.add(address)
        tried[kind] = tried.get(kind, 0) + 1
        answer = client.get(address)
        assert answer.status_code == 200, f"{address}: {answer.status_code}"
        waiting += [found if found.startswith("/") else path + found for found in map(unescape, re.findall(r'href="([/?][^"#]*)', answer.text))]
    assert {"match", "team", "tag_match", "play", "plays", "insights", "antistrat"} <= set(tried)
