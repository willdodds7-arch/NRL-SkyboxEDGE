"""The plain-words tips on the home page and at the top of other pages."""

import sqlite3
from contextlib import closing

import pytest

from nrlstats import brief, create_app, news, nextmatch
from nrlstats.queries import Filters, seasons


@pytest.fixture
def found(sample):
    with closing(sqlite3.connect(sample["db"])) as db:
        db.row_factory = sqlite3.Row
        season = seasons(db)[0]
        yield brief.Brief(db, Filters(season["season"], season["first_round"], season["last_round"]))


def test_home_asks_for_your_team_then_theirs_then_answers(client):
    first = client.get("/").text
    assert "Who&#39;s your team?" in first and "/?us=ash" in first
    second = client.get("/?us=ash").text
    assert "Who are you playing?" in second and "them=ash" not in second
    them = second.split("them=")[1].split('"')[0]
    answer = client.get(f"/?us=ash&them={them}").text
    assert "How to beat the" in answer and "Do this" in answer and "Watch out for this" in answer


def test_every_tip_passes_its_limit_and_has_words_and_a_picture(found):
    teams = list(found.season.games)
    for them in teams[1:]:
        for points, dangerous in zip(found.match_up(teams[0], them), (False, True)):
            assert len(points) <= brief.SHOWN
            for point in points:
                assert point.headline and point.reason.endswith(".") and point.picture["words"]
                assert point.kind in ("side", "duel")  # never who scores, which is too close to luck
                assert point.holds in brief.HOLDS["duel"] if point.kind == "duel" else point.strength >= nextmatch.SURE
                assert "{" not in point.reason
                if point.kind == "side":
                    assert point.good == dangerous
            first = [point.holds for point in points]
            assert first == sorted(first, reverse=True) or points[-1].kind == "duel"


def test_tries_are_compared_with_the_other_teams(found):
    team = next(iter(found.season.games))
    scored, allowed, _ = found._tries
    for strength, group, own, usual in found.tries(team, allowed=True):
        assert own == allowed[team, group] and (strength > 0) == (own > usual)
    assert sum(scored.values()) == sum(allowed.values())


def test_a_mismatch_needs_a_good_runner_and_a_poor_tackler(found):
    teams = list(found.season.games)
    for us in teams:
        for point in found.duels(us, teams[0] if us != teams[0] else teams[1])[0]:
            assert point.picture["runs_for"] == us and point.headline.startswith("Run ")


def test_the_words_cover_every_topic_that_can_be_shown(found):
    for topic in found.season.topics():
        if topic.key not in ("kick_metres",) and (topic.key, topic.against) != ("errors", True):
            assert (topic.key, topic.against) in brief.SIDES
    assert {topic.key for topic in found.season.topics()} - {"points"} <= set(brief.DID)


@pytest.mark.parametrize("place, words", [(1, "Best of 17"), (2, "2nd best of 17"), (17, "Worst of 17"), (15, "3rd worst of 17")])
def test_places_are_counted_from_the_nearer_end(place, words):
    assert brief.place_words(place, 17) == words


def test_who_scores_is_left_out_when_it_is_all_from_last_season(found):
    teams = list(found.season.games)
    seen = [team for team in teams for allowed in (True, False) if found.try_point(team, allowed)]
    assert all(found.try_point(team, allowed).holds == 4 for team in seen for allowed in (True, False) if found.try_point(team, allowed))
    found.db.execute("INSERT INTO fixtures (season, round, home_team_id, away_team_id) VALUES (?, 1, ?, ?)", [found.filters.season + 1, *teams[:2]])
    assert seen and not any(found.try_point(team, allowed) for team in teams for allowed in (True, False))
    found.db.rollback()


def test_a_new_season_with_few_games_uses_the_one_before(tmp_path):
    with closing(sqlite3.connect(tmp_path / "two.db")) as db:
        db.row_factory = sqlite3.Row
        db.execute("CREATE TABLE matches (match_id, season, round, date, home_team_id, away_team_id)")
        db.executemany("INSERT INTO matches VALUES (?, ?, ?, '', 'A', 'B')",
                       [(f"{year}-{n}", year, n) for year, games in ((2026, 8), (2027, 2)) for n in range(1, games + 1)])
        assert brief.latest(db, seasons(db), "A", "B").season == 2026


# --- the next match: the draw, injuries and who is at which club ---

@pytest.fixture
def ahead(sample, tmp_path):
    """The sample with a draw, squads and injuries, and the Bears, who have signed two players and not played yet."""
    path = tmp_path / "next.db"
    path.write_bytes(sample["db"].read_bytes())
    with closing(sqlite3.connect(path)) as db:
        db.row_factory = sqlite3.Row
        year = seasons(db)[0]["season"]
        db.execute("INSERT INTO teams (team_id, name, abbreviation, colour) VALUES ('new', 'Bears', 'NEW', '#8c1d18')")
        db.execute("INSERT INTO squads SELECT s.team_id, p.name || p.player_id, p.player_id FROM player_match_stats s"
                   " JOIN matches m USING (match_id) JOIN players p USING (player_id) WHERE m.season = ? GROUP BY p.player_id", [year])
        db.execute("UPDATE squads SET team_id = 'new' WHERE player_id IN (SELECT player_id FROM squads WHERE team_id = 'bnk' LIMIT 2)")
        db.executemany("INSERT INTO fixtures (season, round, home_team_id, away_team_id, date, venue) VALUES (?, ?, ?, ?, ?, ?)", [
            (year + 1, 1, "ash", "bnk", "2020-03-01", "Old Park"), (year + 1, 2, "new", "ash", "2999-03-08", "New Park"),
            (year + 1, 3, "bnk", "ash", None, None)])
        db.commit()
        yield path, db, Filters(year, seasons(db)[0]["first_round"], seasons(db)[0]["last_round"])


def test_your_next_game_is_offered_first(ahead):
    page = create_app(ahead[0]).test_client().get("/?us=ash").text
    assert "Your next game" in page and "Round 2, Friday 8 March, New Park" in page


def test_players_who_left_or_are_hurt_are_not_in_the_tips(ahead):
    _, db, filters = ahead
    before = brief.Brief(db, filters, ahead=True)
    runner = next(point.picture["runner"] for them in before.season.games if them != "ash" for point in before.duels("ash", them)[0])
    player = db.execute("SELECT q.player_id FROM squads q JOIN players p USING (player_id) WHERE p.name = ? AND q.team_id = 'ash'", [runner]).fetchone()[0]

    def runners(team):
        found = brief.Brief(db, filters, ahead=True)
        return {point.picture["runner"]: point.reason for them in found.season.games if them != team for point in found.duels(team, them)[0]}
    assert runner in runners("ash")
    db.execute("INSERT INTO injuries VALUES ('ash', ?, ?, 'Knee', 'TBC')", [runner, player])
    assert runner not in runners("ash")
    db.execute("UPDATE injuries SET expected_return = 'Round 1'")
    assert "coming back from injury" in runners("ash")[runner]
    db.execute("DELETE FROM injuries")
    db.execute("UPDATE squads SET team_id = 'new' WHERE player_id = ?", [player])
    assert runner not in runners("ash")
    db.execute("DELETE FROM squads WHERE team_id = 'new' AND player_id != ?", [player])
    db.execute("UPDATE squads SET team_id = 'new' WHERE team_id = 'ash'")
    assert "has just joined from the" in runners("new")[runner]


@pytest.mark.parametrize("words, back", [("Next Season", True), ("Pre-Season Challenge", True), ("Round 1", True), ("Round 5", False), ("TBC", False)])
def test_when_an_injured_player_is_back(ahead, words, back):
    _, db, _ = ahead
    db.execute("INSERT INTO injuries VALUES ('ash', 'Someone', NULL, 'Knee', ?)", [words])
    assert (not news.sidelined(db, "ash")) == back


def test_a_team_that_has_not_played_yet(ahead):
    client = create_app(ahead[0]).test_client()
    for address in ("/?us=ash&them=new", "/?us=new&them=ash", "/teams/new"):
        assert client.get(address).status_code == 200
    page = client.get("/?us=ash&them=new").text
    assert "enough on how they play as a team" in page and "Round 2, " in page


def test_tries_leave_out_players_who_have_gone(ahead):
    _, db, filters = ahead
    found = brief.Brief(db, filters, ahead=True)
    (team, group), scorers = next((key, names) for key, names in found._tries[2].items() if len(names) > 1)
    player, count = scorers.most_common(1)[0]
    db.execute("DELETE FROM squads WHERE player_id = ?", [player[0]])
    own = {name: tries for _, name, tries, _ in brief.Brief(db, filters, ahead=True).tries(team, allowed=False)}
    assert own[group] == sum(scorers.values()) - count


def test_where_a_team_lets_in_tries_is_always_shown(client, found):
    us, them = list(found.season.games)[:2]
    rows = found.tries_let_in(them)
    assert [own for _, own, _ in rows] == sorted((own for _, own, _ in rows), reverse=True)
    page = client.get(f"/?us={us}&them={them}").text
    assert "Where they let in tries" in page and f"They let in {sum(own for _, own, _ in rows)} tries." in page
    assert f'data-team="{us}"' in page and "data-copy-plan" in page


def test_numbers_put_the_best_team_furthest_right():
    assert brief.spots({"a": 10, "b": 20, "c": 15}) == {"a": 0, "b": 100, "c": 50}
    assert brief.spots({"a": 10, "b": 20}, high_is_good=False) == {"a": 100, "b": 0}
    assert brief.spots({"a": 3, "b": 3}) == {"a": 50, "b": 50}


def test_a_plan_says_how_sure_each_tip_is_and_folds_the_rest(client):
    teams = [team for team in ("bnk", "cdr", "elm") if client.get(f"/teams/{team}").status_code == 200]
    for them in teams:
        page = client.get(f"/?us=ash&them={them}").text
        tips = page.count('<ul class="tips">')
        assert "How sure are these tips?" in page and page.count('class="sure"') >= tips
        assert page.index("How sure are these tips?") < page.index('class="panel part"')
        if "Nothing is sure enough to call a weakness" in page and "Nothing is sure enough to call a danger" not in page:
            assert page.index("Watch out for this") < page.index("Do this")  # never open on an empty list


def test_the_head_to_head_is_summed_up_in_a_line(client):
    from types import SimpleNamespace
    from nrlstats import web
    number = lambda **spots: SimpleNamespace(spots=spots)
    with client.application.test_request_context("/"):
        client.application.preprocess_request()
        name = web.g.teams["ash"]["name"]
        assert web.ahead_words([number(ash=90, bnk=10), number(ash=80, bnk=10), number(ash=10, bnk=90)], "ash", "bnk") == f"The {name} are ahead on 2 of 3"
        assert web.ahead_words([number(ash=90, bnk=10), number(ash=10, bnk=90)], "ash", "bnk") == "You're level, ahead on 1 of 2 each"
        assert web.ahead_words([number(ash=90)], "ash", "bnk") == f"Only the {name} have numbers so far"
