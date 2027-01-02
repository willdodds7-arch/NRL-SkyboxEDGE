import re
from types import SimpleNamespace

import pytest

from nrlstats import search, similar
from test_pages import Links
from test_plays import db, plays, site  # noqa: F401  (fixtures)

SEASON = SimpleNamespace(season=2026, first_round=1, last_round=12)


@pytest.fixture
def ask(db):  # noqa: F811
    names = search.Names(db)

    def read(text):
        query = search.read(text, names)
        return [[term.label() for term in terms] for terms in query.steps], query
    return read


def found(db, query):  # noqa: F811
    return search.results(db, query.steps, SEASON, 10_000)


@pytest.mark.parametrize("text, steps", [
    ("Raiders shift left then kick", [["Raiders", "shift left"], ["kick"]]),
    ("RAIDERS' left shift, followed by a bomb!", [["Raiders", "shift left"], ["bomb"]]),
    ("Raiders against the Eels on tackle 5", [["Raiders", "against Eels", "tackle 5"]]),
    ("fifth tackle", [["tackle 5"]]),
    ("tackles 2 to 4", [["tackles 2 to 4"]]),
    ("last tackle no kick", [["last tackle", "no kick"]]),
    ("kick to the left", [["kick to the left"]]),
    ("kick on the right", [["kick to the right"]]),
    ("kick from the right", [["kick", "from the right of the field"]]),
    ("shift on the left", [["shift", "from the left of the field"]]),
    ("kick by the halfback", [["kick by the halfback"]]),
    ("halfback kick", [["kick by the halfback"]]),
    ("bomb inside 20 trailing by 6", [["bomb", "within 20 m of the try line", "trailing by 6 or more"]]),
    ("own 20 dropped ball", [["inside their own 20 m", "dropped pass"]]),
    ("line break after a fast play-the-ball", [["line break", "after a fast play-the-ball"]]),
    ("from a scrum shift", [["set started from: scrum", "shift"]]),
    ("last 10 minutes try", [["last 10 minutes", "try"]]),
    ("then", []),
])
def test_a_line_is_read_as_expected(ask, text, steps):
    read, query = ask(text)
    assert read == steps and not query.unknown


def test_words_it_does_not_know_are_reported(ask):
    read, query = ask("rihgt shfit zzz")
    assert read == [] and query.unknown == ["rihgt", "shfit", "zzz"]
    assert query.suggestion == "right shift zzz"
    assert ask("try or error")[1].hints and ask("shift after a bomb")[1].unknown == ["after"]
    assert ask("kick not")[1].unknown == ["not"]
    assert len(ask("kick then " * 9)[1].steps) == search.MOST_STEPS


def test_every_example_finds_something(ask, db):  # noqa: F811
    for words in search.EXAMPLES:
        _, query = ask(words.format(team="Raiders"))
        assert not query.unknown and search.count(db, query.steps, SEASON), words


def test_results_are_the_plays_described(ask, db):  # noqa: F811
    """Checked against the plays themselves, not with the search's own SQL."""
    _, query = ask("raiders shift left then kick")
    rows = found(db, query)
    expected = set()
    everything = db.execute("SELECT p.*, l.call FROM plays p LEFT JOIN looks l USING (play_id) ORDER BY match_id, number").fetchall()
    kicked = {row[0] for row in db.execute("SELECT play_id FROM play_actions WHERE type = 'kick'")}
    for one, two in zip(everything, everything[1:]):
        if (one["team_id"], one["call"]) == ("raiders", "left") and two["play_id"] in kicked \
                and (one["match_id"], one["set_number"], one["team_id"]) == (two["match_id"], two["set_number"], two["team_id"]):
            expected.add((one["play_id"], two["play_id"]))
    assert expected and {(row["play_0"], row["play_1"]) for row in rows} == expected
    happened, chances = search.follow_rate(db, query.steps, SEASON)
    assert happened == len(expected) <= chances


def test_leaving_something_out_splits_the_plays(ask, db):  # noqa: F811
    every, kicks, others = (len(found(db, ask(words)[1])) for words in ("last tackle", "last tackle kick", "last tackle no kick"))
    assert kicks and others and kicks + others == every


def test_a_player_is_tied_to_what_they_did(ask, db):  # noqa: F811
    kicker = db.execute("SELECT n.name, a.player_id, COUNT(DISTINCT play_id) AS n FROM play_actions a JOIN players n USING (player_id)"
                        " WHERE type = 'kick' GROUP BY 2 ORDER BY n DESC").fetchone()
    assert len(found(db, ask(f"kick by {kicker['name']}")[1])) == kicker["n"]
    assert len(found(db, ask(kicker["name"])[1])) > kicker["n"]


def test_values_never_reach_the_sql(site):  # noqa: F811
    assert site.get("/search?q=kick'; DROP TABLE plays; --").status_code == 200
    page = site.get("/search?q=<script>alert(1)</script>").text
    assert "<script>alert" not in page


def test_the_nearest_shape_is_the_closest_play():
    straight, bent = [(10, 10), (20, 10)], [(10, 10), (10, 20)]
    assert similar._apart(similar.along(straight), similar.along([(50, 40), (55, 40), (60, 40)])) < 1e-9
    assert similar._apart(similar.along(straight), similar.along(bent)) > 5
    assert similar.along([(3, 3)]) == [(0.0, 0.0)] * similar.POINTS


def test_similar_plays_have_the_same_call_and_place(db):  # noqa: F811
    play = similar.look(db, db.execute("SELECT play_id FROM looks WHERE kick_kind = 'Bomb'").fetchone()[0])
    close, compared, middle, _ = similar.find(db, play, SEASON)
    assert close and compared >= len(close) and close[0].gap <= middle
    assert [match.gap for match in close] == sorted(match.gap for match in close)
    for match in close:
        assert match.row["play_id"] != play["play_id"] and match.row["kick_kind"] == "Bomb"
        assert abs(match.row["x"] - play["x"]) <= similar.UPFIELD and abs(match.row["y"] - play["y"]) <= similar.ACROSS
    mine = similar.find(db, play, SEASON, play["team_id"])[0]
    assert {match.row["team_id"] for match in mine} <= {play["team_id"]}


def test_pages_step_through_and_overlay(site):  # noqa: F811
    first = site.get("/search?q=raiders+shift+left+then+kick").text
    total = int(re.search(r'class="count"><strong>([\d,]+)', first)[1])
    assert f"1 of {total}" in first and 'data-key="ArrowRight"' in first and 'data-key="ArrowLeft"' not in first
    assert f"{total} of {total}" in site.get("/search?q=raiders+shift+left+then+kick&n=9999").text
    for place in ("field", "ruck"):
        page = site.get(f"/search?q=raiders+shift+left+then+kick&view=all&place={place}").text
        assert page.count('polyline class="path') == total
    ruck = {re.match(r"[\d.,-]+", points)[0] for points in re.findall(r'class="path \w+" points="([^"]+)', page)}
    assert {spot.replace("-", "") for spot in ruck} == {"0.0,0.0"}


def test_links_from_a_play_and_a_search_open(site):  # noqa: F811
    page = site.get("/search?q=raiders+shift+left").text
    for address in sorted(Links(page).found):
        if address.startswith("/"):
            assert site.get(address).status_code == 200, address
    link = next(address for address in Links(page).found if address.endswith("/similar"))
    alike = site.get(link).text
    assert "Metres apart" in alike and link in site.get(link.removesuffix("/similar")).text
    assert site.get("/plays/nothing/similar").status_code == 404


def test_nothing_found_and_nothing_loaded(site, client):  # noqa: F811
    assert "No plays match" in site.get("/search?q=raiders+kick+then+eels+shift").text
    assert "What it understands" in site.get("/search").text
    assert "There are no plays in this data yet" in client.get("/search").text
