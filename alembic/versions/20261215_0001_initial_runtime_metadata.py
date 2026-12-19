"""Create the Phase B operational metadata table."""

from __future__ import annotations

from alembic import op
import sqlalchemy as sa

revision = "20261215_0001"
down_revision = None
branch_labels = None
depends_on = None


def upgrade() -> None:
    """Create the only Phase B application table."""
    op.create_table(
        "system_metadata",
        sa.Column("key", sa.String(length=128), nullable=False),
        sa.Column("value", sa.Text(), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
        sa.PrimaryKeyConstraint("key", name=op.f("pk_system_metadata")),
    )


def downgrade() -> None:
    """Remove only the Phase B operational table."""
    op.drop_table("system_metadata")
