import re
from html.parser import HTMLParser
from pathlib import Path

import pytest
from flask import g

from nrlstats import create_app, web
from nrlstats.stats import STATS


class Links(HTMLParser):
    def __init__(self, html):
        super().__init__()
        self.found = set()
        self.feed(html)

    def handle_starttag(self, tag, attrs):
        if tag == "a":
            self.found.add(dict(attrs)["href"])


def test_every_kind_of_page_and_its_links_work(client):
    waiting, seen, kinds = ["/"], set(), {}
    while waiting:
        address = waiting.pop()
        # A few of each kind of page is enough; there are hundreds of players.
        kind = re.sub(r"(/\w+/)[^?]+", r"\1*", address).split("?")[0]
        if address in seen or not address.startswith("/") or kinds.get(kind, 0) >= 15:
            continue
        seen.add(address)
        kinds[kind] = kinds.get(kind, 0) + 1
        response = client.get(address)
        assert response.status_code == 200, address
        assert "Sample data." in response.text, address
        waiting.extend(sorted(Links(response.text).found))
    assert set(kinds) == {"/", "/season", "/leaderboards", "/players", "/players/*", "/teams", "/teams/*", "/matches/*", "/matchup", "/insights", "/plays", "/analysis", "/antistrat", "/search", "/playbook"}


@pytest.mark.parametrize("stat", STATS)
@pytest.mark.parametrize("by", ["players", "teams", "conceded"])
def test_every_statistic_has_a_leaderboard(client, stat, by):
    for mode in ("total", "game", "80"):
        page = client.get(f"/leaderboards?stat={stat}&by={by}&mode={mode}")
        assert page.status_code == 200
        assert "<tbody>" in page.text


@pytest.mark.parametrize("query", [
    "season=1066&from=x&to=-4&team=nobody&position=Goalie&stat=drop&mode=x&min=7&page=-1",
    "from=20&to=3", "page=99999999999999999999", "team=ash'--", "season=",
])
def test_nonsense_filters_do_not_break_pages(client, query):
    for address in ("/", "/?us=ash", "/?us=ash&them=nobody", "/season", "/leaderboards", "/players", "/players/p001", "/teams", "/teams/ash", "/matchup", "/insights"):
        assert client.get(f"{address}?{query}").status_code == 200


def test_filters_narrow_the_player_list(client):
    def count(query):
        return int(re.search(r'class="note">(\d+) player', client.get(f"/players?{query}").text)[1])
    everyone, team, both = count(""), count("team=ash"), count("team=ash&position=Winger")
    assert everyone > team > both > 0


def test_search_is_literal_and_escaped(client):
    assert "No players match" in client.get("/players?q=%25").text
    page = client.get("/players?q=<script>alert(1)</script>").text
    assert "<script>alert" not in page


def test_a_team_is_never_matched_up_with_itself(client):
    page = client.get("/matchup?us=ash&them=ash").text
    assert "<h1>Ashbourne Anchors against Banksia Bushrangers</h1>" in page


def test_unknown_things_are_not_found(client):
    for address in ("/players/nobody", "/teams/nobody", "/matches/nobody", "/nowhere"):
        assert client.get(address).status_code == 404


def test_without_data_the_site_says_what_to_do(tmp_path):
    response = create_app(tmp_path / "none.db").test_client().get("/")
    assert response.status_code == 503
    assert "manage.py season 2026" in response.text
    assert "sample" not in response.text


def test_every_colour_has_a_light_and_a_dark_version():
    """The switch in the menu works through light-dark(), so a rule for the computer's setting would ignore it."""
    static = Path(web.__file__).parent / "static"
    for sheet in static.glob("*.css"):
        assert "prefers-color-scheme" not in sheet.read_text(), sheet.name


def test_a_players_clubs_are_in_the_order_played_for(client):
    with client.application.app_context():
        g.teams = {"SYD": "Roosters", "MAN": "Sea Eagles"}
        assert web.team_rows("2026-05-02 MAN,2026-03-07 SYD,2026-05-09 MAN,2026-03-14 SYD") == ["Roosters", "Sea Eagles"]


def test_a_named_player_with_no_matches_yet_has_no_link(client):
    link = client.application.jinja_env.get_template("_parts.html").module.player_link
    assert link(None, "New Player", 2026) == "New Player"
