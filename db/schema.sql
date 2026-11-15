CREATE TABLE IF NOT EXISTS tasks (
    id uuid PRIMARY KEY DEFAULT gen_random_uuid(),
    title text NOT NULL CHECK (char_length(title) BETWEEN 1 AND 200),
    deadline timestamptz,
    created_at timestamptz NOT NULL DEFAULT clock_timestamp(),
    completed_at timestamptz
);

CREATE TABLE IF NOT EXISTS task_cache_version (
    singleton boolean PRIMARY KEY DEFAULT true CHECK (singleton),
    generation uuid NOT NULL DEFAULT gen_random_uuid(),
    version bigint NOT NULL DEFAULT 0
);
INSERT INTO task_cache_version (singleton) VALUES (true) ON CONFLICT DO NOTHING;

CREATE TABLE IF NOT EXISTS outbox (
    id uuid PRIMARY KEY DEFAULT gen_random_uuid(),
    task_id uuid NOT NULL UNIQUE,
    title text NOT NULL,
    deadline timestamptz,
    completed_at timestamptz NOT NULL,
    published_at timestamptz
);
CREATE INDEX IF NOT EXISTS outbox_pending ON outbox (completed_at, id)
    WHERE published_at IS NULL;

CREATE TABLE IF NOT EXISTS task_history (
    event_id uuid PRIMARY KEY REFERENCES outbox (id),
    task_id uuid NOT NULL,
    title text NOT NULL,
    deadline timestamptz,
    completed_at timestamptz NOT NULL,
    outcome text NOT NULL CHECK (outcome IN ('on_time', 'late', 'no_deadline'))
);
CREATE INDEX IF NOT EXISTS task_history_recent ON task_history (completed_at DESC, event_id DESC);
