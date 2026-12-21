-- Series revisions, occurrences, calculation windows and the transactional outbox.
-- calendar_interval (kind task_plan, state active, task_id) is owned by revision 005.
-- This migration only references it from application code.

CREATE FUNCTION series_array_unique(items anyarray) RETURNS boolean
LANGUAGE sql IMMUTABLE AS $$
  SELECT items IS NULL OR cardinality(items) = (SELECT count(DISTINCT item) FROM unnest(items) AS item)
$$;

CREATE TABLE series (
 id uuid PRIMARY KEY,
 workspace_id uuid NOT NULL REFERENCES workspace(id),
 version bigint NOT NULL DEFAULT 1 CHECK (version >= 1),
 state text NOT NULL CHECK (state IN ('active','stopped')),
 stopped_from_date date,
 created_by uuid NOT NULL,
 created_at timestamptz NOT NULL DEFAULT now(),
 updated_at timestamptz NOT NULL DEFAULT now(),
 UNIQUE (workspace_id, id),
 UNIQUE (workspace_id, id, version),
 FOREIGN KEY (workspace_id, created_by) REFERENCES app_user(workspace_id, id),
 CHECK (
  (state = 'active' AND stopped_from_date IS NULL) OR
  (state = 'stopped' AND stopped_from_date IS NOT NULL)
 )
);

CREATE TABLE series_revision (
 workspace_id uuid NOT NULL,
 series_id uuid NOT NULL,
 version bigint NOT NULL CHECK (version >= 1),
 frequency text NOT NULL CHECK (frequency IN ('daily','weekly','monthly')),
 weekdays smallint[],
 month_day smallint,
 start_date date NOT NULL,
 end_date date,
 timezone text NOT NULL CHECK (char_length(timezone) BETWEEN 1 AND 64),
 skip_dates date[] NOT NULL DEFAULT '{}',
 effective_from_date date NOT NULL,
 task_template jsonb NOT NULL,
 created_by uuid NOT NULL,
 created_at timestamptz NOT NULL DEFAULT now(),
 PRIMARY KEY (workspace_id, series_id, version),
 FOREIGN KEY (workspace_id, series_id) REFERENCES series(workspace_id, id),
 FOREIGN KEY (workspace_id, created_by) REFERENCES app_user(workspace_id, id),
 CHECK (end_date IS NULL OR end_date >= start_date),
 CHECK (
  (frequency = 'daily' AND weekdays IS NULL AND month_day IS NULL) OR
  (frequency = 'weekly' AND month_day IS NULL AND weekdays IS NOT NULL
    AND cardinality(weekdays) BETWEEN 1 AND 7
    AND weekdays <@ ARRAY[1,2,3,4,5,6,7]::smallint[]) OR
  (frequency = 'monthly' AND weekdays IS NULL AND month_day BETWEEN 1 AND 31)
 ),
 CHECK (series_array_unique(weekdays)),
 CHECK (series_array_unique(skip_dates))
);

ALTER TABLE series ADD CONSTRAINT series_current_revision_fk
 FOREIGN KEY (workspace_id, id, version)
 REFERENCES series_revision(workspace_id, series_id, version)
 DEFERRABLE INITIALLY DEFERRED;

CREATE TABLE series_occurrence (
 workspace_id uuid NOT NULL,
 series_id uuid NOT NULL,
 occurrence_date date NOT NULL,
 generated_version bigint NOT NULL CHECK (generated_version >= 1),
 task_id uuid,
 state text NOT NULL CHECK (state IN ('generated','skipped','superseded')),
 override boolean NOT NULL DEFAULT false,
 created_at timestamptz NOT NULL DEFAULT now(),
 updated_at timestamptz NOT NULL DEFAULT now(),
 PRIMARY KEY (workspace_id, series_id, occurrence_date),
 FOREIGN KEY (workspace_id, series_id) REFERENCES series(workspace_id, id),
 FOREIGN KEY (workspace_id, series_id, generated_version)
  REFERENCES series_revision(workspace_id, series_id, version),
 FOREIGN KEY (workspace_id, task_id) REFERENCES task(workspace_id, id),
 CHECK (state <> 'generated' OR task_id IS NOT NULL)
);
CREATE UNIQUE INDEX series_occurrence_task ON series_occurrence (task_id) WHERE task_id IS NOT NULL;

CREATE TABLE series_window (
 id uuid PRIMARY KEY,
 workspace_id uuid NOT NULL,
 series_id uuid NOT NULL,
 series_version bigint NOT NULL CHECK (series_version >= 1),
 from_date date NOT NULL,
 until_date date NOT NULL,
 state text NOT NULL CHECK (state IN ('queued','applied','obsolete','failed')),
 created_at timestamptz NOT NULL DEFAULT now(),
 applied_at timestamptz,
 last_error text,
 UNIQUE (workspace_id, id),
 UNIQUE (series_id, series_version, from_date, until_date),
 FOREIGN KEY (workspace_id, series_id, series_version)
  REFERENCES series_revision(workspace_id, series_id, version),
 CHECK (from_date < until_date),
 CHECK ((until_date - from_date) BETWEEN 1 AND 31)
);
CREATE INDEX series_window_state ON series_window (workspace_id, state, created_at);

CREATE TABLE outbox_event (
 id uuid PRIMARY KEY,
 workspace_id uuid NOT NULL REFERENCES workspace(id),
 window_id uuid NOT NULL,
 routing_key text NOT NULL,
 schema_version integer NOT NULL CHECK (schema_version = 1),
 payload jsonb NOT NULL,
 correlation_id uuid NOT NULL,
 causation_id uuid NOT NULL,
 occurred_at timestamptz NOT NULL DEFAULT now(),
 status text NOT NULL CHECK (status IN ('pending','leased','sent','failed')),
 lease_id uuid,
 lease_until timestamptz,
 next_attempt_at timestamptz NOT NULL DEFAULT now(),
 delivery_attempts integer NOT NULL DEFAULT 0 CHECK (delivery_attempts >= 0),
 sent_at timestamptz,
 last_error_code text,
 UNIQUE (window_id, routing_key),
 FOREIGN KEY (workspace_id, window_id) REFERENCES series_window(workspace_id, id)
);
CREATE INDEX outbox_event_due ON outbox_event (next_attempt_at, occurred_at, id)
 WHERE status IN ('pending','leased');

CREATE TABLE inbox_event (
 workspace_id uuid NOT NULL REFERENCES workspace(id),
 consumer text NOT NULL,
 event_id uuid NOT NULL,
 response_event_id uuid NOT NULL,
 window_id uuid,
 processed_at timestamptz NOT NULL DEFAULT now(),
 outcome text NOT NULL CHECK (outcome IN ('applied','obsolete','rejected')),
 reason_code text,
 PRIMARY KEY (workspace_id, consumer, event_id)
);
CREATE INDEX inbox_event_processed ON inbox_event (workspace_id, processed_at);

ALTER TABLE task ADD CONSTRAINT task_series_fk
 FOREIGN KEY (workspace_id, series_id) REFERENCES series(workspace_id, id);
ALTER TABLE task ADD CONSTRAINT task_series_occurrence_fk
 FOREIGN KEY (workspace_id, series_id, series_local_date)
 REFERENCES series_occurrence(workspace_id, series_id, occurrence_date)
 DEFERRABLE INITIALLY DEFERRED;
CREATE UNIQUE INDEX task_series_date ON task (series_id, series_local_date)
 WHERE series_id IS NOT NULL;
CREATE INDEX task_series ON task (workspace_id, series_id, series_local_date)
 WHERE series_id IS NOT NULL;
