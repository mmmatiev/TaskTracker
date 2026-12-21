"""Personal calendar intervals."""

from pathlib import Path

from alembic import op

revision = "005"
down_revision = "004"


def upgrade():
    op.execute((Path(__file__).parents[1] / "005_calendar.sql").read_text())


def downgrade():
    op.execute("DROP TABLE IF EXISTS calendar_interval")
