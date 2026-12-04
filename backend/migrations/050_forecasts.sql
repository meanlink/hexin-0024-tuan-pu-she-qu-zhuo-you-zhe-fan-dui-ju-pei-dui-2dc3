CREATE TABLE forecasts (
    season_code text NOT NULL,
    round_number smallint NOT NULL,
    board smallint NOT NULL,
    version text NOT NULL CHECK (version IN ('full','recent')),
    home_prob double precision NOT NULL CHECK (home_prob > 0 AND home_prob < 1),
    computed_at timestamptz NOT NULL DEFAULT now(),
    PRIMARY KEY (season_code, round_number, board, version),
    FOREIGN KEY (season_code, round_number, board) REFERENCES pairings(season_code, round_number, board)
);
CREATE TABLE forecast_marks (
    season_code text NOT NULL,
    round_number smallint NOT NULL,
    board smallint NOT NULL,
    scored boolean NOT NULL,
    full_prob double precision,
    recent_prob double precision,
    marked_at timestamptz NOT NULL DEFAULT now(),
    PRIMARY KEY (season_code, round_number, board),
    FOREIGN KEY (season_code, round_number, board) REFERENCES pairings(season_code, round_number, board),
    CHECK (scored = (full_prob IS NOT NULL AND recent_prob IS NOT NULL))
);
CREATE TABLE forecast_scores (
    season_code text NOT NULL,
    round_number smallint NOT NULL,
    board smallint NOT NULL,
    full_loss double precision NOT NULL CHECK (full_loss >= 0),
    recent_loss double precision NOT NULL CHECK (recent_loss >= 0),
    scored_at timestamptz NOT NULL DEFAULT now(),
    PRIMARY KEY (season_code, round_number, board),
    FOREIGN KEY (season_code, round_number, board) REFERENCES forecast_marks(season_code, round_number, board)
);
