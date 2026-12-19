"""Canonical Place contracts and deterministic normalization/deduplication."""

from __future__ import annotations

import re
import unicodedata
from datetime import datetime, timezone
from difflib import SequenceMatcher
from enum import StrEnum

from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator

from city_quest.domain.coordinates import CoordinateSystem, GeoPoint


class PlaceCategory(StrEnum):
    """Normalized top-level categories used independent of provider taxonomies."""

    LANDMARK = "landmark"
    HISTORIC_SITE = "historic_site"
    MUSEUM = "museum"
    PARK = "park"
    PUBLIC_SPACE = "public_space"
    CULTURAL_SITE = "cultural_site"
    OTHER = "other"


class PlaceSourceType(StrEnum):
    """Provenance class for all persisted place facts."""

    PROVIDER = "provider"
    WEB_RESEARCH = "web_research"
    CURATED = "curated"
    DEMO = "demo"


class VerificationStatus(StrEnum):
    """Verification level of provider or editorial place data."""

    UNVERIFIED = "unverified"
    PARTIALLY_VERIFIED = "partially_verified"
    VERIFIED = "verified"


class PlaceData(BaseModel):
    """Validated input data for one canonical place and its initial source."""

    model_config = ConfigDict(extra="forbid")

    name: str = Field(min_length=1, max_length=300)
    city_id: str = Field(min_length=1, max_length=100)
    category: PlaceCategory
    address: str | None = Field(default=None, max_length=1_000)
    subcategory: str | None = Field(default=None, max_length=300)
    coordinates: GeoPoint | None = None
    provider_name: str = Field(min_length=1, max_length=100)
    provider_place_id: str | None = Field(default=None, max_length=200)
    source_name: str = Field(min_length=1, max_length=200)
    source_url: str | None = Field(default=None, max_length=2_000)
    source_type: PlaceSourceType = PlaceSourceType.PROVIDER
    verification_status: VerificationStatus = VerificationStatus.UNVERIFIED
    last_verified_at: datetime | None = None
    geofence_radius_m: int = Field(default=100, ge=10, le=5_000)

    @field_validator("name", "city_id", "provider_name", "source_name")
    @classmethod
    def trim_required_text(cls, value: str) -> str:
        normalized = value.strip()
        if not normalized:
            raise ValueError("required place text cannot be blank")
        return normalized

    @field_validator("address", "subcategory")
    @classmethod
    def trim_optional_text(cls, value: str | None) -> str | None:
        normalized = value.strip() if value else None
        return normalized or None


class ProviderPlaceIdentity(BaseModel):
    """One external provider identifier mapped to the canonical internal Place ID."""

    provider_name: str
    provider_place_id: str


class PlaceRecord(BaseModel):
    """Canonical Place output with source, timestamps, and provider identity."""

    model_config = ConfigDict(from_attributes=True)

    id: str
    name: str
    normalized_name: str
    city_id: str
    category: PlaceCategory
    address: str | None
    subcategory: str | None
    coordinates: GeoPoint | None
    provider_name: str
    provider_place_id: str | None
    provider_identities: list[ProviderPlaceIdentity] = Field(default_factory=list)
    source_name: str
    source_url: str | None
    source_type: PlaceSourceType
    verification_status: VerificationStatus
    last_verified_at: datetime | None
    geofence_radius_m: int
    created_at: datetime
    updated_at: datetime


def normalize_place_name(value: str) -> str:
    """Normalize Unicode/case/spacing/punctuation without translating names."""
    normalized = unicodedata.normalize("NFKC", value).casefold()
    return "".join(character for character in normalized if character.isalnum())


def normalize_place_address(value: str | None) -> str | None:
    """Normalize address whitespace/punctuation for the address-backed key."""
    if value is None:
        return None
    normalized = unicodedata.normalize("NFKC", value).casefold()
    return "".join(character for character in normalized if character.isalnum()) or None


def similar_name(left: str, right: str, threshold: float = 0.92) -> bool:
    """Compare normalized names only as one part of spatial de-duplication."""
    normalized_left = normalize_place_name(left)
    normalized_right = normalize_place_name(right)
    return bool(normalized_left and normalized_right) and SequenceMatcher(
        None, normalized_left, normalized_right,
    ).ratio() >= threshold
