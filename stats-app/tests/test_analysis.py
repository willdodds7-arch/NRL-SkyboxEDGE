import re
import sqlite3
from collections import Counter

import pytest

from nrlstats import create_app, decisions, flow, kicking, pressure, value
from nrlstats.importer import import_folder
from nrlstats.queries import Filters

from test_importer import edit
from test_pages import Links
from test_plays import db, folder, plays, rows, site  # noqa: F401  (fixtures)

ALL = Filters(2026, 1, 12)
PAGES = ["/analysis", "/analysis/last-tackle", "/analysis/kicking", "/analysis/pressure", "/analysis/flow"]
MATCH = "2026-r01-raiders-dragons"


# --- points value ------------------------------------------------------------

def test_the_ball_is_worth_more_closer_to_the_line_and_earlier_in_the_set(db):
    table = value.table(db)
    first = [table[1, strip]["value"] for strip in range(value.STRIPS)]
    assert first == sorted(first) and first[0] < 0.5 < 2 < first[-1] < value.TRY_POINTS
    assert all(table[1, strip]["value"] > table[6, strip]["value"] for strip in range(value.STRIPS))
    assert table[6, 0]["value"] < 0  # the other side is about to have it here


def test_a_value_is_the_average_of_what_followed(db):
    """The values settle: on average, plays neither gain nor lose."""
    gained, n = db.execute("SELECT SUM(worth_after - worth), COUNT(*) FROM plays WHERE worth_after IS NOT NULL").fetchone()
    assert abs(gained / n) < 0.02


def test_each_play_is_worth_what_came_next(db):
    found = db.execute("SELECT * FROM plays WHERE match_id = ? ORDER BY number", [MATCH]).fetchall()
    table = value.table(db)
    checked = Counter()
    for play, following in zip(found, found[1:]):
        assert play["worth"] == table[value.state(play["tackle"], play["x"])]["value"]
        if (play["clock"] < 2400) != (following["clock"] < 2400):
            assert play["worth_after"] is None
            checked["half"] += 1
        elif play["result"] == "Try":
            assert play["worth_after"] == value.TRY_POINTS
            checked["try"] += 1
        else:
            kept = play["team_id"] == following["team_id"]
            assert play["worth_after"] == pytest.approx(following["worth"] * (1 if kept else -1))
            checked["kept" if kept else "lost"] += 1
    assert found[-1]["worth_after"] is None
    assert checked["half"] == 1 and min(checked[key] for key in ("try", "kept", "lost")) > 0


def test_the_player_at_fault_gets_the_error(db):
    for row in db.execute("SELECT p.owner_id, p.owner_did, a.player_id FROM plays p JOIN play_actions a USING (play_id)"
                          " WHERE a.type = 'error' AND a.team_id = p.team_id"):
        assert (row["owner_id"], row["owner_did"]) == (row["player_id"], "error")
    dropped_by_them = db.execute("SELECT p.owner_did FROM plays p JOIN play_actions a USING (play_id)"
                                 " WHERE a.type = 'error' AND a.team_id <> p.team_id").fetchall()
    assert dropped_by_them and {row[0] for row in dropped_by_them} == {"kick"}


def test_shots_at_goal_and_restarts_are_skipped_over(folder, tmp_path):
    """A penalty goal belongs to the play that won it, and a drop-out does not break the chain."""
    plays_ = rows({"csv": folder}, "plays")
    first, shot, after = plays_[0]["play_id"], plays_[1]["play_id"], plays_[2]["play_id"]
    restart, last = plays_[3]["play_id"], plays_[4]["play_id"]

    def change(actions):
        kept = [row for row in actions if row["play_id"] not in (shot, restart)]
        base = next(row for row in actions if row["play_id"] == shot)
        blank = {**base, "number": "1", "end_x": "", "end_y": "", "seconds": "", "contact": "", "reason": "", "reason_by": ""}
        return kept + [{**blank, "type": "goal", "kind": "Penalty goal", "outcome": "Goal"},
                       {**blank, "play_id": restart, "type": "restart", "kind": "Drop-out", "outcome": "Caught"}]
    edit(folder, "play_actions", change)
    import_folder(folder, tmp_path / "nrl.db")
    found = {row[0]: row[1:] for row in sqlite3.connect(tmp_path / "nrl.db").execute("SELECT play_id, worth, worth_after, team_id FROM plays")}
    assert found[first][1] == 2
    assert found[shot][:2] == found[restart][:2] == (None, None)
    sign = 1 if found[after][2] == found[last][2] else -1
    assert found[after][1] == pytest.approx(sign * found[last][0])


@pytest.mark.parametrize("outcome, words", [("Goal", "then kicked the shot at goal"), ("Missed", "then missed the shot at goal")])
def test_a_penalty_says_how_the_shot_at_goal_went(folder, tmp_path, outcome, words):
    won, shot = [row["play_id"] for row in rows({"csv": folder}, "plays")[:2]]

    def change(actions):
        base = next(row for row in actions if row["play_id"] == shot)
        blank = {**base, "end_x": "", "end_y": "", "seconds": "", "contact": "", "reason": "", "reason_by": "", "outcome": ""}
        offender = next(row for row in actions if row["play_id"] == won and row["team_id"] != base["team_id"])
        return [row for row in actions if row["play_id"] not in (won, shot)] + [
            {**blank, "play_id": won, "number": "1", "type": "penalty", "kind": "Offside", "team_id": offender["team_id"],
             "player_id": offender["player_id"], "other_player_id": ""},
            {**blank, "number": "1", "type": "goal", "kind": "Penalty goal", "outcome": outcome}]
    edit(folder, "play_actions", change)
    import_folder(folder, tmp_path / "nrl.db")
    page = create_app(tmp_path / "nrl.db").test_client().get(f"/analysis/flow?match={MATCH}&block=0").text
    assert words in page


def test_plays_without_positions_still_load(folder, tmp_path):
    edit(folder, "plays", lambda rows: [row.update(x="", y="", end_x="", end_y="") for row in rows] and None)
    import_folder(folder, tmp_path / "nrl.db")
    site = create_app(tmp_path / "nrl.db").test_client()
    for page in PAGES:
        assert "These plays have no positions" in site.get(page).text
    assert site.get(f"/matches/{MATCH}").status_code == 200


# --- last tackle -------------------------------------------------------------

def test_every_last_tackle_is_one_choice(db):
    guide = decisions.Guide(db, 2026)
    kicked = {row[0] for row in db.execute("SELECT play_id FROM play_actions WHERE type = 'kick'")}
    assert len(guide.plays) == len({play.row["play_id"] for play in guide.plays}) == sum(zone["n"] for zone in guide.zones)
    assert all((play.choice != decisions.RUN) == (play.row["play_id"] in kicked) for play in guide.plays)
    assert sum(line["n"] for _, line in guide.teams(1, 12)) == len(guide.plays)


def test_a_planted_bad_choice_is_found_and_priced(db):
    guide = decisions.Guide(db, 2026)
    games = {f"m{n}": 10 for n in range(12)}

    def cell(worth, wobble):
        return decisions.Cell({key: (n * (worth + wobble * (-1) ** int(key[1:])), n) for key, n in games.items()})
    guide.cells.update({(4, decisions.RUN): cell(1.2, 0.1), (4, decisions.ATTACK): cell(0.5, 0.1),
                        (4, decisions.TERRITORY): decisions.Cell({"m0": (9.0, 3)})})
    zone = guide.zones[4] = guide._zone(4)
    assert zone["best"] == decisions.RUN and zone["worse"] == {decisions.ATTACK} and zone["proven"]
    assert decisions.TERRITORY not in zone["known"]  # three plays prove nothing, however good
    bad = decisions.Play({}, 4, decisions.ATTACK, 0)
    assert guide.cost(bad) == pytest.approx(0.7)
    assert guide.cost(decisions.Play({}, 4, decisions.RUN, -3)) == 0  # a good choice that failed is still good
    guide.cells[4, decisions.RUN] = cell(0.6, 2)
    assert not guide._zone(4)["worse"]


# --- kick ratings ------------------------------------------------------------

def test_kicks_are_only_compared_with_other_players_kicks(db):
    ratings = kicking.Ratings(db, 2026)
    one = ratings.kicks[0]
    like = [k for k in ratings.kicks if kicking._groups(k)[-1] == kicking._groups(one)[-1] and k["player_id"] != one["player_id"]]
    assert like
    everyone = [k["after"] for k in ratings.kicks if k["player_id"] != one["player_id"]]
    assert min(everyone) <= one["expected"] <= max(everyone)


def test_a_much_better_kicker_is_rated_better(db):
    ratings = kicking.Ratings(db, 2026)
    star = Counter(kick["player_id"] for kick in ratings.kicks).most_common(1)[0][0]
    assert not all(line["proven"] for line in ratings.kickers(ALL)[0])
    for kick in ratings.kicks:
        if kick["player_id"] == star:
            kick["above"] += 1
    top = ratings.kickers(ALL)[0][0]
    assert top["player_id"] == star and top["proven"] and top["rating"] > 5


# --- pressure ----------------------------------------------------------------

def test_pressure_uses_distance_then_the_number_close(folder, tmp_path):
    cases = [("0.5", "0", "", "Contact"), ("2", "0", "", "Close"), ("5", "3", "", "Near"), ("9", "3", "", "None"),
             ("", "0", "", "None"), ("", "1", "", "Near"), ("", "2", "", "Close"), ("", "4", "", "Contact"),
             ("9", "0", "One", "Contact"), ("", "", "", None)]

    def change(rows):
        kicks = [row for row in rows if row["type"] == "kick"]
        for row, (closest, defenders, contact, _) in zip(kicks, cases):
            row.update(closest=closest, defenders=defenders, contact=contact)
    edit(folder, "play_actions", change)
    import_folder(folder, tmp_path / "nrl.db")
    db = sqlite3.connect(tmp_path / "nrl.db")
    found = [row[0] for row in db.execute(f"SELECT ({pressure.PRESSURE_SQL}) FROM play_actions a WHERE type = 'kick' ORDER BY rowid LIMIT ?", [len(cases)])]
    assert found == [level for *_, level in cases]


def test_forced_and_unforced_errors_add_up(db, site):
    total = db.execute("SELECT COUNT(*) FROM play_actions WHERE type = 'error'").fetchone()[0]
    lines = dict(pressure.teams(db, ALL))
    games = {team: 12 for team in lines}
    for who in ("own", "theirs"):
        assert round(sum(line[f"{who} {key}"] * games[team] for team, line in lines.items() for key in pressure.FORCED)) == total
    page = site.get("/plays?type=error&forced=Unforced&team=eels").text
    shown = int(re.search(r'<dl class="tiles"><div><dt>[^<]+</dt><dd>([\d,]+)', page)[1])
    assert shown == round(lines["eels"]["own Unforced"] * 12) > 0


def test_a_tagged_reason_beats_the_distance(db):
    for row in db.execute(f"SELECT a.reason, ({pressure.FORCED_SQL}) AS forced FROM play_actions a WHERE type = 'error'"):
        expected = {"Unforced": "Unforced", "Pressure": "Forced", "In the tackle": "Forced"}.get(row["reason"])
        assert expected in (None, row["forced"])


# --- match flow --------------------------------------------------------------

def test_the_line_follows_whoever_is_gaining():
    def play(minute, team, gained):
        return {"clock": minute * 60, "team_id": team, "gained": gained}
    line = dict(flow.line([play(5, "home", 1), play(20, "away", 1), play(50, "away", -5)], "home"))
    assert line[6] > 0.7 and 0 < line[15] < line[6] and line[21] < 0
    assert line[41] == 0  # the second half starts level
    assert 0 < line[51] <= flow.MOST  # their loss is a gain for home, up to the limit
    assert flow.swings([play(5, "home", 1), play(50, "away", -5)], "home")[0] == (10, 5)


def test_golden_point_makes_the_chart_longer():
    assert len(flow.line([{"clock": 5000, "team_id": "a", "gained": 1}], "a")) == 84


def test_the_plays_of_a_swing_are_the_ones_in_it(db, site):
    page = site.get(f"/analysis/flow?match={MATCH}&block=3").text
    listed = set(re.findall(r'href="/plays/([^"]+)">[^<]', page))
    inside = {row[0] for row in db.execute(
        "SELECT play_id FROM plays WHERE match_id = ? AND clock >= 900 AND clock < 1200 AND worth_after IS NOT NULL", [MATCH])}
    assert listed == inside and inside


# --- the pages ---------------------------------------------------------------

@pytest.mark.parametrize("page", PAGES)
def test_pages_and_their_links_work(site, page):
    for query in ("", "?team=eels", "?from=3&to=4", "?from=2&to=2&team=tigers", "?team=nobody&match=x&player=y&block=99&season=q"):
        response = site.get(page + query)
        assert response.status_code == 200 and "Sample data." in response.text, query
        links = sorted(link for link in Links(response.text).found if link.startswith("/"))
        for link in links[:: max(1, len(links) // 8)]:
            assert site.get(link).status_code == 200, link


@pytest.mark.parametrize("page", PAGES)
def test_without_plays_the_pages_say_what_to_do(client, page):
    assert "manage.py sample-plays" in client.get(page).text


def test_the_page_only_says_clearly_when_it_is(db, site):
    lines = kicking.Ratings(db, 2026).kickers(ALL)[0]
    page = site.get("/analysis/kicking").text
    assert page.count(">Clearly ") == sum(line["proven"] for line in lines)
    assert page.count(">Could be luck<") == sum(not line["proven"] for line in lines) > 0
    guide, page = decisions.Guide(db, 2026), site.get("/analysis/last-tackle").text
    assert page.count("is clearly best") == sum(zone["proven"] for zone in guide.zones)


def test_no_column_of_plays_hides_a_name_the_queries_use(db):
    """SQLite reads HAVING value as a column called value if there is one, before the result's own name."""
    columns = {row["name"] for table in ("plays", "play_actions", "matches") for row in db.execute(f"PRAGMA table_info({table})")}
    assert not columns & {"value", "gained", "pressure", "won", "forced"}


def test_other_pages_show_the_values(site):
    assert "The ball was worth" in site.get(f"/plays/{MATCH}-005").text
    assert "Who was on top" in site.get(f"/matches/{MATCH}").text


def test_the_points_field_follows_the_chosen_tackle(site):
    page = site.get("/analysis?tackle=5").text
    assert "worth on tackle 5" in page and page.count('class="band') == 10
    row = re.search(r"<tr><th>5</th>(.*?)</tr>", page, re.S)[1]
    drawn = re.search(r'<svg class="field".*?</svg>', page, re.S)[0]
    assert re.findall(r">([+−]?\d+\.\d)</td>", row) == re.findall(r">([+−]?\d+\.\d)</text>", drawn)
    assert "worth on tackle 1" in site.get("/analysis?tackle=99").text


def test_the_last_tackle_field_agrees_with_the_guide(db, site):
    page = site.get("/analysis/last-tackle").text
    zones = decisions.Guide(db, 2026).zones
    assert page.count('class="band') == len(zones)
    assert len(re.findall(r'class="band choice-\d', page)) == sum(zone["proven"] for zone in zones)
