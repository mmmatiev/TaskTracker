CREATE TABLE calendar_interval (
 id uuid PRIMARY KEY,
 workspace_id uuid NOT NULL REFERENCES workspace(id),
 participant_id uuid NOT NULL,
 kind text NOT NULL CHECK (kind IN ('event','block','task_plan','review')),
 title text CHECK (title IS NULL OR (title <> '' AND char_length(title) <= 200)),
 description_md text CHECK (description_md IS NULL OR octet_length(description_md) <= 65536),
 task_id uuid,
 assignment_id uuid,
 attempt_id uuid,
 result_version_id uuid,
 starts_at timestamptz NOT NULL,
 ends_at timestamptz NOT NULL,
 timezone text NOT NULL CHECK (char_length(timezone) BETWEEN 1 AND 100),
 state text NOT NULL CHECK (state IN ('active','released')),
 review_binding text CHECK (
  review_binding IS NULL OR review_binding IN ('provisional','bound','needs_confirmation','finished')
 ),
 pending_attempt_id uuid,
 pending_result_version_id uuid,
 version bigint NOT NULL DEFAULT 1 CHECK (version >= 1),
 created_by uuid NOT NULL,
 created_at timestamptz NOT NULL DEFAULT now(),
 updated_at timestamptz NOT NULL DEFAULT now(),
 released_at timestamptz,
 UNIQUE (workspace_id, id),
 FOREIGN KEY (workspace_id, participant_id) REFERENCES app_user(workspace_id, id),
 FOREIGN KEY (workspace_id, created_by) REFERENCES app_user(workspace_id, id),
 FOREIGN KEY (workspace_id, task_id) REFERENCES task(workspace_id, id),
 CHECK (starts_at < ends_at),
 CHECK ((state = 'released') = (released_at IS NOT NULL)),
 CHECK (pending_result_version_id IS NULL OR pending_attempt_id IS NOT NULL),
 CHECK (review_binding IS DISTINCT FROM 'needs_confirmation' OR pending_attempt_id IS NOT NULL),
 CHECK (
  (
   kind IN ('event','block') AND title IS NOT NULL AND task_id IS NULL
   AND assignment_id IS NULL AND attempt_id IS NULL AND result_version_id IS NULL
   AND review_binding IS NULL AND pending_attempt_id IS NULL AND pending_result_version_id IS NULL
  ) OR (
   kind = 'task_plan' AND task_id IS NOT NULL
   AND assignment_id IS NULL AND attempt_id IS NULL AND result_version_id IS NULL
   AND review_binding IS NULL AND pending_attempt_id IS NULL AND pending_result_version_id IS NULL
  ) OR (
   kind = 'review' AND task_id IS NOT NULL AND assignment_id IS NOT NULL AND attempt_id IS NOT NULL
   AND review_binding IS NOT NULL
  )
 )
);

CREATE UNIQUE INDEX uq_interval_active_task_plan
 ON calendar_interval (workspace_id, task_id)
 WHERE kind = 'task_plan' AND state = 'active';

CREATE UNIQUE INDEX uq_interval_review_round
 ON calendar_interval (workspace_id, attempt_id)
 WHERE kind = 'review' AND state = 'active'
   AND review_binding IN ('provisional','bound','needs_confirmation');

CREATE INDEX ix_interval_participant_range ON calendar_interval
 (workspace_id, participant_id, starts_at, ends_at)
 WHERE state = 'active';

CREATE INDEX calendar_interval_task ON calendar_interval (workspace_id, task_id, starts_at, id);
