"""SQLite event store model."""
from datetime import datetime, timezone

from sqlalchemy import JSON, Column, DateTime, Integer, String
from sqlalchemy.orm import declarative_base
from sqlalchemy.types import TypeDecorator

Base = declarative_base()


def utcnow() -> datetime:
    return datetime.now(timezone.utc)


class UTCDateTime(TypeDecorator):
    """Store timestamps in UTC; always read back timezone-aware UTC."""

    impl = DateTime(timezone=True)
    cache_ok = True

    def process_bind_param(self, value, dialect):
        if value is None:
            return None
        if value.tzinfo is None:
            value = value.replace(tzinfo=timezone.utc)
        return value.astimezone(timezone.utc)

    def process_result_value(self, value, dialect):
        if value is not None and value.tzinfo is None:
            return value.replace(tzinfo=timezone.utc)
        return value


class IngestedEvent(Base):
    __tablename__ = "ingested_event"

    id = Column(Integer, primary_key=True)
    provider = Column(String, nullable=False)                 # e.g. "birdnetpi"
    endpoint_url = Column(String, nullable=False)             # e.g. "/webhook/birdnetpi/detection"
    received_at = Column(UTCDateTime, default=utcnow)         # when the webhook arrived
    fields = Column(JSON, nullable=False)                     # transformed business fields
    created_at = Column(UTCDateTime, default=utcnow, nullable=False)
    updated_at = Column(UTCDateTime, default=utcnow, onupdate=utcnow, nullable=False)
