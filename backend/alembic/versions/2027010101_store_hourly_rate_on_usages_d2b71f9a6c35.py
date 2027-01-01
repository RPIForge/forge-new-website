"""Store the hourly rate a usage was charged at.

An edit keeps the prices a print was charged at. Materials already record
theirs, but the rate for machine time could only be worked back from the cost,
which is rounded to the cent and is zero on a free reprint.

Older rows stay NULL, meaning unknown: what they were charged at was never
recorded, and today's rate may not be it.
"""

import sqlalchemy as sa
from alembic import op

revision = "d2b71f9a6c35"
down_revision = "58cc2d19e406"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column("machine_usages", sa.Column("hourly_rate", sa.DECIMAL(precision=10, scale=5), nullable=True))


def downgrade() -> None:
    op.drop_column("machine_usages", "hourly_rate")
