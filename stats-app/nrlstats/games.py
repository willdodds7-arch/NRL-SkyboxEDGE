"""Finds what stands out in whole sets and games: how sets start and end, tempo, the bench,
and how far and fast players move. The rules are the ones in findings.py.
"""

from collections import defaultdict
from dataclasses import replace

from .actions import AREAS, JUST_CONCEDED, JUST_NOW, JUST_SCORED, MOVEMENT, OTHER_TIMES, PERIODS, RESTS, RESULTS, Average
from .findings import Finding, Search

GAME = 10  # a number that a game has only one of counts as this many plays, as games are what matter
CHANGES = ["1st", "2nd", "3rd", "4th", "5th", "6th", "7th", "8th"]
SETS = {
    "metres": Average("metres", "m gained a set", "", 4, "metres", counted="sets"),
    "plays": Average("plays", "plays a set", "", 0.4, "plays", counted="sets"),
    "wait": Average("wait", "s before the set started", "", 3, "seconds", counted="sets"),
    "tempo": Average("tempo", "s from one play to the next", "", 0.75, "seconds", counted="plays"),
    "passes": Average("passes", "passes a play", "", 0.2, "passes", counted="plays"),
    "across": Average("across", "m across the field a play", "", 2, "metres", counted="plays"),
}
BENCH = {
    "first": Average("first", "minutes before a starter’s first rest", "", 5, "minutes", whole=True, counted="starts"),
    "stint": Average("stint", "minutes a stint from the bench", "", 4, "minutes", counted="stints"),
    "when": Average("when", "minutes on the clock", "", 5, "minutes", whole=True, counted="changes"),
    "changes": Average("changes", "changes a game", "", 1, "changes", whole=True, counted="games"),
}
# One question for each, so rows can be grouped by it quickly.
ASK = {average.key: Finding(average=average) for average in [*SETS.values(), *BENCH.values(), *MOVEMENT]}
STARTED = Finding(dimension="start", is_share=True, of_sets=True)
ENDED = Finding(dimension="ended", is_share=True, of_sets=True)
CHANGED = Finding(dimension="period", is_share=True, of_sets=True)
ONLY_BY_SITUATION = {"wait", "first", "when"}
OWN_TYPE = {"Kick": "kick", "Error": "error"}  # sets that end this way have a play of this type
ENDS = ["Kick", "Try", "Error", "Touch", "Penalty", "The last tackle"]


def _band(value, edges, names):
    return next((name for edge, name in zip(edges, names) if value < edge), names[-1])


class GameSearch(Search):
    """Takes the same filters as Search, but only the team, the opponent and the rounds count."""

    def report(self, team):
        """{heading: findings} for one team."""
        tables = self._collect([*self._sets(), *self._bench(), *([] if self.against else self._movement())])
        parts = [
            ("What stands out from other teams", lambda: self._look(tables, team, "habit")),
            ("When it is different", lambda: self._look(tables, team, "split")),
            ("What has changed this season", lambda: self._look(tables, team, "change")),
            ("Players who stand out", lambda: [] if self.against else self._look_at_players(team)),
        ]
        self._teams.add(team)
        habits, splits, changes, players = self._after_all([search for _, search in parts])
        found = self._one_story(habits, splits, changes, players)
        return dict(zip((heading for heading, _ in parts), found))

    def trends(self, teams):
        """What stands out, for every team at once."""
        tables, self.trends_only = self._collect([*self._sets(), *self._bench(), *self._movement()]), True
        self._teams.update(teams)
        found = self._after_all([lambda: [f for team in teams for f in self._look(tables, team, "habit", closely=False)]])[0]
        self.trends_only = False
        return found

    # Each row is (question, team, match, {situation: value}, total, plays). When the question
    # is about shares, the total is the value that this one had.

    def _look(self, tables, team, kind, closely=True):
        found = []
        for question, situation, values in tables:
            if situation and not closely:
                continue
            if not situation and (kind == "split" or question.average and question.average.key in ONLY_BY_SITUATION):
                continue
            if kind == "split":
                turned = defaultdict(dict)
                for value, games in values.items():
                    for key, amount in games.items():
                        turned[key][value] = amount
                self._add_shifts(found, turned, lambda value, asked=question, name=situation: replace(asked, within=(name, value)))
                continue
            for value, games in values.items():
                asked = replace(question, within=(situation, value)) if situation else question
                ours, theirs = {}, {}
                for (who, match_id), amount in games.items():
                    self._merge(ours if self._is_subject(who, match_id, team) else theirs, match_id, amount)
                if kind == "habit":
                    self._add(found, kind, team, asked, ours, theirs)
                else:
                    self._add_change(found, team, asked, ours)
        return self._sorted(found)

    @staticmethod
    def _collect(rows):
        """[(question, situation or None, {its value: {(team, match): (total, plays)}})]."""
        asked, counts = {}, defaultdict(lambda: defaultdict(lambda: defaultdict(dict)))
        for question, team, match_id, situations, total, plays in rows:
            asked[id(question)] = question
            what = total if question.is_share else None
            for situation, where in [(None, None), *situations.items()]:
                if where is not None or situation is None:
                    cell = counts[id(question), situation][where][team, match_id]
                    old = cell.get(what, (0, 0))
                    cell[what] = old[0] + (plays if question.is_share else total), old[1] + plays
        tables = []
        for (number, situation), groups in counts.items():
            question = asked[number]
            if not question.is_share:
                tables.append((question, situation, {where: {key: cell[None] for key, cell in games.items()}
                                                     for where, games in groups.items()}))
                continue
            for value in {value for games in groups.values() for cell in games.values() for value in cell}:
                tables.append((replace(question, value=value), situation, {where: {
                    key: (cell.get(value, (0, 0))[0], sum(n for _, n in cell.values())) for key, cell in games.items()}
                    for where, games in groups.items()}))
        return tables

    def _sets(self):
        """How each set and play went. A set restart begins the tackle count again, so it is a set of its own."""
        passes = dict(self.db.execute("SELECT play_id, COUNT(*) FROM play_actions WHERE type = 'pass' GROUP BY 1").fetchall())
        info = {row["match_id"]: row for row in self.db.execute("SELECT * FROM matches").fetchall()}
        sets, before = [], None
        for play in self.db.execute("SELECT * FROM plays ORDER BY match_id, number"):
            if play["match_id"] in self.sides:
                if not (before and all(before[key] == play[key] for key in ("match_id", "set_number", "set_start", "team_id"))):
                    sets.append([])
                sets[-1].append(play)
            before = play
        for number, plays in enumerate(sets):
            first, last = plays[0], plays[-1]
            if first["set_start"] is None:
                continue
            match_id, team, match = first["match_id"], first["team_id"], info[first["match_id"]]
            home = team == match["home_team_id"]
            rest = match["home_rest"] if home else match["away_rest"]
            whole = {"venue": "Home" if home else "Away", "weather": match["weather"],
                     "rest": rest and _band(rest, (7, 9), RESTS)}
            when = {**whole, "start": first["set_start"], **self._moment(first)}
            yield STARTED, team, match_id, {"period": when["period"], "score": when["score"]}, first["set_start"], 1
            following = sets[number + 1][0] if number + 1 < len(sets) else None
            again = following and (following["match_id"], following["set_number"]) == (match_id, first["set_number"])
            if last["result"] and not again:
                yield ENDED, team, match_id, when, ENDS[-1] if last["result"] == "Tackle" else last["result"], 1
            if last["end_x"] is not None and first["x"] is not None:
                yield ASK["metres"], team, match_id, when, min(100, last["end_x"]) - first["x"], 1
            yield ASK["plays"], team, match_id, when, len(plays), 1
            earlier = sets[number - 1][-1] if number else None
            if earlier and earlier["match_id"] == match_id and earlier["end_clock"] is not None and first["set_start"] != "Set restart":
                gap = first["clock"] - earlier["end_clock"]
                if 0 <= gap <= 180 and _band(first["clock"], (2400,), ("1", "2")) == _band(earlier["clock"], (2400,), ("1", "2")):
                    yield ASK["wait"], team, match_id, {"start": when["start"]}, gap, 1
            for play, after in zip(plays, [*plays[1:], None]):
                here = {**when, **self._moment(play), "tackle": None if play["tackle"] is None else str(play["tackle"])}
                if after:
                    yield ASK["tempo"], team, match_id, here, after["clock"] - play["clock"], 1
                if play["result"] != "Kick" or play["play_id"] in passes:
                    yield ASK["passes"], team, match_id, here, passes.get(play["play_id"], 0), 1
                if play["result"] == "Tackle" and None not in (play["y"], play["end_y"]):
                    yield ASK["across"], team, match_id, here, abs(play["end_y"] - play["y"]), 1

    @staticmethod
    def _moment(play):
        score = None
        if play["score_for"] is not None and play["score_against"] is not None:
            ahead = play["score_for"] - play["score_against"]
            score = "Leading" if ahead > 0 else "Trailing" if ahead else "Level"
        recent = OTHER_TIMES
        if play["since_try"] is not None and play["since_try"] <= JUST_NOW:
            recent = JUST_SCORED if play["last_try_by"] == play["team_id"] else JUST_CONCEDED
        return {"recent": recent, "period": _band(play["clock"], (1200, 2400, 3600), PERIODS), "score": score,
                "area": None if play["x"] is None else _band(play["x"], (20, 40, 60, 80, 100), AREAS)}

    def _spells(self):
        """Each spell on the field, with its team and the position its player had that day."""
        return [row for row in self.db.execute(
            "SELECT s.*, t.team_id, t.position FROM spells s JOIN player_match_stats t USING (match_id, player_id)"
            " ORDER BY s.match_id, t.team_id, s.seconds_on") if row["match_id"] in self.sides]

    def _bench(self):
        """When each change is made, and how long players stay on. Time in the sin bin is not a rest."""
        changes = defaultdict(list)
        spells = self._spells()
        binned = {(row["match_id"], row["player_id"]) for row in spells if row["ended_by"] == "sin bin"}
        for spell in spells:
            key = spell["team_id"], spell["match_id"]
            changes[key]  # a team that made none still counts
            if (spell["match_id"], spell["player_id"]) in binned:
                continue
            minutes = (spell["seconds_off"] - spell["seconds_on"]) / 60
            if spell["seconds_on"]:
                changes[key].append(spell["seconds_on"])
                if spell["position"] == "Interchange":
                    yield ASK["stint"], *key, {}, minutes, 1
            elif spell["position"] != "Interchange":
                yield ASK["first"], *key, {"position": spell["position"]}, GAME * minutes, GAME
        for key, times in changes.items():
            yield ASK["changes"], *key, {}, GAME * len(times), GAME
            for name, seconds in zip(CHANGES, sorted(times)):
                yield ASK["when"], *key, {"change": name}, GAME * seconds / 60, GAME
            for seconds in times:
                yield CHANGED, *key, {}, _band(seconds, (1200, 2400, 3600), PERIODS), 1

    def _movement(self, players=False):
        """From GPS or tracking, for each player and game."""
        for average in MOVEMENT:
            total, per = average.sql
            for row in self.db.execute(
                    f"SELECT team_id, match_id, player_id, position, {total}, {per} FROM player_match_stats"
                    f" WHERE {total} IS NOT NULL AND minutes > 0").fetchall():
                if row[1] in self.sides:
                    team, match_id, player, position, amount, n = row
                    yield (average, team, match_id, player, position, amount, n) if players else (
                        ASK[average.key], team, match_id, {}, amount, n)

    def _look_at_players(self, team):
        """Each player against others in the same position, and against their own earlier games."""
        rows = list(self._movement(players=True))
        for spell in self._spells():
            if not spell["seconds_on"] and spell["ended_by"] != "sin bin":
                minutes = (spell["seconds_off"] - spell["seconds_on"]) / 60
                rows.append((BENCH["first"], spell["team_id"], spell["match_id"], spell["player_id"], spell["position"],
                             GAME * minutes, GAME))
        found = []
        places = defaultdict(lambda: defaultdict(dict))
        players, games = defaultdict(lambda: defaultdict(dict)), defaultdict(dict)
        peers = defaultdict(lambda: defaultdict(dict))
        for average, who, match_id, player, position, amount, n in rows:
            target = players[average, player, position] if who == team else places[average, position]
            self._merge(target[who, match_id], "", (amount, n))
            if who == team:
                self._merge(games[average, player], match_id, (amount, n))
            else:
                self._merge(peers[average, position][player], "", (amount, n))
        for (average, player, position), tables in players.items():
            self._add_player(found, team, Finding(average=average, player=player), position,
                             {**places[average, position], **tables}, peers[average, position].values())
        for (average, player), played in games.items():
            self._add_change(found, team, Finding(average=average, player=player), played)
        return self._sorted(found)

    def _which_plays(self, finding, touches):
        return None  # sets and stints are not plays, so there is no overlap to look for

    def links(self, finding):
        """Filters for the plays in the two groups. Mostly these are runs, as nearly every set has one."""
        if finding.average and finding.average.key not in SETS or finding.of_sets and finding.dimension == "period":
            return None, None  # about the bench or movement, not about plays
        plain, focus = finding, {}
        if finding.dimension == "ended" and finding.value in OWN_TYPE:
            focus = {"type": OWN_TYPE[finding.value], "at": "start"}
        if focus or finding.dimension == "ended" and finding.value not in RESULTS:
            plain = replace(plain, dimension=None, value=None)
        if finding.within and finding.within[0] not in self.dimensions:
            plain = replace(finding, within=None)
        if plain.dimension not in self.dimensions:
            plain = replace(plain, dimension=None, value=None)
        return tuple({**changes, **focus} for changes in super().links(plain))

