"""Store the hourly rate a usage was charged at.

So that editing a usage later charges the price it was logged at. Usages from
before this get the rate their machine type has now.
"""

import sqlalchemy as sa
from alembic import op

revision = "d2b71f9a6c35"
down_revision = "58cc2d19e406"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column("machine_usages", sa.Column("hourly_rate", sa.DECIMAL(precision=10, scale=5), nullable=True))
    # Sessions billed by material have no duration, and are not charged for time.
    op.execute("""
        UPDATE machine_usages
        SET hourly_rate = CASE WHEN duration_seconds = 0 THEN 0 ELSE machine_types.cost_per_hour END
        FROM machines JOIN machine_types ON machine_types.id = machines.type_id
        WHERE machines.id = machine_usages.machine_id
    """)


def downgrade() -> None:
    op.drop_column("machine_usages", "hourly_rate")
