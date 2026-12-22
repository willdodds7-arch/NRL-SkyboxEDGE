"""Simulates one match, writes it out, and checks what the app would read."""

import json
import sys
from pathlib import Path

import numpy as np
import pytest

sys.path.insert(0, str(Path(__file__).parents[1]))

import simulate
from nrlsim import check
from nrlsim.clubs import Traits, make_clubs
from nrlsim.engine import CHOICES, CUES, Match
from nrlsim.export import write_replay
from nrlsim.measure import measure_tell, visible_plays
from nrlsim.viewer import write_match

MATCH = "2026-r21-cbr-par"


@pytest.fixture(scope="module")
def folder(tmp_path_factory):
    out = tmp_path_factory.mktemp("sim")
    simulate.run([(21, "2026-07-25", "CBR", "PAR")], 7, out)
    return out / "data"


@pytest.fixture(scope="module")
def tracks(folder):
    return check.Tracks(folder / "tracks" / f"{MATCH}.npz")


def test_every_action_matches_the_tracks(folder):
    checked, problems = check.agreement(folder)
    assert checked > 3000
    assert problems == []


def test_a_wrong_position_is_caught(folder, tmp_path):
    for path in folder.glob("*.csv"):
        (tmp_path / path.name).write_bytes(path.read_bytes())
    (tmp_path / "tracks").symlink_to(folder / "tracks")
    lines = (tmp_path / "play_actions.csv").read_text().splitlines()
    column = lines[0].split(",").index("x")
    row = lines[1].split(",")
    row[column] = str(float(row[column]) + 1)
    lines[1] = ",".join(row)
    (tmp_path / "play_actions.csv").write_text("\n".join(lines) + "\n")
    assert check.agreement(tmp_path)[1]


def test_the_match_lasts_80_minutes_with_26_players(folder, tracks):
    assert 4800 <= len(tracks.players) / tracks.hz < 5040
    on_field = (tracks.players >= 0).sum(axis=1)
    assert on_field.max() == 26
    ended_by = [s["ended_by"] for s in check.read(folder, "spells")]
    if "sin bin" not in ended_by:
        assert on_field.min() == 26
    assert ended_by.count("interchange") <= 16


def test_no_player_is_on_the_field_twice(tracks):
    for frame in tracks.players[::600]:
        on = frame[frame >= 0]
        assert len(set(on.tolist())) == len(on)


def test_the_score_adds_up_from_plays_and_players(folder):
    match = check.read(folder, "matches")[0]
    actions, plays = check.read(folder, "play_actions"), check.read(folder, "plays")
    for side in ("home", "away"):
        team, score = match[f"{side}_team_id"], int(match[f"{side}_score"])
        tries = sum(p["result"] == "Try" and p["team_id"] == team for p in plays)
        goals = [a["kind"] for a in actions if a["type"] == "goal" and a["outcome"] == "Goal" and a["team_id"] == team]
        assert score == 4 * tries + sum(1 if kind == "Field goal" else 2 for kind in goals)
        rows = [s for s in check.read(folder, "player_match_stats") if s["team_id"] == team]
        assert score == sum(4 * int(s["tries"]) + 2 * int(s["goals"]) + int(s["field_goals"]) for s in rows)


def test_plays_follow_one_another(folder):
    plays = check.read(folder, "plays")
    clocks = [float(p["clock"]) for p in plays]
    assert clocks == sorted(clocks)
    assert {p["tackle"] for p in plays} <= {"", "0", "1", "2", "3", "4", "5", "6"}


def test_the_same_seed_gives_the_same_match():
    clubs = make_clubs(7)
    first, second = (Match(clubs["SGI"], clubs["WST"], 3).run() for _ in range(2))
    assert first.score == second.score
    assert np.array_equal(first.track, second.track, equal_nan=True)


def test_the_answers_stay_out_of_the_data_folder(folder):
    answers = json.loads((folder.parent / "answers" / "patterns.json").read_text())
    assert answers["planted"]
    header = (folder / "play_actions.csv").read_text().splitlines()[0]
    assert "cause" not in header and "tired" not in header
    assert not list(folder.rglob("patterns.json"))


def test_the_viewer_file_and_a_replay_clip_can_be_written(folder, tmp_path):
    write_match(folder, MATCH, tmp_path / "match.json")
    data = json.loads((tmp_path / "match.json").read_text())
    assert len(data["seats"]) == 26 and data["note"].startswith("Simulated")
    clubs = make_clubs(7)
    match = Match(clubs["CBR"], clubs["PAR"], 5).run()
    write_replay(match, tmp_path / "clip.json", 10, 11)
    clip = json.loads((tmp_path / "clip.json").read_text())
    assert clip["sample"] is True and len(clip["players"]) >= 26


def test_a_pattern_waits_for_its_round():
    traits = Traits(offloads=2.0, late_ruck=0.5, starts={"offloads": 12})
    assert traits.in_round(11).offloads == 1.0 and traits.in_round(11).late_ruck == 0.5
    assert traits.in_round(12).offloads == 2.0
    assert set(traits.patterns()) == {"offloads", "late_ruck"} and Traits().patterns() == {}


def test_planted_patterns_come_from_a_file_and_are_measured(tmp_path):
    fixtures = [(1, "2026-03-05", "CBR", "PAR"), (2, "2026-03-12", "PAR", "CBR")]
    simulate.run(fixtures, 7, tmp_path / "out", {"PAR": {"opponent_ruck": 0.8}}, tmp_path / "key")
    key = json.loads((tmp_path / "key" / "patterns.json").read_text())
    assert [p["team_id"] for p in key["planted"]] == ["PAR"] and key["nothing_planted"] == ["CBR"]
    measured = key["planted"][0]["measured"]
    assert measured["planted"]["value"] > measured["other clubs"]["value"] + 0.4
    assert not (tmp_path / "out" / "answers").exists()


def test_pressure_and_skill_change_a_kick():
    clubs = make_clubs(7)
    match = Match(clubs["CBR"], clubs["PAR"], 5)

    def reach(boot, gap):
        match.boot[:] = boot
        match.P[:] = 90, 60
        match.P[6] = 30, 34
        match.P[20] = 30 + gap, 34
        return np.mean([match.aim(6, "Clearing")[0][0] for _ in range(300)]) - 30
    assert reach(1.3, 9) > reach(1.0, 9) + 5
    assert reach(1.15, 9) > reach(1.15, 0.5) + 2


def test_a_tell_shows_in_the_finished_files(tmp_path):
    tell = {"cue": "halfback stands deep", "choice": "kick", "chance": 0.7, "tackles": [2, 3, 4]}
    assert tell["cue"] in CUES and tell["choice"] in CHOICES
    fixtures = [(n, "2026-03-05", *pair) for n, pair in enumerate((("CBR", "PAR"), ("PAR", "CBR")), 1)]
    simulate.run(fixtures, 7, tmp_path, {"PAR": {"tells": [tell]}})
    key = json.loads((tmp_path / "answers" / "patterns.json").read_text())
    assert key["nothing_planted"] == ["CBR"]
    measured = key["tells"][0]["measured"]
    assert measured["while it holds"]["with_cue"]["rate"] > 0.4
    assert measured["while it holds"]["without_cue"]["rate"] < 0.15
    assert measured["other teams"]["with_cue"]["rate"] < 0.2
    late = measure_tell({**key["tells"][0], "rounds": [2, 2]}, visible_plays(tmp_path / "data"))
    assert late["while it does not hold"]["with_cue"]["plays"] > 0
    assert "tells" not in "".join(path.read_text() for path in (tmp_path / "data").glob("*.csv"))
