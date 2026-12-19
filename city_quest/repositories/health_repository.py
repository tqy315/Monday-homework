"""Readiness query and runtime metadata persistence."""

from __future__ import annotations

from sqlalchemy import select
from sqlalchemy.orm import Session

from city_quest.db.models.system_metadata import SystemMetadata


class HealthRepository:
    """Execute a real database probe through the request's SQLAlchemy session."""

    def __init__(self, session: Session) -> None:
        self.session = session

    def is_database_available(self) -> bool:
        """Return true only if the expected migrated schema is queryable."""
        self.session.execute(select(SystemMetadata.key).limit(0))
        return True


class SystemMetadataRepository:
    """Load and persist operational metadata in the migrated system table."""

    def __init__(self, session: Session) -> None:
        self.session = session

    def get(self, key: str) -> SystemMetadata | None:
        return self.session.scalar(select(SystemMetadata).where(SystemMetadata.key == key))

    def put(self, key: str, value: str) -> SystemMetadata:
        record = self.get(key)
        if record is None:
            record = SystemMetadata(key=key, value=value)
            self.session.add(record)
        else:
            record.value = value
        self.session.flush()
        return record
