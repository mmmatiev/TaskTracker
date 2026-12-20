"""Access audit, command retries, login limits and role changes."""

from pathlib import Path
from alembic import op

revision = "002"
down_revision = "001"


def upgrade():
    op.execute((Path(__file__).parents[1] / "002_access.sql").read_text())


def downgrade():
    op.execute("""
DROP TABLE command_receipt, audit_event, login_attempt;
ALTER TABLE agent_token DROP CONSTRAINT agent_token_workspace_id_user_id_agent_role_fkey;
ALTER TABLE agent_token ADD FOREIGN KEY(workspace_id,user_id,agent_role)
 REFERENCES app_user(workspace_id,id,role)
""")
