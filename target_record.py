"""Canonical internal record — every provider transformation must produce this."""
from datetime import datetime, timezone

from pydantic import BaseModel, Field, field_validator


class TargetRecord(BaseModel):
    species: str                                # scientific name, e.g. "Turdus merula"
    latitude: float = Field(ge=-90, le=90)
    longitude: float = Field(ge=-180, le=180)
    observed_at: datetime                       # normalized to UTC
    source: str                                 # provider name

    common_name: str | None = None
    confidence: float | None = Field(default=None, ge=0, le=1)
    source_url: str | None = None

    @field_validator("observed_at")
    @classmethod
    def _to_utc(cls, value: datetime) -> datetime:
        if value.tzinfo is None:
            return value.replace(tzinfo=timezone.utc)
        return value.astimezone(timezone.utc)
