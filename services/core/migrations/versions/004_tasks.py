"""Tasks, checklist, comments, links, history and task grant FKs."""

from pathlib import Path

from alembic import op

revision = "004"
down_revision = "003"


def upgrade():
    op.execute((Path(__file__).parents[1] / "004_tasks.sql").read_text())


def downgrade():
    op.execute("""
ALTER TABLE access_grant DROP CONSTRAINT access_grant_task_fk;
DROP INDEX IF EXISTS access_grant_task;
DROP TABLE history_event, task_link, task_comment, checklist_item, task;
""")
