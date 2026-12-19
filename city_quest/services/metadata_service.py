"""Validated use cases for the small operational metadata repository."""

from __future__ import annotations

from city_quest.db.models.system_metadata import SystemMetadata
from city_quest.repositories.health_repository import SystemMetadataRepository


class MetadataService:
    """Enforce metadata key/value bounds before writing through the repository."""

    def __init__(self, repository: SystemMetadataRepository) -> None:
        self.repository = repository

    def get_value(self, key: str) -> str | None:
        self._validate_key(key)
        record = self.repository.get(key)
        return record.value if record else None

    def set_value(self, key: str, value: str) -> SystemMetadata:
        self._validate_key(key)
        if len(value) > 4_096:
            raise ValueError("metadata value cannot exceed 4096 characters")
        return self.repository.put(key, value)

    @staticmethod
    def _validate_key(key: str) -> None:
        if not key or len(key) > 128 or any(ord(char) < 32 for char in key):
            raise ValueError("metadata key must contain 1 to 128 printable characters")
