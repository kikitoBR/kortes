-- Kortes Desktop: how many cuts a video really made, still to be told to the site (it was
-- unreachable when the video ended). The worker sends them again every few minutes.
-- (init_db splits this file on semicolons: none in comments.)
CREATE TABLE IF NOT EXISTS pending_settlements (
    id VARCHAR(250) PRIMARY KEY,
    payload JSONB NOT NULL,
    created_at TIMESTAMPTZ NOT NULL DEFAULT NOW()
);
