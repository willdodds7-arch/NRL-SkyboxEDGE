-- One row of provenance: where the data came from and whether it is made up.
CREATE TABLE source (
    id INTEGER PRIMARY KEY CHECK (id = 1),
    name TEXT NOT NULL,
    is_sample INTEGER NOT NULL CHECK (is_sample IN (0, 1)),
    terms_url TEXT,
    imported_at TEXT NOT NULL
);

CREATE TABLE teams (
    team_id TEXT PRIMARY KEY,
    name TEXT NOT NULL UNIQUE,
    abbreviation TEXT NOT NULL UNIQUE,
    colour TEXT NOT NULL
);

CREATE TABLE players (
    player_id TEXT PRIMARY KEY,
    name TEXT NOT NULL
);

CREATE TABLE matches (
    match_id TEXT PRIMARY KEY,
    season INTEGER NOT NULL,
    round INTEGER NOT NULL,
    stage TEXT NOT NULL CHECK (stage IN ('regular', 'finals')),
    date TEXT NOT NULL,
    home_team_id TEXT NOT NULL REFERENCES teams,
    away_team_id TEXT NOT NULL REFERENCES teams,
    home_score INTEGER NOT NULL,
    away_score INTEGER NOT NULL,
    CHECK (home_team_id <> away_team_id)
);
CREATE INDEX matches_season_round ON matches (season, round);

CREATE TABLE byes (
    season INTEGER NOT NULL,
    round INTEGER NOT NULL,
    team_id TEXT NOT NULL REFERENCES teams,
    PRIMARY KEY (season, round, team_id)
);

-- Team and position are stored per match, because players change both.
-- A NULL stat means "the source did not record it", which is not zero.
CREATE TABLE player_match_stats (
    match_id TEXT NOT NULL REFERENCES matches,
    player_id TEXT NOT NULL REFERENCES players,
    team_id TEXT NOT NULL REFERENCES teams,
    position TEXT NOT NULL,
    jersey INTEGER,
    minutes INTEGER,
    tries INTEGER,
    goals INTEGER,
    goal_attempts INTEGER,
    field_goals INTEGER,
    two_point_field_goals INTEGER,
    try_assists INTEGER,
    line_breaks INTEGER,
    line_break_assists INTEGER,
    tackle_breaks INTEGER,
    offloads INTEGER,
    runs INTEGER,
    run_metres INTEGER,
    post_contact_metres INTEGER,
    kick_metres INTEGER,
    forced_dropouts INTEGER,
    tackles INTEGER,
    missed_tackles INTEGER,
    errors INTEGER,
    penalties_conceded INTEGER,
    PRIMARY KEY (match_id, player_id)
);
CREATE INDEX stats_player ON player_match_stats (player_id);
CREATE INDEX stats_team ON player_match_stats (team_id);
