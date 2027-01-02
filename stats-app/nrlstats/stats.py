"""The one place that defines positions and statistics.

Everything else (import, leaderboards, player and team pages) reads from here,
so adding a statistic means adding a column to schema.sql and a line below.
"""

from dataclasses import dataclass

POSITIONS = [
    "Fullback",
    "Winger",
    "Centre",
    "Five-eighth",
    "Halfback",
    "Prop",
    "Hooker",
    "Second row",
    "Lock",
    "Interchange",
]

# Columns a source may supply for each player in each match.
RAW_STATS = [
    "minutes", "tries", "goals", "goal_attempts", "field_goals",
    "two_point_field_goals", "try_assists", "line_breaks",
    "line_break_assists", "tackle_breaks", "offloads", "runs", "run_metres",
    "post_contact_metres", "kick_metres", "forced_dropouts", "tackles",
    "missed_tackles", "errors", "penalties_conceded",
    "passes", "receipts", "hit_ups", "dummy_half_runs",
    "kick_return_metres", "kicks", "bombs", "grubbers",
    "kicks_defused", "ineffective_tackles", "intercepts", "one_on_one_steals",
    "ruck_infringements", "sin_bins", "on_reports",
]

POINTS_SQL = (
    "(4 * COALESCE(s.tries, 0) + 2 * COALESCE(s.goals, 0)"
    " + COALESCE(s.field_goals, 0) + 2 * COALESCE(s.two_point_field_goals, 0))"
)


@dataclass(frozen=True)
class Stat:
    key: str
    label: str
    group: str
    value: str  # SQL for one player in one match
    per: str | None = None  # for rates: SQL for the denominator
    scale: int = 1  # 100 turns a rate into a percentage
    min_volume: float = 0  # for rates: denominator needed per game to be ranked
    volume_label: str = ""
    lower_is_better: bool = False
    places: int = 1  # decimal places

    @property
    def is_rate(self):
        return self.per is not None

    @property
    def suffix(self):
        return "%" if self.scale == 100 else ""


def _count(key, label, group, **kwargs):
    return Stat(key, label, group, f"s.{key}", **kwargs)


_ALL = [
    Stat("points", "Points", "Scoring", POINTS_SQL),
    _count("tries", "Tries", "Scoring"),
    _count("goals", "Goals", "Scoring"),
    Stat("goal_percentage", "Goal kicking %", "Scoring", "s.goals",
         per="s.goal_attempts", scale=100, min_volume=1,
         volume_label="goal attempt"),
    _count("try_assists", "Try assists", "Attack"),
    _count("line_breaks", "Line breaks", "Attack"),
    _count("line_break_assists", "Line break assists", "Attack"),
    _count("tackle_breaks", "Tackle breaks", "Attack"),
    _count("offloads", "Offloads", "Attack"),
    _count("runs", "Runs", "Running"),
    _count("run_metres", "Run metres", "Running"),
    _count("post_contact_metres", "Post-contact metres", "Running"),
    Stat("metres_per_run", "Metres per run", "Running", "s.run_metres",
         per="s.runs", min_volume=5, volume_label="runs"),
    _count("hit_ups", "Hit-ups", "Running"),
    _count("dummy_half_runs", "Dummy half runs", "Running"),
    _count("kick_return_metres", "Kick return metres", "Running"),
    # Weighted by runs, because the source gives each player's average but not how many it is of.
    Stat("ruck_speed", "Play-the-ball seconds", "Running", "(s.play_the_ball_seconds * s.runs)",
         per="(CASE WHEN s.play_the_ball_seconds IS NOT NULL THEN s.runs END)", min_volume=5, volume_label="runs",
         lower_is_better=True, places=2),
    _count("passes", "Passes", "Passing"),
    _count("receipts", "Receipts", "Passing"),
    _count("kicks", "Kicks", "Kicking"),
    _count("bombs", "Bombs", "Kicking"),
    _count("grubbers", "Grubbers", "Kicking"),
    _count("kicks_defused", "Kicks defused", "Kicking"),
    _count("kick_metres", "Kick metres", "Kicking"),
    _count("forced_dropouts", "Forced drop-outs", "Kicking"),
    _count("tackles", "Tackles", "Defence"),
    _count("missed_tackles", "Missed tackles", "Defence", lower_is_better=True),
    Stat("tackle_efficiency", "Tackle efficiency %", "Defence", "s.tackles",
         per="(s.tackles + s.missed_tackles)", scale=100, min_volume=5,
         volume_label="attempted tackles"),
    _count("ineffective_tackles", "Ineffective tackles", "Defence", lower_is_better=True),
    _count("one_on_one_steals", "One-on-one steals", "Defence"),
    _count("intercepts", "Intercepts", "Defence"),
    _count("errors", "Errors", "Discipline", lower_is_better=True),
    _count("penalties_conceded", "Penalties conceded", "Discipline",
           lower_is_better=True),
    _count("ruck_infringements", "Ruck infringements", "Discipline", lower_is_better=True),
    _count("sin_bins", "Sin bins", "Discipline", lower_is_better=True),
    _count("on_reports", "Times on report", "Discipline", lower_is_better=True),
]

STATS = {stat.key: stat for stat in _ALL}

# Figures for a whole team in a match, from team_match_stats.
TEAM_STATS = {stat.key: stat for stat in [
    Stat("completion", "Completion rate", "Team", "t.completion", per="1", scale=100),
    Stat("possession", "Possession", "Team", "t.possession", per="1", scale=100),
    Stat("set_distance", "Metres per set", "Team", "t.set_distance", per="1"),
    Stat("play_the_ball_seconds", "Play-the-ball seconds", "Team", "t.play_the_ball_seconds", per="1", lower_is_better=True, places=2),
    Stat("kick_defusal", "Kicks defused", "Team", "t.kick_defusal", per="1", scale=100),
]}

MODES = {"total": "Total", "game": "Per game", "80": "Per 80 minutes"}


def aggregate_sql(stat, mode):
    """SQL that totals or averages `stat` over the grouped match rows.

    Averages only count matches in which the statistic was recorded.
    """
    if stat.is_rate:
        # Leave out rows where either half is missing, so the halves match.
        both = f"{stat.value} IS NOT NULL AND {stat.per} IS NOT NULL"
        top = f"SUM(CASE WHEN {both} THEN {stat.value} END)"
        bottom = f"SUM(CASE WHEN {both} THEN {stat.per} END)"
        return f"{stat.scale}.0 * {top} / NULLIF({bottom}, 0)"
    if mode == "total":
        return f"SUM({stat.value})"
    if mode == "game":
        games = f"COUNT(DISTINCT CASE WHEN {stat.value} IS NOT NULL THEN s.match_id END)"
        return f"SUM({stat.value}) * 1.0 / NULLIF({games}, 0)"
    if mode == "80":
        timed = f"{stat.value} IS NOT NULL AND s.minutes IS NOT NULL"
        return (
            f"SUM(CASE WHEN {timed} THEN {stat.value} END) * 80.0"
            f" / NULLIF(SUM(CASE WHEN {timed} THEN s.minutes END), 0)"
        )
    raise ValueError(f"Unknown mode: {mode}")


def format_value(stat, value, mode="total"):
    if value is None:
        return "–"
    if stat.is_rate or mode != "total":
        return f"{value:,.{stat.places}f}{stat.suffix}"
    return f"{value:,.0f}"
