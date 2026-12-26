"""SQLAlchemy models for the SQLite event store.

Every webhook that transforms successfully becomes one ``IngestedEvent`` row.
"""
from datetime import datetime, timezone

from sqlalchemy import JSON, Column, DateTime, Integer, String
from sqlalchemy.orm import declarative_base
from sqlalchemy.types import TypeDecorator

# Base class for all ORM models in this project.
Base = declarative_base()


def utcnow() -> datetime:
    """Current time as a timezone-aware UTC datetime."""
    return datetime.now(timezone.utc)


class UTCDateTime(TypeDecorator):
    """A DateTime column that always stores and returns UTC.

    SQLite has no native timezone support, so a plain ``DateTime(timezone=True)``
    silently drops the tzinfo and comes back naive. This decorator converts
    values to UTC on the way in and re-attaches UTC on the way out, so every
    timestamp in the app is timezone-aware UTC and safe to compare.
    """

    impl = DateTime(timezone=True)   # underlying column type
    cache_ok = True                  # lets SQLAlchemy cache compiled SQL for this type

    def process_bind_param(self, value, dialect):
        """Normalize a Python datetime to UTC before writing it."""
        if value is None:
            return None
        if value.tzinfo is None:
            value = value.replace(tzinfo=timezone.utc)   # naive -> assume UTC
        return value.astimezone(timezone.utc)

    def process_result_value(self, value, dialect):
        """Re-attach UTC to datetimes read back from SQLite."""
        if value is not None and value.tzinfo is None:
            return value.replace(tzinfo=timezone.utc)
        return value


class IngestedEvent(Base):
    """One accepted webhook event.

    Written when ``transform(payload)`` succeeds (or during replay after a fix
    PR is merged). ``fields`` holds the transformed ``TargetRecord`` as JSON.
    """

    __tablename__ = "ingested_event"

    id = Column(Integer, primary_key=True)                 # auto-increment row id
    provider = Column(String, nullable=False)              # e.g. "birdnetpi"
    endpoint_url = Column(String, nullable=False)          # e.g. "/webhook/birdnetpi/detection"
    received_at = Column(UTCDateTime, default=utcnow)      # when the webhook arrived
    fields = Column(JSON, nullable=False)                  # transformed business fields (TargetRecord)
    created_at = Column(UTCDateTime, default=utcnow, nullable=False)                    # row inserted
    updated_at = Column(UTCDateTime, default=utcnow, onupdate=utcnow, nullable=False)   # row last changed
