"""Create canonical Place storage and provider ID mapping."""

from __future__ import annotations

from alembic import op
import sqlalchemy as sa

revision = "20261216_0002"
down_revision = "20261215_0001"
branch_labels = None
depends_on = None


def upgrade() -> None:
    """Create a source-aware Place table without seeding unverified POIs."""
    op.create_table(
        "places",
        sa.Column("id", sa.String(length=36), nullable=False),
        sa.Column("name", sa.String(length=300), nullable=False),
        sa.Column("normalized_name", sa.String(length=600), nullable=False),
        sa.Column("city_id", sa.String(length=100), nullable=False),
        sa.Column("category", sa.String(length=40), nullable=False),
        sa.Column("address", sa.String(length=1000), nullable=True),
        sa.Column("normalized_address", sa.String(length=1200), nullable=True),
        sa.Column("subcategory", sa.String(length=300), nullable=True),
        sa.Column("longitude", sa.Float(), nullable=True),
        sa.Column("latitude", sa.Float(), nullable=True),
        sa.Column("coordinate_system", sa.String(length=10), nullable=True),
        sa.Column("source_coordinate_system", sa.String(length=10), nullable=True),
        sa.Column("coordinate_transform_library", sa.String(length=100), nullable=True),
        sa.Column("coordinate_transform_version", sa.String(length=30), nullable=True),
        sa.Column("provider_name", sa.String(length=100), nullable=False),
        sa.Column("provider_place_id", sa.String(length=200), nullable=True),
        sa.Column("source_name", sa.String(length=200), nullable=False),
        sa.Column("source_url", sa.String(length=2000), nullable=True),
        sa.Column("source_type", sa.String(length=30), nullable=False),
        sa.Column("verification_status", sa.String(length=30), nullable=False),
        sa.Column("last_verified_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("geofence_radius_m", sa.Integer(), nullable=False, server_default="100"),
        sa.Column("is_active", sa.Boolean(), nullable=False, server_default=sa.true()),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_places")),
    )
    op.create_index("ix_places_city_id", "places", ["city_id"], unique=False)
    op.create_index("ix_places_city_normalized_name", "places", ["city_id", "normalized_name"], unique=False)
    op.create_index(
        "uq_places_provider_identity",
        "places",
        ["provider_name", "provider_place_id"],
        unique=True,
        sqlite_where=sa.text("provider_place_id IS NOT NULL"),
    )
    op.create_table(
        "place_provider_identities",
        sa.Column("provider_name", sa.String(length=100), nullable=False),
        sa.Column("provider_place_id", sa.String(length=200), nullable=False),
        sa.Column("place_id", sa.String(length=36), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()),
        sa.ForeignKeyConstraint(["place_id"], ["places.id"], name=op.f("fk_place_provider_identities_place_id_places"), ondelete="CASCADE"),
        sa.PrimaryKeyConstraint("provider_name", "provider_place_id", name=op.f("pk_place_provider_identities")),
    )
    op.create_index("ix_place_provider_identities_place_id", "place_provider_identities", ["place_id"], unique=False)


def downgrade() -> None:
    """Remove only the Phase D1 Place table."""
    op.drop_index("ix_place_provider_identities_place_id", table_name="place_provider_identities")
    op.drop_table("place_provider_identities")
    op.drop_index("uq_places_provider_identity", table_name="places")
    op.drop_index("ix_places_city_normalized_name", table_name="places")
    op.drop_index("ix_places_city_id", table_name="places")
    op.drop_table("places")
