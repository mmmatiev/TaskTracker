ALTER TABLE attempt ADD CONSTRAINT attempt_task_scope UNIQUE(workspace_id, task_id, id);
ALTER TABLE attempt ADD CONSTRAINT attempt_author_scope UNIQUE(workspace_id, task_id, id, agent_id);

CREATE TABLE result_version (
 id uuid PRIMARY KEY DEFAULT gen_random_uuid(),
 workspace_id uuid NOT NULL,
 task_id uuid NOT NULL,
 attempt_id uuid NOT NULL,
 number integer NOT NULL CHECK (number > 0),
 author_id uuid NOT NULL,
 body_md text NOT NULL CHECK (btrim(body_md) <> '' AND octet_length(body_md) <= 65536),
 links jsonb NOT NULL DEFAULT '[]' CHECK (jsonb_typeof(links)='array'),
 created_at timestamptz NOT NULL DEFAULT clock_timestamp(),
 UNIQUE(attempt_id, number),
 UNIQUE(workspace_id, task_id, attempt_id, id),
 FOREIGN KEY(workspace_id, task_id, attempt_id, author_id)
   REFERENCES attempt(workspace_id, task_id, id, agent_id)
);
ALTER TABLE attempt ADD CONSTRAINT attempt_result_fk
 FOREIGN KEY(workspace_id, task_id, id, current_result_version_id)
 REFERENCES result_version(workspace_id, task_id, attempt_id, id);

CREATE FUNCTION protect_result_version() RETURNS trigger LANGUAGE plpgsql AS $$
BEGIN
 RAISE EXCEPTION 'Result versions are immutable';
END
$$;
CREATE TRIGGER result_immutable BEFORE UPDATE OR DELETE ON result_version
 FOR EACH ROW EXECUTE FUNCTION protect_result_version();

CREATE TABLE decision (
 id uuid PRIMARY KEY DEFAULT gen_random_uuid(),
 workspace_id uuid NOT NULL,
 task_id uuid NOT NULL,
 attempt_id uuid NOT NULL,
 kind text NOT NULL CHECK (kind IN ('question','review','reschedule')),
 status text NOT NULL DEFAULT 'open',
 from_user_id uuid NOT NULL,
 to_user_id uuid NOT NULL,
 created_at timestamptz NOT NULL DEFAULT clock_timestamp(),
 due jsonb CHECK (jsonb_typeof(due)='object'),
 blocking boolean NOT NULL DEFAULT false,
 text_md text CHECK (octet_length(text_md)<=65536),
 options jsonb NOT NULL DEFAULT '[]' CHECK (jsonb_typeof(options)='array'),
 result_version_id uuid,
 interval_id uuid,
 proposal jsonb CHECK (jsonb_typeof(proposal)='object'),
 response jsonb CHECK (jsonb_typeof(response)='object' AND response ?& ARRAY['actor_id','at','outcome']),
 FOREIGN KEY(workspace_id,task_id,attempt_id,from_user_id)
   REFERENCES attempt(workspace_id,task_id,id,agent_id),
 FOREIGN KEY(workspace_id,to_user_id) REFERENCES app_user(workspace_id,id),
 FOREIGN KEY(workspace_id,task_id,attempt_id,result_version_id)
   REFERENCES result_version(workspace_id,task_id,attempt_id,id),
 FOREIGN KEY(workspace_id,interval_id) REFERENCES calendar_interval(workspace_id,id),
 CHECK ((status='open')=(response IS NULL)),
 CHECK (status IN ('open','cancelled') OR (kind='question' AND status='answered')
  OR (kind IN ('review','reschedule') AND status IN ('accepted','rejected'))
  OR (kind='review' AND status='rework')),
 CHECK (kind='question' OR (NOT blocking AND options='[]')),
 CHECK (kind<>'question' OR (text_md IS NOT NULL AND btrim(text_md)<>'')),
 CHECK ((kind='review')=(result_version_id IS NOT NULL)),
 CHECK ((kind='reschedule')=(proposal IS NOT NULL) AND (kind='reschedule')=(interval_id IS NOT NULL))
);
CREATE UNIQUE INDEX one_open_review ON decision(attempt_id) WHERE status='open' AND kind='review';
CREATE INDEX decision_recipient ON decision(workspace_id,to_user_id,kind,created_at,id) WHERE status='open';
CREATE INDEX decision_attempt ON decision(workspace_id,attempt_id,blocking) WHERE status='open';
CREATE INDEX decision_task ON decision(workspace_id,task_id,created_at,id);
ALTER TABLE calendar_interval
 ADD CONSTRAINT review_assignment_fk FOREIGN KEY(workspace_id,assignment_id) REFERENCES assignment(workspace_id,id),
 ADD CONSTRAINT review_attempt_fk FOREIGN KEY(workspace_id,task_id,attempt_id) REFERENCES attempt(workspace_id,task_id,id),
 ADD CONSTRAINT review_pending_attempt_fk FOREIGN KEY(workspace_id,task_id,pending_attempt_id) REFERENCES attempt(workspace_id,task_id,id),
 ADD CONSTRAINT review_result_fk FOREIGN KEY(workspace_id,task_id,attempt_id,result_version_id) REFERENCES result_version(workspace_id,task_id,attempt_id,id),
 ADD CONSTRAINT review_pending_result_fk FOREIGN KEY(workspace_id,task_id,pending_attempt_id,pending_result_version_id) REFERENCES result_version(workspace_id,task_id,attempt_id,id);
