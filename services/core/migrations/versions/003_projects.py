"""Projects, sections, context revisions, project grant FKs and change feed."""

from pathlib import Path

from alembic import op

revision = "003"
down_revision = "002"


def upgrade():
    op.execute((Path(__file__).parents[1] / "003_projects.sql").read_text())


def downgrade():
    op.execute("""
ALTER TABLE access_grant DROP CONSTRAINT access_grant_project_fk;
DROP INDEX IF EXISTS access_grant_project;
ALTER TABLE project DROP CONSTRAINT project_current_context_fk;
DROP TABLE change_entry, project_section, project_context_revision, project;
""")
