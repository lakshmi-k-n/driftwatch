"""Canonical internal record — every provider transformation must produce this.

``transform(payload)`` in any transformation file returns a dict covering these
fields; the app validates it with ``TargetRecord.model_validate(...)``.
"""
from datetime import datetime, timezone

from pydantic import BaseModel, Field, field_validator


class TargetRecord(BaseModel):
    """Business fields shared by all webhook providers."""

    # --- required ---
    species: str                                # scientific name, e.g. "Turdus merula"
    latitude: float = Field(ge=-90, le=90)      # WGS84 latitude, degrees
    longitude: float = Field(ge=-180, le=180)   # WGS84 longitude, degrees
    observed_at: datetime                       # when the bird was observed (UTC)
    source: str                                 # provider name, e.g. "birdnetpi"

    # --- optional: a provider may not supply these ---
    common_name: str | None = None              # e.g. "Common Blackbird"
    confidence: float | None = Field(default=None, ge=0, le=1)  # detection confidence, 0–1
    source_url: str | None = None               # link to the original record, if any

    @field_validator("observed_at")
    @classmethod
    def _to_utc(cls, value: datetime) -> datetime:
        """Normalize the timestamp to timezone-aware UTC.

        Naive datetimes are assumed to already be UTC; offset-aware ones are
        converted. This keeps every stored timestamp comparable.
        """
        if value.tzinfo is None:
            return value.replace(tzinfo=timezone.utc)
        return value.astimezone(timezone.utc)
