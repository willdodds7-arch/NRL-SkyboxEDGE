-- One row of provenance: where the data came from and whether it is made up.
CREATE TABLE source (
    id INTEGER PRIMARY KEY CHECK (id = 1),
    name TEXT NOT NULL,
    is_sample INTEGER NOT NULL CHECK (is_sample IN (0, 1)),
    terms_url TEXT,
    may_share INTEGER NOT NULL DEFAULT 0, -- 1 if the terms let a copy of the data go in a preview
    imported_at TEXT NOT NULL,
    fetched_at TEXT -- when the source was last asked, if the files say. Older files can be imported again later
);

CREATE TABLE teams (
    team_id TEXT PRIMARY KEY,
    name TEXT NOT NULL UNIQUE,
    abbreviation TEXT NOT NULL UNIQUE,
    colour TEXT NOT NULL
);

CREATE TABLE players (
    player_id TEXT PRIMARY KEY,
    name TEXT NOT NULL,
    height INTEGER, -- centimetres
    weight INTEGER, -- kilograms
    born TEXT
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
    -- Worked out at import: days since each side's last match that season.
    home_rest INTEGER,
    away_rest INTEGER,
    weather TEXT CHECK (weather IN ('Dry', 'Wet')),
    venue TEXT,
    city TEXT,
    kick_off TEXT, -- in UTC
    attendance INTEGER,
    conditions TEXT, -- the source's own word for the weather
    ground TEXT, -- and for the state of the ground
    referee TEXT,
    -- At kick-off, except rain, which is the total over the match.
    temperature REAL, -- degrees Celsius
    humidity INTEGER,
    rain REAL, -- millimetres
    wind REAL, -- kilometres an hour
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
    passes INTEGER,
    receipts INTEGER,
    hit_ups INTEGER,
    dummy_half_runs INTEGER,
    kick_return_metres INTEGER,
    kicks INTEGER,
    bombs INTEGER,
    grubbers INTEGER,
    kicks_defused INTEGER,
    ineffective_tackles INTEGER,
    intercepts INTEGER,
    one_on_one_steals INTEGER,
    ruck_infringements INTEGER,
    sin_bins INTEGER,
    on_reports INTEGER,
    play_the_ball_seconds REAL, -- the average for this player's own play-the-balls
    -- From GPS or tracking, when the source has it.
    distance REAL, -- metres
    high_speed_metres REAL,
    sprints INTEGER,
    top_speed REAL, -- metres a second
    PRIMARY KEY (match_id, player_id)
) WITHOUT ROWID;
CREATE INDEX stats_player ON player_match_stats (player_id, team_id, position); -- holds all that lineups.py needs of a career
CREATE INDEX stats_team ON player_match_stats (team_id);

-- What a source gives for a whole team, and that its players' figures do not add up to.
CREATE TABLE team_match_stats (
    match_id TEXT NOT NULL REFERENCES matches,
    team_id TEXT NOT NULL REFERENCES teams,
    half_time_score INTEGER,
    possession REAL, -- percent
    sets INTEGER,
    completed_sets INTEGER,
    completion REAL, -- percent
    set_distance REAL, -- metres
    play_the_ball_seconds REAL,
    kick_defusal REAL, -- percent
    interchanges INTEGER,
    coach TEXT,
    PRIMARY KEY (match_id, team_id)
) WITHOUT ROWID;

-- Matches still to be played.
CREATE TABLE fixtures (
    season INTEGER NOT NULL,
    round INTEGER NOT NULL,
    home_team_id TEXT NOT NULL REFERENCES teams,
    away_team_id TEXT NOT NULL REFERENCES teams,
    date TEXT,
    kick_off TEXT, -- in UTC
    venue TEXT,
    city TEXT,
    page TEXT, -- where the source shows the match, without its own address
    PRIMARY KEY (season, round, home_team_id)
);

-- Who was hurt when the data was fetched, in the source's own words.
CREATE TABLE injuries (
    team_id TEXT NOT NULL REFERENCES teams,
    name TEXT NOT NULL,
    player_id TEXT REFERENCES players, -- blank for a player with no matches in this data
    injury TEXT NOT NULL,
    expected_return TEXT NOT NULL,
    PRIMARY KEY (team_id, name)
);

-- Which club each player was with when the data was fetched.
CREATE TABLE squads (
    team_id TEXT NOT NULL REFERENCES teams,
    name TEXT NOT NULL,
    player_id TEXT REFERENCES players,
    PRIMARY KEY (team_id, name)
);

-- The sides named for matches still to be played, which come out a few days before.
CREATE TABLE named_sides (
    season INTEGER NOT NULL,
    round INTEGER NOT NULL,
    team_id TEXT NOT NULL REFERENCES teams,
    jersey INTEGER NOT NULL,
    name TEXT NOT NULL,
    player_id TEXT REFERENCES players, -- blank for a player with no matches in this data
    PRIMARY KEY (season, round, team_id, jersey)
);

-- State of Origin, which players fit in between club matches.
CREATE TABLE rep_games (
    player_id TEXT NOT NULL REFERENCES players,
    date TEXT NOT NULL,
    game TEXT NOT NULL,
    side TEXT NOT NULL,
    minutes INTEGER NOT NULL,
    PRIMARY KEY (player_id, date)
);

-- Pre-season matches. They are kept out of every average, rating and tip, because clubs rest and try out players.
CREATE TABLE trials (
    trial_id TEXT PRIMARY KEY,
    season INTEGER NOT NULL,
    round INTEGER NOT NULL,
    home_team_id TEXT NOT NULL REFERENCES teams,
    away_team_id TEXT NOT NULL REFERENCES teams,
    date TEXT,
    kick_off TEXT, -- in UTC
    venue TEXT,
    city TEXT,
    page TEXT,
    home_score INTEGER, -- blank until it has been played
    away_score INTEGER
);

CREATE TABLE trial_players (
    trial_id TEXT NOT NULL REFERENCES trials,
    team_id TEXT NOT NULL REFERENCES teams,
    player_id TEXT NOT NULL, -- not in the players table until they have played a match that counts
    name TEXT NOT NULL,
    jersey INTEGER,
    position TEXT,
    minutes INTEGER, -- blank until it has been played, 0 for a player who was named and not used
    PRIMARY KEY (trial_id, player_id)
);

-- What happened and when, without where on the field. The team is the one that did it, so
-- an error or a penalty is against that team.
CREATE TABLE match_events (
    match_id TEXT NOT NULL REFERENCES matches,
    number INTEGER NOT NULL,
    clock INTEGER NOT NULL, -- match seconds
    type TEXT NOT NULL,
    detail TEXT,
    team_id TEXT NOT NULL REFERENCES teams,
    player_id TEXT REFERENCES players,
    other_player_id TEXT REFERENCES players, -- who went off, for an interchange
    PRIMARY KEY (match_id, number)
) WITHOUT ROWID;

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
    end_clock REAL,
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
    -- And who scored the last try before it, and how many seconds before.
    last_try_by TEXT REFERENCES teams,
    since_try INTEGER,
    -- Worked out at import by value.py, from the view of the team with the ball:
    -- points expected before and after the play, and who the change is credited to.
    worth REAL,
    worth_after REAL,
    owner_id TEXT REFERENCES players,
    owner_did TEXT, -- run, pass, kick, error or penalty
    -- From tracking (see tracks.py). When the ball leaves the play-the-ball: how far
    -- back the defensive line stands and how wide it is, how fast it then moves up,
    -- and how far behind the ball the attack stands.
    line_back REAL,
    line_width REAL,
    line_speed REAL, -- metres a second
    attack_back REAL,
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
    contact_x REAL, -- where along the field a runner was first touched
    contested INTEGER, -- 1 if a chaser competed for the kick
    restart INTEGER, -- 1 if a penalty was given as a set restart
    -- Worked out at import: the positions the two players played that day.
    position TEXT,
    other_position TEXT,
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
    ended_by TEXT, -- such as interchange, full time or sin bin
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

-- What stands out on the main play explorer pages, worked out ahead by saved.py.
CREATE TABLE saved_findings (
    page TEXT PRIMARY KEY,
    compared INTEGER NOT NULL, -- how many comparisons were made
    found TEXT NOT NULL -- JSON
);

-- Worked out at import by prediction.py: points a match better than an average player or club, after the last match held.
CREATE TABLE player_strengths (
    player_id TEXT PRIMARY KEY REFERENCES players,
    strength REAL NOT NULL
);
CREATE TABLE club_strengths (
    team_id TEXT PRIMARY KEY REFERENCES teams,
    strength REAL NOT NULL
);
-- How many winners were picked in seasons that the prediction was not built on, and by two simpler ways.
CREATE TABLE prediction_record (
    season INTEGER PRIMARY KEY,
    matches INTEGER NOT NULL,
    likely_right INTEGER NOT NULL, -- from the likely sides
    named_right INTEGER NOT NULL, -- from the sides that played
    ladder_right INTEGER NOT NULL, -- by picking the higher side on the ladder
    home_right INTEGER NOT NULL -- by always picking the home side
);

-- Worked out at import: the statistics that at least one player has in at least one match.
CREATE TABLE recorded_stats (stat TEXT PRIMARY KEY);
