"""Plays one match, a tenth of a second at a time.

All 26 players steer towards targets within limits on speed and acceleration.
What happens (a pass, a tackle, a try) is decided from where they are, so an
action's position is always its player's position at that moment.

Inside the engine, positions follow the team with the ball: it attacks towards
x = 100 and y = 0 is its left touchline. `flip` turns the field around when
possession changes. Recorded tracks use one fixed view, in which the home team
always attacks towards x = 100.
"""

import math
import random

import numpy as np

HZ = 10
DT = 1 / HZ
HALF = 2400
FIELD = np.array([100.0, 68.0])
IN_GOAL = 8
GRAVITY = 9.8
MIDDLES = (8, 9, 10, 13)
# Edge defenders in order across the field, as the attack sees it from its left.
# The middles slot in wherever the ball is.
EDGES = (2, 3, 12, 7, 6, 11, 4, 5)
# How far out of his way each role goes to make a tackle, in metres.
KEENNESS = np.array([2.5, 2.5, 1, 1, 2.5, 0, 0, -3.5, -3.5, -3.5, -1.5, -1.5, -3.5])
# Who each edge defender marks: a left winger faces a right winger.
MARKING = {2: 5, 3: 4, 12: 11, 4: 3, 5: 2, 11: 12}
# Where attackers stand: lane from the left, how much the lane follows the ball, depth behind it.
LANES = {5: (3.5, .08, 9), 4: (12, .2, 8), 11: (21, .45, 7), 6: (27, .6, 8), 1: (36, .7, 13), 13: (31, .85, 7),
         9: (34, 1, 1), 8: (26, 1, 7), 10: (42, 1, 7), 7: (41, .6, 8), 12: (47, .45, 7), 3: (56, .2, 8), 2: (64.5, .08, 9)}
LANE = np.array([LANES[r][0] for r in range(1, 14)])
FOLLOW = np.array([LANES[r][1] for r in range(1, 14)])
DEPTH = np.array([float(LANES[r][2]) for r in range(1, 14)])
# Planned interchanges: minute, role whose player comes off, jersey coming on.
ROTATION = [(23, 8, 15), (26, 10, 16), (31, 13, 17), (50, 8, 8), (53, 10, 10), (57, 13, 13), (61, 9, 14), (65, 11, 17)]

AVERAGE_BOOT = 1.15  # a typical halfback or five-eighth
PASS_PRESSURE = 0.07  # added chance a pass goes wrong with a defender on top of the passer
PASS_REACH = 4.0  # metres; a defender further away than this doesn't matter
KICK_LENGTH = 0.9  # kick distance grows with (skill / average) to this power
KICK_AIM = 3  # aiming error shrinks with (skill / average) to this power
KICK_REACH = 3.5  # metres; as above, for kicks
KICK_SHORTER = 0.13  # share of distance lost with a defender on top of the kicker
KICK_WILDER = 0.8  # extra aiming error with a defender on top of the kicker

EDGE_LINE = (3, 4, 11, 12)  # the centres and second rowers
LOOK = 3.0  # metres to one side of the ruck before a player counts as standing on that side
DEEP = 10.5  # metres behind the ruck
# What a defender can see before the ball is played. `seen` holds the ruck (x, y), where some of the
# backs stand, the last play-the-ball in seconds, the roles of who played it and the dummy half, and how far the last
# tackle of this set went forwards (gain) and across (drift, negative for left).
CUES = {
    "halfback stands left of the ruck": lambda s: s["halfback"][1] < s["y"] - LOOK,
    "halfback stands right of the ruck": lambda s: s["halfback"][1] > s["y"] + LOOK,
    "halfback stands deep": lambda s: s["halfback"][0] < s["x"] - DEEP,
    "fullback stands left of the ruck": lambda s: s["fullback"][1] < s["y"] - LOOK,
    "fullback stands right of the ruck": lambda s: s["fullback"][1] > s["y"] + LOOK,
    "fullback stands close": lambda s: s["fullback"][0] > s["x"] - 10.5,
    "five-eighth stands on the halfback's side": lambda s: (s["halfback"][1] - s["y"]) * (s["five_eighth"][1] - s["y"]) > 0,
    "left winger has come infield": lambda s: s["left_winger"][1] > 12,
    "right winger has come infield": lambda s: s["right_winger"][1] < 56,
    "last ball carrier was a prop": lambda s: s["carrier"] in (8, 10),
    "lock stands wide": lambda s: abs(s["lock"][1] - s["y"]) > 12,
    "both props stand left of the ruck": lambda s: max(s["props"][:, 1]) < s["y"] - 2,
    "edge line stands flat": lambda s: s["x"] - float(np.mean(s["edges"][:, 0])) < 5.6,
    "team is 7 or more points behind": lambda s: s["lead"] <= -7,
    "last tackle had an offload": lambda s: s["offload"],
    "last tackle had three or more tacklers": lambda s: s["tacklers"] >= 3,
    "set began with a scrum": lambda s: s["set_start"] == "Scrum",
    "attack line is narrow": lambda s: np.ptp(s["line"][:, 1]) < 46,
    "left centre stands beside the winger": lambda s: abs(s["left_centre"][1] - s["left_winger"][1]) < 4,
    "five-eighth stands deep": lambda s: s["five_eighth"][0] < s["x"] - DEEP,
    "last tackle gained under 3 metres": lambda s: s["gain"] is not None and s["gain"] < 3,
    "a replacement came on in the last 3 minutes": lambda s: s["fresh"],
    "last 10 minutes of a half": lambda s: s["half_clock"] >= HALF - 600,
    "ruck is within 12 metres of a touchline": lambda s: min(s["y"], 68 - s["y"]) < 12,
    "slow play-the-ball": lambda s: s["ruck"] >= 3.8,
    "quick play-the-ball": lambda s: s["ruck"] <= 2.8,
    "dummy half is not the hooker": lambda s: s["dummy_half"] != 9,
    "last tackle gained 10 metres": lambda s: s["gain"] is not None and s["gain"] >= 10,
    "last tackle went left": lambda s: s["drift"] is not None and s["drift"] <= -8,
    "last tackle went right": lambda s: s["drift"] is not None and s["drift"] >= 8,
}
CHOICES = ("hit-up", "dummy-half run", "shift left", "shift right", "kick")


def fits(tell, tackle, x):
    """Whether a tell applies on this tackle and in this part of the field."""
    low, high = tell.get("zone", (0, 100))
    return tackle in tell.get("tackles", (1, 2, 3, 4, 5)) and low <= x <= high


def effects():
    """The size of the general effects, for the answer key."""
    return {
        "pass_pressure": f"A pass is {PASS_PRESSURE:.0%} more likely to go wrong with a defender on the passer, before the "
                         f"receiver's hands are counted. This falls evenly to nothing at {PASS_REACH:g} m",
        "kick_skill_distance": f"Aimed distance is multiplied by (boot / {AVERAGE_BOOT}) ** {KICK_LENGTH:g}",
        "kick_skill_aim": f"Aiming error (about 1.9 m each way) is divided by (boot / {AVERAGE_BOOT}) ** {KICK_AIM:g}",
        "kick_skill_hang": f"Hang time of a bomb is multiplied by (boot / {AVERAGE_BOOT}) ** 0.6",
        "kick_pressure": f"A defender on the kicker takes {KICK_SHORTER:.0%} off the distance and adds {KICK_WILDER:.0%} to the "
                         f"aiming error. Both fall evenly to nothing at {KICK_REACH:g} m",
    }


class Match:
    def __init__(self, home, away, seed, round_number=1, wet=None):
        self.rng = random.Random(seed)
        self.noise = np.random.default_rng(seed)
        self.clubs = (home, away)
        self.habits = tuple(club.traits.in_round(round_number) for club in self.clubs)
        self.wet = self.rng.random() < 0.22 if wet is None else wet
        self.people = [(side, jersey) for side in (0, 1) for jersey in range(1, 20)]
        self.seat = np.array([side * 19 + role - 1 for side in (0, 1) for role in range(1, 14)])

        self.P, self.V = np.zeros((26, 2)), np.zeros((26, 2))
        self.T, self.S = np.zeros((26, 2)), np.full(26, 2.0)
        self.drift = np.zeros((26, 2))
        self.att = 0
        self.stun = np.zeros(26)
        self.active = np.ones(26, bool)
        self.leaving = np.zeros(26, bool)
        self.incoming = {}   # slot -> seat coming on
        self.binned = {}     # slot -> frame at which it returns
        self.acute, self.chronic = np.zeros(38), np.zeros(38)
        for column in ("top_speed", "strength", "tackling", "hands", "passing", "boot", "fitness"):
            setattr(self, column, np.array([getattr(self.clubs[s].squad[j], column) for s, j in self.people]))
        for side in (0, 1):
            quality = self.clubs[side].traits.strength
            seats = slice(side * 19, side * 19 + 19)
            self.tackling[seats] *= quality ** 2
            self.strength[seats] *= quality
            self.hands[seats] *= quality ** 0.5

        size = 2 * (HALF + 120) * HZ
        self.track = np.full((size, 26, 2), np.nan, np.float32)
        self.track_seat = np.full((size, 26), -1, np.int8)
        self.ball_track = np.zeros((size, 3), np.float32)
        self.holder_track = np.full(size, -1, np.int8)
        self.tired_track = np.zeros((size, 26), np.float32)
        self.n = 0
        self.holder = None                 # slot with the ball
        self.ball = np.array([50., 34., 0.1])
        self.edge = 1.2                    # how close to the touchline players without the ball go
        self.last_ruck, self.from_ruck = (0, 0), False
        self.moment = "dead"               # dead, ruck or live: when interchanges may start

        self.score, self.last_try = [0, 0], [-999, -999]
        self.plays, self.actions, self.spells, self.truth, self.stoppages = [], [], [], [], []
        self.play = None
        self.on_since = {int(seat): 0.0 for seat in self.seat}
        self.sets = 0
        self.changes = [[(m * 60 + self.rng.randint(-150, 150), r, j) for m, r, j in ROTATION] for _ in (0, 1)]
        for side in (0, 1):
            early = self.habits[side].early_bench * 60
            self.changes[side] = [(clock - early, role, jersey) for clock, role, jersey in self.changes[side]]
        self.half_ends = []

    # --- people ------------------------------------------------------------

    @property
    def now(self):
        """Match clock in seconds at the latest recorded frame."""
        return (self.n - 1) / HZ

    def a(self, role):
        return self.att * 13 + role - 1

    def d(self, role):
        return (1 - self.att) * 13 + role - 1

    @property
    def attack(self):
        return np.arange(13) + self.att * 13

    @property
    def defence(self):
        return np.arange(13) + (1 - self.att) * 13

    def role(self, slot):
        return slot % 13 + 1

    def traits(self, slot):
        return self.habits[slot // 13]

    def ok(self, slot):
        return self.active[slot] and not self.leaving[slot]

    def able(self):
        return self.active & ~self.leaving

    def pick(self, roles, attacking=True, but=()):
        """The first role that is on the field and free, in order of preference."""
        side = self.a if attacking else self.d
        for role in (*roles, *range(1, 14)):
            slot = side(role)
            if self.ok(slot) and slot not in but:
                return slot
        raise RuntimeError("no player available")

    def of(self, column, slot):
        return float(getattr(self, column)[self.seat[slot]])

    def tired(self, slot=None):
        """0 when fresh, 1 when spent."""
        level = np.clip(0.45 * self.acute + 0.75 * self.chronic, 0, 1)[self.seat]
        return level if slot is None else float(level[slot])

    # --- time and movement --------------------------------------------------

    def world(self, p):
        return np.array(p, float) if self.att == 0 else FIELD - p

    def flip(self):
        self.P, self.V, self.T = FIELD - self.P, -self.V, FIELD - self.T
        self.ball[:2] = FIELD - self.ball[:2]
        self.drift = -self.drift
        self.att = 1 - self.att

    def step(self):
        """Move everyone for a tenth of a second and record it."""
        self._interchange()
        self.drift += (-self.drift * 0.25 + self.noise.normal(0, 0.62, (26, 2))) * DT
        target = self.T + self.drift * 1.2
        across = np.clip(target[:, 1], self.edge, 68 - self.edge)
        if self.holder is not None:  # only a runner can be carried out of play
            across[self.holder] = np.clip(target[self.holder, 1], -1, 69)
        target[:, 1] = across
        speed = self.S.copy()
        if self.leaving.any():
            for slot in np.flatnonzero(self.leaving):
                target[slot] = self._gate(slot)
                speed[slot] = 5.0
        tired = self.tired()
        speed = np.minimum(speed, self.top_speed[self.seat] * (1 - 0.13 * tired))
        gap = target - self.P
        distance = np.sqrt((gap * gap).sum(1)) + 1e-9
        speed = np.minimum(speed, np.sqrt(2 * 4.0 * distance))
        speed = np.where(distance < 0.3, distance, speed)
        change = gap / distance[:, None] * speed[:, None] - self.V
        size = np.sqrt((change * change).sum(1)) + 1e-9
        limit = 5.0 * (1 - 0.15 * tired) * DT
        self.V += change * np.minimum(1, limit / size)[:, None]
        self.V[~self.active] = 0
        self.P += self.V * DT
        np.clip(self.P[:, 0], -IN_GOAL + 0.2, 100 + IN_GOAL - 0.2, out=self.P[:, 0])
        if self.holder is not None:
            self.ball[:2], self.ball[2] = self.P[self.holder], 1.0
        self._tire()
        self._record()

    def _tire(self):
        pace = np.sqrt((self.V * self.V).sum(1))
        effort = 0.0042 * np.maximum(0, pace - 2.2) ** 1.5 / self.fitness[self.seat]
        self.acute *= 1 - DT / 50
        self.chronic *= 1 - DT / 9000
        self.acute[self.seat] += effort * DT
        self.chronic[self.seat] += (effort * 0.012 + 0.00011 / self.fitness[self.seat]) * DT
        np.clip(self.acute, 0, 1.2, out=self.acute)

    def strain(self, slot, amount=0.05):
        """A collision costs energy as well as running."""
        self.acute[self.seat[slot]] += amount / self.of("fitness", slot)
        self.chronic[self.seat[slot]] += amount * 0.045 / self.of("fitness", slot)

    def _record(self):
        i = self.n
        positions = self.P if self.att == 0 else FIELD - self.P
        self.track[i] = np.where(self.active[:, None], positions, np.nan)
        self.track_seat[i] = np.where(self.active, self.seat, -1)
        self.ball_track[i, :2] = self.world(self.ball[:2])
        self.ball_track[i, 2] = self.ball[2]
        self.holder_track[i] = -1 if self.holder is None else self.holder
        self.tired_track[i] = self.tired()
        self.n += 1

    def fly(self, first, last, start, end, peak, z0=1.0, z1=1.0):
        """Draw the ball's path between two frames, in world positions."""
        k = np.linspace(0, 1, last - first + 1)[:, None]
        self.ball_track[first:last + 1, :2] = start + (end - start) * k
        self.ball_track[first:last + 1, 2] = (z0 + (z1 - z0) * k + 4 * peak * k * (1 - k))[:, 0]

    def wait(self, seconds):
        for _ in range(round(seconds * HZ)):
            self.step()

    def arrange(self, targets, seconds, floor=0.6, cap=4.5):
        """Give everyone `seconds` to reach `targets`, at no more pace than that needs."""
        self.moment = "dead"
        self.T = targets.copy()
        steps = round(seconds * HZ)
        for left in range(steps, 0, -1):
            gap = np.sqrt(((self.T - self.P) ** 2).sum(1))
            self.S = np.clip(gap / max(0.5, left * DT * 0.75), floor, cap)
            self.step()

    # --- interchange ---------------------------------------------------------

    def _gate(self, slot):
        """The spot on the touchline where a team changes players."""
        side = slot // 13
        gate = np.array([46.0 if side == 0 else 54.0, -1.0])
        return gate if self.att == 0 else FIELD - gate

    def _interchange(self):
        clock = self.n / HZ
        for slot in np.flatnonzero(self.leaving):
            gate = self._gate(slot)
            if abs(self.P[slot, 1] - gate[1]) < 0.9:
                self._swap(int(slot))
        for slot, back in list(self.binned.items()):
            if self.n >= back:
                del self.binned[slot]
                self.active[slot] = True
                self.P[slot], self.V[slot] = self._gate(slot), 0
                self.on_since[int(self.seat[slot])] = clock
        if self.moment == "live" or self.n % HZ:
            return
        for side in (0, 1):
            if self.moment == "ruck" and side != self.att:
                continue
            due = self.changes[side]
            if due and due[0][0] <= clock and not self.leaving[side * 13:side * 13 + 13].any():
                _, role, jersey = due[0]
                slot, seat = side * 13 + role - 1, side * 19 + jersey - 1
                if not self.active[slot] or slot == self.holder or seat in self.on_since:
                    continue
                due.pop(0)
                self.leaving[slot] = True
                self.incoming[slot] = seat

    def _swap(self, slot):
        clock = self.n / HZ
        seat, old = self.incoming.pop(slot), int(self.seat[slot])
        self._end_spell(old, clock, seat)
        self.seat[slot] = seat
        self.on_since[seat] = clock
        self.leaving[slot] = False

    def _end_spell(self, seat, clock, replaced_by=None, reason="interchange"):
        self.spells.append({"seat": seat, "on": self.on_since.pop(seat), "off": clock,
                            "replaced_by": replaced_by, "reason": reason})

    def _sin_bin(self, slot):
        if self.leaving[slot] or slot in self.binned:
            return
        self._end_spell(int(self.seat[slot]), self.n / HZ, reason="sin bin")
        self.active[slot] = False
        self.binned[slot] = self.n + 600 * HZ

    # --- recording plays -------------------------------------------------------

    def begin(self, x, y, tackle, start):
        self.play = {"number": len(self.plays) + 1, "side": self.att, "clock": self.now, "set_number": self.sets,
                     "score_for": self.score[self.att], "score_against": self.score[1 - self.att],
                     "set_start": start, "tackle": tackle, "x": x, "y": y, "line_break": 0, "moves": 0,
                     "markers": self.markers}

    def act(self, kind_of, slot, at=None, end=None, frame=None, end_frame=None, other=None, **more):
        """Record an action. Positions are from the view of the team with the ball in this play."""
        self.play["moves"] += 1
        frame = self.n - 1 if frame is None else frame
        action = {"play": self.play["number"], "number": self.play["moves"], "type": kind_of, "side": slot // 13,
                  "slot": int(slot), "seat": int(self.track_seat[frame, slot]), "other": None, "frame": frame, "end_frame": end_frame,
                  "at": self.seen(frame, slot) if at is None else at, "end": end, **more}
        if other is not None:
            action["other"] = int(self.track_seat[end_frame if end_frame is not None else frame, other])
        self.actions.append(action)
        return action

    def seen(self, frame, slot):
        """A slot's recorded position, from the view of the team that began this play."""
        p = self.track[frame, slot].astype(float)
        return p if self.play["side"] == 0 else FIELD - p

    def view(self, p):
        """Convert a position from the current view to the view of the play being recorded."""
        p = np.array(p, float)
        return p if self.play["side"] == self.att else FIELD - p

    def finish(self, result, end):
        self.play.update(result=result, end_x=float(end[0]), end_y=float(end[1]), end_clock=self.now)
        self.plays.append(self.play)
        self.play = None

    def cause(self, action, risks):
        """Pick the true cause of an event in proportion to what made it likely."""
        name = self.rng.choices(list(risks), list(risks.values()))[0]
        self.truth.append({"play": action["play"], "number": action["number"], "cause": name,
                           "tired": round(float(self.tired_track[action["frame"], action["who"]]), 3)})
        return name

    def close_defenders(self, slot, within=3.0):
        other = self.defence if slot // 13 == self.att else self.attack
        gap = np.sqrt(((self.P[other] - self.P[slot]) ** 2).sum(1))
        return int(((gap < within) & self.able()[other]).sum())

    def pressure(self, slot, reach, ignore=()):
        """1 with an opponent on top of the ball player, falling to 0 at `reach` metres. Opponents behind don't count."""
        d = np.array([s for s in (self.defence if slot // 13 == self.att else self.attack) if s not in ignore and self.active[s]])
        gap = (self.P[d] - self.P[slot]) * (1 if slot // 13 == self.att else -1, 1)
        near = np.hypot(*gap.T)[gap[:, 0] > -1]
        return max(0.0, 1 - float(near.min()) / reach) if len(near) else 0.0

    def error(self, slot, kind, risks, contact=0, at=None):
        """An error, with the reason a video tagger could see and the true cause kept apart."""
        action = self.act("error", slot, at=at, kind=kind, defenders=self.close_defenders(slot), who=slot,
                          contact=("None", "One", "Two or more")[min(2, contact)])
        cause = self.cause(action, risks)
        action["reason"] = {"Pressure": "Pressure", "Bad pass": "Bad pass", "Wet ball": "Wet ball", "Contact": "In the tackle",
                            "Tired": "Unclear", "Unforced": "Unforced"}[cause]
        return cause

    def clumsy(self, slot):
        """How likely a handling error is, compared with an average player."""
        t = self.traits(slot)
        own_end = slot // 13 == self.att and self.P[slot, 0] < 30
        return t.knock_ons * (t.own_end_errors if own_end else 1) * (t.late_knock_ons if self.now > 3600 else 1) / self.of("hands", slot) ** 3

    # --- formations --------------------------------------------------------------

    def shape(self, x, y, tackle, line=10.0, markers=()):
        """Targets for both teams around a play-the-ball at (x, y)."""
        targets = np.zeros((26, 2))
        lanes = LANE + FOLLOW * (y - 34)
        depth = DEPTH.copy()
        for role, offset in ((8, -8), (10, 8), (13, -3)):
            lanes[role - 1] = y + offset
        if y < 16:
            lanes[7], lanes[9], lanes[12] = y + 13, y + 7, y + 19
        elif y > 52:
            lanes[7], lanes[9], lanes[12] = y - 7, y - 13, y - 19
        targets[self.attack, 0] = np.maximum(x - depth, -6)
        targets[self.attack, 1] = np.clip(lanes, 2, 66)

        front = min(x + line, 99.6)
        back = [1] + ([2, 5] if tackle >= 5 and x < 82 else [])
        def standing(roles):
            return [r for r in roles if r not in back and self.d(r) not in markers and self.ok(self.d(r))]
        edges, middles = standing(EDGES), standing(MIDDLES)
        count = len(edges) + len(middles)
        split = round(min(len(edges) - 1, max(1, y / 68 * count - len(middles) / 2)))
        line_roles = edges[:split] + middles + edges[split:]
        for k, role in enumerate(line_roles):
            u = (k + 0.5) / count
            even = 3.5 + 61 * u
            around = y + (u - (0.5 * y / 34)) * 44
            targets[self.d(role)] = front, min(65.5, max(2.5, 0.5 * even + 0.5 * around))
        deep = min(front + (24 if tackle >= 5 else 17), 101)
        targets[self.d(1)] = deep, 34 + 0.55 * (y - 34)
        if len(back) == 3:
            for role, lane in ((2, 9), (5, 59)):
                targets[self.d(role)] = min(front + 17, 100.5), lane
        for slot, side in zip(markers, (-0.25, 0.5)):
            targets[slot] = x + 1.1, y + side
        return targets

    # --- open play ------------------------------------------------------------------

    def chase(self, c, chain=(), kind=None):
        """Set targets for everyone while slot `c` carries the ball."""
        P, V = self.P, self.V
        at, going = P[c], V[c]
        d, a = self.defence, self.attack
        top = self.top_speed[self.seat]
        able = self.able()

        gap = P[d] - at
        distance = np.sqrt((gap * gap).sum(1))
        behind = P[d, 0] < at[0] - 0.8
        cost = distance + KEENNESS * (not self.broken) + 5 * behind + 99 * ~able[d] + 6 * (self.stun[d] > self.n)
        for slot in self.markers:  # markers follow across, but the line makes the first contact
            if slot // 13 != self.att:
                cost[slot % 13] += 7
        order = np.argsort(cost)
        hunters = order[:6 if self.broken else 1 if chain else 6 if kind == "Kick return" else 4]
        lead = np.clip(distance / 9, 0, 1.1)[:, None]
        T = P[d].copy()
        T[:, 0] = np.where(behind, at[0] + 3, np.maximum(np.minimum(P[d, 0], 99.8) - 5, at[0] + (9 if kind == "Kick return" else 3)))
        slide = np.clip(0.4 * (at[1] - P[d, 1]), -3.2, 3.2)
        for role, mark in MARKING.items():  # edge defenders stay with their opposite number
            if able[a[mark - 1]]:
                slide[role - 1] = 0.25 * slide[role - 1] + np.clip(0.6 * (P[a[mark - 1], 1] - P[d[role - 1], 1]), -3, 3)
        T[:, 1] += slide
        S = np.where(behind, 7.0 if self.broken else 5.0, 2.0 * (1 - 0.2 * self.tired()[d]))
        if not self.broken and 0 not in hunters[:2]:
            T[0] = min(max(at[0] + 13, P[d[0], 0] - 2), 100.5), 0.75 * at[1] + 8.5
            S[0] = 2.6
        meet = at + going * lead * 0.95 + (0.5, 0)
        # A defender in front holds his ground and lines up where the runner will arrive.
        ahead = gap[:, 0]
        arrive = np.clip(ahead / (max(2.5, going[0]) + 2.5), 0, 1.6)
        front = (ahead > 1.0) & (ahead < 14)
        meet[:, 1] = np.where(front, at[1] + going[1] * arrive, meet[:, 1])
        meet[:, 0] = np.where(front, np.maximum(at[0] + 0.6, P[d, 0] - np.where(np.abs(gap[:, 1]) < 3, 0.8, 0.3)), meet[:, 0])
        T[hunters] = meet[hunters]
        S[hunters] = np.where((distance < 11) & (kind != "Kick return") & ~behind & (not self.broken) & (np.abs(gap[:, 1]) < 2), 6.0, np.where(self.broken | (front & (distance < 14)), top[d], 5.0))[hunters]
        S = np.where(self.stun[d] > self.n, 0.7, S)
        self.T[d], self.S[d] = T, S

        T = np.empty((13, 2))
        T[:, 0] = at[0] - 4.5
        lanes = LANE + 0.3 * (at[1] - 34)
        T[:, 1] = np.clip(0.75 * lanes + 0.25 * at[1], 2, 66)
        S = np.full(13, 2.3)
        if self.broken:
            near = np.argsort(((P[a] - at) ** 2).sum(1) + 1e6 * ~able[a])[1:4]
            for k, mate in enumerate(near):
                T[mate] = at + (-2.5 - k, (4, -4, 8)[k])
                S[mate] = 10
            if a[0] not in a[near]:  # the fullback always backs up a break
                T[0], S[0] = at + (-3, -5 if at[1] > 34 else 5), 10
        self.T[a], self.S[a] = T, S
        for k, mate in enumerate(chain):
            lane = min(65, max(3, self.lane_of[mate]))
            self.T[mate] = (at[0] - 0.8, lane) if k == 0 else (at[0] - 4 - 2 * (k - 1), lane)
            self.S[mate] = 6.4 if k == 0 else 5.2

    def steer(self, c, straight):
        """Where a runner heads: forwards, into the biggest gap, away from the touchline."""
        P = self.P
        d = self.defence[(self.stun[self.defence] <= self.n) & self.able()[self.defence]]
        at = P[c]
        best, choice = -1e9, 0.0
        for angle in ((-0.3, 0, 0.3) if straight else (-1.1, -0.75, -0.4, 0, 0.4, 0.75, 1.1)):
            spot = at + np.array([math.cos(angle), math.sin(angle)]) * 5.5
            clear = min(6.0, math.sqrt(min(((P[d] + self.V[d] * 0.5 - spot) ** 2).sum(1), default=99)))
            value = 4.2 * math.cos(angle) + clear * (0.2 if straight else 0.45)
            margin = min(spot[1], 68 - spot[1])
            if margin < 7:
                value -= 3 * (7 - margin)
            if value > best:
                best, choice = value, angle
        return np.array([math.cos(choice), math.sin(choice)])

    def pass_ball(self, giver, taker, kind, rest=()):
        """Throw from hand to hand. Returns 'Caught', 'Dropped', 'Forward' or 'Intercepted'."""
        rng = self.rng
        first = self.n - 1
        start = self.P[giver].copy()
        distance = float(np.hypot(*(self.P[taker] - start)))
        rushed = self.pressure(giver, PASS_REACH, self.markers if kind == "Dummy half" else ())
        steps = max(2, round(distance / rng.uniform(14, 18) * HZ))
        forward = rng.random() < 0.0032 * (1.6 if distance > 12 else 1)
        self.holder = None
        thief = None
        if distance > 6 and rng.random() < 0.012:
            d = self.defence
            middle = (start + self.P[taker]) / 2
            gaps = np.sqrt(((self.P[d] - middle) ** 2).sum(1)) + 99 * ~self.able()[d]
            if gaps.min() < 3.5:
                thief = int(d[gaps.argmin()])
        for _ in range(steps):
            self.chase(taker, rest)  # defenders read the pass and shift with it
            ahead = self.P[taker] + self.V[taker] * 0.5
            self.T[taker] = (start[0] + 2.2 if forward else min(ahead[0], start[0] - 0.5)), ahead[1]
            self.S[taker] = 7
            if thief is not None:
                self.T[thief], self.S[thief] = (start + self.P[taker]) / 2, 8
            self.step()
            if not forward and self.P[taker, 0] > start[0] - 0.05:
                self.P[taker, 0] = start[0] - 0.05
                self.V[taker, 0] = min(0, self.V[taker, 0])
                self.track[self.n - 1, taker] = self.world(self.P[taker])
        last = self.n - 1
        if thief is not None and np.hypot(*(self.P[thief] - (start + self.P[taker]) / 2)) < 1.6:
            self.fly(first, last, self.world(start), self.world(self.P[thief]), 0.2)
            self.act("pass", giver, end=self.view(self.P[thief]), frame=first, end_frame=last, other=thief,
                     kind=kind, outcome="Intercepted", seconds=steps * DT)
            self.last_touch = thief
            return "Intercepted"
        near = self.close_defenders(taker, 4.5)
        tired = self.tired(taker)
        poor = 0.012 * max(0.2, 1.5 - self.of("passing", giver)) * (1 + distance / 12)
        risks = {"Unforced": 0.002, "Pressure": 0.004 * min(2, near) + PASS_PRESSURE * rushed, "Bad pass": 0.7 * poor,
                 "Tired": 0.012 * tired, "Wet ball": 0.012 * self.wet}
        outcome = "Caught"
        if forward and self.P[taker, 0] > start[0]:
            outcome = "Forward"
        elif rng.random() < sum(risks.values()) * self.clumsy(taker):
            outcome = "Dropped"
        self.fly(first, last, self.world(start), self.world(self.P[taker]), 0.02 * distance)
        self.act("pass", giver, end=self.view(self.P[taker]), frame=first, end_frame=last, other=taker,
                 kind=kind, outcome=outcome, seconds=steps * DT, defenders=self.close_defenders(taker))
        self.ball[:2], self.ball[2] = self.P[taker], 1.0
        if outcome == "Forward":
            self.error(giver, "Forward pass", {"Unforced": 1, "Pressure": 2 * rushed, "Tired": tired})
        elif outcome == "Dropped":
            self.error(taker, "Knock-on from a pass", risks)
        else:
            self.holder = taker
            self.last_touch = taker
        return outcome

    def pass_kind(self, giver, taker, skipped=False):
        length = float(np.hypot(*(self.P[taker] - self.P[giver])))
        return "Cut-out" if skipped else "Long" if length > 10 else "Short"

    def carry(self, c, chain=(), kind="Hit-up", first_pass="Dummy half"):
        """Open play from slot `c` taking the ball until it is dead or changes hands.

        `chain` lists who the ball is meant to go through. Returns the next state.
        """
        rng = self.rng
        chain = list(chain)
        self.moment = "live"
        self.broken = False
        self.holder = c
        lanes = LANE + FOLLOW * (self.P[c, 1] - 34)
        self.lane_of = {mate: (self.P[mate, 1] if k == 0 else 0.5 * self.P[mate, 1] + 0.5 * float(lanes[self.role(mate) - 1]))
                        for k, mate in enumerate(chain)}
        began = self.n - 1
        line = float(self.P[c, 0])
        hold = rng.uniform(0.2, 0.45) if first_pass else rng.uniform(0.5, 1.0)
        heading = np.array([1.0, 0.0])
        next_kind = first_pass
        beaten = set()

        for tick in range(400):
            held = (self.n - 1 - began) * DT
            self.chase(c, chain, kind)
            if chain:
                pace = 1.2 if next_kind == "Dummy half" else 3.6
                self.T[c], self.S[c] = self.P[c] + (6, 0.15 * np.sign(self.P[chain[0], 1] - self.P[c, 1]) * 6), pace
            else:
                if tick % 3 == 0:
                    wanted = self.steer(c, straight=kind == "Hit-up")
                    heading = 0.6 * heading + 0.4 * wanted
                if self.broken and self.P[c, 0] > 88:
                    heading = np.array([1.0, np.clip((34 - self.P[c, 1]) * 0.03, -0.6, 0.6)])
                self.T[c], self.S[c] = self.P[c] + heading * 9, 10 if self.broken else 6.8 if kind == "Hit-up" else 7.6
            self.step()

            x, y = self.P[c]
            d = self.defence
            gaps = np.sqrt(((self.P[d] - self.P[c]) ** 2).sum(1)) + 99 * ~self.able()[d]

            if x >= 100.6:
                return self.touch_down(c, began, kind)
            if y < 0.1 or y > 67.9:
                return self.into_touch(c, began, kind)
            if not self.broken and x > line + 3:
                ahead = int(((self.P[d, 0] > x + 0.4) & self.able()[d]).sum())
                if ahead <= (3 if self.play["tackle"] == 6 else 1 if kind == "Kick return" else 2) and gaps.min() > 2.2:
                    self.broken = True
                    self.play["line_break"], self.play["break_frame"] = 1, self.n - 1

            free = self.stun[d] <= self.n
            touching = [int(d[k]) for k in np.argsort(gaps) if gaps[k] < 1.5 and free[k]]
            if touching:
                if next_kind == "Dummy half" and chain:
                    kind = "Dummy-half run"  # caught before he could pass
                state = self.tackle(c, touching, began, kind, beaten)
                if state is None:
                    continue
                if state[0] == "offload":
                    c, began, kind, chain = state[1], self.n - 1, "Support run", []
                    next_kind = None
                    continue
                return state

            if chain:
                mate = chain[0]
                gap = self.P[mate] - self.P[c]
                flight = np.hypot(*gap) / 15
                arriving = self.P[mate, 0] + self.V[mate, 0] * flight
                urgent = gaps[free].min() < 3.0 if free.any() else False
                ready = arriving > x - 2.4 or held > hold + 0.5
                if held > hold + 3:  # nobody got into position, so take it on alone
                    chain = []
                elif held >= hold and (ready or urgent) and self.P[mate, 0] < x - 0.15:
                    end_run = next_kind != "Dummy half" and held > 0.4
                    skipped = len(chain) > 1 and rng.random() < 0.16 * self.traits(c).cut_outs
                    if skipped:
                        if self.P[chain[1], 0] < x - 0.15:
                            chain.pop(0)
                        mate = chain[0]
                    label = next_kind or self.pass_kind(c, mate, skipped)
                    if self.broken or end_run and self.P[c, 0] - self.seen_now(began, c)[0] > 2.5:
                        self.run_action(c, began, "Edge run", "Passed")
                    outcome = self.pass_ball(c, mate, label, chain[1:])
                    if outcome != "Caught":
                        return self.gone_wrong(outcome, mate)
                    c = chain.pop(0)
                    began, next_kind, hold = self.n - 1, None, rng.uniform(0.35, 0.9)
                    self.lane_of = {m: self.lane_of.get(m, self.P[m, 1]) for m in chain}
            elif self.broken and held > 0.6:
                k = int(np.argmin(gaps))
                if gaps[k] < 3.2 and rng.random() < 0.35:
                    mates = [int(m) for m in self.attack if m != c and self.ok(m)
                             and 2 < np.hypot(*(self.P[m] - self.P[c])) < 12 and self.P[m, 0] < x - 0.8]
                    if mates:
                        mate = max(mates, key=lambda m: self.space(m))
                        if self.space(mate) > 3:
                            self.run_action(c, began, kind, "Line break")
                            outcome = self.pass_ball(c, mate, self.pass_kind(c, mate))
                            if outcome != "Caught":
                                return self.gone_wrong(outcome, mate)
                            c, began, kind = mate, self.n - 1, "Support run"
        raise RuntimeError("a run never ended")

    def space(self, slot):
        d = self.defence
        return float((np.sqrt(((self.P[d] - self.P[slot]) ** 2).sum(1)) + 99 * ~self.able()[d]).min())

    def seen_now(self, frame, slot):
        """A recorded position in the current view."""
        p = self.track[frame, slot].astype(float)
        return p if self.att == 0 else FIELD - p

    def run_action(self, c, began, kind, outcome, contact=None):
        action = self.act("run", c, end=self.view(self.P[c]), frame=began, end_frame=self.n - 1, kind=kind, outcome=outcome,
                          seconds=(self.n - 1 - began) * DT, defenders=self.close_defenders(c), contact_x=contact)
        self.last_run = action
        return action

    def tackle(self, c, touching, began, kind, beaten):
        """Resolve contact. None means the runner got away and play goes on."""
        rng = self.rng
        first = touching[0]
        t = self.traits(first)
        pace = float(np.hypot(*self.V[c]))
        leak = (t.leak if self.role(first) in t.leaky_edge else 1) * (t.late_misses if self.now > 3600 else 1)
        leak *= t.slow_start if self.now < 1200 else 1
        leak *= t.after_try if self.now - self.last_try[first // 13] < 300 else 1
        leak *= t.goal_line_misses if self.P[c, 0] > 80 else 1
        help_near = int((np.sqrt(((self.P[self.defence] - self.P[c]) ** 2).sum(1)) < 2.6).sum()) - 1
        miss = (0.157 * leak * (0.55 + pace / 13) * self.of("strength", c) ** 1.5 / self.of("tackling", first) ** 1.6
                * (1 + 0.9 * self.tired(first)) * (0.62 if help_near > 0 else 1.15))
        if self.P[c, 0] > 92:
            miss *= 2.2
        if first not in beaten and rng.random() < min(0.7, miss):
            beaten.add(first)
            action = self.act("tackle", first, end=self.view(self.P[c]), other=c, end_frame=self.n - 1, outcome="Missed",
                              who=first)
            tired = self.tired(first)
            self.cause(action, {"Beaten": 1, "Tired": 0.9 * tired, "Planted": (leak - 1) * (1 + 0.9 * tired)})
            self.stun[first] = self.n + rng.randint(9, 15)
            self.strain(first, 0.03)
            self.V[c] *= rng.uniform(0.3, 0.8)  # even a missed tackle slows the runner
            return None

        contact = self.P[c].copy()
        contact_frame = self.n - 1
        tacklers = {first: (contact_frame, self.P[c].copy())}
        self.V[c] *= 0.5
        self.V[first] *= 0.5
        length = max(9, round(rng.gauss(17, 4)))
        drive = max(0.3, rng.gauss(3.7, 0.8) * self.of("strength", c) * (1 - 0.25 * self.tired(c)))
        drive *= self.traits(c).drive
        offload_at = rng.randint(4, 10) if rng.random() < 0.105 * self.traits(c).offloads else None
        more = t.third_man
        wants = 1 + (rng.random() < 0.8) + (rng.random() < 0.42 * more) + (rng.random() < 0.1 * more)
        for k in range(length):
            self.chase(c)
            for slot in self.defence:
                if slot not in tacklers and np.hypot(*(self.P[slot] - self.P[c])) > 7:
                    self.S[slot] = min(self.S[slot], 1.3)
            push = drive / (1 + 0.55 * (len(tacklers) - 1)) * (1 - 0.6 * k / length)
            if self.P[c, 0] > 96:  # the goal line is defended hardest
                push *= 0.95
            self.T[c], self.S[c] = self.P[c] + (6, 2.5 * (self.P[c, 1] < 4) - 2.5 * (self.P[c, 1] > 64)), push
            for n, slot in enumerate(tacklers):
                self.T[slot] = self.P[c] + ((0.6, 0), (0.1, 0.6), (0.1, -0.6), (-0.4, 0.2))[n % 4]
                self.S[slot] = 6
            self.step()
            if len(tacklers) < wants:
                for slot in self.defence:
                    if (slot not in tacklers and len(tacklers) < wants and self.stun[slot] <= self.n and self.ok(slot)
                            and np.hypot(*(self.P[slot] - self.P[c])) < 1.35):
                        tacklers[int(slot)] = self.n - 1, self.P[c].copy()
            if offload_at is not None and k >= offload_at:
                mates = [int(m) for m in self.attack if m != c and self.ok(m)
                         and 1.5 < np.hypot(*(self.P[m] - self.P[c])) < 9 and self.P[m, 0] < self.P[c, 0] - 0.5]
                if mates:
                    mate = max(mates, key=self.space)
                    self.record_tackles(c, tacklers)
                    self.run_action(c, began, kind, "Passed", contact[0])
                    outcome = self.pass_ball(c, mate, "Offload")
                    if outcome != "Caught":
                        return self.gone_wrong(outcome, mate)
                    for slot in tacklers:
                        self.stun[slot] = self.n + 8
                    return "offload", mate
            if self.P[c, 0] >= 100.4 and k > 2:
                if len(tacklers) >= 2 and rng.random() < 0.45:
                    break
                self.record_tackles(c, tacklers)
                return self.touch_down(c, began, kind, contact[0])
            if self.P[c, 1] < 0.1 or self.P[c, 1] > 67.9:
                self.record_tackles(c, tacklers)
                return self.into_touch(c, began, kind, contact[0])

        self.record_tackles(c, tacklers)
        for slot in (c, *tacklers):
            self.strain(slot)
        tired = self.tired(c)
        risks = {"Contact": 0.008 + 0.003 * len(tacklers), "Tired": 0.02 * tired, "Wet ball": 0.012 * self.wet,
                 "Unforced": 0.004}
        if rng.random() < sum(risks.values()) * self.clumsy(c):
            self.run_action(c, began, kind, "Error", contact[0])
            self.error(c, "Knock-on in contact", risks, len(tacklers))
            return self.gone_wrong("Dropped", c)
        if rng.random() < 0.0065:
            self.run_action(c, began, kind, "Penalty", contact[0])
            return self.give_penalty(first, "High tackle")
        x, y = float(self.P[c, 0]), float(self.P[c, 1])
        self.run_action(c, began, kind, "Line break" if self.broken else "Tackled", contact[0])
        if x < 0 and self.play["set_start"] in ("Kick return", "Kick-off"):
            self.finish("Tackle", self.view((x, y)))
            return ("dropout",)
        return "held", c, x, y, tuple(tacklers)

    def record_tackles(self, c, tacklers):
        for slot, (frame, at) in tacklers.items():
            self.act("tackle", slot, end=self.view(self.P[c]), frame=frame, end_frame=self.n - 1, other=c, outcome="Made",
                     seconds=(self.n - 1 - frame) * DT)

    # --- how a play can end ----------------------------------------------------------

    def loose(self, velocity, limit=6.0):
        """The ball bounces until someone gathers it or it goes out. Returns (slot, None) or (None, why)."""
        self.edge = 0.0
        found = self._bounce(np.array(velocity, float), limit)
        self.edge = 1.2
        return found

    def _bounce(self, velocity, limit):
        self.holder = None
        self.ball[2] = 0.2
        for k in range(round(limit * HZ)):
            gaps = np.sqrt(((self.P - self.ball[:2]) ** 2).sum(1)) + 99 * ~self.able() + 9 * (self.stun > self.n)
            for side in (self.attack, self.defence):
                near = side[np.argsort(gaps[side])]
                for slot in near[:2]:
                    self.T[slot], self.S[slot] = self.ball[:2] + velocity * 0.5, 9
                for slot in near[2:]:
                    self.T[slot] = self.P[slot] + 0.35 * (self.ball[:2] - self.P[slot])
                    self.S[slot] = 2.2
            self.ball[:2] += velocity * DT
            self.ball[2] = 0.2 + 0.5 * abs(math.sin(k * 0.6)) * min(1, np.hypot(*velocity) / 6)
            velocity *= 0.955
            self.step()
            x, y = self.ball[:2]
            if not 0 <= y <= 68:
                return None, "touch" if 0 < x < 100 else "dead"
            if x > 100 + IN_GOAL or x < -IN_GOAL:
                return None, "dead"
            if k > 2:
                gaps = np.sqrt(((self.P - self.ball[:2]) ** 2).sum(1)) + 99 * ~self.able() + 9 * (self.stun > self.n)
                slot = int(gaps.argmin())
                if gaps[slot] < 0.9:
                    self.take(slot)
                    return slot, None
        slot = int(gaps.argmin())
        while gaps[slot] >= 0.9:
            self.T[slot], self.S[slot] = self.ball[:2], 8
            self.step()
            gaps = np.sqrt(((self.P - self.ball[:2]) ** 2).sum(1)) + 99 * ~self.able()
        self.take(slot)
        return slot, None

    def take(self, slot):
        """Gather the ball: from this frame it is in the player's hands."""
        self.holder = slot
        self.last_touch = slot
        self.ball[:2], self.ball[2] = self.P[slot], 1.0
        self.ball_track[self.n - 1, :2] = self.world(self.P[slot])
        self.ball_track[self.n - 1, 2] = 1.0
        self.holder_track[self.n - 1] = slot

    def turn_over(self, start):
        self.flip()
        self.sets += 1
        self.begin(*map(float, self.P[self.holder]), 1, start)

    def gone_wrong(self, outcome, slot):
        """After a dropped, forward or intercepted ball."""
        if outcome == "Intercepted":
            at = self.P[self.last_touch].copy()
            self.holder = self.last_touch
            self.holder_track[self.n - 1] = self.holder
            self.finish("Error", self.view(at))
            self.turn_over("Error")
            return self.carry(self.holder, (), "Support run", None)
        spot = self.view(self.ball[:2])
        place = self.ball[:2].copy()
        slots_side = slot // 13
        if outcome == "Dropped":
            way = 1 if slots_side == self.att else -1
            who, _ = self.loose((way * self.rng.uniform(1, 5), self.rng.uniform(-2.5, 2.5)), 2.5)
            if who is not None and who // 13 != slots_side and self.rng.random() < 0.5 and 3 < self.P[who, 0] < 97:
                self.finish("Error", spot)
                if who // 13 != self.att:
                    self.turn_over("Error")
                else:
                    self.sets += 1
                    self.begin(*map(float, self.P[who]), 1, "Error")
                return self.carry(who, (), "Support run", None)
        self.finish("Error", spot)
        self.holder = None
        self.ball[2] = 0.1
        if slots_side == self.att:
            return "scrum", 100 - place[0], 68 - place[1], True
        return "scrum", place[0], place[1], False

    def into_touch(self, c, began, kind, contact=None):
        self.run_action(c, began, kind, "Touch", contact)
        self.error(c, "Into touch", {"Pressure": 1, "Unforced": 0.3, "Tired": self.tired(c)}, 1 if contact else 0)
        x, y = self.P[c]
        self.finish("Touch", self.view((x, y)))
        self.holder = None
        return "scrum", 100 - x, 68 - y, True

    def touch_down(self, c, began, kind, contact=None):
        """Carry on over the line, ground it, then take the conversion."""
        if contact is None:
            for _ in range(self.rng.randint(3, 9)):
                self.chase(c)
                self.T[c], self.S[c] = (min(105, self.P[c, 0] + 4), self.P[c, 1] + np.clip(34 - self.P[c, 1], -3, 3)), 5
                self.step()
        self.run_action(c, began, kind, "Try", contact)
        return self.score_try(c)

    def score_try(self, c):
        rng = self.rng
        side = c // 13
        self.score[side] += 4
        self.last_try[side] = self.now
        spot = self.P[c].copy()
        self.finish("Try", self.view(spot))
        self.plays[-1]["scorer"] = int(self.seat[c])
        self.moment = "dead"
        kicker = max((s for s in self.attack if self.ok(s)), key=lambda s: self.of("boot", s))
        tee = np.array([100 - 24 - 0.25 * abs(spot[1] - 34), np.clip(spot[1], 4, 64)])
        T = self.P.copy()
        T[self.attack] = np.column_stack([np.full(13, 55.0), LANE * 0.6 + 14])
        T[self.defence] = np.column_stack([np.full(13, 101.5), 34 + (LANE - 34) * 0.35])
        T[kicker] = tee - (2.5, 0.8)
        self.holder = kicker
        self.arrange(T, rng.uniform(56, 74))
        self.goal_kick(kicker, tee, 2)
        return ("kickoff", 1 - side)

    def goal_kick(self, kicker, tee, points, kind="Conversion"):
        """A kick at goal, as a play of its own with no tackle number."""
        rng = self.rng
        self.moment = "live"  # nobody is replaced until the kick is taken, least of all the kicker
        self.holder = None
        self.ball[:2], self.ball[2] = tee, 0.15
        self.T[kicker], self.S[kicker] = tee, 3.5
        for _ in range(100):
            self.step()
            if np.hypot(*(self.P[kicker] - tee)) < 0.6:
                break
        self.T[kicker] = self.P[kicker]
        self.begin(*map(float, tee), None, None)
        first = self.n - 1
        distance, wide = 100 - tee[0], abs(tee[1] - 34)
        chance = 0.87 - 0.0078 * wide - 0.004 * max(0, distance - 24) + 0.25 * (self.of("boot", kicker) - 1.2)
        good = rng.random() < chance
        end = np.array([103.0, 34 + (rng.uniform(-2, 2) if good else rng.choice((-1, 1)) * rng.uniform(3.6, 7))])
        steps = round(np.hypot(*(end - tee)) / 24 * HZ)
        self.wait(steps * DT)
        self.fly(first, self.n - 1, self.world(tee), self.world(end), 7, 0.15, 5)
        self.ball[:2], self.ball[2] = end, 0.1
        self.act("kick", kicker, at=self.view(tee), end=self.view(end), frame=first, end_frame=self.n - 1, kind=kind,
                 outcome="Goal" if good else "Missed", seconds=steps * DT)
        if good:
            self.score[self.att] += points
        self.finish("Kick", end)
        self.moment = "dead"
        return good

    # --- kicks -----------------------------------------------------------------------

    def aim(self, kicker, kind):
        """Landing spot, hang time and roll for a kick."""
        rng = self.rng
        x, y = self.P[kicker]
        left = rng.random() < self.traits(kicker).kick_left
        skill = self.of("boot", kicker) / AVERAGE_BOOT
        rushed = self.pressure(kicker, KICK_REACH) if kind not in ("Kick-off", "Drop-out") else 0
        wobble = (1 + KICK_WILDER * rushed) / skill ** KICK_AIM
        carry = skill ** KICK_LENGTH * (1 - KICK_SHORTER * rushed) * self.traits(kicker).kick_length

        def corner(low, high):
            depth = rng.uniform(low, high)
            return depth if left else 68 - depth
        if kind == "Bomb":
            end = min(101, x + carry * rng.uniform(25, 38)), corner(9, 24)
            hang, roll = rng.uniform(3.7, 4.7) * skill ** 0.6, 3
        elif kind == "Crossfield":
            end = rng.uniform(95, 101.5), corner(4, 11)
            hang, roll = rng.uniform(2.6, 3.3), 3
        elif kind == "Chip":
            end = min(101, x + carry * rng.uniform(13, 19)), min(62, max(6, y + rng.uniform(-9, 9)))
            hang, roll = rng.uniform(1.6, 2.1), 4
        elif kind == "Grubber":
            end = min(100, x + rng.uniform(8, 15)), y + (0.55 * (corner(12, 27) - y))
            hang, roll = 0.7, 10
        elif kind == "Clearing":
            end = min(94, x + carry * rng.uniform(32, 46)), corner(6, 28)
            hang, roll = rng.uniform(2.9, 3.7), 7
        elif kind == "40/20 attempt":
            end = min(88, x + carry * rng.uniform(46, 54)), corner(1.5, 6)
            hang, roll = rng.uniform(2.6, 3), 8
        elif kind == "Drop-out":
            end = rng.uniform(46, 60), rng.uniform(12, 56)
            hang, roll = rng.uniform(3.4, 4.2), 5
        elif kind == "Kick-off":
            across = rng.uniform(8, 34)
            end = rng.uniform(86, 97), across if rng.random() < self.traits(kicker).kickoff_left else 68 - across
            hang, roll = rng.uniform(3.9, 4.6), 4
        else:
            raise ValueError(kind)
        end = np.array(end, float) + np.array([rng.gauss(0, 1.8), rng.gauss(0, 2.0)]) * wobble
        end[1] = min(72.5, max(-4.5, end[1]))  # a kick this far out is followed no further
        reach = np.hypot(*(end - self.P[kicker]))
        if kind != "Grubber" and reach / hang > 23:
            hang = reach / 23
        return end, hang, roll

    def kick(self, kicker, kind):
        """Kick, chase and gather. Returns the next state."""
        rng = self.rng
        self.moment = "live"
        end, hang, roll = self.aim(kicker, kind)
        near = self.close_defenders(kicker, 2.5)
        frame = self.n - 1
        start = self.P[kicker].copy()
        self.holder = None
        self.ball[:2], self.ball[2] = start, 1.0
        onside = start[0]
        general = kind not in ("Kick-off", "Drop-out")
        record = {"kind": kind, "defenders": near}

        if general and near and rng.random() < 0.05 * near:
            action = self.act("kick", kicker, end=self.view(start), frame=frame, kind=kind, outcome="Charged down", seconds=0.0,
                              defenders=near)
            who, why = self.loose((-rng.uniform(2, 7), rng.uniform(-3, 3)))
            action["end"] = self.view(self.ball[:2])
            action["end_frame"] = self.n - 1
            if who is None:
                self.finish("Touch" if why == "touch" else "Kick", self.view(self.ball[:2]))
                x, y = self.ball[:2]
                return ("dropout_by", self.att) if why == "dead" else ("scrum", 100 - x, 68 - y, True)
            return self.gathered(who, action, live=True)

        steps = max(3, round(hang * HZ))
        d = self.defence
        chasers = sorted((s for s in self.attack if s != kicker and self.ok(s)),
                         key=lambda s: np.hypot(*(self.P[s] - end)) / self.of("top_speed", s))
        catchers = sorted((s for s in d if self.ok(s)),
                          key=lambda s: np.hypot(*(self.P[s] - end)) + (0 if self.role(s) in (1, 2, 5) or not general else 5))
        for k in range(steps):
            spot = np.clip(end, (-6, 0.8), (106, 67.2))
            self.T[self.attack] = np.column_stack([np.minimum(self.P[self.attack, 0] + 6, end[0] - 4),
                                                   self.P[self.attack, 1] + 0.12 * (end[1] - self.P[self.attack, 1])])
            self.S[self.attack] = 4.4 if general else 5.2
            self.T[d] = np.column_stack([np.maximum(self.P[d, 0], np.minimum(end[0] - 9, 95)),
                                         self.P[d, 1] + 0.15 * (end[1] - self.P[d, 1])])
            self.S[d] = 3.2
            for n, slot in enumerate(chasers[:3]):
                self.T[slot], self.S[slot] = spot + ((0, 0), (-3, 3), (-4, -3))[n], 10
            for n, slot in enumerate(catchers[:2]):
                self.T[slot], self.S[slot] = spot + ((0, 0), (3, 0))[n], 10
            self.step()
        last = self.n - 1
        peak = 0.25 if kind == "Grubber" else GRAVITY * hang * hang / 8
        gaps = np.sqrt(((self.P - end) ** 2).sum(1)) + 99 * ~self.able()
        inside = 0 < end[1] < 68 and end[0] < 100 + IN_GOAL
        under = [int(s) for s in np.argsort(gaps) if gaps[s] < 1.7] if inside and kind != "Grubber" else []
        flight = {"frame": frame, "end_frame": last, "seconds": steps * DT, **record}

        def draw(to):
            self.fly(frame, last, self.world(start), self.world(to), peak, 1.0, 1.0 if under else 0.1)
            self.ball[:2], self.ball[2] = to, 1.0 if under else 0.1

        if not inside:  # out on the full
            draw(end)
            action = self.act("kick", kicker, end=self.view(end), outcome="Touch" if end[0] < 100 else "Dead", **flight)
            if end[0] >= 100:
                self.finish("Kick", self.view(end))
                return ("twenty",)
            self.finish("Touch", self.view(end))
            if kind in ("Kick-off", "Drop-out"):
                return "penalty", 50.0, 34.0, True
            return "handover", 100 - start[0], 68 - start[1], "Handover"

        if under:
            ours = [s for s in under if s // 13 == self.att]
            theirs = [s for s in under if s // 13 != self.att]
            contested = bool(ours and theirs)
            if contested:
                draw_of_luck = rng.random()
                who = theirs[0] if draw_of_luck < 0.58 else ours[0]
            else:
                who = under[0]
            draw(self.P[who])
            risks = {"Unforced": 0.012, "Pressure": 0.1 if contested else 0.012 * self.close_defenders(who, 5),
                     "Wet ball": 0.03 * self.wet, "Tired": 0.03 * self.tired(who)}
            if rng.random() < sum(risks.values()) * self.clumsy(who) * self.traits(who).dropped_kicks:
                lost_by_them = who // 13 != self.att
                self.act("kick", kicker, end=self.view(self.P[who]), other=who,
                         outcome="Knocked on by them" if lost_by_them else "Caught", contested=contested, **flight)
                self.error(who, "Knock-on from a kick", risks, int(contested))
                return self.gone_wrong("Dropped", who)
            action = self.act("kick", kicker, end=self.view(self.P[who]), other=who, outcome="Caught", contested=contested, **flight)
            self.take(who)
            return self.gathered(who, action, on_full=True)

        draw(end)
        action = self.act("kick", kicker, end=self.view(end), outcome="Caught", contested=False, **flight)
        way = end - start
        way = way / (np.hypot(*way) + 1e-9)
        bounce = rng.uniform(0.6, 1.2) * roll
        spin = rng.gauss(0, 1.2)
        if kind == "40/20 attempt":
            spin = (-1 if end[1] < 34 else 1) * rng.uniform(0, 4)
        who, why = self.loose(way * bounce + (0, spin), 8)
        if who is None:
            x, y = self.ball[:2]
            if why == "touch":
                good = kind == "40/20 attempt" and start[0] <= 40 and x >= 80
                action["outcome"] = "40/20" if good else "Touch"
                self.finish("Touch", self.view((x, y)))
                if good:
                    self.sets += 1
                    return "tap", float(x), float(np.clip(y, 10, 58)), "40/20", 1
                if kind in ("Kick-off",):
                    return "dropout_by", 1 - self.att
                return "scrum", 100 - x, 68 - y, True
            action["outcome"] = "Dead"
            self.finish("Kick", self.view((x, y)))
            if kind in ("Kick-off",):
                return "dropout_by", 1 - self.att
            return ("twenty",)
        return self.gathered(who, action)

    def gathered(self, who, action, on_full=False, live=False):
        """Someone has the ball after a kick."""
        general = action["kind"] not in ("Kick-off", "Drop-out")
        action["other"] = int(self.seat[who])
        action["catch"], action["catch_frame"] = self.view(self.P[who]), self.n - 1
        x, y = map(float, self.P[who])
        if who // 13 == self.att:
            if not live:
                action["outcome"] = "Regathered"
            if x >= 100:
                action["outcome"] = "Try"
                self.act("run", who, end=self.view((x, y)), frame=self.n - 1, end_frame=self.n - 1, kind="Support run",
                         outcome="Try", seconds=0.0)
                return self.score_try(who)
            self.finish("Kick", self.view((x, y)))
            self.sets += 1
            self.begin(x, y, 1, "Kick return")
            return self.carry(who, (), "Support run", None)
        if x > 100:
            if on_full and general:
                self.finish("Kick", self.view((x, y)))
                return ("twenty",)
            if self.close_defenders(who, 9):
                self.wait(0.5)
                if general:
                    action["outcome"] = "Forced drop-out"
                self.finish("Kick", self.view((x, y)))
                return "dropout_by", 1 - self.att
        self.finish("Kick", self.view((x, y)))
        self.turn_over({"Kick-off": "Kick-off", "Drop-out": "Drop-out"}.get(action["kind"], "Kick return"))
        self.holder = who
        return self.carry(who, (), "Kick return", None)

    # --- restarts ----------------------------------------------------------------------

    def give_penalty(self, offender, kind):
        """A full penalty against `offender`, during a play."""
        self.act("penalty", offender, kind=kind)
        at = self.ball[:2].copy()
        ours = offender // 13 == self.att
        self.finish("Penalty", self.view(at))
        if self.rng.random() < (0.1 if kind in ("High tackle", "Offside") else 0.03):
            self._sin_bin(offender)
        if ours:
            return "penalty", 100 - at[0], 68 - at[1], True
        return "penalty", at[0], at[1], False

    def do_kickoff(self, side, first=False):
        if side != self.att:
            self.flip()
        kicker = self.pick((7, 6, 1))
        T = np.zeros((26, 2))
        T[self.attack] = np.column_stack([np.full(13, 47.5), LANE])
        spots = {1: (90, 34), 2: (87, 12), 5: (87, 56), 3: (76, 14), 4: (76, 54), 6: (78, 34), 7: (82, 24), 9: (82, 44),
                 8: (66, 26), 10: (66, 42), 13: (63, 34), 11: (62, 52), 12: (62, 16)}
        for role, spot in spots.items():
            T[self.d(role)] = spot
        T[kicker] = 47.8, 34
        self.holder = None
        self.ball[:] = 50, 34, 0.15
        if first:
            self.P, self.V[:] = T + self.noise.normal(0, 0.8, (26, 2)), 0
            self.P[self.attack, 0] = np.minimum(self.P[self.attack, 0], 49)
            self.T = T.copy()
            self._record()
            self.wait(1.0)
        else:
            self.arrange(T, self.rng.uniform(20, 28))
        self.T[kicker], self.S[kicker] = (50.3, 34), 4
        for _ in range(12):
            self.step()
            if self.P[kicker, 0] > 49.4:
                break
        self.sets += 1
        self.begin(*map(float, self.P[kicker]), None, "Kick-off")
        return self.kick(kicker, "Kick-off")

    def do_dropout(self, side):
        """`side` kicks from its own goal line."""
        if side != self.att:
            self.flip()
        kicker = self.pick((7, 6, 1))
        T = np.zeros((26, 2))
        T[self.attack] = np.column_stack([np.full(13, -1.0), LANE])
        T[self.defence] = np.column_stack([np.where(np.isin(np.arange(1, 14), (1, 2, 5, 6, 7)), 52.0, 24.0), 68 - LANE])
        T[self.d(1)] = 58, 34
        T[kicker] = -0.8, 34
        self.holder = kicker
        self.arrange(T, self.rng.uniform(18, 26))
        self.sets += 1
        self.begin(*map(float, self.P[kicker]), None, "Drop-out")
        return self.kick(kicker, "Drop-out")

    def do_scrum(self, x, y, turned):
        """Six forwards a side pack down. (x, y) is seen by the team that feeds it."""
        rng = self.rng
        if turned:
            self.flip()
        self.sets += 1
        x = float(np.clip(x, 10, 90))
        y = float(rng.choice((12, 20, 34)) if y < 34 else rng.choice((56, 48, 34)))
        T = self.shape(x, y, 1)
        pack = ((8, 1, -1.1), (10, 1, 1.1), (9, 1, 0), (11, 2.2, -.8), (12, 2.2, .8), (13, 3.2, 0))
        for role, back, side in pack:
            T[self.a(role)], T[self.d(role)] = (x - back, y + side), (x + back, y + side)
        for role, lane in ((5, 5), (4, 15), (6, 26), (7, y), (1, 40), (3, 53), (2, 63)):
            T[self.a(role)] = x - (6 if role == 7 else 9), min(65, max(3, lane + 0.2 * (y - 34) if role != 7 else y + (6 if y < 40 else -6)))
        for role, lane in ((2, 5), (3, 16), (7, 27), (6, 41), (4, 53), (5, 63)):
            T[self.d(role)] = min(x + 10, 99), lane
        T[self.d(1)] = min(x + 28, 101), 34
        self.holder = None
        self.ball[:] = x, y, 0.1
        self.arrange(T, rng.uniform(24, 36))
        lock = self.pick((13, 11, 12))
        self.T[lock], self.S[lock] = (x - 3.0, y), 3
        self.wait(1.2)
        self.roll_to(lock, 4)
        self.begin(x, y, 1, "Scrum")
        half = self.pick((7, 6), but=(lock,))
        favoured = self.traits(half).scrum_left
        chain = [half] + self.wide_men(half, rng.choice((2, 3)), None if favoured == 0.5 else rng.random() < favoured)
        for slot in [self.a(r) for r in (8, 9, 10, 11, 12)] + [self.d(r) for r in (8, 9, 10, 11, 12, 13)]:
            self.stun[slot] = self.n + 12
        return self.carry(lock, chain, "Edge run", "Short")

    def roll_to(self, slot, steps=3):
        """The ball travels along the ground to a player's hands."""
        first, start = self.n - 1, self.ball.copy()
        self.holder = None
        for _ in range(steps):
            self.step()
        self.fly(first, self.n - 1, self.world(start[:2]), self.world(self.P[slot]), 0, 0.1, 0.8)
        self.take(slot)

    def do_penalty(self, x, y, turned):
        rng = self.rng
        if turned:
            self.flip()
        self.sets += 1
        x, y = float(np.clip(x, 3, 95)), float(np.clip(y, 3, 65))
        lead = self.score[self.att] - self.score[1 - self.att]
        late = self.now > 2 * HALF - 1200
        kicker = max((s for s in self.attack if self.ok(s)), key=lambda s: self.of("boot", s))
        if x > 62 and abs(y - 34) < 26 and rng.random() < (0.3 if late and -2 <= lead <= 6 else 0.05):
            tee = np.array([min(x, 82), y])
            T = self.shape(tee[0], tee[1], 1)
            T[self.defence, 0] = np.maximum(T[self.defence, 0], 96)
            T[kicker] = tee - (2.5, 0.8)
            self.holder = kicker
            self.arrange(T, rng.uniform(45, 65))
            if self.goal_kick(kicker, tee, 2, "Penalty goal"):
                return "kickoff", 1 - self.att
            return ("twenty",)
        if x < 72:  # find touch, then tap ten metres in from there
            T = self.shape(x, y, 1)
            T[kicker] = x - 1, y
            self.holder = kicker
            self.arrange(T, rng.uniform(16, 26))
            self.begin(*map(float, self.P[kicker]), None, "Penalty")
            first, start = self.n - 1, self.P[kicker].copy()
            left = y < 34
            end = np.array([min(91, x + rng.uniform(20, 36)), -0.6 if left else 68.6])
            steps = round(np.hypot(*(end - start)) / 20 * HZ)
            self.holder = None
            self.T[:, 0] += 8
            self.wait(steps * DT)
            self.fly(first, self.n - 1, self.world(start), self.world(end), 5, 1, 1)
            self.ball[:2], self.ball[2] = end, 0.1
            self.act("kick", kicker, end=end, frame=first, end_frame=self.n - 1, kind="Touch finder", outcome="Touch",
                     seconds=steps * DT)
            self.finish("Touch", end)
            x, y = float(end[0]), 10.0 if left else 58.0
            return "tap", x, y, "Penalty", 1
        return "tap", x, y, "Penalty", 1

    def do_tap(self, x, y, start, tackle, seconds=None):
        """Restart with a tap from (x, y), the defence ten metres back."""
        half = self.pick((9, 7, 6))
        T = self.shape(x, y, 1)
        T[half] = x - 0.8, y
        self.holder = half
        self.arrange(T, seconds or self.rng.uniform(11, 18), cap=5.5)
        return self.run_play(x, y, tackle, start, half)

    def do_twenty(self):
        self.flip()
        self.sets += 1
        return self.do_tap(20.0, self.rng.uniform(24, 44), "20 m tap", 0, self.rng.uniform(9, 16))

    # --- the set -------------------------------------------------------------------------

    def first_receiver(self, half):
        """Who an edge play goes through first."""
        share = self.traits(half).six_first
        return self.pick((6, 7, 13) if share and self.rng.random() < share else (7, 6, 13), but=(half,))

    def wide_men(self, half, count, go_left=None):
        """Who the ball goes through on one side after the halfback."""
        y = self.P[half, 1]
        if go_left is None:
            go_left = self.rng.random() < self.traits(half).shift_left + (y - 34) / 80
        names = (6, 11, 1, 4, 5) if go_left else (6, 12, 1, 3, 2)
        ordered = sorted((self.a(r) for r in names if self.a(r) != half and self.ok(self.a(r))),
                         key=lambda s: self.P[s, 1], reverse=go_left)
        ahead = [s for s in ordered if (self.P[s, 1] < y - 2 if go_left else self.P[s, 1] > y + 2)]
        if not ahead:
            return []
        keep = sorted(self.rng.sample(range(len(ahead)), min(count, len(ahead))))
        return [ahead[k] for k in keep]

    def stand(self, targets, x, y, tackle):
        """Vary where the backs wait, as every team does from one ruck to the next."""
        rng = self.rng
        left = rng.random() < min(0.8, max(0.2, y / 68))
        depth = rng.uniform(12, 15) if rng.random() < {5: 0.4, 6: 0.75}.get(tackle, 0.25) else rng.uniform(6, 9)
        targets[self.a(7)] = max(-6, x - depth), min(65, max(3, y + rng.uniform(6, 12) * (-1 if left else 1)))
        side = rng.choice((-1, 0, 1))
        targets[self.a(1), 1] = min(64, max(4, y + side * rng.uniform(7, 16) + rng.uniform(-1.5, 1.5)))
        if rng.random() < 0.3:
            targets[self.a(1), 0] = max(-6, x - rng.uniform(7, 9))
        left = rng.random() < min(0.8, max(0.2, y / 68))
        targets[self.a(6), 1] = min(64, max(4, y + rng.uniform(9, 16) * (-1 if left else 1)))
        if rng.random() < 0.2:
            wide = rng.uniform(15, 19) * (-1 if y > 34 else 1)
            targets[self.a(13), 1] = y + wide
        if rng.random() < 0.18 and y > 18:
            targets[self.a(8), 1], targets[self.a(10), 1] = y - rng.uniform(8, 11), y - rng.uniform(4, 6)
        if rng.random() < 0.25:
            for role in EDGE_LINE:
                targets[self.a(role), 0] = max(-6, x - rng.uniform(3, 4.5))
        if rng.random() < 0.3:
            targets[self.a(6), 0] = max(-6, x - rng.uniform(12, 15))
        if rng.random() < 0.2:
            for role in (2, 3, 4, 5, 11, 12):
                targets[self.a(role), 1] = y + 0.55 * (targets[self.a(role), 1] - y)
        if rng.random() < 0.2:
            targets[self.a(4), 1] = targets[self.a(5), 1] + rng.uniform(1.5, 2.5)
        for role, lane in ((5, rng.uniform(15, 20)), (2, rng.uniform(48, 53))):
            if rng.random() < 0.18:
                targets[self.a(role), 1] = lane

    def visible(self, x, y, half):
        """What a defender can see as the ball is played."""
        before = self.plays[-1] if self.plays else None
        same = before and before["side"] == self.att and before["set_number"] == self.sets and before["result"] == "Tackle"
        return {"x": x, "y": y, "halfback": self.P[self.a(7)], "fullback": self.P[self.a(1)],
                "five_eighth": self.P[self.a(6)], "left_winger": self.P[self.a(5)], "right_winger": self.P[self.a(2)],
                "carrier": self.last_carrier, "tacklers": self.last_tacklers,
                "lock": self.P[self.a(13)], "props": self.P[[self.a(8), self.a(10)]],
                "edges": self.P[[self.a(r) for r in EDGE_LINE]], "set_start": self.play["set_start"],
                "line": self.P[self.attack], "left_centre": self.P[self.a(4)],
                "fresh": any(0 < self.on_since.get(int(seat), 0) > self.now - 180 for seat in self.seat[self.attack]),
                "half_clock": self.now - (self.half_ends[0] / HZ if self.half_ends else 0),
                "lead": self.score[self.att] - self.score[1 - self.att],
                "offload": bool(before) and any(a["kind"] == "Offload" for a in self.actions[-12:]
                                                if a["play"] == before["number"] and a["type"] == "pass"),
                "ruck": (self.last_ruck[1] - self.last_ruck[0]) * DT, "dummy_half": self.role(half),
                "gain": before["end_x"] - before["x"] if same else None,
                "drift": before["end_y"] - before["y"] if same else None}

    def given_away(self, x, y, tackle, half):
        """The choice a tell leads to on this play, if any."""
        if not self.from_ruck:
            return None
        seen = self.visible(x, y, half)
        for tell in self.traits(half).tells:
            if fits(tell, tackle, x) and CUES[tell["cue"]](seen) and self.rng.random() < tell["chance"]:
                return tell["choice"]
        return None

    def ruck(self, c, x, y, tacklers, tackle, new_ball=False):
        """From the tackle being held to the ball being played. Returns the dummy half, or a new state."""
        rng = self.rng
        self.moment = "ruck"
        held = self.n - 1
        tired = self.tired(c)
        pin = np.mean([self.tired(s) for s in tacklers]) if tacklers else 0.3
        base = 2.25 + 0.27 * len(tacklers) + 0.95 * tired - 0.35 * pin + rng.gauss(0, 0.32)
        if rng.random() < 0.1:
            base += rng.uniform(0.6, 2.2)
        base += self.habits[1 - c // 13].opponent_ruck
        if self.now > 3600:
            base += self.traits(c).late_ruck
        if x > 80:
            base += self.traits(c).red_zone_ruck
        wanted = max(1.7, base)
        if x > 99.3:  # held up over the line: the ball is played ten metres out
            x, wanted = 90.0, wanted + 3.5
        markers = tuple(sorted((s for s in tacklers if self.ok(s)), key=lambda s: self.role(s) not in MIDDLES)[:2])
        if len(markers) < 2:
            near = sorted((s for s in self.defence if self.ok(s) and s not in markers),
                          key=lambda s: np.hypot(*(self.P[s] - (x, y))))
            markers = (*markers, *near[:2 - len(markers)])

        def eta(slot):
            liking = {9: 0, 7: 1.5, 6: 1.8, 13: 1.2, 1: 2.0}.get(self.role(slot), 2.6)
            return max(0, np.hypot(*(self.P[slot] - (x - 1, y))) / 6.5 - wanted) * 3 + liking
        half = min((s for s in self.attack if s != c and self.ok(s)), key=eta)
        T = self.shape(x, y, tackle, 11, markers)
        self.stand(T, x, y, tackle)
        T[c] = self.P[c]
        T[half] = x - 0.9, y
        self.T = T
        self.holder = c
        steps = round(wanted * HZ)
        for k in range(steps + 45):
            left = max(0.25, (steps - k) * DT)
            gap = np.sqrt(((self.T - self.P) ** 2).sum(1))
            self.S = np.clip(gap / left, 0.3, 4.2)
            self.S[self.defence] = np.clip(gap[self.defence] / left * 1.05, 0.4, 5.5)
            for slot in tacklers:
                if k < 7:
                    self.S[slot] = 0.4
            self.S[half] = 5.4 if k < steps else 7
            if abs(self.P[c, 0] - x) > 1:
                self.T[c], self.S[c] = (x, y), 3.2
            else:
                self.S[c] = 0.1
                self.V[c] *= 0.6
            self.step()
            if k >= steps - 1 and np.hypot(*(self.P[half] - (x - 0.9, y))) < 0.9:
                break
        self.last_ruck = (held, self.n - 1)
        self.from_ruck, self.last_carrier, self.last_tacklers = True, self.role(c), len(tacklers)
        self.markers = markers
        return half

    def run_play(self, x, y, tackle, start, half):
        """One tackle of a set, from the ball coming into play."""
        rng = self.rng
        self.begin(x, y, tackle, start)
        lead = self.score[self.att] - self.score[1 - self.att]
        left = 2 * HALF - self.now
        last = tackle == 6
        close = 60 < x < 85 and 12 < y < 56
        plan = self.given_away(x, y, tackle, half)
        self.from_ruck = False

        if close and left < 420 and -1 <= lead <= 1 and tackle >= 4 and rng.random() < 0.5:
            return self.field_goal(half)
        early = rng.random() < {4: 0.05, 5: self.traits(half).kick_early}.get(tackle, 0)
        chasing = left < 240 and lead < 0
        if plan is None and last and rng.random() < (0.35 if chasing else 0.95) or plan is None and early or plan == "kick":
            return self.last_tackle_kick(x, half, last)

        shift = 0.22 + 0.03 * tackle + (0.1 if x > 70 else 0) - (0.12 if x < 20 else 0)
        if last or chasing:
            shift = 0.75
        habits = self.traits(half)
        shift = min(0.85, shift * habits.edge_plays * (habits.ahead_edge if lead >= 6 else 1))
        shift = min(0.85, shift * (habits.restart_edge if start == "Set restart" else 1))
        dart = (0.075 if x < 80 else 0.03) * habits.dummy_half_runs
        roll = rng.random()
        if plan == "dummy-half run":
            return self.carry(half, (), "Dummy-half run", None)
        if plan in ("shift left", "shift right"):
            first = self.first_receiver(half)
            wide = self.wide_men(first, rng.choice((1, 2, 2, 3)), plan == "shift left")
            if wide:
                return self.carry(half, [first] + wide, "Edge run")
        if plan == "hit-up":
            roll = 1
        if roll < dart and not last:
            return self.carry(half, (), "Dummy-half run", None)
        if roll < max(0.075, dart) + shift:
            first = self.first_receiver(half)
            chain = [first] + self.wide_men(first, rng.choices((1, 2, 3), (3, 4, 3))[0])
            return self.carry(half, chain, "Edge run")
        runners = sorted((self.a(r) for r in (8, 10, 13, 11, 12, 3, 4) if self.ok(self.a(r)) and self.a(r) != half),
                         key=lambda s: abs(self.P[s, 1] - y) + abs(self.P[s, 0] - x + 7) + rng.uniform(0, 9)
                         + {3: 9, 4: 9, 11: 5, 12: 5}.get(self.role(s), 0) * (tackle > 1))
        if x < 25 and tackle <= 2 and rng.random() < habits.back_carries:  # outside backs carry it out of their own end
            runners.insert(0, self.pick((rng.choice((2, 5)), 1), but=(half,)))
        if habits.go_to_lock and rng.random() < habits.go_to_lock:
            runners.insert(0, self.pick((13, 8, 10), but=(half,)))
        chain = runners[:1]
        if rng.random() < 0.42 and len(runners) > 1 and runners[0] != runners[1]:
            chain = runners[:2]
        return self.carry(half, chain, "Hit-up")

    def last_tackle_kick(self, x, half, last):
        rng = self.rng
        kicker = self.pick(rng.choices(((7, 6), (6, 7)), (0.72, 0.28))[0], but=(half,))
        self.moment = "live"
        self.broken = False
        self.lane_of = {kicker: self.P[kicker, 1]}
        self.holder = half
        self.stun[list(self.markers)] = self.n + 4
        for k in range(35):
            self.chase(half, (kicker,))
            self.S[half] = 0.8
            self.T[kicker], self.S[kicker] = (min(self.P[kicker, 0] + 0.5, x - 6), self.P[kicker, 1]), 5
            self.step()
            if k >= 2 and self.P[kicker, 0] < self.P[half, 0] - 3:
                break
        else:  # the kicker never got back behind the ball
            return self.carry(half, (), "Dummy-half run", None)
        outcome = self.pass_ball(half, kicker, "Dummy half")
        if outcome != "Caught":
            return self.gone_wrong(outcome, kicker)
        for _ in range(rng.randint(5, 11)):
            self.chase(kicker)
            self.S[self.defence] = np.minimum(self.S[self.defence], 6.6)
            self.T[kicker], self.S[kicker] = self.P[kicker] + (4, 0), 3.0
            self.step()
            if self.space(kicker) < 1.3:
                break
        if x < 45:
            kinds = {"Clearing": 6, "Bomb": 2.2, "40/20 attempt": 0.6 if 18 < self.P[kicker, 0] < 40 else 0}
        elif x < 68:
            kinds = {"Bomb": 6, "Clearing": 1.6, "Chip": 0.5, "Grubber": 0.4}
        else:
            kinds = {"Grubber": 4.4, "Bomb": 2.6, "Crossfield": 2.2, "Chip": 0.9}
        kinds["Bomb"] *= self.traits(kicker).bombs
        if "Grubber" in kinds:
            kinds["Grubber"] *= self.traits(kicker).grubbers
        return self.kick(kicker, rng.choices(list(kinds), list(kinds.values()))[0])

    def field_goal(self, half):
        rng = self.rng
        kicker = self.pick((7, 6), but=(half,))
        self.moment = "live"
        self.broken = False
        self.lane_of = {kicker: self.P[kicker, 1]}
        self.stun[list(self.markers)] = self.n + 5
        if self.pass_ball(half, kicker, "Dummy half") != "Caught":
            return self.gone_wrong("Dropped", kicker)
        for _ in range(5):
            self.chase(kicker)
            self.T[kicker] = self.P[kicker]
            self.step()
        first, start = self.n - 1, self.P[kicker].copy()
        good = rng.random() < 0.55
        end = np.array([106.0, 34 + (rng.uniform(-2, 2) if good else rng.choice((-1, 1)) * rng.uniform(3.6, 8))])
        self.holder = None
        steps = round(np.hypot(*(end - start)) / 23 * HZ)
        self.wait(steps * DT)
        self.fly(first, self.n - 1, self.world(start), self.world(end), 6, 0.3, 4)
        self.ball[:2], self.ball[2] = end, 0.1
        self.act("kick", kicker, end=end, frame=first, end_frame=self.n - 1, kind="Field goal",
                 outcome="Goal" if good else "Missed", seconds=steps * DT)
        if good:
            self.score[self.att] += 1
        self.finish("Kick", end)
        return ("kickoff", 1 - self.att) if good else ("twenty",)

    def after_tackle(self, c, x, y, tacklers):
        """The tackle is complete: play the ball, hand over, restart the count or give a penalty."""
        rng = self.rng
        play = self.play
        tackle = play["tackle"]
        if tackle >= 6:
            self.finish("Tackle", self.view((x, y)))
            self.holder = None
            self.ball[2] = 0.1
            return "handover", 100 - x, 68 - y, "Handover"
        half = self.ruck(c, x, y, tacklers, tackle + 1)
        held, played = self.last_ruck
        at = self.seen(played, c)
        self.act("ruck", c, at=self.seen(held, c), end=at, frame=held, end_frame=played, seconds=(played - held) * DT,
                 defenders=len(tacklers))
        x, y = map(float, self.P[c])
        roll, sloppy = rng.random(), 0.0022 * self.clumsy(c) * (1 + self.tired(c))
        if roll < sloppy:
            self.error(c, "Play-the-ball", {"Unforced": 1, "Tired": 2 * self.tired(c), "Wet ball": 0.5 * self.wet})
            return self.gone_wrong("Dropped", c)
        offender = tacklers[-1] if tacklers else self.markers[0]
        infringed = 0.036 * self.traits(offender).ruck_penalties * (1 + 0.5 * self.tired(offender))
        start, next_tackle = play["set_start"], tackle + 1
        if roll < sloppy + infringed:
            if x < 20 or rng.random() < 0.08:
                return self.give_penalty(offender, rng.choice(("Ruck infringement", "Holding down")))
            self.act("penalty", offender, kind="Ruck infringement", restart=1)
            start, next_tackle = "Set restart", 1
        elif roll < sloppy + infringed + 0.008 * self.habits[1 - self.att].offside:
            return self.give_penalty(self.pick((rng.randint(2, 13),), attacking=False), rng.choice(("Offside", "Offside", "Other", "Dissent")))
        self.finish("Tackle", self.view((x, y)))
        self.holder = None
        self.ball[:2], self.ball[2] = (x, y), 0.1
        self.roll_to(half)
        self.stun[list(self.markers)] = self.n + 14
        return "play", x, y, next_tackle, start, half

    def do_handover(self, x, y, start):
        """The other team plays the ball where it was turned over."""
        self.flip()
        self.sets += 1
        x = float(np.clip(x, 1, 99))
        c = min((s for s in self.attack if self.ok(s) and self.role(s) != 9), key=lambda s: np.hypot(*(self.P[s] - (x, y))))
        self.moment = "ruck"
        self.T = self.shape(x, y, 1)
        self.T[c] = x, y
        self.S[:] = 3.6
        for _ in range(100):
            self.step()
            if np.hypot(*(self.P[c] - (x, y))) < 0.7:
                break
        x, y = map(float, self.P[c])
        half = self.ruck(c, x, y, (), 1)
        self.holder = None
        self.ball[:2], self.ball[2] = (x, y), 0.1
        self.roll_to(half)
        self.stun[list(self.markers)] = self.n + 14
        return "play", x, y, 1, start, half

    # --- the match -----------------------------------------------------------------------

    def play_half(self, kicking_side, ends):
        state = ("kickoff", kicking_side, True)
        while True:
            name, *rest = state
            # The siren ends the half at the next stop in play.
            if self.n >= ends * HZ and name != "kickoff" or (name == "kickoff" and self.n >= ends * HZ):
                if self.play is not None:
                    self.finish("Tackle", self.view(self.P[rest[0]]) if name == "held" else self.view(self.ball[:2]))
                return
            if name == "held":
                state = self.after_tackle(*rest)
            elif name == "play":
                x, y, tackle, start, half = rest
                state = self.run_play(x, y, tackle, start, half)
            elif name == "handover":
                state = self.do_handover(*rest)
            elif name == "tap":
                x, y, start, tackle = rest
                state = self.do_tap(x, y, start, tackle)
            elif name == "dropout_by":
                state = self.do_dropout(rest[0])
            elif name == "dropout":
                state = self.do_dropout(self.att)
            elif name == "twenty":
                state = self.do_twenty()
            else:
                state = {"kickoff": self.do_kickoff, "scrum": self.do_scrum, "penalty": self.do_penalty}[name](*rest)

    def run(self):
        first = self.rng.randint(0, 1)
        self.markers, self.broken, self.lane_of, self.last_touch = (), False, {}, None
        self.play_half(first, HALF)
        self.half_ends.append(self.n)
        for slot in np.flatnonzero(self.leaving):
            self._swap(int(slot))
        self.acute *= 0.08
        self.chronic *= 0.82
        self.stun[:] = 0
        self.moment = "dead"
        self.play_half(1 - first, self.n / HZ + HALF)
        self.half_ends.append(self.n)
        for seat in list(self.on_since):
            self._end_spell(seat, self.n / HZ, reason="full time")
        for name in ("track", "track_seat", "ball_track", "holder_track", "tired_track"):
            setattr(self, name, getattr(self, name)[:self.n])
        return self
