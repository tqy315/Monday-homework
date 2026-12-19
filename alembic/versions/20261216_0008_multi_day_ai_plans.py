"""Persist AI travel request and day-by-day itinerary data."""

from alembic import op
import sqlalchemy as sa

revision = "20261216_0008"
down_revision = "20261216_0007"
branch_labels = None
depends_on = None


def upgrade() -> None:
    with op.batch_alter_table("itinerary_versions", recreate="always") as batch:
        batch.add_column(sa.Column("planning_request", sa.JSON(), nullable=True))
        batch.add_column(sa.Column("daily_plan", sa.JSON(), nullable=True))
        batch.drop_constraint(op.f("ck_itinerary_versions_itinerary_travel_mode"), type_="check")
        batch.create_check_constraint(
            op.f("ck_itinerary_versions_itinerary_travel_mode"),
            "travel_mode IN ('walking', 'cycling', 'driving', 'transit', 'mixed')",
        )

    with op.batch_alter_table("itinerary_stops", recreate="always") as batch:
        batch.drop_constraint(op.f("ck_itinerary_stops_stop_selection_source"), type_="check")
        batch.create_check_constraint(
            op.f("ck_itinerary_stops_stop_selection_source"),
            "selection_source IN ('user', 'discovery', 'agent')",
        )


def downgrade() -> None:
    with op.batch_alter_table("itinerary_stops", recreate="always") as batch:
        batch.drop_constraint(op.f("ck_itinerary_stops_stop_selection_source"), type_="check")
        batch.create_check_constraint(
            op.f("ck_itinerary_stops_stop_selection_source"),
            "selection_source IN ('user', 'discovery')",
        )

    with op.batch_alter_table("itinerary_versions", recreate="always") as batch:
        batch.drop_constraint(op.f("ck_itinerary_versions_itinerary_travel_mode"), type_="check")
        batch.create_check_constraint(
            op.f("ck_itinerary_versions_itinerary_travel_mode"),
            "travel_mode IN ('walking', 'cycling', 'driving', 'transit')",
        )
        batch.drop_column("daily_plan")
        batch.drop_column("planning_request")
