"""Persist deterministic budget summaries alongside itinerary versions."""

from alembic import op
import sqlalchemy as sa

revision = "20261216_0009"
down_revision = "20261216_0008"
branch_labels = None
depends_on = None


def upgrade() -> None:
    with op.batch_alter_table("itinerary_versions", recreate="always") as batch:
        batch.add_column(sa.Column("budget_summary", sa.JSON(), nullable=True))


def downgrade() -> None:
    with op.batch_alter_table("itinerary_versions", recreate="always") as batch:
        batch.drop_column("budget_summary")
