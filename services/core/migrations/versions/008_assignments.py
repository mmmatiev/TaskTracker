"""Assignments and attempts."""

from pathlib import Path

from alembic import op

revision = "008"
down_revision = "007"


def upgrade():
    op.execute((Path(__file__).parents[1] / "008_assignments.sql").read_text())


def downgrade():
    op.execute("""
ALTER TABLE assignment DROP CONSTRAINT IF EXISTS assignment_active_attempt_fk;
DROP TABLE IF EXISTS attempt, assignment;
""")
