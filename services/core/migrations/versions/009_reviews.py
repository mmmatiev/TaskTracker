"""Questions, rescheduling decisions and versioned reviews."""

from pathlib import Path

from alembic import op

revision = "009"
down_revision = "008"


def upgrade():
    op.execute((Path(__file__).parents[1] / "009_reviews.sql").read_text())


def downgrade():
    op.execute("""
ALTER TABLE calendar_interval
 DROP CONSTRAINT review_pending_result_fk, DROP CONSTRAINT review_result_fk,
 DROP CONSTRAINT review_pending_attempt_fk, DROP CONSTRAINT review_attempt_fk,
 DROP CONSTRAINT review_assignment_fk;
ALTER TABLE attempt DROP CONSTRAINT attempt_result_fk;
DROP TABLE decision, result_version;
DROP FUNCTION protect_result_version();
ALTER TABLE attempt DROP CONSTRAINT attempt_author_scope, DROP CONSTRAINT attempt_task_scope;
""")
