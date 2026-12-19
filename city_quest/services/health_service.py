"""Application-level database readiness behavior."""

import logging

logger = logging.getLogger(__name__)


class HealthService:
    """Delegate readiness to the repository and keep API handlers persistence-agnostic."""

    def __init__(self, repository) -> None:
        self.repository = repository

    def database_is_ready(self) -> bool:
        """Probe database availability while normalizing SQLAlchemy failures."""
        try:
            return self.repository.is_database_available()
        except Exception:
            logger.exception(
                "Database readiness probe failed",
                extra={"error_code": "service_unavailable", "provider_name": "sqlite"},
            )
            return False
