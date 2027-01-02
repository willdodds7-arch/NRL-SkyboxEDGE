"""Write made-up play-by-play data for four clubs in the import format.

The club names are real, as placeholders. Everything else is invented: players,
fixtures, results and every play. Each club is given random habits, such as a
favourite side, so the explorer has something to find. They say nothing about
the real clubs. Three clubs also have a planted tell, listed in TELLS, for the
Anti-strat pages to find, and one has none. Player statistics are added up from the plays, so all pages agree.
"""

import csv
import json
import random
from datetime import date, timedelta
from pathlib import Path

from .importer import FILES
from .looks import call_of, pack
from .sample import FIRST_NAMES, LINE_UP, SURNAME_ENDS, SURNAME_STARTS

CLUBS = [("Raiders", "CBR", "#7ab800"), ("Dragons", "SGI", "#d5002b"),
         ("Eels", "PAR", "#0a5ec2"), ("Tigers", "WST", "#f57600")]
ROUNDS = 12
SEASON, OPENING_DAY = 2026, date(2026, 3, 5)
HALF = 2400

# Jerseys by where they defend. An attack down its left meets a right-side defence.
RIGHT, MIDDLE, LEFT = (2, 3, 12, 7), (8, 9, 10, 13), (5, 4, 11, 6)
FORWARDS = (8, 10, 11, 12, 13)
# (minute, jersey going off, jersey coming on)
CHANGES = [(23, 8, 14), (27, 10, 15), (34, 13, 16), (48, 14, 8), (53, 15, 10), (58, 16, 13), (62, 11, 17)]
# (who moves, how far back and across, what it gives away, the last round it is seen in)
TELLS = {"raiders": (7, 0, 7, "right", ROUNDS), "dragons": (6, 5, 0, "attack", ROUNDS), "eels": (1, 0, -8, "left", 7)}
# Where each jersey lines up: metres back from the ruck, then a place across the field or beside the ruck.
LINE = {5: (8, 5), 4: (8, 13), 11: (7, 21), 12: (7, 47), 3: (8, 55), 2: (8, 63)}
BESIDE = {9: (0.5, 0), 8: (5, -4), 10: (5, 4), 13: (6, 8), 6: (8, -9), 7: (8, 9), 1: (13, 1)}
CLEAN = {"Caught", "Passed", "Tackled"}


def _habits(rng):
    left = rng.uniform(0.3, 0.7)
    return {
        "left": left,  # share of wide plays that go left
        "wide": rng.uniform(0.28, 0.48),
        "kicks": {"Bomb": rng.uniform(1, 4), "Grubber": rng.uniform(1, 4),
                  "Crossfield": rng.uniform(0.5, 3), "Chip": 0.4},
        "kick_left": min(0.8, max(0.2, left + rng.uniform(-0.2, 0.2))),
        "ruck": rng.uniform(3.2, 3.7),  # seconds its own play-the-balls take
        "wrestle": rng.uniform(-0.15, 0.3),  # seconds it adds to opponents'
        "tiring": rng.uniform(0.2, 1.1),  # how much its players fade
        "hands": rng.uniform(0.8, 1.25),
        "weak_side": rng.choice([RIGHT, LEFT]),
        "defence": rng.uniform(0.9, 1.15),
    }


class _Match:
    def __init__(self, rng, match_id, home, away, squads, habits):
        self.rng, self.match_id, self.habits, self.squads = rng, match_id, habits, squads
        self.home, self.away = home, away
        self.plays, self.actions, self.spells, self.formations = [], [], [], []
        self.score = {home: 0, away: 0}
        self.goals = {home: [0, 0], away: [0, 0]}
        self.clock, self.sets = 0, 0
        self.field = {team: {jersey: jersey for jersey in range(1, 14)} for team in (home, away)}
        self.came_on = {(team, jersey): 0 for team in (home, away) for jersey in range(1, 14)}
        self.changes = {team: [(m * 60 + rng.randint(-120, 120), off, on) for m, off, on in CHANGES]
                        for team in (home, away)}
        self.efforts = {}
        # Drawn apart, so that adding distances left every play as it was.
        self.space, self.stance = random.Random(match_id), random.Random(f"{match_id} stance")

    # --- people -----------------------------------------------------------

    def person(self, team, jersey):
        return self.squads[team][jersey]["player_id"]

    def on(self, team, slot):
        return self.field[team][slot]

    def interchange(self):
        for team, waiting in self.changes.items():
            while waiting and waiting[0][0] <= self.clock:
                _, off, on = waiting.pop(0)
                slot = next(slot for slot, jersey in self.field[team].items() if jersey == off)
                self.end_spell(team, off)
                self.field[team][slot] = on
                self.came_on[team, on] = self.clock

    def end_spell(self, team, jersey):
        self.spells.append({"match_id": self.match_id, "player_id": self.person(team, jersey),
                            "seconds_on": self.came_on.pop((team, jersey)), "seconds_off": min(self.clock, 2 * HALF)})

    def tired(self, team, jersey):
        """0 when fresh, about 1 after a long, busy spell."""
        spell = (self.clock - self.came_on[team, jersey]) / 60
        recent = [t for t in self.efforts.get((team, jersey), []) if t > self.clock - 600]
        long_spell = min(1, spell / (70 if jersey not in (*FORWARDS, 14, 15, 16, 17) else 38))
        return min(1.4, 0.55 * long_spell + 0.07 * len(recent)) * self.habits[team]["tiring"]

    def work(self, team, jersey):
        self.efforts.setdefault((team, jersey), []).append(self.clock)

    # --- one play ---------------------------------------------------------

    def act(self, type_, team, jersey, start, end=None, other=None, **more):
        self.moves.append({
            "type": type_, "team_id": team, "player_id": self.person(team, jersey),
            "other_player_id": self.person(*other) if other else None,
            "x": round(start[0], 1), "y": round(start[1], 1),
            "end_x": round(end[0], 1) if end else None, "end_y": round(end[1], 1) if end else None, **more,
        })
        move = self.moves[-1]
        if type_ in ("pass", "kick", "error") and more.get("kind") != "Dummy half":
            self.nearest(move, team, start)
        return move

    def nearest(self, move, team, at):
        """The closest defender, in keeping with how many were close."""
        defence = self.away if team == self.home else self.home
        rush = self.habits[defence]["rush"]
        low, high = {0: (6.2, 14), 1: (2.6, 6), 2: (1.2, 3.4)}.get(move["defenders"] or 0, (0.3, 1.5))
        if move.get("contact") in ("One", "Two or more"):
            low, high = 0, 0.6
        side = RIGHT if at[1] < 22 else LEFT if at[1] > 46 else MIDDLE
        jersey = self.on(defence, self.space.choices(side, (4, 3, 5, 5)[:len(side)])[0])
        move["closest"] = round(self.space.uniform(low, high) / rush, 1)
        move["closest_player_id"] = self.person(defence, jersey)

    def error(self, team, jersey, kind, at, defenders, contact, reason):
        self.act("error", team, jersey, at, kind=kind, defenders=defenders, contact=contact,
                 reason=reason, reason_by="tagger")

    def line_up(self, team, start, play_id):
        """Where everyone stood just before the ball left dummy half."""
        rng, (x, y) = self.stance, start
        call = call_of(y, [move for move in self.moves if move["team_id"] == team and move["type"] in ("pass", "run", "kick")])
        if not call:
            return
        men = {jersey: [x - back, across] for jersey, (back, across) in LINE.items()}
        men |= {jersey: [x - back, y + aside] for jersey, (back, aside) in BESIDE.items()}
        who, back, across, gives_away, until = TELLS.get(team, (1, 0, 0, None, 0))
        if int(self.match_id.split("-r")[1][:2]) <= until and rng.random() < (0.65 if call == gives_away else 0.07):
            men[who][0] -= back
            men[who][1] += across
        if rng.random() < (0.5 if call == "right" else 0.15):  # every club does this, so it is no tell
            men[8][1] += 9
        # The defence faces the other way, so its left and right are swapped.
        across = {n: 68 - LINE[n][1] if n in LINE else y - BESIDE[n][1] for n in range(1, 14)}
        defence = {n: [min(100, x + 10) + (6 if n == 1 else 0), across[n]] for n in across}

        def settle(spots, side):
            return pack({self.on(side, jersey): (max(-9, spot[0] + rng.gauss(0, 0.5)), min(67, max(1, spot[1] + rng.gauss(0, 0.8))))
                         for jersey, spot in spots.items()})
        self.formations.append({"play_id": play_id, "attack": settle(men, team),
                                "defence": settle(defence, self.away if team == self.home else self.home)})

    def finish(self, team, start, end, tackle, set_start, result, line_break=False, takes=12):
        other = self.away if team == self.home else self.home
        play_id = f"{self.match_id}-{len(self.plays) + 1:03d}"
        self.plays.append({
            "play_id": play_id, "match_id": self.match_id, "number": len(self.plays) + 1, "team_id": team,
            "clock": self.clock, "score_for": self.before[team], "score_against": self.before[other],
            "set_number": self.sets, "set_start": set_start, "tackle": tackle,
            "x": round(start[0], 1), "y": round(start[1], 1), "end_x": round(end[0], 1), "end_y": round(end[1], 1),
            "result": result, "line_break": int(line_break),
        })
        self.line_up(team, start, play_id)
        for number, move in enumerate(self.moves, start=1):
            self.actions.append({**move, "play_id": play_id, "number": number})
        self.clock += takes
        self.before = dict(self.score)
        self.interchange()

    def tacklers(self, defence, y, count):
        side = RIGHT if y < 22 else LEFT if y > 46 else MIDDLE
        chosen = [self.on(defence, slot) for slot in side]
        near = [self.on(defence, slot) for slot in (MIDDLE if side is not MIDDLE else (11, 12))]
        pool = chosen + self.rng.sample(near, 2)
        weights = [3] * len(chosen) + [2] * 2
        picked = []
        while len(picked) < count:
            jersey = self.rng.choices(pool, weights)[0]
            if jersey not in picked:
                picked.append(jersey)
        return side, picked

    def carry(self, attack, defence, jersey, at, tackle, set_start, start, kind, quick):
        """A run and everything that ends it. Returns what happens next."""
        rng, habits = self.rng, self.habits
        x, y = at
        tired = self.tired(attack, jersey)
        side, group = self.tacklers(defence, y, rng.choices([1, 2, 3], [2, 5, 4])[0])
        gain = rng.gauss(9.2 - 1.8 * tired + 1.6 * quick, 3.2) + (6 if kind == "Kick return" else 0)
        end = [x + max(1, gain), min(66, max(2, y + rng.gauss(0, 3)))]
        soft = 1.35 if side is habits[defence]["weak_side"] else 1
        missed = [d for d in group if rng.random() < 0.07 * soft * (0.7 + 1.1 * self.tired(defence, d)) * habits[defence]["defence"]]
        broke = bool(missed) and rng.random() < (0.17 if len(missed) < 2 else 0.4) * soft
        dropped = not broke and rng.random() < 0.012 * habits[attack]["hands"] * (0.6 + 2.2 * tired) * (1.6 if len(group) > 2 else 0.8)
        if broke:
            end[0] += rng.expovariate(1 / 17)
        touch = not broke and (y < 9 or y > 59) and rng.random() < 0.035
        if touch:
            end[1] = 0 if y < 34 else 68
        near_line = end[0] >= 100
        if near_line and not broke and rng.random() < 0.72:
            end[0], near_line = rng.uniform(97, 99.6), False
        end[0] = min(end[0], 103) if near_line else min(end[0], 99.6)
        outcome = ("Error" if dropped else "Try" if near_line else "Line break" if broke
                   else "Touch" if touch else "Tackled")
        run = self.act("run", attack, jersey, at, end, kind=kind, outcome=outcome, defenders=len(group))
        self.work(attack, jersey)
        for defender in group:
            if defender in missed or not (near_line or touch):
                self.act("tackle", defence, defender, end, other=(attack, jersey),
                         outcome="Missed" if defender in missed else "Made")
                self.work(defence, defender)
        done = dict(line_break=broke, takes=rng.randint(9, 14))
        if dropped:
            contact = "One" if len(group) == 1 else "Two or more"
            self.error(attack, jersey, "Knock-on in contact", end, len(group), contact,
                       rng.choices(["In the tackle", "Unforced", "Wet ball", "Unclear"], [6, 1, 1, 1])[0])
            self.finish(attack, start, end, tackle, set_start, "Error", takes=55)
            return "turnover", end, "Error"
        if near_line:
            self.score_try(attack)
            self.finish(attack, start, end, tackle, set_start, "Try", broke, takes=150)
            return "try", end, None
        if touch:
            self.finish(attack, start, end, tackle, set_start, "Touch", takes=45)
            return "turnover", end, "Scrum"
        if rng.random() < 0.022:
            kind = rng.choices(["Ruck infringement", "Holding down", "High tackle", "Offside"], [4, 3, 3, 3])[0]
            self.act("penalty", defence, group[0], end, kind=kind)
            run["outcome"] = "Penalty"
            self.finish(attack, start, end, tackle, set_start, "Penalty", broke, takes=45)
            return "penalty", end, "Penalty"
        seconds = (habits[attack]["ruck"] + habits[defence]["wrestle"] + 0.3 * (len(group) - 2) + 0.75 * (tired - 0.4)
                   - 0.05 * (gain - 9) - (0.8 if broke else 0) + rng.gauss(0, 0.5))
        seconds = round(min(8, max(1.6, seconds)), 1)
        self.act("ruck", attack, jersey, end, seconds=seconds, defenders=len(group))
        self.finish(attack, start, end, tackle, set_start, "Tackle", **done)
        return "next", end, seconds

    def score_try(self, team):
        self.score[team] += 4
        self.goals[team][1] += 1
        if self.rng.random() < 0.76:
            self.score[team] += 2
            self.goals[team][0] += 1

    def throw(self, attack, receiver, passer, at, to, kind, defenders):
        """One pass. Returns whether it was caught."""
        rng = self.rng
        far = abs(to[1] - at[1])
        risk = 0.006 * self.habits[attack]["hands"] * (0.5 + 1.8 * self.tired(attack, receiver)) \
            * (1 + far / 9) * (1 + 0.9 * defenders)
        fate = rng.random()
        outcome = "Dropped" if fate < risk else "Forward" if fate < risk * 1.12 else \
            "Intercepted" if fate < risk * 1.2 and far > 10 else "Caught"
        self.act("pass", attack, passer, at, to, (attack, receiver), kind=kind, outcome=outcome, defenders=defenders)
        if outcome == "Dropped":
            reason = "Pressure" if defenders >= 2 else "Bad pass" if far > 14 else "Unforced"
            self.error(attack, receiver, "Knock-on from a pass", to, defenders,
                       rng.choices(["None", "One"], [4, 1 + defenders])[0],
                       rng.choices([reason, "Wet ball", "Unclear"], [7, 1, 1])[0])
        elif outcome == "Forward":
            self.error(attack, passer, "Forward pass", at, defenders, "None", "Bad pass")
        return outcome == "Caught"

    def play(self, attack, defence, start, tackle, set_start, quick):
        rng, habit = self.rng, self.habits[attack]
        x, y = start
        self.moves = []
        if tackle == 1 and set_start in ("Kick return", "Kick-off"):
            runner = self.on(attack, rng.choices([1, 2, 5, 8, 10], [5, 2, 2, 2, 2] if set_start == "Kick return" else [1, 1, 1, 4, 4])[0])
            return self.carry(attack, defence, runner, start, tackle, set_start, start, "Kick return", 0)
        if (tackle == 6 and rng.random() < (0.93 if x < 88 else 0.75)) or (tackle == 5 and rng.random() < 0.12):
            return self.kick(attack, defence, start, tackle, set_start)
        hooker = self.on(attack, 9)
        if rng.random() < 0.13 + 0.12 * quick:
            runner = self.on(attack, rng.choices([9, 1, 2, 5], [5, 2, 1, 1])[0])
            return self.carry(attack, defence, runner, start, tackle, set_start, start, "Dummy-half run", quick)
        wide = rng.random() < habit["wide"] * (1.35 if x > 60 else 0.8)
        left = rng.random() < habit["left"]
        way = -1 if left else 1
        if not wide:
            runner = self.on(attack, rng.choice(FORWARDS))
            to = (max(0.5, x - rng.uniform(1, 4)), min(64, max(4, y + rng.choice([-1, 1]) * rng.uniform(4, 11))))
            if not self.throw(attack, runner, hooker, start, to, "Dummy half", rng.choices([0, 1], [3, 1])[0]):
                self.finish(attack, start, to, tackle, set_start, "Error", takes=55)
                return "turnover", to, "Error"
            return self.carry(attack, defence, runner, to, tackle, set_start, start, "Hit-up", quick)
        # A shift: hooker to a half, then one or two passes towards the chosen edge.
        half = self.on(attack, 6 if left else 7)
        spots = [(max(0.5, x - rng.uniform(3, 6)), min(60, max(8, y + way * rng.uniform(7, 13))))]
        chain = [(hooker, half, "Dummy half")]
        edge = [11, 4, 5] if left else [12, 3, 2]
        for slot in ([edge[0]], [1, edge[1]], [edge[1]], [1, edge[2]], [])[rng.choices(range(5), [4, 3, 2, 3, 3])[0]]:
            last = spots[-1]
            step = rng.uniform(6, 13) if rng.random() < 0.7 else rng.uniform(14, 21)
            kind = "Cut-out" if step > 14 and rng.random() < 0.6 else "Long" if step > 11 else "Short"
            chain.append((chain[-1][1], self.on(attack, slot), kind))
            spots.append((max(0.5, last[0] - rng.uniform(0, 2.5)), min(65, max(3, last[1] + way * step))))
        at = start
        for (passer, receiver, kind), to in zip(chain, spots):
            if passer == receiver:
                continue
            if not self.throw(attack, receiver, passer, at, to, kind, rng.choices([0, 1, 2], [4, 3, 2])[0]):
                self.finish(attack, start, to, tackle, set_start, "Error", takes=55)
                return "turnover", to, "Error"
            at = to
        return self.carry(attack, defence, receiver, at, tackle, set_start, start,
                          "Edge run" if at[1] < 20 or at[1] > 48 else "Support run", quick)

    def kick(self, attack, defence, start, tackle, set_start):
        rng, habit = self.rng, self.habits[attack]
        kicker, hooker = self.on(attack, 7 if rng.random() < 0.75 else 6), self.on(attack, 9)
        at = (max(0.5, start[0] - rng.uniform(5, 9)), min(60, max(8, start[1] + rng.uniform(-9, 9))))
        if not self.throw(attack, kicker, hooker, start, at, "Dummy half", 0):
            self.finish(attack, start, at, tackle, set_start, "Error", takes=55)
            return "turnover", at, "Error"
        x, y = at
        left = rng.random() < habit["kick_left"]
        pressure = rng.choices([0, 1, 2], [4, 4, 2])[0]
        if x < 52:
            kind = "40/20 attempt" if 22 < x < 40 and rng.random() < 0.09 else "Clearing"
            to = [x + rng.gauss(48, 7) - 3 * pressure, rng.uniform(6, 24) if left else rng.uniform(44, 62)]
            hang = rng.gauss(3.3, 0.4)
        else:
            kind = rng.choices(list(habit["kicks"]), list(habit["kicks"].values()))[0]
            depth = {"Bomb": 95, "Grubber": 101, "Crossfield": 97, "Chip": x + 16}[kind]
            wide = {"Crossfield": 5}.get(kind, 15)
            to = [min(107, max(x + 8, rng.gauss(depth - pressure, 4))), min(66, max(2, rng.gauss(wide if left else 68 - wide, 6)))]
            hang = {"Bomb": rng.gauss(4.1, 0.4), "Grubber": rng.gauss(1.4, 0.3), "Crossfield": rng.gauss(2.8, 0.4), "Chip": 1.9}[kind]
        full, wing = self.on(defence, 1), self.on(defence, 2 if to[1] < 34 else 5)
        catcher = wing if to[1] < 16 or to[1] > 52 else full
        chaser = self.on(attack, (5 if to[1] < 34 else 2) if rng.random() < 0.7 else (4 if to[1] < 34 else 3))
        roll, side = rng.random(), 0 if to[1] < 34 else 68
        if kind == "40/20 attempt" and roll < 0.35:
            to = [rng.uniform(80, 90), side]
            fate = "40/20"
        elif kind in ("Clearing", "40/20 attempt"):
            fate = "Dead" if to[0] > 104 else "Touch" if roll < 0.12 else "Caught"
            to = [min(to[0], 109), side if fate == "Touch" else to[1]]
        elif to[0] >= 105 and roll < 0.7:
            to[0], fate = 109, "Dead"
        else:
            good = 1.25 if pressure == 0 else 0.8
            table = {"Bomb": (0.05, 0.07, 0.05, 0.14), "Grubber": (0.10, 0.03, 0.32, 0.05),
                     "Crossfield": (0.13, 0.08, 0.05, 0.09), "Chip": (0.06, 0.14, 0.04, 0.08)}[kind]
            fates = ["Try", "Regathered", "Forced drop-out", "Knocked on by them"]
            weights = [chance * good for chance in table]
            fate = rng.choices([*fates, "Caught"], [*weights, 1 - sum(weights)])[0]
            if fate == "Try":
                to[0] = max(100.5, to[0])
            elif fate != "Forced drop-out":
                to[0] = min(to[0], 99)
        other = {"Try": (attack, chaser), "Regathered": (attack, chaser), "40/20": None, "Touch": None, "Dead": None}.get(fate, (defence, catcher))
        self.act("kick", attack, kicker, at, to, other, kind=kind, outcome=fate, seconds=round(max(0.8, hang), 1), defenders=pressure)
        if fate == "Knocked on by them":
            self.error(defence, catcher, "Knock-on from a kick", to, 2 if hang > 3 else 1, "One", "Pressure")
        if fate == "Try":
            self.score_try(attack)
        self.finish(attack, start, to, tackle, set_start, "Try" if fate == "Try" else "Kick",
                    takes={"Try": 150, "Dead": 40, "Touch": 40, "Forced drop-out": 45}.get(fate, 12))
        return {
            "Try": ("try", to, None), "Regathered": ("again", to, "Kick return"),
            "Forced drop-out": ("again", [rng.uniform(52, 62), 34], "Drop-out"),
            "Knocked on by them": ("again", to, "Error"), "40/20": ("again", [to[0], 20 if side == 0 else 48], "40/20"),
            "Dead": ("turnover", [80, 34], "20 m tap"), "Touch": ("turnover", [to[0], 15 if side == 0 else 53], "Scrum"),
        }.get(fate, ("turnover", to, "Kick return"))

    # --- the match --------------------------------------------------------

    def run(self):
        rng = self.rng
        for half, first in ((0, self.home), (1, self.away)):
            self.clock = max(self.clock, half * HALF)
            attack, start, set_start = first, [rng.uniform(4, 16), rng.uniform(15, 53)], "Kick-off"
            self.before = dict(self.score)
            while self.clock < (half + 1) * HALF:
                defence = self.away if attack == self.home else self.home
                self.sets += 1
                quick, tackle = 0, 1
                while True:
                    what, end, detail = self.play(attack, defence, start, tackle, set_start, quick)
                    if what != "next":
                        break
                    start, quick, tackle = end, 1 if detail < 3 else 0 if detail < 4 else -0.6, tackle + 1
                    if tackle > 6 or self.clock >= (half + 1) * HALF:
                        what, detail = "turnover", "Handover"
                        break
                if what == "try":  # the team that conceded kicks off to the scorers
                    start, set_start = [rng.uniform(4, 16), rng.uniform(15, 53)], "Kick-off"
                elif what == "turnover":
                    attack, set_start = defence, detail
                    start = [min(96, max(3, 100 - end[0])), min(62, max(6, 68 - end[1]))]
                else:
                    set_start = detail
                    gain = 24 if what == "penalty" else 0
                    start = [min(90, end[0] + gain), min(58, max(10, end[1]))]
        for team, jersey in list(self.came_on):
            self.end_spell(team, jersey)
        return self


def _stats(game, squads):
    """Each player's match statistics, added up from the plays."""
    lines = {}
    for team in (game.home, game.away):
        for jersey, player in squads[team].items():
            lines[player["player_id"]] = {
                "match_id": game.match_id, "player_id": player["player_id"], "team_id": team, "jersey": jersey,
                "position": LINE_UP[jersey - 1] if jersey <= 13 else "Interchange",
                **dict.fromkeys(["tries", "goals", "goal_attempts", "field_goals", "two_point_field_goals", "try_assists",
                                 "line_breaks", "line_break_assists", "tackle_breaks", "offloads", "runs",
                                 "forced_dropouts", "tackles", "missed_tackles", "errors", "penalties_conceded"], 0),
                "run_metres": 0.0, "kick_metres": 0.0,
                "minutes": round(sum(s["seconds_off"] - s["seconds_on"] for s in game.spells
                                     if s["player_id"] == player["player_id"]) / 60),
            }
        kicker = lines[squads[team][7]["player_id"]]
        kicker["goals"], kicker["goal_attempts"] = game.goals[team]
    play_x = {play["play_id"]: play["x"] for play in game.plays}
    passer = {}
    for move in game.actions:
        line, outcome = lines[move["player_id"]], move["outcome"] if "outcome" in move else None
        kind = move["type"]
        if kind == "pass":
            passer[move["play_id"]] = move["player_id"]
        elif kind == "run":
            line["runs"] += 1
            line["run_metres"] += max(0, min(100, move["end_x"]) - max(0, play_x[move["play_id"]]))
            maker = lines.get(passer.get(move["play_id"]))
            if outcome == "Try":
                line["tries"] += 1
                if maker:
                    maker["try_assists"] += 1
            if outcome == "Line break":
                line["line_breaks"] += 1
                if maker:
                    maker["line_break_assists"] += 1
        elif kind == "kick":
            line["kick_metres"] += max(0, move["end_x"] - move["x"])
            line["forced_dropouts"] += outcome == "Forced drop-out"
            if outcome == "Try":
                line["try_assists"] += 1
                lines[move["other_player_id"]]["tries"] += 1
        elif kind == "tackle":
            line["tackles" if outcome == "Made" else "missed_tackles"] += 1
            if outcome == "Missed":
                lines[move["other_player_id"]]["tackle_breaks"] += 1
        elif kind == "error":
            line["errors"] += 1
        elif kind == "penalty":
            line["penalties_conceded"] += 1
    for line in lines.values():
        line["run_metres"], line["kick_metres"] = round(line["run_metres"]), round(line["kick_metres"])
    return list(lines.values())


def _add_measures(tables, seed):
    """What only tracking and careful tagging record. Every club is alike in these. They
    have their own random numbers, so adding one does not change the plays."""
    rng = random.Random(seed + 1)

    def about(middle, spread, low=0, high=200):
        return round(min(high, max(low, rng.gauss(middle, spread))), 2)
    for match in tables["matches"]:
        match["weather"] = rng.choice(["Dry", "Dry", "Wet"])
    for play in tables["plays"]:
        if play["tackle"]:
            play.update(line_back=about(10, 1, 5, 16), line_width=about(48, 5), line_speed=about(1.6, 0.5),
                        attack_back=about(7, 2))
    for move in tables["play_actions"]:
        kind = move["type"]
        if kind == "run":
            move["contact_x"] = round(move["x"] + rng.uniform(0.4, 0.8) * (move["end_x"] - move["x"]), 1)
        elif kind in ("pass", "kick", "error"):
            move["closest"] = about(6, 2)
        elif kind == "penalty":
            move["restart"] = 1 if rng.random() < 0.6 else None
        if kind in ("kick", "restart"):
            move["contested"] = int(rng.random() < 0.2)
        if kind == "tackle" and move["outcome"] == "Made":
            move["seconds"] = about(1.5, 0.4)
    for line in tables["player_match_stats"]:
        minutes = line["minutes"]
        line.update(distance=round(minutes * about(105, 6)), high_speed_metres=round(minutes * about(7, 1)),
                    sprints=round(minutes * about(0.15, 0.03)), top_speed=about(8.3, 0.4))


def write_play_sample(folder, seed=26):
    rng = random.Random(seed)
    folder = Path(folder)
    folder.mkdir(parents=True, exist_ok=True)
    tables = {name: [] for name in FILES}
    names = [f"{first} {start}{end}" for first in FIRST_NAMES for start in SURNAME_STARTS for end in SURNAME_ENDS]
    rng.shuffle(names)
    squads = {}
    for name, abbreviation, colour in CLUBS:
        team = name.lower()
        tables["teams"].append({"team_id": team, "name": name, "abbreviation": abbreviation, "colour": colour})
        squads[team] = {jersey: {"player_id": f"{abbreviation.lower()}{jersey:02d}", "name": names.pop()}
                        for jersey in range(1, 18)}
        tables["players"].extend(squads[team].values())
    habits = {team: _habits(rng) for team in squads}
    for team in squads:  # how fast its defenders come up
        habits[team]["rush"] = random.Random(f"{seed} {team}").uniform(0.8, 1.25)
    a, b, c, d = squads
    cycle = [[(a, b), (c, d)], [(c, a), (d, b)], [(a, d), (b, c)]]
    for number in range(1, ROUNDS + 1):
        for game_number, (home, away) in enumerate(cycle[(number - 1) % 3]):
            if (number - 1) // 3 % 2:
                home, away = away, home
            match_id = f"{SEASON}-r{number:02d}-{home}-{away}"
            game = _Match(rng, match_id, home, away, squads, habits).run()
            tables["matches"].append({
                "match_id": match_id, "season": SEASON, "round": number, "stage": "regular",
                "date": OPENING_DAY + timedelta(weeks=number - 1, days=game_number + 1),
                "home_team_id": home, "away_team_id": away,
                "home_score": game.score[home], "away_score": game.score[away],
            })
            tables["plays"].extend(game.plays)
            tables["play_actions"].extend(game.actions)
            tables["spells"].extend(game.spells)
            tables["formations"].extend(game.formations)
            tables["player_match_stats"].extend(_stats(game, squads))
    _add_measures(tables, seed)
    for name, columns in FILES.items():
        with (folder / f"{name}.csv").open("w", newline="", encoding="utf-8") as handle:
            writer = csv.DictWriter(handle, columns, extrasaction="ignore")
            writer.writeheader()
            writer.writerows(tables[name])
    (folder / "source.json").write_text(json.dumps({
        "name": "Made-up sample plays", "is_sample": True,
    }, indent=2) + "\n", encoding="utf-8")
