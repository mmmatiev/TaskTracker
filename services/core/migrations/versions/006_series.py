"""Series revisions, occurrences, windows, outbox and inbox."""

from pathlib import Path

from alembic import op

revision = "006"
down_revision = "005"


def upgrade():
    op.execute((Path(__file__).parents[1] / "006_series.sql").read_text())


def downgrade():
    op.execute("""
ALTER TABLE task DROP CONSTRAINT IF EXISTS task_series_occurrence_fk;
ALTER TABLE task DROP CONSTRAINT IF EXISTS task_series_fk;
DROP INDEX IF EXISTS task_series_date;
DROP INDEX IF EXISTS task_series;
DROP TABLE IF EXISTS inbox_event, outbox_event, series_window, series_occurrence;
ALTER TABLE series DROP CONSTRAINT IF EXISTS series_current_revision_fk;
DROP TABLE IF EXISTS series_revision, series;
DROP FUNCTION IF EXISTS series_array_unique(anyarray);
""")
