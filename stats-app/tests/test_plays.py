import csv
import json
import random
import re
import shutil
import sqlite3
from collections import Counter

import pytest

from nrlstats import create_app
from nrlstats.actions import ACTIONS, dimensions_for
from nrlstats.advice import advise
from nrlstats.behind import look_behind
from nrlstats.evidence import likely_starts
from nrlstats.explorer import PlayFilters, breakdown, replace, summary
from nrlstats.findings import Finding, Search, best_start, big_enough, compare_with_others, judge, judge_change, smallest_gap
from nrlstats.games import GameSearch
from nrlstats.importer import ImportFailed, import_folder
from nrlstats.play_pages import options_for, through_chart
from nrlstats.sample_plays import write_play_sample
from nrlstats.saved import save_all
from nrlstats.wording import finding_sentence

from test_importer import edit
from test_pages import Links


@pytest.fixture(scope="session")
def plays(tmp_path_factory):
    folder = tmp_path_factory.mktemp("plays")
    write_play_sample(folder / "csv")
    return {"csv": folder / "csv", "db": folder / "nrl.db", "result": import_folder(folder / "csv", folder / "nrl.db")}


@pytest.fixture
def site(plays):
    return create_app(plays["db"]).test_client()


@pytest.fixture
def db(plays):
    connection = sqlite3.connect(plays["db"])
    connection.row_factory = sqlite3.Row
    yield connection
    connection.close()


def rows(plays, name):
    with (plays["csv"] / f"{name}.csv").open(newline="") as handle:
        return list(csv.DictReader(handle))


def shown(page):
    """The headline count on an explorer page."""
    found = re.search(r'<dl class="tiles"><div><dt>[^<]+</dt><dd>([\d,]+)', page)
    return int(found[1].replace(",", "")) if found else 0


# --- the data ----------------------------------------------------------------

def test_the_sample_is_consistent(plays):
    assert plays["result"]["warnings"] == []
    actions = rows(plays, "play_actions")
    errors = Counter(a["player_id"] for a in actions if a["type"] == "error")
    totals = Counter()
    for line in rows(plays, "player_match_stats"):
        totals[line["player_id"]] += int(line["errors"])
    assert +totals == errors
    for number, action in enumerate(actions):
        if action["outcome"] == "Dropped":
            assert actions[number + 1]["type"] == "error"
        if action["type"] == "pass":  # a legal pass does not go forward
            assert float(action["end_x"]) <= float(action["x"])


def test_every_player_on_the_field_adds_up_to_26(plays):
    for match_id in {row["match_id"] for row in rows(plays, "spells")}:
        spells = [row for row in rows(plays, "spells") if row["match_id"] == match_id]
        assert sum(int(s["seconds_off"]) - int(s["seconds_on"]) for s in spells) == 26 * 4800


def test_context_is_worked_out_at_import(plays, db):
    row = db.execute("SELECT a.*, p.clock AS at, p.match_id FROM play_actions a JOIN plays p USING (play_id)"
                     " WHERE recent_work = 6 AND type = 'ruck' LIMIT 1").fetchone()
    in_play = {p["play_id"]: p for p in rows(plays, "plays") if p["match_id"] == row["match_id"]}
    work = [a for a in rows(plays, "play_actions") if a["play_id"] in in_play and a["type"] in ("run", "tackle")
            and a["player_id"] == row["player_id"] and row["at"] - 600 < int(in_play[a["play_id"]]["clock"]) < row["at"]]
    assert len(work) == 6
    before = db.execute(
        "SELECT p.ruck_before, a.seconds FROM plays p JOIN plays b ON b.match_id = p.match_id AND b.number = p.number - 1"
        " AND b.set_number = p.set_number JOIN play_actions a ON a.play_id = b.play_id AND a.type = 'ruck'").fetchall()
    assert before and all(row["ruck_before"] == row["seconds"] for row in before)


@pytest.fixture
def folder(plays, tmp_path):
    return shutil.copytree(plays["csv"], tmp_path / "csv")


@pytest.mark.parametrize("name, column, value, message", [
    ("plays", "match_id", "nothing", "unknown match_id"),
    ("plays", "x", "400", "must be a number from"),
    ("plays", "number", "2", "another play in this match has number 2"),
    ("play_actions", "type", "scrum", "type must be one of"),
    ("play_actions", "outcome", "Excellent", "outcome of a run must be one of"),
    ("play_actions", "player_id", "nobody", "unknown player_id"),
    ("play_actions", "play_id", "nothing", "unknown play_id"),
    ("spells", "seconds_off", "0", "seconds_off is before seconds_on"),
])
def test_bad_plays_are_refused(folder, tmp_path, name, column, value, message):
    row = 5 if name == "spells" else 0
    edit(folder, name, lambda rows: rows[row].update({column: value, **({"seconds_on": "5"} if name == "spells" else {})}))
    with pytest.raises(ImportFailed, match=message):
        import_folder(folder, tmp_path / "nrl.db")


def test_adding_a_match_again_replaces_its_plays(folder, tmp_path):
    database = tmp_path / "nrl.db"
    import_folder(folder, database)
    match_id = rows({"csv": folder}, "plays")[0]["match_id"]
    new = tmp_path / "round"
    new.mkdir()
    shutil.copy(folder / "source.json", new)
    for name in ("plays", "play_actions"):
        shutil.copy(folder / f"{name}.csv", new)
    edit(new, "plays", lambda rows: [row for row in rows if row["match_id"] == match_id][:10])
    kept = {row["play_id"] for row in rows({"csv": new}, "plays")}
    edit(new, "play_actions", lambda rows: [row for row in rows if row["play_id"] in kept])
    import_folder(new, database, add=True)
    db = sqlite3.connect(database)
    assert db.execute("SELECT COUNT(*) FROM plays WHERE match_id = ?", [match_id]).fetchone()[0] == 10
    assert db.execute("SELECT COUNT(DISTINCT match_id) FROM plays").fetchone()[0] == 24
    assert db.execute("SELECT COUNT(*) FROM play_actions a LEFT JOIN plays p USING (play_id)"
                      " WHERE p.play_id IS NULL").fetchone()[0] == 0


# --- the pages ---------------------------------------------------------------

def test_counts_match_the_files(plays, site):
    kicks = [a for a in rows(plays, "play_actions") if a["type"] == "kick"]
    assert shown(site.get("/plays").text) == len(kicks)
    bombs = [a for a in kicks if a["kind"] == "Bomb" and a["team_id"] == "eels"]
    assert shown(site.get("/plays?type=kick&kind=Bomb&team=eels").text) == len(bombs)
    against = [a for a in kicks if a["team_id"] != "eels" and "eels" in a["play_id"]]
    assert shown(site.get("/plays?vs=eels").text) == len(against)


@pytest.mark.parametrize("kind", ACTIONS)
def test_splitting_by_anything_keeps_every_play(db, kind):
    action = ACTIONS[kind]
    everything = PlayFilters(kind, 2026, 1, 12, at=action.place)
    total = summary(db, everything)["n"]
    for key in dimensions_for(action):
        parts = breakdown(db, everything, key)
        for part in parts:
            assert part["value"] in options_for(action, key)
            assert summary(db, replace(everything, chosen=((key, part["value"]),)))["n"] == part["n"]
        if key in ("kind", "side", "tackle"):  # always recorded in the sample
            assert sum(part["n"] for part in parts) == total


def test_every_pass_in_a_match_is_drawn(plays, site):
    match_id = "2026-r01-raiders-dragons"
    passes = [a for a in rows(plays, "play_actions") if a["type"] == "pass" and a["play_id"].startswith(match_id)]
    page = site.get(f"/plays?type=pass&match={match_id}").text
    assert page.count('<line class="path') == len(passes) <= 300


def test_links_from_the_explorer_work(site):
    for kind in ACTIONS:
        for query in (f"type={kind}&team=raiders", f"type={kind}&vs=tigers", f"type={kind}&show=zones"):
            page = site.get(f"/plays?{query}")
            assert page.status_code == 200 and "Sample data." in page.text
            links = sorted(link for link in Links(page.text).found if link.startswith("/plays"))
            for link in links[:: max(1, len(links) // 2)]:
                assert site.get(link).status_code == 200, link


def test_a_finding_links_to_the_plays_it_counted(site):
    page = site.get("/plays?type=kick&team=raiders").text
    card = page.split('<li class="card">')[1]
    counted = int(re.search(r'([\d,]+) of [\d,]+ in', card)[1].replace(",", ""))
    link = re.search(r'<p class="note"><a href="([^"]+)">See these plays', card)[1].replace("&amp;", "&")
    assert shown(site.get(link).text) == counted


def test_the_field_on_a_team_page_counts_its_plays(site):
    for name, query in (("breaks", "type=run&marked=yes"), ("kicks", "type=kick"), ("missed", "type=tackle&marked=yes")):
        for side, who in (("us", "team"), ("them", "vs")):
            page = site.get(f"/teams/eels?map={name}&by={side}&from=3&to=9").text
            counted = int(re.search(r'<p class="note">([\d,]+) in \d+ games?\.', page)[1].replace(",", ""))
            assert counted == shown(site.get(f"/plays?{query}&{who}=eels&from=3&to=9").text) > 0
    assert "from=3" in re.search(r'href="([^"]+)">Errors</a>', page)[1]  # switching keeps the rounds


def test_the_field_on_a_player_page_draws_each_play(plays, site):
    kicker = Counter(a["player_id"] for a in rows(plays, "play_actions") if a["type"] == "kick").most_common()[-1]
    page = site.get(f"/players/{kicker[0]}?map=kicks")
    assert page.text.count('<line class="path') == kicker[1]
    assert site.get(f"/players/{kicker[0]}?map=x&by=y&endpoint=z&_external=1&player_id=q").status_code == 200


def test_nonsense_is_ignored(site):
    everything = shown(site.get("/plays").text)
    for query in ("type=dance&kind=x&side=Up&at=z&strip=99&marked=1&player=no&match=no&other=no",
                  "team=x'--&vs=<script>&page=-4&by=sql&show=q"):
        page = site.get(f"/plays?{query}")
        assert page.status_code == 200 and shown(page.text) == everything
    assert site.get("/plays/nothing").status_code == 404


def test_an_error_page_calls_reasons_guesses(plays, site):
    errors = [a["play_id"] for a in rows(plays, "play_actions") if a["type"] == "error"]
    pages = [site.get(f"/plays/{play_id}").text for play_id in errors[:40]]
    assert all("What was different" in page for page in pages)
    assert any("Possible reason, a guess:" in page for page in pages)
    assert not any("because" in page for page in pages)


def test_without_plays_the_page_says_what_to_do(client):
    page = client.get("/plays").text
    assert "does not record plays" in page and "sample-plays" not in page


# --- the findings ------------------------------------------------------------

def games(rate, plays=20, count=12, wobble=0.0):
    return {f"m{n:02d}": (plays * (rate + wobble * (-1) ** n), plays) for n in range(count)}


def test_a_steady_big_gap_is_a_strong_trend():
    order = [f"m{n:02d}" for n in range(12)]
    assert judge(games(0.6, wobble=0.02), games(0.4, wobble=-0.02), order=order)[0] == "Strong trend"


def test_small_gaps_and_small_groups_say_nothing():
    assert judge(games(0.45), games(0.40)) is None
    assert judge(games(0.9, count=3), games(0.1)) is None
    assert judge(games(0.9, plays=1), games(0.1)) is None


def test_one_odd_game_is_not_a_trend():
    odd = games(0.3)
    odd["m00"] = (100, 100)
    found = judge(odd, games(0.3, wobble=0.02))
    assert found is None or found[0] == "Early sign"


def test_a_gap_that_faded_is_not_strong():
    order = [f"m{n:02d}" for n in range(12)]
    faded = {match_id: (13 if n < 8 else 9, 20) for n, match_id in enumerate(order)}
    assert judge(faded, games(0.4, wobble=0.03), order=order)[0] != "Strong trend"


def test_the_size_that_matters_shrinks_smoothly_with_the_rate():
    assert big_enough(0.05, 0.02)
    assert not big_enough(0.03, 0.015)
    assert big_enough(0.09, 0.05) and big_enough(0.14, 0.08)
    assert not big_enough(0.14, 0.10)
    assert not big_enough(0.35, 0.30)
    assert big_enough(3.7, 3.4 - 1e-9, measure="seconds")
    needed = [smallest_gap(rate / 1000) for rate in range(1001)]
    assert all(0 <= after - before < 0.001 for before, after in zip(needed, needed[1:]))


def test_one_fact_is_not_told_from_both_ends(db):
    for kind in ("kick", "pass", "run"):
        for team in ("raiders", "tigers"):
            told = {}
            for finding in Search(db, PlayFilters(kind, 2026, 1, 12, team=team, at="start")).habits(team):
                told.setdefault((finding.dimension, finding.within), set()).add(finding.gap > 0)
            assert all(len(ways) == 1 for (dimension, _), ways in told.items() if dimension)


def test_a_handful_of_rare_events_is_not_a_trend():
    few = {f"m{n:02d}": (1 if n < 8 else 0, 20) for n in range(12)}
    none = {match_id: (0, 20) for match_id in few}
    assert judge(few, none)[0] == "Early sign"
    many = {match_id: (total * 10, plays * 10) for match_id, (total, plays) in few.items()}
    assert judge(many, {match_id: (0, 200) for match_id in few})[0] == "Trend"


def test_planted_habits_are_found_and_never_explained(db):
    """The sample makes the Raiders slow to play the ball, and the Raiders and Tigers tire the most.

    Both are counted among the other's "other teams", so only the larger gap has to stand out.
    """
    def search(team):
        return Search(db, PlayFilters("ruck", 2026, 1, 12, team=team, at="start"))

    def tires(team, labels):
        return any(f.dimension in ("work", "spell", "period") and f.label in labels and f.gap > 0
                   for f in search(team).splits())
    raiders = search("raiders")
    overall = next(f for f in raiders.habits("raiders") if f.dimension is None)
    assert overall.label == "Strong trend" and overall.gap > 0.3
    assert tires(None, ["Strong trend", "Trend"])
    assert tires("tigers", ["Strong trend", "Trend", "Early sign"])  # 12 rounds are too few to be sure
    for finding in raiders.habits("raiders") + raiders.splits() + raiders.changes("raiders"):
        assert "because" not in finding_sentence(finding, "ruck", "Raiders")


def test_a_shot_at_goal_is_not_a_kick(folder, tmp_path):
    def convert(rows):
        kick = next(row for row in rows if row["type"] == "kick")
        kick.update(type="goal", kind="Conversion", outcome="Goal")
    edit(folder, "play_actions", convert)
    import_folder(folder, tmp_path / "nrl.db")
    page = create_app(tmp_path / "nrl.db").test_client().get("/plays?type=goal").text
    assert shown(page) == 1 and "Shots at goal" in page


def test_source_marks_the_plays_as_made_up(plays):
    assert json.loads((plays["csv"] / "source.json").read_text())["is_sample"] is True


def test_what_every_team_does_is_not_about_one_team():
    ours = games(0.5, wobble=0.03), games(0.2, wobble=0.03)
    same = games(0.52, wobble=-0.03), games(0.21, wobble=-0.03)
    flat = games(0.22, wobble=-0.03), games(0.21, wobble=0.02)
    assert compare_with_others("Trend", *ours, same) is None
    assert compare_with_others("Trend", *ours, flat) == "Trend"
    assert compare_with_others("Trend", *ours, ({}, {})) == "Trend"


def test_none_out_of_a_few_is_not_a_trend():
    never = {f"m{n:02d}": (0, 5) for n in range(12)}
    sometimes = {f"m{n:02d}": (12, 400) for n in range(12)}
    assert judge(never, sometimes)[0] == "Early sign"


def test_errors_per_game_are_compared_with_one_average_team(plays):
    app = create_app(plays["db"])
    lines = []
    for team in ("raiders", "dragons", "eels", "tigers"):
        with app.test_request_context(f"/plays?type=error&team={team}"):
            app.preprocess_request()
            chart = through_chart(PlayFilters("error", 2026, 1, 12, team=team, at="start"))
            lines.append([[float(point["value"]) for point in line["points"]] for line in chart["lines"]])
    for block, average in enumerate(lines[0][1]):
        assert sum(own[block] for own, _ in lines) / 4 == pytest.approx(average, abs=0.11)


def season(rates, plays=40):
    return {f"m{number:02d}": (round(rate * plays), plays) for number, rate in enumerate(rates)}


def test_a_change_is_dated_from_the_game_it_began():
    wobble = [0.03, -0.03, 0, 0.03, -0.03, 0]
    before, after = [0.2 + w for w in wobble * 2], [0.5 + w for w in wobble]
    label, _, recent, earlier, _ = judge_change(season(before + after))
    assert (label, len(recent), len(earlier)) == ("Trend", 6, 12)
    # With four more games it was already there before them.
    label, _, recent, earlier, _ = judge_change(season(before + after + [0.5, 0.52, 0.48, 0.5]))
    assert (label, len(recent), len(earlier)) == ("Strong trend", 10, 12)
    # A change can be older than the last few games.
    label, _, recent, earlier, _ = judge_change(season(before[:8] + after * 3))
    assert (label, len(recent), len(earlier)) == ("Strong trend", 18, 8)


def test_a_few_steady_games_do_not_pull_the_start_late():
    # The true change is at game 9. The last 6 games happen to be very alike.
    games = [0.21, 0.35, 0.18, 0.3, 0.27, 0.16, 0.33, 0.24, 0.52, 0.41, 0.6, 0.44, 0.58, 0.39,
             0.56, 0.45, 0.6, 0.43, 0.56, 0.55, 0.56, 0.55, 0.56, 0.55]
    counted = [(100 * rate, 100) for rate in games]
    assert best_start(counted)[1] == 8
    first, last = likely_starts(counted)
    assert first <= 8 <= last


def test_a_newer_change_is_only_an_early_sign():
    assert judge_change(season([0.1] * 14 + [0.9] * 3))[0] == "Early sign"
    label, _, recent, *_ = judge_change(season([0.1, 0.12, 0.08, 0.1] + [0.9] * 4))
    assert (label, len(recent)) == ("Early sign", 4)
    assert judge_change(season([0.1] * 3 + [0.9] * 4)) is None


def test_trying_every_start_does_not_make_luck_a_trend():
    rng, trends = random.Random(7), 0
    for _ in range(300):
        found = judge_change(season([min(1, max(0, rng.gauss(0.3, 0.1))) for _ in range(24)]))
        trends += bool(found) and found[0] != "Early sign"
    assert trends <= 2  # 0.3 expected at 1 in 1,000


def test_how_sets_start_counts_each_set_once(db):
    search = GameSearch(db, PlayFilters("run", 2026, 1, 12, team="raiders", at="start"))
    sets = db.execute("SELECT COUNT(*) FROM (SELECT DISTINCT match_id, set_number, set_start FROM plays"
                      " WHERE team_id = 'raiders' AND set_start IS NOT NULL)").fetchone()[0]
    search._sorted = lambda found: found
    found = [f for f in search.report("raiders")["What stands out from other teams"]
             if f.dimension == "start" and f.kind == "habit" and not f.within]
    assert found and all(f.of_sets and f.first[1] == sets for f in found)
    for kind in ACTIONS:
        other = Search(db, PlayFilters(kind, 2026, 1, 12, team="raiders", at="start"))
        assert not any(f.dimension == "start" for f in other.habits("raiders") + other.changes("raiders"))


def test_the_set_start_card_hides_when_a_player_is_chosen(db, plays):
    player = rows(plays, "players")[0]["player_id"]
    assert Search(db, PlayFilters("restart", 2026, 1, 12, team="raiders", at="end")).follows_whole_games
    assert not Search(db, PlayFilters("restart", 2026, 1, 12, team="raiders", player=player, at="end")).follows_whole_games


def test_how_often_counts_the_chances(db):
    search = Search(db, PlayFilters("penalty", 2026, 1, 12, team="raiders", at="start"))
    counts = {
        value: (sum(times for times, _ in ours.values()), sum(chances for _, chances in ours.values()))
        for value, (ours, _) in search._how_often(lambda team, _: team == "raiders", lambda team, _: False)}
    given, faced = [db.execute(sql).fetchone()[0] for sql in (
        "SELECT COUNT(*) FROM play_actions WHERE type = 'penalty' AND team_id = 'raiders'",
        "SELECT COUNT(*) FROM play_actions a JOIN plays p USING (play_id) JOIN matches m USING (match_id)"
        " WHERE a.type = 'ruck' AND a.team_id <> 'raiders' AND 'raiders' IN (m.home_team_id, m.away_team_id)")]
    assert counts[None] == (given, faced)
    assert sum(times for value, (times, _) in counts.items() if value) == given


def test_doing_more_of_something_is_noticed(folder, tmp_path):
    """Three times the Eels' penalties of every kind leaves the share of each kind as it was."""
    def more(rows):
        extra = []
        for row in rows:
            if row["type"] == "penalty" and row["team_id"] == "eels":
                last = max(int(r["number"]) for r in by_play[row["play_id"]])
                for step in (1, 2):
                    copy = {**row, "number": last + step}
                    by_play[row["play_id"]].append(copy)
                    extra.append(copy)
        rows.extend(extra)
    by_play = {}
    with (folder / "play_actions.csv").open(newline="") as handle:
        for row in csv.DictReader(handle):
            by_play.setdefault(row["play_id"], []).append(row)
    edit(folder, "play_actions", more)
    import_folder(folder, tmp_path / "more.db")
    with sqlite3.connect(tmp_path / "more.db") as changed:
        changed.row_factory = sqlite3.Row
        found = Search(changed, PlayFilters("penalty", 2026, 1, 12, team="eels", at="start")).habits("eels")
    more_often = next(f for f in found if f.per)
    assert more_often.gap > 0 and more_often.label != "Early sign"
    assert "per 100 play-the-balls faced" in finding_sentence(more_often, "penalty", "Eels")


def test_findings_about_the_same_plays_are_shown_once(db):
    for kind in ACTIONS:
        for team in ("raiders", "dragons", "eels", "tigers"):
            search = Search(db, PlayFilters(kind, 2026, 1, 12, team=team, at=ACTIONS[kind].place))
            for found in (search.habits(team), search.splits(), search.changes(team)):
                for place, finding in enumerate(found):
                    assert not search._already_told(finding, found[:place])


def test_longer_kicks_are_not_the_same_as_more_long_kicks(folder, tmp_path):
    """Moving where the Eels' bombs land changes the distance of bombs only."""
    def longer(rows):
        for row in rows:
            if row["type"] == "kick" and row["kind"] == "Bomb" and row["team_id"] == "eels":
                row["x"] = max(0, float(row["x"]) - 12)
    edit(folder, "play_actions", longer)
    import_folder(folder, tmp_path / "longer.db")
    with sqlite3.connect(tmp_path / "longer.db") as changed:
        changed.row_factory = sqlite3.Row
        search = Search(changed, PlayFilters("kick", 2026, 1, 12, team="eels", at="end"))
        search._sorted = lambda found: found
        found = [f for f in search.habits("eels") if f.average and f.average.key == "far" and f.gap > 0]
    assert [f.within for f in found] == [("kind", "Bomb")] and 5 <= found[0].gap <= 20
    assert "m a kick for bombs, against" in finding_sentence(found[0], "kick", "Eels")


def add_measures(folder, tmp_path, name, change):
    """The sample again, with `change` made to one of its files."""
    edit(folder, name, change)
    import_folder(folder, tmp_path / "changed.db")
    changed = sqlite3.connect(tmp_path / "changed.db")
    changed.row_factory = sqlite3.Row
    return changed


def trends(found):
    return [f for f in found if f.label != "Early sign"]


def test_metres_after_contact_are_compared(folder, tmp_path):
    def stronger(rows):
        for row in rows:
            if row["type"] == "run" and row["team_id"] == "eels":
                row["contact_x"] = max(-15, float(row["contact_x"]) - 3)
    db = add_measures(folder, tmp_path, "play_actions", stronger)
    found = trends(Search(db, PlayFilters("run", 2026, 1, 12, team="eels")).habits("eels"))
    after = next(f for f in found if f.average and f.average.key == "after")
    assert after.within is None and 2 <= after.gap <= 4
    assert "m after contact a run, against" in finding_sentence(after, "run", "Eels")


def test_line_speed_after_60_minutes_is_compared(folder, tmp_path):
    def slower(rows):
        for row in rows:
            if row["team_id"] != "eels" and "eels" in row["match_id"] and float(row["clock"]) >= 3600 and row["line_speed"]:
                row["line_speed"] = float(row["line_speed"]) - 0.8
    db = add_measures(folder, tmp_path, "plays", slower)
    search = Search(db, PlayFilters("tackle", 2026, 1, 12, team="eels"))
    habits, splits, *_ = search.together("eels")
    late = [f for f in trends(habits + splits) if f.average and f.average.key == "line_speed"]
    assert late[0].within == ("period", "60+ min") and late[0].gap < -0.5


def test_one_players_change_is_noticed(folder, tmp_path):
    def faster(rows):
        for row in rows:
            if row["player_id"] == "par09" and int(row["match_id"][6:8]) >= 7:
                row["distance"] = float(row["distance"]) * 1.2
    db = add_measures(folder, tmp_path, "player_match_stats", faster)
    change = GameSearch(db, PlayFilters("run", 2026, 1, 12, team="eels")).report("eels")
    change = next(f for f in change["Players who stand out"] if f.kind == "change")
    assert (change.player, change.average.key) == ("par09", "distance")
    assert finding_sentence(change, "run", "Eels", 7, "Abe").startswith("Abe (Eels): ")


def test_a_choice_that_depends_on_the_score_is_noticed(folder, tmp_path, plays):
    trailing = {row["play_id"] for row in rows(plays, "plays") if int(row["score_for"]) < int(row["score_against"])}

    def bomb(rows):
        for row in rows:
            if row["type"] == "kick" and row["team_id"] == "raiders":
                row["kind"] = "Bomb" if row["play_id"] in trailing else "Grubber"
    db = add_measures(folder, tmp_path, "play_actions", bomb)
    search = Search(db, PlayFilters("kick", 2026, 1, 12, team="raiders", at="end"))
    found = next(f for f in search.splits() if f.is_share and f.within == ("score", "Trailing"))
    assert (found.dimension, found.value) in (("kind", "Bomb"), ("kind", "Grubber")) and abs(found.gap) == 1
    assert "of kicks when trailing were " in finding_sentence(found, "kick", "Raiders")


def test_later_changes_from_the_bench_are_noticed(folder, tmp_path):
    def later(rows):
        for row in rows:
            if row["player_id"].startswith("par") and int(row["seconds_on"]):
                row["seconds_on"] = min(int(row["seconds_on"]) + 900, int(row["seconds_off"]))
    db = add_measures(folder, tmp_path, "spells", later)
    search = GameSearch(db, PlayFilters("run", 2026, 1, 12, team="eels", at="start"))
    found = trends(search.report("eels")["What stands out from other teams"])
    when = next(f for f in found if f.average and f.average.key == "when")
    assert when.within[0] == "change" and 12 <= when.gap <= 18
    assert re.match(r"Eels: [\d.]+ minutes on the clock for the \w+ change, against", finding_sentence(when, "run", "Eels"))
    assert search.links(when) == (None, None)


def test_the_bar_rises_with_the_number_of_comparisons(db):
    search = Search(db, PlayFilters("run", 2026, 1, 12, team="eels"))
    search.compared = 100
    easy = search.bar
    search.compared = 3000
    assert search.bar < easy <= 0.001
    lucky = replace(search.changes("eels")[0], label="Trend", chance=search.bar * 2)
    assert search._sorted([lucky])[0].label == "Early sign"


def test_sets_and_bench_page_works(site):
    for query in ("", "?team=eels", "?vs=eels"):
        page = site.get(f"/plays/sets-and-bench{query}")
        assert page.status_code == 200 and "Sample data." in page.text
        for link in sorted(link for link in Links(page.text).found if link.startswith("/plays"))[::9]:
            assert site.get(link).status_code == 200, link


def test_a_page_without_trends_says_to_choose_a_team(db):
    """Early signs and changes are only looked for with a team chosen, so say so."""
    page = create_app(db.execute("PRAGMA database_list").fetchone()["file"]).test_client()
    empty = [text for kind in ACTIONS if "Nothing stands out" in (text := page.get(f"/plays?type={kind}").text)]
    assert empty and all("Choose a team to" in text for text in empty)


def test_only_the_built_in_part_is_left_out(db):
    search = Search(db, PlayFilters("tackle", 2026, 1, 12, team="eels"))
    search._sorted = lambda found: found
    search._add = lambda found, kind, team, question, *groups: found.append(question)
    compared = {f.value for f in search.splits() if f.dimension == "area"}
    assert "Their last 20" in compared and "In-goal" not in compared


def test_the_closest_early_signs_come_first(db, site):
    search = Search(db, PlayFilters("run", 2026, 1, 12, team="eels"))
    near = [f.closeness for f in search.habits("eels") if f.label == "Early sign"]
    assert near == sorted(near, reverse=True) and all(0 <= n <= 1 for n in near)
    page = site.get("/plays?type=run&team=eels").get_data(as_text=True)
    assert page.index("Closest to being a trend, but not proven") < page.index('<details class="early">')


def test_tracks_measure_the_defensive_line():
    np = pytest.importorskip("numpy")
    from nrlstats.tracks import measure
    moments = np.zeros((30, 26, 2), dtype=np.int16)
    moments[:, :13, 0] = 2500  # the attack stands 5 m behind the ball at 30
    for moment in range(30):
        moments[moment, 13:, 0] = 4000 - 20 * moment  # the defence is 10 m back and moves up 2 m a second
    moments[:, 13:, 1] = np.linspace(1000, 5800, 13)
    assert measure(moments, 10, 0, 30, True) == pytest.approx((10, 48, 2, 5), abs=0.01)
    mirrored = moments[:, [*range(13, 26), *range(13)]].copy()
    mirrored[:, :, 0] = 10000 - mirrored[:, :, 0]
    assert measure(mirrored, 10, 0, 30, False) == pytest.approx((10, 48, 2, 5), abs=0.01)
    assert measure(moments, 10, 2.5, 30, True) is None  # the tracks end first


def test_a_bad_pass_is_told_only_as_an_error(db):
    search = Search(db, PlayFilters("pass", 2026, 1, 12, team="raiders", at="start"))
    search._sorted = lambda found: found
    for finding in search.habits("raiders") + search.changes("raiders"):
        assert (finding.dimension or finding.average) and finding.value not in ("Caught", "Dropped", "Forward")
    # A filter that the errors page does not have brings them back.
    assert Search(db, PlayFilters("pass", 2026, 1, 12, team="raiders", at="start", chosen=(("kind", "Long"),)))._has_overall


# --- cards a coach can use ---------------------------------------------------

def share_of(dimension, value, kind="change", up=True, starts=("m3", "m5"), **more):
    rates = ((30, 100, 6), (10, 100, 6)) if up else ((10, 100, 6), (30, 100, 6))
    return Finding(kind=kind, team="eels", dimension=dimension, value=value, is_share=True, label="Strong trend", chance=1e-6,
                   first=rates[0], second=rates[1], likely=(.1, .3), starts=starts if kind == "change" else None,
                   since=starts[0] if kind == "change" else None, groups=({"m9": rates[0][:2]}, {"m1": rates[1][:2]}), **more)


def cards_for(db, findings):
    search = Search(db, PlayFilters("pass", 2026, 1, 12, team="eels"))
    search.order = [f"m{number}" for number in range(1, 13)]
    search._already_told = lambda finding, kept: False
    return search._sorted(findings)


def test_one_change_is_one_card(db):
    """A five-eighth who takes over from the halfback shows up in who passes and who receives."""
    more = share_of("position", "Five-eighth")
    fewer = share_of("position", "Halfback", up=False, within=("kind", "Long"))
    receives = share_of("receiver", "Five-eighth", starts=("m4", "m6"))
    later = share_of("receiver", "Five-eighth", starts=("m7", "m8"), within=("kind", "Long"))
    other = share_of("side", "Left")
    cards = cards_for(db, [more, fewer, receives, later, other])
    assert sorted(len(card.also) for card in cards) == [0, 0, 2]
    assert {"Five-eighth", "Halfback"} == {f.value for card in cards if card.also for f in (card, *card.also)}


def test_the_exact_finding_leads_when_it_is_as_sure(db):
    broad = share_of("side", "Left", kind="habit")
    exact = replace(broad, within=("kind", "Long"), first=(45, 100, 6))
    assert cards_for(db, [broad, exact])[0].within
    assert not cards_for(db, [broad, replace(exact, chance=1e-4)])[0].within


def test_a_habit_that_began_with_a_change_is_told_there(db):
    search = Search(db, PlayFilters("pass", 2026, 1, 12, team="eels"))
    habit, change = share_of("position", "Five-eighth", kind="habit"), share_of("position", "Five-eighth")
    habits, changes = search._newly_so([habit], [change])
    assert not habits and changes[0].also == (habit,)
    always = replace(change, second=(25, 100, 6), first=(45, 100, 6))  # already above the others before it
    assert search._newly_so([habit], [always]) == ([habit], [always])


def test_plays_just_after_a_try_are_known(plays, db):
    last = {}
    for play in db.execute("SELECT * FROM plays ORDER BY match_id, number"):
        by, clock = last.get(play["match_id"], (None, None))
        assert (play["last_try_by"], play["since_try"]) == (by, None if by is None else play["clock"] - clock)
        if play["result"] == "Try":
            last[play["match_id"]] = play["team_id"], play["clock"]
    counts = {row["value"]: row["n"] for row in breakdown(db, PlayFilters("run", 2026, 1, 12, at="start"), "recent")}
    assert set(counts) == {"Just scored", "Just conceded", "Other times"}
    search = Search(db, PlayFilters("run", 2026, 1, 12, team="eels", at="start"))
    search._sorted = lambda found: found
    assert not any(("recent", "Other times") in f.situations for f in search.splits() + search.habits("eels"))


def test_a_trend_shows_where_when_and_what_to_do(db, site):
    page = site.get("/plays?type=kick&team=raiders").text
    for words in ("Game by game", "Where on the field", "Plays to watch", "To play them:", "If this is your team:"):
        assert words in page
    search = Search(db, PlayFilters("kick", 2026, 1, 12, team="raiders", at="end"))
    for finding in [f for found in search.together("raiders") for f in found if f.label != "Early sign"]:
        behind = look_behind(search, finding)
        assert len(behind["games"]["bars"]) == finding.first[2] + (finding.second[2] if finding.kind == "change" else 0)
        assert len({row["match_id"] for row in behind["plays"]}) == len(behind["plays"])
        assert sum(cell["share"] for cell in behind["map"]["cells"]) == pytest.approx(1)


@pytest.mark.parametrize("kind", ACTIONS)
def test_every_kind_of_trend_has_ideas(db, kind):
    search = Search(db, PlayFilters(kind, 2026, 1, 12, team="eels", at=ACTIONS[kind].place))
    search._sorted = lambda found: found
    for against in (False, True):
        for finding in search.habits("eels") + search.splits():
            for idea in advise(replace(finding, label="Trend", against=against), kind) or ():
                assert idea.endswith(".") and "{" not in idea and "None" not in idea


# --- saved findings ----------------------------------------------------------

def test_saved_findings_give_the_same_pages(plays, tmp_path):
    copy = shutil.copy(plays["db"], tmp_path / "nrl.db")
    before = create_app(plays["db"]).test_client()
    assert save_all(copy) == (1 + 2 * 4) * (len(ACTIONS) + 1)
    after = create_app(copy).test_client()
    for address in ("/plays?type=kick&team=raiders", "/plays?type=ruck&vs=eels", "/plays?type=pass&team=tigers", "/plays?type=run",
                    "/plays/sets-and-bench", "/plays/sets-and-bench?team=raiders"):
        assert after.get(address).text == before.get(address).text


def test_other_filters_do_not_use_what_was_saved(plays, tmp_path):
    copy = shutil.copy(plays["db"], tmp_path / "nrl.db")
    save_all(copy)
    with sqlite3.connect(copy) as db:
        db.execute("UPDATE saved_findings SET compared = 987654")
    client = create_app(copy).test_client()
    assert "987654" in client.get("/plays?type=kick&team=raiders").text
    for more in ("&side=Left", "&from=2", "&marked=yes", "&at=start"):
        assert "987654" not in client.get(f"/plays?type=kick&team=raiders{more}").text


def test_the_field_on_a_matchup_counts_each_view(site):
    for side, who in (("we-make", "team=eels"), ("they-allow", "vs=raiders"), ("they-make", "team=raiders"), ("we-allow", "vs=eels")):
        page = site.get(f"/matchup?us=eels&them=raiders&map=kicks&by={side}&from=3&to=9").text
        counted = int(re.search(r'<p class="note">([\d,]+) in \d+ games?\.', page)[1].replace(",", ""))
        assert counted == shown(site.get(f"/plays?type=kick&{who}&from=3&to=9").text) > 0
    assert "them=raiders" in re.search(r'href="([^"]+)">Errors</a>', page)[1]  # switching keeps the teams


def test_the_field_on_a_match_page_shows_only_that_match(plays, site):
    match_id = rows(plays, "plays")[0]["match_id"]
    page = site.get(f"/matches/{match_id}?map=kicks&by=away").text
    both = [int(re.search(r'<p class="note">([\d,]+) in 1 game\.', site.get(f"/matches/{match_id}?map=kicks&by={side}").text)[1])
            for side in ("home", "away")]
    assert sum(both) == shown(site.get(f"/plays?type=kick&match={match_id}").text)
    assert page.count('<line class="path') == both[1]
