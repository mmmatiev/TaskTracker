CREATE TABLE task (
 id uuid PRIMARY KEY,
 workspace_id uuid NOT NULL REFERENCES workspace(id),
 title text NOT NULL CHECK (title <> '' AND char_length(title) <= 200),
 description_md text CHECK (description_md IS NULL OR octet_length(description_md) <= 65536),
 status text NOT NULL CHECK (status IN ('planned','working','paused','blocked','review','done','cancelled')),
 priority smallint NOT NULL DEFAULT 3 CHECK (priority BETWEEN 1 AND 4),
 project_id uuid,
 section_id uuid,
 parent_id uuid,
 assignee_id uuid,
 sort_order bigint NOT NULL DEFAULT 0,
 plan_date date,
 available_from_date date,
 available_from_at timestamptz,
 available_from_timezone text,
 due_date date,
 due_at timestamptz,
 due_timezone text,
 blocked_reason text CHECK (blocked_reason IS NULL OR octet_length(blocked_reason) <= 65536),
 completed_at timestamptz,
 archived_at timestamptz,
 deleted_at timestamptz,
 series_id uuid,
 series_local_date date,
 version bigint NOT NULL DEFAULT 1 CHECK (version >= 1),
 created_by uuid NOT NULL,
 created_at timestamptz NOT NULL DEFAULT now(),
 updated_at timestamptz NOT NULL DEFAULT now(),
 UNIQUE (workspace_id, id),
 FOREIGN KEY (workspace_id, created_by) REFERENCES app_user(workspace_id, id),
 FOREIGN KEY (workspace_id, assignee_id) REFERENCES app_user(workspace_id, id),
 FOREIGN KEY (workspace_id, project_id) REFERENCES project(workspace_id, id),
 FOREIGN KEY (workspace_id, project_id, section_id) REFERENCES project_section(workspace_id, project_id, id),
 FOREIGN KEY (workspace_id, parent_id) REFERENCES task(workspace_id, id),
 CHECK (section_id IS NULL OR project_id IS NOT NULL),
 CHECK (parent_id IS NULL OR parent_id <> id),
 CHECK (
  (available_from_date IS NULL AND available_from_at IS NULL AND available_from_timezone IS NULL) OR
  (available_from_date IS NOT NULL AND available_from_at IS NULL AND available_from_timezone IS NOT NULL) OR
  (available_from_date IS NULL AND available_from_at IS NOT NULL AND available_from_timezone IS NULL)
 ),
 CHECK (
  (due_date IS NULL AND due_at IS NULL AND due_timezone IS NULL) OR
  (due_date IS NOT NULL AND due_at IS NULL AND due_timezone IS NOT NULL) OR
  (due_date IS NULL AND due_at IS NOT NULL AND due_timezone IS NULL)
 ),
 CHECK (status <> 'blocked' OR (blocked_reason IS NOT NULL AND blocked_reason <> '')),
 CHECK (status <> 'done' OR completed_at IS NOT NULL),
 CHECK (status = 'done' OR completed_at IS NULL),
 CHECK ((series_id IS NULL) = (series_local_date IS NULL))
);
CREATE INDEX task_tree ON task (workspace_id, parent_id, sort_order, id)
 WHERE deleted_at IS NULL AND archived_at IS NULL;
CREATE INDEX task_project_list ON task (workspace_id, project_id, section_id, status, id)
 WHERE deleted_at IS NULL AND archived_at IS NULL;
CREATE INDEX task_inbox ON task (workspace_id, created_by, id)
 WHERE project_id IS NULL AND deleted_at IS NULL;
CREATE INDEX task_assignee ON task (workspace_id, assignee_id, status, id)
 WHERE deleted_at IS NULL;
CREATE INDEX task_plan_date ON task (workspace_id, plan_date, id)
 WHERE deleted_at IS NULL AND archived_at IS NULL;
CREATE INDEX task_due_at ON task (workspace_id, due_at, id)
 WHERE deleted_at IS NULL AND archived_at IS NULL AND status NOT IN ('done','cancelled');
CREATE INDEX task_due_date ON task (workspace_id, due_date, id)
 WHERE deleted_at IS NULL AND archived_at IS NULL AND status NOT IN ('done','cancelled');
CREATE INDEX task_parent ON task (workspace_id, parent_id) WHERE parent_id IS NOT NULL;
CREATE INDEX task_section ON task (workspace_id, section_id) WHERE section_id IS NOT NULL;

CREATE TABLE checklist_item (
 id uuid PRIMARY KEY,
 workspace_id uuid NOT NULL,
 task_id uuid NOT NULL,
 title text NOT NULL CHECK (title <> '' AND octet_length(title) <= 65536),
 sort_order bigint NOT NULL,
 checked boolean NOT NULL DEFAULT false,
 checked_by uuid,
 checked_at timestamptz,
 created_at timestamptz NOT NULL DEFAULT now(),
 UNIQUE (workspace_id, id),
 FOREIGN KEY (workspace_id, task_id) REFERENCES task(workspace_id, id),
 FOREIGN KEY (workspace_id, checked_by) REFERENCES app_user(workspace_id, id),
 CHECK (
  (checked AND checked_by IS NOT NULL AND checked_at IS NOT NULL) OR
  (NOT checked AND checked_by IS NULL AND checked_at IS NULL)
 )
);
CREATE INDEX checklist_item_order ON checklist_item (workspace_id, task_id, sort_order, id);

CREATE TABLE task_comment (
 id uuid PRIMARY KEY,
 workspace_id uuid NOT NULL,
 task_id uuid NOT NULL,
 author_id uuid NOT NULL,
 body_md text NOT NULL CHECK (body_md <> '' AND octet_length(body_md) <= 65536),
 links jsonb NOT NULL DEFAULT '[]'::jsonb,
 created_at timestamptz NOT NULL DEFAULT now(),
 UNIQUE (workspace_id, id),
 FOREIGN KEY (workspace_id, task_id) REFERENCES task(workspace_id, id),
 FOREIGN KEY (workspace_id, author_id) REFERENCES app_user(workspace_id, id)
);
CREATE INDEX task_comment_list ON task_comment (workspace_id, task_id, created_at, id);

CREATE TABLE task_link (
 id uuid PRIMARY KEY,
 workspace_id uuid NOT NULL,
 task_id uuid NOT NULL,
 author_id uuid NOT NULL,
 url text NOT NULL CHECK (url <> '' AND char_length(url) <= 2048),
 label text CHECK (label IS NULL OR char_length(label) <= 200),
 source_kind text NOT NULL CHECK (source_kind IN ('owner_instruction','user_comment','agent_result','external_link')),
 source_id uuid,
 source_revision bigint,
 created_at timestamptz NOT NULL DEFAULT now(),
 retired_at timestamptz,
 UNIQUE (workspace_id, id),
 FOREIGN KEY (workspace_id, task_id) REFERENCES task(workspace_id, id),
 FOREIGN KEY (workspace_id, author_id) REFERENCES app_user(workspace_id, id)
);
CREATE INDEX task_link_list ON task_link (workspace_id, task_id, created_at, id)
 WHERE retired_at IS NULL;

CREATE TABLE history_event (
 id uuid PRIMARY KEY DEFAULT gen_random_uuid(),
 workspace_id uuid NOT NULL REFERENCES workspace(id),
 entity_kind text NOT NULL,
 entity_id uuid NOT NULL,
 action text NOT NULL,
 actor_type text NOT NULL CHECK (actor_type IN ('user','system')),
 actor_id uuid,
 task_id uuid,
 task_version bigint CHECK (task_version IS NULL OR task_version >= 1),
 attempt_id uuid,
 decision_id uuid,
 result_version_id uuid,
 operation_id uuid,
 occurred_at timestamptz NOT NULL DEFAULT now(),
 data jsonb NOT NULL DEFAULT '{}'::jsonb,
 FOREIGN KEY (workspace_id, actor_id) REFERENCES app_user(workspace_id, id),
 FOREIGN KEY (workspace_id, task_id) REFERENCES task(workspace_id, id),
 CHECK (actor_type <> 'user' OR actor_id IS NOT NULL)
);
CREATE INDEX history_event_task ON history_event (workspace_id, task_id, occurred_at DESC, id);
CREATE INDEX history_event_actor ON history_event (workspace_id, actor_id, occurred_at DESC, id);

ALTER TABLE access_grant ADD CONSTRAINT access_grant_task_fk
 FOREIGN KEY (workspace_id, task_id) REFERENCES task(workspace_id, id);
CREATE INDEX access_grant_task ON access_grant (workspace_id, task_id)
 WHERE task_id IS NOT NULL;
