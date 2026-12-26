"""SQLite event store model."""
from datetime import datetime, timezone

from sqlalchemy import JSON, Column, DateTime, Integer, String
from sqlalchemy.orm import declarative_base

Base = declarative_base()


def utcnow() -> datetime:
    return datetime.now(timezone.utc)


class IngestedEvent(Base):
    __tablename__ = "ingested_event"

    id = Column(Integer, primary_key=True)
    provider = Column(String, nullable=False)        # e.g. "birdnetpi"
    endpoint_url = Column(String, nullable=False)    # e.g. "/webhook/birdnetpi/detection"
    received_at = Column(DateTime, default=utcnow)   # when the webhook arrived
    fields = Column(JSON, nullable=False)            # transformed business fields
