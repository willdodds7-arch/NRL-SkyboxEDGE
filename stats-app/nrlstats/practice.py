"""Practice mode: an opponent's play as it ran, for someone to defend against.

This gathers a play for static/practice.js, which runs it, moves the defender being
controlled and marks what they did. The attack follows the path it took on the day,
so it does not change its mind when the defender does something different.
"""

from pathlib import Path

from . import explorer, looks, motion

BACK = 1  # the jersey that stands behind the line, for a kick nobody caught


def scenario(db, play_id):
    """Everything needed to run a play, or None if it did not start from dummy half with places recorded."""
    play = explorer.play(db, play_id)
    if not play:
        return None
    actions = [dict(action) for action in explorer.play_actions(db, play_id)]
    first = motion.starts([play], actions).get(play_id)
    if not first:
        return None
    men = {row["player_id"]: row for row in db.execute(
        "SELECT s.player_id, s.team_id, s.jersey, s.position, n.name FROM player_match_stats s JOIN players n USING (player_id)"
        " WHERE s.match_id = ?", [play["match_id"]])}
    for action in actions:
        for key, column in (("by", "player_id"), ("to", "other_player_id")):
            action[key] = men[action[column]]["jersey"] if action[column] in men else None
    path = Path(db.execute("PRAGMA database_list").fetchone()[2])
    moves = motion.recorded(path, play_id)
    if moves:
        moves.kick = _kick(actions, play["team_id"], first["clock"])
    else:
        stood = db.execute("SELECT attack, defence FROM formations WHERE play_id = ?", [play_id]).fetchone()
        ours = [action for action in actions if action["type"] == "tackle" or action["team_id"] == play["team_id"]]
        moves = motion.rebuild(ours, looks.unpack(stood["attack"]), looks.unpack(stood["defence"])) if stood else None
    if not moves or not moves.attack or not moves.defence:
        return None

    def side(paths, ours):
        people = {man["jersey"]: man for man in men.values() if (man["team_id"] == play["team_id"]) == ours}
        return {jersey: {"name": people[jersey]["name"] if jersey in people else str(jersey),
                         "position": people[jersey]["position"] if jersey in people else None,
                         "path": _short(path)} for jersey, path in sorted(paths.items())}

    return {"play_id": play_id, "hz": motion.HZ, "lead": moves.left, "recorded": moves.recorded,
            "attack": side(moves.attack, True), "defence": side(moves.defence, False), "ball": _short(moves.ball),
            "holder": moves.holder, "kick": moves.kick and _short([moves.kick])[0],
            "tackle": play["tackle"], "result": play["result"], "you": _suggested(actions, moves)}


def _kick(actions, team_id, left):
    """The last kick in the shape Motion keeps it, from a play whose times were recorded."""
    kicks = [action for action in actions if action["type"] == "kick" and action["team_id"] == team_id
             and None not in (action["clock"], action["seconds"], action["end_x"], action["end_y"])]
    if not kicks:
        return None
    begun = kicks[-1]["clock"] - left
    return begun, begun + kicks[-1]["seconds"], kicks[-1]["end_x"], kicks[-1]["end_y"]


def _suggested(actions, moves):
    """The defender with the job on this play: whoever caught the kick, or first got a hand on the last runner."""
    caught = [action["to"] for action in actions if action["type"] == "kick" and action["outcome"] == "Caught"]
    runner = next((action["by"] for action in reversed(actions) if action["type"] == "run"), None)
    tackled = [action["by"] for action in actions if action["type"] == "tackle" and action["to"] == runner]
    for jersey in [*(caught or tackled), BACK if moves.kick else None]:
        if jersey in moves.defence:
            return jersey
    end = moves.ball[-1]
    return min(moves.defence, key=lambda jersey: (moves.defence[jersey][-1][0] - end[0]) ** 2 + (moves.defence[jersey][-1][1] - end[1]) ** 2)


def _short(path):
    return [[round(value, 1) for value in spot] for spot in path]
