import json
import re

import pytest

from nrlstats import preview
from nrlstats.preview import page_name, write_preview


@pytest.mark.parametrize("address, name", [
    ("/", "home"),
    ("/teams/cbc?season=2026&from=1&to=27", "teams-cbc"),
    ("/leaderboards?season=2026&stat=run_metres&mode=game&min=5", "leaderboards"),
    ("/leaderboards?stat=tries&by=conceded&mode=total&position=Second+row", "leaderboards-tries-conceded-total-Second-row"),
    ("/players?team=pin&position=&page=2", "players-pin-2"),
    ("/matchup?them=lon&us=cbc", "matchup-cbc-lon"),
])
def test_page_names(address, name):
    assert page_name(address) == name


def test_every_link_in_the_preview_leads_to_a_saved_page(sample, tmp_path, monkeypatch):
    def fewer(_client):
        yield from ("/", "/teams", "/insights", "/players", "/players?team=pin",
                    "/leaderboards", "/matchup", "/matchup?us=ash&them=bnk", "/teams/ash")
    monkeypatch.setattr(preview, "addresses", fewer)
    write_preview(sample["db"], tmp_path / "out")
    where = json.loads((tmp_path / "out" / "where.json").read_text())
    pages = {}
    for path in (tmp_path / "out").glob("pages-*.json"):
        pages.update(json.loads(path.read_text()))
    assert set(where) == set(pages) and "players-p001" in pages
    everything = [page["html"] for page in pages.values()] + [(tmp_path / "out" / "index.html").read_text()]
    for html in everything:
        assert set(re.findall(r'href="#([^"]+)"', html)) - {"main"} <= set(pages)
        assert 'href="/' not in html and 'src="/' not in html
    assert '<select name="team" disabled>' not in pages["players-pin"]["html"]
    assert '<select name="position" disabled>' in pages["players-p001"]["html"]
