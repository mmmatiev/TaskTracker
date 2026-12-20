ALTER TABLE agent_token DROP CONSTRAINT agent_token_workspace_id_user_id_agent_role_fkey;
ALTER TABLE agent_token ADD FOREIGN KEY(workspace_id,user_id,agent_role)
 REFERENCES app_user(workspace_id,id,role) ON UPDATE CASCADE;

CREATE TABLE login_attempt (
 login_hash text NOT NULL, ip_hash text NOT NULL, attempted_at timestamptz NOT NULL DEFAULT now()
);
CREATE INDEX login_window ON login_attempt(attempted_at);

CREATE TABLE audit_event (
 id uuid PRIMARY KEY DEFAULT gen_random_uuid(), workspace_id uuid NOT NULL REFERENCES workspace,
 actor_id uuid, actor_type text NOT NULL CHECK(actor_type IN ('user','system','unknown')),
 action text NOT NULL, target_id uuid, outcome text NOT NULL DEFAULT 'success',
 operation_id uuid, correlation_id uuid, occurred_at timestamptz NOT NULL DEFAULT now(),
 FOREIGN KEY(workspace_id,actor_id) REFERENCES app_user(workspace_id,id)
);
CREATE INDEX audit_time ON audit_event(workspace_id,occurred_at,id);
CREATE INDEX audit_actor ON audit_event(workspace_id,actor_id,occurred_at);

CREATE TABLE command_receipt (
 workspace_id uuid NOT NULL, actor_id uuid NOT NULL, operation text NOT NULL,
 idempotency_key uuid NOT NULL, fingerprint bytea NOT NULL, operation_id uuid NOT NULL UNIQUE,
 result jsonb, response_status smallint NOT NULL, created_at timestamptz NOT NULL DEFAULT now(),
 result_expires_at timestamptz NOT NULL DEFAULT now() + interval '7 days',
 expires_at timestamptz NOT NULL DEFAULT now() + interval '30 days',
 PRIMARY KEY(workspace_id,actor_id,operation,idempotency_key),
 FOREIGN KEY(workspace_id,actor_id) REFERENCES app_user(workspace_id,id)
);
CREATE INDEX receipt_cleanup ON command_receipt(expires_at);
