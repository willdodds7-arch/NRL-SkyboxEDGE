"""Clubs, invented squads, and the patterns planted for the insights page to find.

Club names are real, as placeholders. Every player is invented, and nothing
here describes how a real club plays.
"""

import random
from dataclasses import dataclass, field, replace

ROLES = {
    1: "Fullback", 2: "Winger", 3: "Centre", 4: "Centre", 5: "Winger", 6: "Five-eighth", 7: "Halfback",
    8: "Prop", 9: "Hooker", 10: "Prop", 11: "Second row", 12: "Second row", 13: "Lock",
}
# What a bench player is by trade. 2026 rules: six on the bench, four may be used.
BENCH = {14: 9, 15: 8, 16: 10, 17: 12, 18: 3, 19: 11}

CLUBS = {
    "CBR": ("Raiders", "#7ab800"), "SGI": ("Dragons", "#d5002b"), "PAR": ("Eels", "#0a5ec2"),
    "WST": ("Tigers", "#f57600"), "BRI": ("Broncos", "#7a1f4b"), "CBY": ("Bulldogs", "#3b78c9"),
    "CRO": ("Sharks", "#2f9fc4"), "DOL": ("Dolphins", "#c8372d"), "GLD": ("Titans", "#c9a227"),
    "MAN": ("Sea Eagles", "#8a2350"), "MEL": ("Storm", "#5b3a96"), "NEW": ("Knights", "#2b5fa8"),
    "NQL": ("Cowboys", "#4d6fa5"), "NZL": ("Warriors", "#3f8f6b"), "PEN": ("Panthers", "#4f4f57"),
    "SOU": ("Rabbitohs", "#1f7a45"), "SYD": ("Roosters", "#a83246"),
}
FOCUS = ("CBR", "SGI", "PAR", "WST")


@dataclass(frozen=True)
class Traits:
    """How a club plays. Everything is the league norm unless it is planted."""
    strength: float = 1.0           # overall quality; differs by club so that results vary
    kick_left: float = 0.5          # share of attacking kicks aimed at the left
    shift_left: float = 0.5         # share of edge plays that go left when both sides are open
    kick_early: float = 0.6         # share of sets kicked on the fifth tackle, not the last
    offloads: float = 1.0           # multiplies attempted offloads
    late_ruck: float = 0.0          # extra seconds per play-the-ball after the hour
    opponent_ruck: float = 0.0      # extra seconds on every play-the-ball by the other team
    ruck_penalties: float = 1.0     # multiplies ruck infringements
    leaky_edge: tuple = ()          # roles that miss more tackles
    leak: float = 1.0               # how many times more
    late_misses: float = 1.0        # multiplies missed tackles after the hour
    knock_ons: float = 1.0          # multiplies handling errors
    dummy_half_runs: float = 1.0    # multiplies runs from dummy half
    edge_plays: float = 1.0         # multiplies plays that go wide
    bombs: float = 1.0              # multiplies how often an attacking kick is a bomb
    kick_length: float = 1.0        # multiplies the distance of kicks in general play
    slow_start: float = 1.0         # multiplies missed tackles in the first 20 minutes
    own_end_errors: float = 1.0     # multiplies handling errors within 30 metres of its own line
    goal_line_misses: float = 1.0   # multiplies missed tackles within 20 metres of its own line
    late_knock_ons: float = 1.0     # multiplies handling errors after the hour
    dropped_kicks: float = 1.0      # multiplies errors catching kicks
    drive: float = 1.0              # multiplies the push after contact
    grubbers: float = 1.0           # multiplies how often an attacking kick is a grubber
    back_carries: float = 0.4       # share of early carries out of its own end given to outside backs
    kickoff_left: float = 0.5       # share of kick-offs aimed at the left
    scrum_left: float = 0.5         # share of scrum plays that go left; 0.5 leaves it to the field position
    ahead_edge: float = 1.0         # multiplies plays that go wide when 6 or more points ahead
    early_bench: float = 0.0        # minutes earlier that every interchange comes
    cut_outs: float = 1.0           # multiplies passes that skip a player
    third_man: float = 1.0          # multiplies tackles joined by a third or fourth defender
    go_to_lock: float = 0.0         # share of hit-ups set aside for the lock
    after_try: float = 1.0          # multiplies missed tackles in the five minutes after it scores a try
    offside: float = 1.0            # multiplies penalties for offside and dissent
    six_first: float = 0.0          # share of edge plays that go through the five-eighth first, not the halfback
    red_zone_ruck: float = 0.0      # extra seconds per own play-the-ball within 20 metres of the other line
    restart_edge: float = 1.0       # multiplies plays that go wide after a set restart
    tells: tuple = ()               # cues that give away the next play; see CUES in nrlsim/engine.py
    starts: dict = field(default_factory=dict)  # trait -> the round it begins; the norm applies before that

    def in_round(self, number):
        """These traits as they stand in one round."""
        norm = Traits()
        tells = tuple(t for t in self.tells if t.get("rounds", (1, 99))[0] <= number <= t.get("rounds", (1, 99))[1])
        return replace(self, tells=tells, **{name: getattr(norm, name) for name, start in self.starts.items() if number < start})

    def patterns(self):
        """What is planted in this club, in words. Empty when it plays to the league norm."""
        norm = Traits()
        words = {
            "kick_left": f"{self.kick_left:.0%} of attacking kicks are aimed at the left",
            "shift_left": f"{self.shift_left:.0%} of edge plays go left when both sides are open",
            "kick_early": f"Kicks on the fifth tackle in {self.kick_early:.0%} of sets that get there (norm {norm.kick_early:.0%})",
            "offloads": f"Tries {self.offloads:g} times as many offloads",
            "late_ruck": f"Own play-the-balls take {self.late_ruck:+g} s after 60 minutes",
            "opponent_ruck": f"Opponents' play-the-balls take {self.opponent_ruck:+g} s for the whole match",
            "ruck_penalties": f"Gives away {self.ruck_penalties:g} times as many ruck infringements",
            "leak": f"Defenders in jerseys {', '.join(map(str, self.leaky_edge))}, and whoever replaces them, miss "
                    f"{self.leak:g} times as many tackles",
            "late_misses": f"Misses {self.late_misses:g} times as many tackles after 60 minutes",
            "dummy_half_runs": f"Runs from dummy half {self.dummy_half_runs:g} times as often",
            "edge_plays": f"Goes wide {self.edge_plays:g} times as often",
            "bombs": f"Is {self.bombs:g} times as likely to choose a bomb over each other kick",
            "kick_length": f"Bombs, chips and clearing kicks go {self.kick_length:g} times as far",
            "slow_start": f"Misses {self.slow_start:g} times as many tackles in the first 20 minutes",
            "own_end_errors": f"Handling errors are {self.own_end_errors:g} times as likely within 30 m of its own line",
            "goal_line_misses": f"Misses {self.goal_line_misses:g} times as many tackles within 20 m of its own line",
            "late_knock_ons": f"Handling errors are {self.late_knock_ons:g} times as likely after 60 minutes",
            "dropped_kicks": f"Drops {self.dropped_kicks:g} times as many kicks",
            "drive": f"Ball carriers push {self.drive:g} times as hard after contact",
            "grubbers": f"Is {self.grubbers:g} times as likely to choose a grubber over each other kick",
            "back_carries": f"Outside backs take {self.back_carries:.0%} of early hit-ups from inside its own 25 m "
                            f"(norm {norm.back_carries:.0%})",
            "kickoff_left": f"{self.kickoff_left:.0%} of kick-offs are aimed at the left",
            "scrum_left": f"{self.scrum_left:.0%} of plays from a scrum go left when both sides are open",
            "ahead_edge": f"Goes wide {self.ahead_edge:g} times as often when 6 or more points ahead",
            "early_bench": f"Makes every interchange {self.early_bench:g} minutes earlier",
            "cut_outs": f"Skips a player with {self.cut_outs:g} times as many passes",
            "third_man": f"Is {self.third_man:g} times as likely to add a third or fourth tackler",
            "go_to_lock": f"Sets aside {self.go_to_lock:.0%} of hit-ups for the lock",
            "after_try": f"Misses {self.after_try:g} times as many tackles in the 5 minutes after it scores a try",
            "offside": f"Gives away {self.offside:g} times as many penalties away from the ruck contest",
            "six_first": f"{self.six_first:.0%} of edge plays go through the five-eighth first, not the halfback",
            "red_zone_ruck": f"Own play-the-balls take {self.red_zone_ruck:+g} s within 20 m of the other line",
            "restart_edge": f"Goes wide {self.restart_edge:g} times as often after a set restart",
            "knock_ons": f"Handling errors are {self.knock_ons:g} times as likely",
        }
        return {name: text + (f", from round {self.starts[name]}" if name in self.starts else "")
                for name, text in words.items() if getattr(self, name) != getattr(norm, name)}


# The first season's patterns. Anyone can read these, so a fair test of the insights needs others:
# put them in a file outside the repository and pass it with --patterns.
PLANTED = {
    "CBR": {"late_ruck": 0.6, "knock_ons": 2.0, "starts": {"knock_ons": 20}},
    "SGI": {"kick_left": 0.8},
    "PAR": {"leaky_edge": (2, 3, 12), "leak": 2.4},
    "WST": {},
}


@dataclass
class Player:
    player_id: str
    name: str
    role: int
    top_speed: float  # metres a second
    strength: float   # the rest are around 1.0, and higher is better
    tackling: float
    hands: float
    passing: float
    boot: float
    fitness: float


@dataclass
class Club:
    team_id: str
    name: str
    colour: str
    traits: Traits
    squad: dict = field(default_factory=dict)  # jersey -> Player


TOP_SPEED = {1: 9.1, 2: 9.3, 3: 8.9, 4: 8.9, 5: 9.3, 6: 8.5, 7: 8.4, 8: 7.7, 9: 8.2, 10: 7.7, 11: 8.2, 12: 8.2, 13: 8.0}
STRENGTH = {1: 0.92, 2: 1.0, 3: 1.02, 4: 1.02, 5: 1.0, 6: 0.88, 7: 0.84, 8: 1.16, 9: 0.92, 10: 1.16, 11: 1.08, 12: 1.08, 13: 1.1}
TACKLING = {1: 0.8, 2: 0.82, 3: 0.88, 4: 0.88, 5: 0.82, 6: 0.86, 7: 0.84, 8: 1.12, 9: 1.1, 10: 1.12, 11: 1.05, 12: 1.05, 13: 1.14}
FITNESS = {1: 1.15, 2: 1.05, 3: 1.05, 4: 1.05, 5: 1.05, 6: 1.12, 7: 1.12, 8: 0.86, 9: 1.1, 10: 0.86, 11: 1.0, 12: 1.0, 13: 0.95}

FIRST = ("Abel Ari Beau Bodie Cade Callum Cooper Darcy Dane Eli Ezra Finn Flynn Gus Harvey Hugo Isaac Jai Jonah "
         "Kai Kobe Lachie Leo Levi Mace Malakai Miles Nate Noah Otis Pita Quinn Reef Rory Sefa Sione Tama Tate "
         "Toby Vince Wade Zane").split()
STARTS = ("Alder Bram Cren Dorro Ember Fenna Garro Hollo Ister Jarra Kelda Lorra Marro Nerri Orla Penda Quill "
          "Rosta Sorren Tarra Ulver Varro Wenda Yarra Zell").split()
ENDS = "bourne combe dale fell gard holt kiln lock mere nock quist rell stow vane wick".split()


def make_clubs(seed=2026, planted=PLANTED):
    """Every club with 19 invented players, the same each time for one seed."""
    rng = random.Random(seed)
    shared = [tell | {"shared": True} for tell in planted.get("ALL", {}).get("tells", ())]
    names = [f"{first} {start}{end}" for first in FIRST for start in STARTS for end in ENDS]
    rng.shuffle(names)
    clubs = {}
    for team_id, (name, colour) in CLUBS.items():
        mine = planted.get(team_id, {})
        mine = mine | {"tells": (*mine.get("tells", ()), *shared)}
        traits = Traits(strength=round(min(1.09, max(0.91, rng.gauss(1, 0.045))), 3), **mine)
        club = Club(team_id, name, colour, traits)
        for jersey in range(1, 20):
            role = BENCH.get(jersey, jersey)

            def around(value, spread=0.05):
                return round(value * max(0.8, min(1.2, rng.gauss(1, spread))), 3)
            club.squad[jersey] = Player(
                f"{team_id.lower()}-{jersey:02d}", names.pop(), role,
                round(min(9.7, max(7.2, rng.gauss(TOP_SPEED[role], 0.2))), 2),
                around(STRENGTH[role]), around(TACKLING[role]), around(1.05 if role in (1, 6, 7, 9) else 0.98),
                around({7: 1.2, 6: 1.12, 9: 1.15, 1: 1.05, 13: 1.03}.get(role, 0.9)),
                around({7: 1.2, 6: 1.1, 9: 1.0, 1: 0.95}.get(role, 0.8), 0.09), around(FITNESS[role]))
        clubs[team_id] = club
    return clubs
