"""SQLAlchemy models for the SQLite event store.

Every webhook that transforms successfully becomes one ``IngestedEvent`` row,
plus one ``BirdData`` row holding the structured target-model fields.
"""
from datetime import datetime, timezone

from sqlalchemy import JSON, Column, DateTime, Float, ForeignKey, Integer, String, create_engine
from sqlalchemy.orm import declarative_base, relationship, sessionmaker
from sqlalchemy.types import TypeDecorator

# Base class for all ORM models in this project.
Base = declarative_base()

# SQLite database file at the project root.
# Tables are created/upgraded by Alembic migrations (migrations/), not by the app.
DATABASE_URL = "sqlite:///./drift_resolver.db"

# check_same_thread=False lets the connection be used across FastAPI worker threads.
engine = create_engine(DATABASE_URL, connect_args={"check_same_thread": False})

# Session factory: one session per webhook request.
SessionLocal = sessionmaker(bind=engine, autoflush=False, expire_on_commit=False)


def get_session():
    """FastAPI dependency that yields a DB session and closes it afterwards."""
    session = SessionLocal()
    try:
        yield session
    finally:
        session.close()


def utcnow() -> datetime:
    """Current time as a timezone-aware UTC datetime."""
    return datetime.now(timezone.utc)


class UTCDateTime(TypeDecorator):
    """A DateTime column that always stores and returns UTC.

    SQLite has no native timezone support, so a plain ``DateTime(timezone=True)``
    silently drops the tzinfo and comes back naive. This decorator converts
    values to UTC on the way in and re-attaches UTC on the way out, so every
    timestamp in the app is timezone-aware UTC and safe to compare.

    The two methods below are overridden hooks from ``TypeDecorator``;
    SQLAlchemy calls them automatically — never call them directly:

    * ``process_bind_param`` — runs when a Python datetime is sent to the DB
      (INSERT/UPDATE binds, query filters) and normalizes it to UTC.
    * ``process_result_value`` — runs when a DB value is loaded back into
      Python (SELECT) and re-attaches the UTC tzinfo.

    They only apply to reads/writes through a ``UTCDateTime`` column in the
    ORM — not to raw SQL or ``sqlite3`` calls, and not to plain Python values
    that never touch the database.
    """

    impl = DateTime(timezone=True)   # underlying column type
    # Tells SQLAlchemy it is safe to cache the compiled SQL for statements that
    # use this column type (the compiled INSERT/UPDATE SQL template is reused
    # instead of being rebuilt on every run). Safe here because the bind/result
    # behaviour is deterministic.
    cache_ok = True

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

    # The BirdData rows attached to this event.
    bird_data = relationship("BirdData", back_populates="event")


class BirdData(Base):
    """Structured storage of the ``TargetRecord`` fields for an event.

    Mirrors ``target_record.py`` column-for-column so the business fields can
    be queried with SQL instead of digging through the JSON ``fields`` blob.
    Linked to its parent ``IngestedEvent`` via the ``ingested_event_id`` FK.
    """

    __tablename__ = "bird_data"

    id = Column(Integer, primary_key=True)                                   # auto-increment row id
    # Foreign key to the event this bird data belongs to.
    ingested_event_id = Column(
        Integer, ForeignKey("ingested_event.id"), nullable=False
    )

    # --- required target-model fields ---
    species = Column(String, nullable=False)             # scientific name, e.g. "Turdus merula"
    latitude = Column(Float, nullable=False)             # WGS84 latitude, degrees
    longitude = Column(Float, nullable=False)            # WGS84 longitude, degrees
    observed_at = Column(UTCDateTime, nullable=False)    # when the bird was observed (UTC)
    source = Column(String, nullable=False)              # provider name, e.g. "birdnetpi"

    # --- optional target-model fields ---
    common_name = Column(String, nullable=True)          # e.g. "Common Blackbird"
    confidence = Column(Float, nullable=True)            # detection confidence, 0–1
    source_url = Column(String, nullable=True)           # link to the original record

    # --- audit timestamps (UTC) ---
    created_at = Column(UTCDateTime, default=utcnow, nullable=False)                    # row inserted
    updated_at = Column(UTCDateTime, default=utcnow, onupdate=utcnow, nullable=False)   # row last changed

    # Back-reference to the parent event.
    event = relationship("IngestedEvent", back_populates="bird_data")
