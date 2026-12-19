"""Store user favorites independently from discovery lifecycle status."""

from alembic import op
import sqlalchemy as sa

revision = "20261219_0010"
down_revision = "20261216_0009"
branch_labels = None
depends_on = None


def upgrade() -> None:
    with op.batch_alter_table("place_discoveries") as batch:
        batch.add_column(
            sa.Column("is_saved", sa.Boolean(), nullable=False, server_default=sa.false()),
        )
    op.execute(
        "UPDATE place_discoveries "
        "SET is_saved = 1, status = 'discovered' "
        "WHERE status = 'saved'"
    )


def downgrade() -> None:
    op.execute(
        "UPDATE place_discoveries "
        "SET status = 'saved' "
        "WHERE is_saved = 1"
    )
    with op.batch_alter_table("place_discoveries") as batch:
        batch.drop_column("is_saved")
