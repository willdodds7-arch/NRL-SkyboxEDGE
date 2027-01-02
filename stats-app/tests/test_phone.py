"""The Android app updating itself, on the same made-up season as the weekly update."""

import io
import json
import sqlite3
import urllib.error
import zipfile
from contextlib import closing
from datetime import timedelta

import pytest
from test_weekly import START, Season

from nrlstats import create_app, nrlcom, phone, weekly


@pytest.fixture
def both(tmp_path):
    """The weekly update and a phone that was set up on the day before round 1. Returns the phone's update and a check that they agree."""
    web, kept, full = Season(), tmp_path / "kept", tmp_path / "full.db"
    nrlcom.fetch_season(2026, kept, web, 0, lambda _words: None, START)

    def week(days):
        web.now = START + timedelta(days=days)
        weekly.update(kept, tmp_path / "csv", full, web, 0, web.now)
    week(-1)
    mine, folder = tmp_path / "phone.db", tmp_path / "phone"
    mine.write_bytes(full.read_bytes())
    with zipfile.ZipFile(io.BytesIO(phone.bundle(kept, full))) as archive:
        archive.extractall(folder)
    phone.mark_seen(folder, mine, tmp_path / "work")

    def update(days, pressed=False):
        web.now, web.asked = START + timedelta(days=days), []
        for step in phone.STEPS:
            phone.fetch(step, folder, web, web.now, pressed)
        return phone.apply(folder, mine, tmp_path / "work")

    def agree(days):
        week(days)
        return contents(mine) == contents(full)
    update.web, update.folder, update.db, update.agree = web, folder, mine, agree
    return update


def contents(path):
    with closing(sqlite3.connect(path)) as db:
        names = [name for name, in db.execute("SELECT name FROM sqlite_master WHERE type = 'table' AND name NOT IN ('source', 'sqlite_stat1')")]
        return {name: sorted(map(repr, db.execute(f"SELECT * FROM {name}"))) for name in names}


def test_the_phone_ends_up_with_the_same_data_as_the_weekly_update(both):
    for days, results in ((0.5, 1), (7, 1), (15, 2)):
        assert len(both(days)) == results
        assert both.agree(days)


def test_the_season_before_is_never_asked_for_again(both):
    both(0.5)
    assert not [address for address in both.web.asked if "season=2026" in address]


def test_nothing_new_leaves_the_database_alone(both):
    both(0.5)
    before = both.db.read_bytes()
    assert both(0.5) is None
    assert both.db.read_bytes() == before


def test_opening_the_app_again_asks_little_and_pressing_the_button_asks_more(both):
    both(0.5)
    both(0.51)
    again = len(both.web.asked)
    both(0.52, pressed=True)
    assert again < len(both.web.asked)
    assert not [address for address in both.web.asked if "season=2026" in address]


def test_a_refusal_is_passed_on_and_asked_only_once(both):
    asked = []

    def refuse(address):
        asked.append(address)
        raise urllib.error.HTTPError(address, 403, "Forbidden", {}, None)
    with pytest.raises(urllib.error.HTTPError):
        phone.fetch("season", both.folder, refuse, START + timedelta(days=3))
    assert len(asked) == 1


def test_a_check_that_was_cut_off_carries_on_the_next_time(both):
    both.web.now, both.web.asked, both.web.fails_after = START + timedelta(days=7), [], 2
    with pytest.raises(TimeoutError):
        phone.fetch("season", both.folder, both.web, both.web.now)
    both.web.fails_after = None
    assert len(both(7)) == 2
    assert both.agree(7)


def test_someone_who_recovers_is_no_longer_injured(both):
    with closing(sqlite3.connect(both.db)) as db, db:
        db.execute("INSERT INTO injuries (team_id, name, injury, expected_return) VALUES ('MEL', 'A Player', 'Knee', 'Round 3')")
    ahead = json.loads((both.folder / "ahead.json").read_text())
    (both.folder / "ahead.json").write_text(json.dumps({**ahead, "injuries": []}))
    casualties = both.web.__class__.__call__
    both.web.__class__ = type("Fit", (Season,), {"__call__": lambda self, address: json.dumps({"casualties": []})
                                                 if "casualty" in address else casualties(self, address)})
    both(0.5)
    with closing(sqlite3.connect(both.db)) as db:
        assert db.execute("SELECT COUNT(*) FROM injuries").fetchone()[0] == 0


def test_the_main_pages_are_the_menu_and_the_readers_own_team(both):
    both(0.5)
    pages = phone.main_pages(create_app(both.db).test_client(), both.db, "MEL")
    assert {"/", "/?us=MEL"} <= set(pages)
    assert not [address for address in pages if address.startswith("/?us=") and not address.startswith("/?us=MEL")]


def test_the_phone_follows_the_trials_and_asks_little_about_them(tmp_path):
    web, kept, mine, folder = Season(), tmp_path / "kept", tmp_path / "phone.db", tmp_path / "phone"
    nrlcom.fetch_season(2026, kept, web, 0, lambda _words: None, START)
    full = tmp_path / "full.db"
    web.now = START - timedelta(days=60)
    weekly.update(kept, tmp_path / "csv", full, web, 0, web.now)
    mine.write_bytes(full.read_bytes())
    with zipfile.ZipFile(io.BytesIO(phone.bundle(kept, full))) as archive:
        archive.extractall(folder)
    phone.mark_seen(folder, mine, tmp_path / "work")

    def update(days):
        web.now, web.asked = START + timedelta(days=days), []
        for step in phone.STEPS:
            phone.fetch(step, folder, web, web.now)
        phone.apply(folder, mine, tmp_path / "work")
        return len([address for address in web.asked if "competition=119" in address or "/pre-season-trials/" in address])
    assert 0 < update(-40) <= 2
    assert update(-39.9) == 0
    assert update(-22) > 0
    assert update(-20.9) > 0
    weekly.update(kept, tmp_path / "csv", full, web, 0, web.now)
    with closing(sqlite3.connect(mine)) as db:
        assert db.execute("SELECT home_score, away_score FROM trials").fetchall() == [(10, 4)]
    assert contents(mine) == contents(full)
    update(-10)
    assert update(-3) == 0, "every trial has settled"
