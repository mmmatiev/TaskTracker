-- Assignments and attempts. Column names follow the REST DTOs.

CREATE TABLE assignment (
 id uuid PRIMARY KEY,
 workspace_id uuid NOT NULL REFERENCES workspace(id),
 task_id uuid NOT NULL,
 terms jsonb NOT NULL,
 active_attempt_id uuid,
 created_by uuid NOT NULL,
 updated_by uuid NOT NULL,
 created_at timestamptz NOT NULL DEFAULT now(),
 updated_at timestamptz NOT NULL DEFAULT now(),
 UNIQUE (workspace_id, id),
 UNIQUE (workspace_id, task_id),
 FOREIGN KEY (workspace_id, task_id) REFERENCES task(workspace_id, id),
 FOREIGN KEY (workspace_id, created_by) REFERENCES app_user(workspace_id, id),
 FOREIGN KEY (workspace_id, updated_by) REFERENCES app_user(workspace_id, id),
 CHECK (jsonb_typeof(terms) = 'object')
);

CREATE TABLE attempt (
 id uuid PRIMARY KEY,
 workspace_id uuid NOT NULL REFERENCES workspace(id),
 assignment_id uuid NOT NULL,
 task_id uuid NOT NULL,
 agent_id uuid NOT NULL,
 sequence_no integer NOT NULL CHECK (sequence_no >= 1),
 state text NOT NULL CHECK (
  state IN ('assigned','accepted','working','waiting','paused','review','rework','done','closed')
 ),
 terms jsonb NOT NULL,
 used_project_id uuid,
 project_context_version bigint,
 assigned_at timestamptz NOT NULL DEFAULT now(),
 accepted_at timestamptz,
 started_at timestamptz,
 last_progress_at timestamptz,
 ended_at timestamptz,
 progress_percent smallint CHECK (
  progress_percent IS NULL OR progress_percent BETWEEN 0 AND 100
 ),
 progress_md text CHECK (progress_md IS NULL OR octet_length(progress_md) <= 65536),
 stop_reason text CHECK (stop_reason IS NULL OR octet_length(stop_reason) <= 65536),
 current_result_version_id uuid,
 UNIQUE (workspace_id, id),
 UNIQUE (workspace_id, assignment_id, sequence_no),
 FOREIGN KEY (workspace_id, assignment_id) REFERENCES assignment(workspace_id, id),
 FOREIGN KEY (workspace_id, task_id) REFERENCES task(workspace_id, id),
 FOREIGN KEY (workspace_id, agent_id) REFERENCES app_user(workspace_id, id),
 FOREIGN KEY (workspace_id, used_project_id, project_context_version)
  REFERENCES project_context_revision(workspace_id, project_id, revision),
 CHECK (jsonb_typeof(terms) = 'object'),
 CHECK ((used_project_id IS NULL) = (project_context_version IS NULL)),
 CHECK (
  (state IN ('done','closed') AND ended_at IS NOT NULL) OR
  (state NOT IN ('done','closed') AND ended_at IS NULL)
 ),
 CHECK (state <> 'closed' OR (stop_reason IS NOT NULL AND stop_reason <> '')),
 CHECK (accepted_at IS NULL OR assigned_at <= accepted_at),
 CHECK (started_at IS NULL OR (accepted_at IS NOT NULL AND accepted_at <= started_at))
);

CREATE UNIQUE INDEX uq_attempt_active
 ON attempt (workspace_id, assignment_id)
 WHERE state IN ('assigned','accepted','working','waiting','paused','review','rework');
CREATE INDEX attempt_agent_state ON attempt (workspace_id, agent_id, state, last_progress_at, id);
CREATE INDEX attempt_task ON attempt (workspace_id, task_id, sequence_no, id);

ALTER TABLE assignment ADD CONSTRAINT assignment_active_attempt_fk
 FOREIGN KEY (workspace_id, active_attempt_id) REFERENCES attempt(workspace_id, id)
 DEFERRABLE INITIALLY DEFERRED;
