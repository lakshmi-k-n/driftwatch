"""Canonical internal record — every provider transformation must produce this."""
from datetime import datetime

from pydantic import BaseModel, Field


class TargetRecord(BaseModel):
    species: str                                # scientific name, e.g. "Turdus merula"
    latitude: float = Field(ge=-90, le=90)
    longitude: float = Field(ge=-180, le=180)
    observed_at: datetime                       # normalized to UTC
    source: str                                 # provider name

    common_name: str | None = None
    confidence: float | None = Field(default=None, ge=0, le=1)
    source_url: str | None = None
