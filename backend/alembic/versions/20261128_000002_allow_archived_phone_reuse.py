"""Allow phone_primary reuse after patient soft-delete (archived status).

Revision ID: 20261128_000002
Revises: 20260204_000001
Create Date: 2026-11-28
"""

from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op

revision: str = "20261128_000002"
down_revision: Union[str, None] = "20260204_000001"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.execute("ALTER TABLE patients DROP CONSTRAINT IF EXISTS patients_phone_primary_key")
    op.execute("DROP INDEX IF EXISTS ix_patients_phone_primary")
    op.create_index("ix_patients_phone_primary", "patients", ["phone_primary"], unique=False)
    op.create_index(
        "uq_patients_phone_active",
        "patients",
        ["phone_primary"],
        unique=True,
        postgresql_where=sa.text("status != 'archived'"),
    )


def downgrade() -> None:
    op.drop_index("uq_patients_phone_active", table_name="patients")
    op.drop_index("ix_patients_phone_primary", table_name="patients")
    op.create_index("ix_patients_phone_primary", "patients", ["phone_primary"], unique=True)
