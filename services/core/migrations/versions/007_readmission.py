"""Block application traffic between quarantine and explicit readmission."""

from pathlib import Path
from alembic import op

revision = "007"
down_revision = "006"


def upgrade():
    op.execute((Path(__file__).parents[1] / "007_readmission.sql").read_text())


def downgrade():
    op.execute("ALTER TABLE workspace DROP COLUMN recovery_pending")
