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

-- One row per play: one tackle of a set, from play-the-ball to play-the-ball.
-- x is metres from the try line of the team with the ball (0 to 100, in-goal is
-- outside that). y is metres from its left touchline (0 to 68).
CREATE TABLE plays (
    play_id TEXT PRIMARY KEY,
    match_id TEXT NOT NULL REFERENCES matches,
    number INTEGER NOT NULL,
    team_id TEXT NOT NULL REFERENCES teams,
    clock INTEGER NOT NULL,
    score_for INTEGER,
    score_against INTEGER,
    set_number INTEGER NOT NULL,
    set_start TEXT,
    tackle INTEGER,
    x REAL,
    y REAL,
    end_x REAL,
    end_y REAL,
    result TEXT,
    line_break INTEGER,
    clip_start REAL,
    clip_end REAL,
    -- Worked out at import: seconds taken by the play-the-ball before this play.
    ruck_before REAL,
    -- Worked out at import by value.py, from the view of the team with the ball:
    -- points expected before and after the play, and who the change is credited to.
    worth REAL,
    worth_after REAL,
    owner_id TEXT REFERENCES players,
    owner_did TEXT, -- run, pass, kick, error or penalty
    UNIQUE (match_id, number)
);

-- What happened inside a play, in order. Every action uses the play's own x and
-- y, so a tackle is placed from the point of view of the team with the ball.
CREATE TABLE play_actions (
    play_id TEXT NOT NULL REFERENCES plays,
    number INTEGER NOT NULL,
    type TEXT NOT NULL,
    kind TEXT,
    team_id TEXT NOT NULL REFERENCES teams,
    player_id TEXT REFERENCES players,
    other_player_id TEXT REFERENCES players,
    x REAL,
    y REAL,
    end_x REAL,
    end_y REAL,
    outcome TEXT,
    clock REAL, -- match seconds when it started, when the source is that exact
    seconds REAL, -- play-the-ball: tackle called complete to ball played. Kick: time in the air
    defenders INTEGER, -- close enough to affect the action
    contact TEXT, -- how many defenders were touching the player
    reason TEXT,
    reason_by TEXT CHECK (reason_by IN ('tagger', 'app')),
    closest REAL, -- metres to the nearest defender who could reach the player
    closest_player_id TEXT REFERENCES players,
    -- Worked out at import: the player's tackles and runs in the 10 minutes
    -- before, and the seconds since they last came onto the field.
    recent_work INTEGER,
    spell_seconds INTEGER,
    PRIMARY KEY (play_id, number)
);
CREATE INDEX actions_type ON play_actions (type, team_id);

-- What a tackle is worth in each 5 metre strip of the field, for the team with
-- the ball. Worked out at import by value.py.
CREATE TABLE field_values (
    tackle INTEGER NOT NULL,
    strip INTEGER NOT NULL,
    value REAL NOT NULL,
    plays INTEGER NOT NULL,
    PRIMARY KEY (tackle, strip)
);

-- When each player was on the field, in seconds of match time.
CREATE TABLE spells (
    match_id TEXT NOT NULL REFERENCES matches,
    player_id TEXT NOT NULL REFERENCES players,
    seconds_on INTEGER NOT NULL,
    seconds_off INTEGER NOT NULL,
    PRIMARY KEY (match_id, player_id, seconds_on),
    CHECK (seconds_off >= seconds_on)
);

-- Where the players stood just before the ball left dummy half, as jersey,x,y for each
-- player with spaces between, from the view of the team with the ball.
CREATE TABLE formations (
    play_id TEXT PRIMARY KEY REFERENCES plays,
    attack TEXT,
    defence TEXT
);

-- Worked out at import by looks.py, for plays that started from dummy half: what the
-- attack did, and the cues a defender could see beforehand, with | between them.
CREATE TABLE looks (
    play_id TEXT PRIMARY KEY REFERENCES plays,
    call TEXT NOT NULL,
    kick_kind TEXT,
    kick_side TEXT,
    cues TEXT NOT NULL
);

-- Worked out at import by tells.py for whole seasons, because the search is slow. Other
-- ranges of rounds are searched when a page asks for them.
CREATE TABLE tells (
    season INTEGER NOT NULL,
    first_round INTEGER NOT NULL,
    last_round INTEGER NOT NULL,
    team_id TEXT NOT NULL REFERENCES teams,
    found TEXT NOT NULL, -- a JSON list of the fields of Tell
    tried INTEGER NOT NULL,
    last_early INTEGER NOT NULL,
    PRIMARY KEY (season, team_id)
);
