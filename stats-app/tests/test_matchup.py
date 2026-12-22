import sqlite3

from nrlstats import matchup
from nrlstats.matchup import Rated, mismatches
from nrlstats.queries import Filters


def rated(name, attack, defence, position="Lock"):
    stats = {key: (1.0, attack) for key in matchup.ATTACK}
    stats[matchup.DEFENCE] = (90.0, defence)
    return Rated(name, name, position, 10, stats)


def side(*players):
    return {position: [p for p in players if p.position == position] for position in matchup.STARTERS}


def test_strong_attack_at_weak_defence_is_a_mismatch():
    found = mismatches(side(rated("ours", 90, 50)), side(rated("theirs", 50, 10)))
    assert [(m.attacker.name, m.defender.name, m.score) for m in found] == [("ours", "theirs", 90)]


def test_even_or_unrated_players_are_not():
    assert mismatches(side(rated("ours", 50, 50)), side(rated("theirs", 50, 50))) == []
    unrated = Rated("new", "new", "Lock", 1, {})
    assert mismatches(side(unrated), side(rated("theirs", 50, 0))) == []
    assert mismatches(side(rated("ours", 100, 50)), side(unrated)) == []


def test_only_players_in_the_same_position_meet():
    assert mismatches(side(rated("ours", 100, 50)), side(rated("theirs", 50, 0, "Hooker"))) == []


def test_usual_sides_from_the_sample(sample):
    db = sqlite3.connect(sample["db"])
    db.row_factory = sqlite3.Row
    ours, theirs, attack, threats = matchup.compare(db, Filters(2026, 1, 27), "ash", "bnk", 3)
    swapped = matchup.compare(db, Filters(2026, 1, 27), "bnk", "ash", 3)
    db.close()
    assert swapped == (theirs, ours, threats, attack)
    for team in (ours, theirs):
        assert {position: len(players) for position, players in team.items()} == matchup.STARTERS
        ids = [player.player_id for players in team.values() for player in players]
        assert len(ids) == len(set(ids)) == 13
        assert all(0 <= p.attack <= 100 and 0 <= p.defence <= 100 for ps in team.values() for p in ps)
