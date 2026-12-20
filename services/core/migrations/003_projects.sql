CREATE TABLE project (
 id uuid PRIMARY KEY,
 workspace_id uuid NOT NULL REFERENCES workspace(id),
 name text NOT NULL CHECK (name <> '' AND char_length(name) <= 200),
 goal text CHECK (goal IS NULL OR octet_length(goal) <= 65536),
 description_md text CHECK (description_md IS NULL OR octet_length(description_md) <= 65536),
 status text NOT NULL CHECK (status IN ('active','completed','archived')),
 status_before_archive text CHECK (status_before_archive IS NULL OR status_before_archive IN ('active','completed')),
 due_date date,
 due_at timestamptz,
 due_timezone text,
 current_context_revision bigint NOT NULL CHECK (current_context_revision >= 1),
 version bigint NOT NULL DEFAULT 1 CHECK (version >= 1),
 created_by uuid NOT NULL,
 created_at timestamptz NOT NULL DEFAULT now(),
 updated_at timestamptz NOT NULL DEFAULT now(),
 UNIQUE (workspace_id, id),
 FOREIGN KEY (workspace_id, created_by) REFERENCES app_user(workspace_id, id),
 CHECK (
  (due_date IS NULL AND due_at IS NULL AND due_timezone IS NULL) OR
  (due_date IS NOT NULL AND due_at IS NULL AND due_timezone IS NOT NULL) OR
  (due_date IS NULL AND due_at IS NOT NULL AND due_timezone IS NULL)
 ),
 CHECK (
  (status = 'archived' AND status_before_archive IS NOT NULL) OR
  (status <> 'archived' AND status_before_archive IS NULL)
 )
);
CREATE INDEX project_list ON project (workspace_id, created_at, id);
CREATE INDEX project_status_list ON project (workspace_id, status, created_at, id);

CREATE TABLE project_context_revision (
 workspace_id uuid NOT NULL,
 project_id uuid NOT NULL,
 revision bigint NOT NULL CHECK (revision >= 1),
 author_id uuid NOT NULL,
 markdown text NOT NULL CHECK (octet_length(markdown) <= 65536),
 sources jsonb NOT NULL DEFAULT '[]'::jsonb,
 created_at timestamptz NOT NULL DEFAULT now(),
 PRIMARY KEY (workspace_id, project_id, revision),
 FOREIGN KEY (workspace_id, project_id) REFERENCES project(workspace_id, id),
 FOREIGN KEY (workspace_id, author_id) REFERENCES app_user(workspace_id, id)
);

ALTER TABLE project ADD CONSTRAINT project_current_context_fk
 FOREIGN KEY (workspace_id, id, current_context_revision)
 REFERENCES project_context_revision(workspace_id, project_id, revision)
 DEFERRABLE INITIALLY DEFERRED;

CREATE TABLE project_section (
 id uuid PRIMARY KEY,
 workspace_id uuid NOT NULL,
 project_id uuid NOT NULL,
 name text NOT NULL CHECK (name <> '' AND char_length(name) <= 200),
 sort_order bigint NOT NULL,
 version bigint NOT NULL DEFAULT 1 CHECK (version >= 1),
 archived_at timestamptz,
 created_at timestamptz NOT NULL DEFAULT now(),
 updated_at timestamptz NOT NULL DEFAULT now(),
 UNIQUE (workspace_id, id),
 UNIQUE (workspace_id, project_id, id),
 FOREIGN KEY (workspace_id, project_id) REFERENCES project(workspace_id, id)
);
CREATE INDEX project_section_order ON project_section (workspace_id, project_id, sort_order, id)
 WHERE archived_at IS NULL;

CREATE TABLE change_entry (
 workspace_id uuid NOT NULL REFERENCES workspace(id),
 position bigint NOT NULL CHECK (position >= 1),
 entity_kind text NOT NULL,
 entity_id uuid NOT NULL,
 entity_version bigint NOT NULL CHECK (entity_version >= 1),
 task_id uuid,
 action text NOT NULL CHECK (action IN ('upsert','remove')),
 occurred_at timestamptz NOT NULL DEFAULT now(),
 subject_user_id uuid,
 attempt_id uuid,
 operation_id uuid,
 PRIMARY KEY (workspace_id, position)
);
CREATE INDEX change_entry_time ON change_entry (workspace_id, occurred_at);

ALTER TABLE access_grant ADD CONSTRAINT access_grant_project_fk
 FOREIGN KEY (workspace_id, project_id) REFERENCES project(workspace_id, id);
CREATE INDEX access_grant_project ON access_grant (workspace_id, project_id)
 WHERE project_id IS NOT NULL;
