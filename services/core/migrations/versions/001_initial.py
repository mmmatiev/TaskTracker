"""Initial workspace and access schema. Project/task FKs added in 002."""

from alembic import op

revision = "001"
down_revision = None
branch_labels = None
depends_on = None


def upgrade():
    op.execute("""
CREATE TABLE workspace (
 id uuid PRIMARY KEY, singleton boolean NOT NULL DEFAULT true UNIQUE CHECK (singleton),
 owner_id uuid NOT NULL, owner_role text NOT NULL DEFAULT 'owner' CHECK (owner_role = 'owner'),
 version bigint NOT NULL DEFAULT 1 CHECK (version >= 1), agents_suspended boolean NOT NULL DEFAULT false,
 change_position bigint NOT NULL DEFAULT 0 CHECK (change_position >= 0),
 access_revision bigint NOT NULL DEFAULT 1 CHECK (access_revision >= 1), created_at timestamptz NOT NULL DEFAULT now()
);
CREATE TABLE app_user (
 id uuid PRIMARY KEY, workspace_id uuid NOT NULL REFERENCES workspace(id), display_name text NOT NULL,
 role text NOT NULL CHECK (role IN ('owner','viewer','executor')),
 state text NOT NULL CHECK (state IN ('active','suspended','revoked')),
 version bigint NOT NULL DEFAULT 1 CHECK (version >= 1),
 update_interval_minutes integer CHECK (update_interval_minutes > 0), last_contact_at timestamptz,
 created_at timestamptz NOT NULL DEFAULT now(), updated_at timestamptz NOT NULL DEFAULT now(),
 UNIQUE(workspace_id,id), UNIQUE(workspace_id,id,role)
);
CREATE UNIQUE INDEX one_owner_per_workspace ON app_user(workspace_id) WHERE role = 'owner';
ALTER TABLE workspace ADD CONSTRAINT workspace_owner_fk FOREIGN KEY(id,owner_id,owner_role)
 REFERENCES app_user(workspace_id,id,role) DEFERRABLE INITIALLY DEFERRED;
CREATE TABLE owner_credential (
 user_id uuid PRIMARY KEY, workspace_id uuid NOT NULL, owner_role text NOT NULL DEFAULT 'owner' CHECK(owner_role='owner'),
 login text NOT NULL UNIQUE CHECK(login = lower(btrim(login)) AND login <> ''), password_verifier text NOT NULL,
 changed_at timestamptz NOT NULL DEFAULT now(),
 FOREIGN KEY(workspace_id,user_id,owner_role) REFERENCES app_user(workspace_id,id,role)
);
CREATE TABLE user_session (
 id uuid PRIMARY KEY, workspace_id uuid NOT NULL, user_id uuid NOT NULL, secret_verifier text NOT NULL UNIQUE,
 csrf_verifier text NOT NULL, created_at timestamptz NOT NULL DEFAULT now(), last_seen_at timestamptz NOT NULL,
 expires_at timestamptz NOT NULL, revoked_at timestamptz, UNIQUE(workspace_id,id),
 FOREIGN KEY(workspace_id,user_id) REFERENCES app_user(workspace_id,id),
 CHECK(expires_at > created_at AND expires_at <= created_at + interval '24 hours'), CHECK(last_seen_at >= created_at)
);
CREATE TABLE agent_token (
 id uuid PRIMARY KEY, workspace_id uuid NOT NULL, user_id uuid NOT NULL,
 agent_role text NOT NULL CHECK(agent_role IN ('viewer','executor')), secret_verifier text UNIQUE,
 created_at timestamptz NOT NULL DEFAULT now(), expires_at timestamptz, revoked_at timestamptz,
 UNIQUE(workspace_id,id), UNIQUE(workspace_id,id,user_id),
 FOREIGN KEY(workspace_id,user_id,agent_role) REFERENCES app_user(workspace_id,id,role),
 CHECK(revoked_at IS NOT NULL OR secret_verifier IS NOT NULL), CHECK(expires_at IS NULL OR expires_at > created_at)
);
CREATE UNIQUE INDEX one_active_token_per_user ON agent_token(workspace_id,user_id) WHERE revoked_at IS NULL;
CREATE TABLE mcp_auth_context (
 id uuid PRIMARY KEY, workspace_id uuid NOT NULL, token_id uuid NOT NULL, user_id uuid NOT NULL,
 context_verifier text NOT NULL UNIQUE, service_identity text NOT NULL, requested_operation text NOT NULL,
 created_at timestamptz NOT NULL DEFAULT now(), expires_at timestamptz NOT NULL,
 UNIQUE(workspace_id,id), FOREIGN KEY(workspace_id,token_id,user_id) REFERENCES agent_token(workspace_id,id,user_id),
 CHECK(expires_at > created_at AND expires_at <= created_at + interval '60 seconds')
);
CREATE TABLE access_grant (
 id uuid PRIMARY KEY, workspace_id uuid NOT NULL, user_id uuid NOT NULL,
 permission text NOT NULL CHECK(permission IN ('read_project','read_task','read_terms','create_task','read_busy','propose_reschedule','change_due','assign_task')),
 effect text NOT NULL CHECK(effect IN ('allow','deny')), scope_kind text NOT NULL CHECK(scope_kind IN ('workspace','project','task','participant')),
 project_id uuid, task_id uuid, participant_id uuid, created_by uuid NOT NULL, created_at timestamptz NOT NULL DEFAULT now(),
 UNIQUE(workspace_id,id), FOREIGN KEY(workspace_id,user_id) REFERENCES app_user(workspace_id,id),
 FOREIGN KEY(workspace_id,participant_id) REFERENCES app_user(workspace_id,id),
 FOREIGN KEY(workspace_id,created_by) REFERENCES app_user(workspace_id,id),
 CHECK((scope_kind='workspace' AND project_id IS NULL AND task_id IS NULL AND participant_id IS NULL) OR
 (scope_kind='project' AND project_id IS NOT NULL AND task_id IS NULL AND participant_id IS NULL) OR
 (scope_kind='task' AND project_id IS NULL AND task_id IS NOT NULL AND participant_id IS NULL) OR
 (scope_kind='participant' AND project_id IS NULL AND task_id IS NULL AND participant_id IS NOT NULL)),
 UNIQUE NULLS NOT DISTINCT(workspace_id,user_id,permission,scope_kind,project_id,task_id,participant_id)
);
CREATE TABLE user_settings (
 user_id uuid PRIMARY KEY, workspace_id uuid NOT NULL, timezone text NOT NULL, week_start smallint NOT NULL CHECK(week_start BETWEEN 1 AND 7),
 version bigint NOT NULL DEFAULT 1 CHECK(version >= 1), updated_at timestamptz NOT NULL DEFAULT now(),
 UNIQUE(workspace_id,user_id), FOREIGN KEY(workspace_id,user_id) REFERENCES app_user(workspace_id,id)
);
CREATE TABLE work_hours (
 workspace_id uuid NOT NULL, settings_user_id uuid NOT NULL, weekday smallint NOT NULL CHECK(weekday BETWEEN 1 AND 7),
 starts_local time NOT NULL, ends_local time NOT NULL, PRIMARY KEY(settings_user_id,weekday,starts_local),
 FOREIGN KEY(workspace_id,settings_user_id) REFERENCES user_settings(workspace_id,user_id), CHECK(starts_local < ends_local)
)
""")


def downgrade():
    op.execute("""DROP TABLE work_hours, user_settings, access_grant, mcp_auth_context, agent_token, user_session, owner_credential;
ALTER TABLE workspace DROP CONSTRAINT workspace_owner_fk;
DROP TABLE app_user, workspace;""")
