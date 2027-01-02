"""Following a match, on made-up ones: the page as it would look at different times, and the limits on asking for it."""

import copy
import json
import urllib.error
from datetime import timedelta

import pytest
from test_nrlcom import answer
from test_weekly import START, week  # noqa: F401  (a fixture)

from nrlstats import create_app, live

PAGE, START_WORDS = "/draw/2027/round-1/a-v-b/", "2027-03-05T09:00:00Z"


def match():
    """The Broncos beat the Storm 10-4, with the score after each time it changes, as on NRL.com."""
    doc = copy.deepcopy(answer(1, 500011, 500021, start=START_WORDS))
    after = iter(({"homeScore": 4}, {"homeScore": 6}, {"homeScore": 6, "awayScore": 4}, {"homeScore": 10, "awayScore": 4}))
    doc["timeline"].sort(key=lambda event: event["gameSeconds"])
    for event in doc["timeline"]:
        if event["type"] in ("Try", "Goal"):
            event.update(next(after))
    return {**doc, "gameSeconds": 4900, "matchMode": "Post"}


def scores(reading):
    return reading["home"]["score"], reading["away"]["score"]


def test_a_finished_match():
    reading = live.read(match())
    assert (reading["state"], scores(reading), reading["figures_as_of"], reading["golden_point"]) == ("over", (10, 4), "full time", True)
    assert reading["home"]["figures"]["possession"] == 55 and reading["home"]["players"][0]["figures"]["tries"] == 2
    assert reading["home"]["counts"]["Try"] == 2
    json.dumps(reading)


@pytest.mark.parametrize("clock, score, events", [(0, (0, 0), 0), (599, (0, 0), 1), (600, (4, 0), 2), (700, (6, 0), 3), (1300, (6, 4), 5), (4899, (6, 4), 7)])
def test_a_replay_shows_the_match_as_it_stood(clock, score, events):
    reading = live.replay(match(), clock)
    assert (reading["state"], reading["clock"], scores(reading), len(reading["events"])) == ("live", clock, score, events)
    assert reading["replayed"] and all(event["clock"] <= clock for event in reading["events"])


def test_a_replay_has_no_statistics_until_full_time():
    half = live.replay(match(), 2400)
    assert half["half_time"] and half["figures_as_of"] is None
    assert half["home"]["figures"] is None and {player["figures"] for player in half["home"]["players"]} == {None}
    assert half["home"]["counts"] == {"Try": 1, "Goal": 1, "Penalty": 1, "Interchange": 1}
    assert live.replay(match(), 4900) == {**live.read(match()), "replayed": True}


def test_statistics_during_a_match_are_as_of_now():
    reading = live.read({**match(), "matchState": "SomethingNew", "matchMode": "Live", "gameSeconds": 1500})
    assert (reading["state"], reading["figures_as_of"]) == ("live", "now")
    assert live.read({**match(), "matchState": "Postponed", "matchMode": "Live", "gameSeconds": 0, "timeline": []})["state"] == "upcoming"


class Page:
    def __init__(self, doc=None, fails=None):
        self.doc, self.fails, self.asked = doc or {**match(), "matchState": "Live", "matchMode": "Live", "gameSeconds": 1500}, fails, []

    def __call__(self, address):
        self.asked.append(address)
        if self.fails:
            raise self.fails
        return json.dumps(self.doc)


def refusal(code):
    return urllib.error.HTTPError("x", code, "No", {}, None)


def at(**after):
    return START + timedelta(**after)


def test_it_asks_at_most_once_a_minute_whatever_is_on_screen():
    page, state = Page(), {}
    for seconds in range(0, 180, 5):
        told = live.follow(state, PAGE, START_WORDS, at(minutes=30, seconds=seconds), page)
        assert told["reading"]["state"] == "live" and 1 <= told["next"] <= 60
    assert len(page.asked) == 3
    other = live.follow(state, "/draw/other/", START_WORDS, at(minutes=32, seconds=10), page)
    assert other["reading"] is None and len(page.asked) == 3, "another match waits for the same minute"


@pytest.mark.parametrize("code", [401, 403, 429])
def test_a_refusal_stops_it_for_the_day_and_keeps_what_it_had(code):
    page, state = Page(), {}
    live.follow(state, PAGE, START_WORDS, at(minutes=1), page)
    page.fails = refusal(code)
    for minutes in (3, 4, 30):
        told = live.follow(state, PAGE, START_WORDS, at(minutes=minutes), page)
        assert (told["problem"], told["next"]) == ("refused", None) and told["reading"]
    assert live.follow(state, "/draw/other/", START_WORDS, at(minutes=31), page)["problem"] == "refused"
    assert len(page.asked) == 2


@pytest.mark.parametrize("fails", [TimeoutError(), refusal(500)])
def test_a_lost_connection_is_tried_again_a_minute_later(fails):
    page, state = Page(), {}
    live.follow(state, PAGE, START_WORDS, at(minutes=1), page)
    page.fails = fails
    told = live.follow(state, PAGE, START_WORDS, at(minutes=3), page)
    assert (told["problem"], told["next"]) == ("unavailable", 60) and told["reading"]
    page.fails = None
    assert live.follow(state, PAGE, START_WORDS, at(minutes=4), page)["problem"] is None


def test_a_page_that_makes_no_sense_is_a_problem_and_not_a_crash():
    for odd in ({}, {"homeTeam": None}, []):
        page = Page()
        page.doc = odd
        assert live.follow({}, PAGE, START_WORDS, at(minutes=1), page)["problem"] == "unavailable"


def test_it_asks_nothing_long_before_or_once_it_is_over():
    page, state = Page({**match(), "matchState": "Upcoming", "matchMode": "Pre", "stats": None, "timeline": []}), {}
    assert live.follow(state, PAGE, START_WORDS, at(hours=-5), page) == {"reading": None, "next": 3 * 3600, "problem": None}
    assert not page.asked
    told = live.follow(state, PAGE, START_WORDS, at(minutes=-60), page)
    assert (told["reading"]["state"], told["next"], scores(told["reading"])) == ("upcoming", 600, (None, None))
    page.doc = match()
    assert live.follow(state, PAGE, START_WORDS, at(hours=2), page)["reading"]["state"] == "over"
    assert live.follow(state, PAGE, START_WORDS, at(hours=3), page)["next"] is None
    assert len(page.asked) == 2


def test_the_site_follows_a_match_from_the_draw(week):  # noqa: F811
    week(-1)
    app, page = create_app(week.db), Page()
    app.config.update(LIVE_ASK=page, LIVE_NOW=lambda: at(minutes=20))
    client = app.test_client()
    assert [(row["home_team_id"], row["page"]) for row in client.get("/live").json] == [("MEL", "/draw/2027/match/a/")]
    told = client.get("/live/fixtures/2027/1/MEL").json
    assert told["reading"]["clock"] == 1500 and page.asked == ["https://www.nrl.com/draw/2027/match/a/data"]
    client.get("/live/fixtures/2027/1/MEL")
    assert len(page.asked) == 1
    assert client.get("/live/fixtures/2027/1/BRI").status_code == client.get("/live/matches/2027/1/MEL").status_code == 404
