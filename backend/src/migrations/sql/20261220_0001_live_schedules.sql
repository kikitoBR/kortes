-- Kortes Desktop "Lives agendadas": channels watched every minute. When one goes live a
-- live task starts by itself with the options saved here (the home form's payload).
-- (init_db splits this file on semicolons: none in comments.)
CREATE TABLE IF NOT EXISTS live_schedules (
    id VARCHAR(36) PRIMARY KEY,
    user_id VARCHAR(36) NOT NULL,
    url TEXT NOT NULL,
    title TEXT NOT NULL DEFAULT '',
    options JSONB NOT NULL DEFAULT '{}'::jsonb,
    active BOOLEAN NOT NULL DEFAULT TRUE,
    hours_from SMALLINT,
    hours_to SMALLINT,
    state VARCHAR(20) NOT NULL DEFAULT 'waiting',
    last_error TEXT,
    last_stream_id TEXT,
    last_task_id VARCHAR(36),
    last_started_at TIMESTAMPTZ,
    checked_at TIMESTAMPTZ,
    next_check_at TIMESTAMPTZ,
    created_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    updated_at TIMESTAMPTZ NOT NULL DEFAULT NOW()
);

CREATE UNIQUE INDEX IF NOT EXISTS live_schedules_user_url ON live_schedules (user_id, url);
