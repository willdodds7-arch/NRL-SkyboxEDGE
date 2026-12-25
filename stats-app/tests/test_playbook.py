import re
import shutil

import pytest

from nrlstats import create_app
from test_plays import plays  # noqa: F401  (a fixture)


@pytest.fixture
def folder(plays, tmp_path):  # noqa: F811
    shutil.copy(plays["db"], tmp_path / "nrl.db")
    return tmp_path


@pytest.fixture
def site(folder):
    return create_app(folder / "nrl.db").test_client()


def save(site, words="raiders+shift+left+then+kick", **more):
    page = site.get(f"/search?q={words}").text
    ids = re.findall(r'name="play" value="([^"]+)"', page)
    return ids, site.post("/playbook", data={"play": ids, "title": "Left then kick", **more})


def test_a_found_sequence_can_be_saved_and_made_ours(site):
    assert "Nothing saved yet" in site.get("/playbook").text
    ids, saved = save(site)
    assert len(ids) == 2 and saved.status_code == 303
    address = saved.location
    page = site.get(address).text
    assert "Left then kick" in page and 'value="Raiders"' in page  # the folder is the team with the ball
    part, name = re.search(r"<label>([^,]+), [^<]+<input name=\"(part-[^\"]+)\"", page).groups()[::-1]
    site.post(address, data={"title": "Ours", "folder": "Round 5", "notes": "Watch <b>7</b>", part: "Test Player"})
    page = site.get(address).text
    steps = page.split("Step by step")[1].split("Make it yours")[0]
    assert "Test Player" in steps and name not in steps
    assert "A defender tackled" in steps
    assert "Watch &lt;b&gt;7&lt;/b&gt;" in page
    assert "Ours" in site.get("/playbook?folder=Round+5").text
    site.post(f"{address}/remove")
    assert site.get(address).status_code == 404


def test_the_same_play_is_saved_once(site):
    assert save(site)[1].location == save(site)[1].location


def test_filling_parts_shows_names_without_saving_them(site):
    address = save(site)[1].location
    filled = re.findall(r'name="part-[^"]+" value="([^"]+)"', site.get(f"{address}?fill=eels").text)
    assert filled and "Not saved yet" in site.get(f"{address}?fill=eels").text
    assert not re.findall(r'name="part-[^"]+" value="([^"]+)"', site.get(address).text)


def test_saved_plays_outlive_the_match_data(site, folder, sample):
    address = save(site)[1].location
    steps = site.get(address).text.split("Step by step")[1].split("Make it yours")[0]
    shutil.copy(sample["db"], folder / "nrl.db")  # other data, without these plays
    page = site.get(address).text
    assert page.split("Step by step")[1].split("Make it yours")[0] == steps and "Open in the match" not in page
    assert site.get(f"{address}?fill=raiders").status_code == 200


@pytest.mark.parametrize("chosen", [[], ["nothing"], "apart", "too many"])
def test_only_plays_that_follow_each_other_are_saved(site, chosen):
    ids, _ = save(site)
    chosen = {"apart": ids[::-1], "too many": ids * 3}.get(chosen, chosen) if isinstance(chosen, str) else chosen
    assert site.post("/playbook", data={"play": chosen}).status_code == 400


def test_other_sites_cannot_change_it(site):
    _, saved = save(site)
    for origin in ("https://elsewhere.example", "null"):
        assert site.post(f"{saved.location}/remove", headers={"Origin": origin}).status_code == 403
    assert site.post(f"{saved.location}/remove", headers={"Origin": "http://localhost"}).status_code == 303


def test_the_playbook_draws_each_saved_play(site):
    address = save(site)[1].location
    page = site.get("/playbook").text
    card = page.split(f'href="{address}"')[1].split("</a>")[0]
    assert 'class="path' in card and "Raiders v " in card and "2026" in card
