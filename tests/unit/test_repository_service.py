"""Repository and service tests against an isolated migrated SQLite database."""

from __future__ import annotations

from pathlib import Path

from sqlalchemy import create_engine
from sqlalchemy.orm import Session

from city_quest.repositories.health_repository import SystemMetadataRepository
from city_quest.services.metadata_service import MetadataService


def test_metadata_service_persists_and_updates_through_repository(migrated_database: Path) -> None:
    engine = create_engine(f"sqlite:///{migrated_database.as_posix()}")
    try:
        with Session(engine) as session:
            service = MetadataService(SystemMetadataRepository(session))
            assert service.get_value("demo.notice") is None
            service.set_value("demo.notice", "phase-b")
            session.commit()

        with Session(engine) as session:
            service = MetadataService(SystemMetadataRepository(session))
            assert service.get_value("demo.notice") == "phase-b"
            service.set_value("demo.notice", "updated")
            session.commit()

        with Session(engine) as session:
            assert MetadataService(SystemMetadataRepository(session)).get_value("demo.notice") == "updated"
    finally:
        engine.dispose()


def test_metadata_service_rejects_invalid_values_before_database_write(migrated_database: Path) -> None:
    engine = create_engine(f"sqlite:///{migrated_database.as_posix()}")
    try:
        with Session(engine) as session:
            service = MetadataService(SystemMetadataRepository(session))
            try:
                service.set_value("invalid\nkey", "value")
            except ValueError as error:
                assert "metadata key" in str(error)
            else:
                raise AssertionError("invalid metadata key was accepted")
    finally:
        engine.dispose()
