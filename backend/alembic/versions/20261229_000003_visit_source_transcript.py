"""Keep clinician-reviewed source text for visits with or without audio."""

from alembic import op
import sqlalchemy as sa

revision = "20261229_000003"
down_revision = "20261128_000002"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column("visits", sa.Column("source_transcript", sa.Text(), nullable=True))


def downgrade() -> None:
    op.drop_column("visits", "source_transcript")
