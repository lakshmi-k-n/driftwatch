"""Unit tests for the schema models: valid and invalid data creation.

Covers:
- ``TargetRecord`` (pydantic): accepts valid field types/values, rejects
  missing fields, wrong types and out-of-range values.
- ``IngestedEvent`` / ``BirdData`` (SQLAlchemy): accepts valid rows, rejects
  missing required (NOT NULL) values and bad FK / wrong-typed values.
"""

from datetime import UTC, datetime

import pytest
from pydantic import ValidationError
from sqlalchemy import create_engine, event
from sqlalchemy.exc import IntegrityError, StatementError
from sqlalchemy.orm import Session

from models import Base, BirdData, IngestedEvent
from target_record import TargetRecord

# --------------------------------------------------------------------------
# Helpers / fixtures
# --------------------------------------------------------------------------


def make_target_record_payload(**overrides) -> dict:
    """A minimal valid TargetRecord payload, with optional overrides."""
    data = {
        "species": "Turdus merula",
        "latitude": 43.62,
        "longitude": 5.28,
        "observed_at": "2026-05-01T08:30:00Z",
        "source": "birdnetpi",
        "common_name": "Common Blackbird",
        "confidence": 0.8,
        "source_url": "http://birdnetpi.local/123",
    }
    data.update(overrides)
    return data


def make_ingested_event_kwargs(**overrides) -> dict:
    """Valid IngestedEvent constructor kwargs, with optional overrides."""
    data = {
        "provider": "birdnetpi",
        "endpoint_url": "/webhook/birdnetpi/detection",
        "fields": {},
    }
    data.update(overrides)
    return data


def make_bird_data_row(event_id: int | None, **overrides) -> BirdData:
    """A valid BirdData row, with optional overrides."""
    data = {
        "ingested_event_id": event_id,
        "species": "Turdus merula",
        "latitude": 43.62,
        "longitude": 5.28,
        "observed_at": datetime(2026, 5, 1, 8, 30, tzinfo=UTC),
        "source": "birdnetpi",
        "common_name": "Common Blackbird",
        "confidence": 0.8,
        "source_url": "http://birdnetpi.local/123",
    }
    data.update(overrides)
    return BirdData(**data)


@pytest.fixture()
def session():
    """Fresh in-memory SQLite database, with FK enforcement turned on."""
    engine = create_engine("sqlite://")

    @event.listens_for(engine, "connect")
    def _enable_fk(dbapi_conn, _):
        dbapi_conn.execute("PRAGMA foreign_keys=ON")

    Base.metadata.create_all(engine)
    with Session(engine) as s:
        yield s


@pytest.fixture()
def event_id(session) -> int:
    """An existing IngestedEvent row; returns its id."""
    ev = IngestedEvent(**make_ingested_event_kwargs())
    session.add(ev)
    session.commit()
    return ev.id


# --------------------------------------------------------------------------
# TargetRecord — valid creation
# --------------------------------------------------------------------------


def test_target_record_valid_full_payload():
    r = TargetRecord.model_validate(make_target_record_payload())
    assert r.species == "Turdus merula"
    assert r.latitude == 43.62
    assert r.longitude == 5.28
    assert r.confidence == 0.8
    assert r.observed_at == datetime(2026, 5, 1, 8, 30, tzinfo=UTC)


def test_target_record_valid_required_only():
    data = {
        k: make_target_record_payload()[k]
        for k in ("species", "latitude", "longitude", "observed_at", "source")
    }
    r = TargetRecord.model_validate(data)
    assert r.common_name is None
    assert r.confidence is None
    assert r.source_url is None


@pytest.mark.parametrize(
    "field,value",
    [
        ("latitude", -90),
        ("latitude", 90),
        ("longitude", -180),
        ("longitude", 180),
        ("confidence", 0),
        ("confidence", 1),
        ("latitude", 43),
        ("longitude", 5),  # ints accepted where float expected
        ("observed_at", "2026-05-01T10:30:00+02:00"),  # offset datetime
        ("observed_at", "2026-05-01T08:30:00"),  # naive datetime
        ("common_name", None),
        ("confidence", None),
        ("source_url", None),
    ],
)
def test_target_record_valid_values(field, value):
    TargetRecord.model_validate(make_target_record_payload(**{field: value}))


# --------------------------------------------------------------------------
# TargetRecord — invalid creation
# --------------------------------------------------------------------------


@pytest.mark.parametrize(
    "field", ["species", "latitude", "longitude", "observed_at", "source"]
)
def test_target_record_missing_required_field(field):
    data = make_target_record_payload()
    data.pop(field)
    with pytest.raises(ValidationError):
        TargetRecord.model_validate(data)


@pytest.mark.parametrize(
    "field,value",
    [
        ("species", 123),  # number where string expected
        ("species", None),
        ("source", 123),
        ("source", None),
        ("latitude", "north"),  # non-numeric string
        ("latitude", None),
        ("longitude", "east"),
        ("longitude", []),
        ("observed_at", "not-a-date"),
        ("confidence", "high"),
        ("common_name", 123),
    ],
)
def test_target_record_invalid_types(field, value):
    with pytest.raises(ValidationError):
        TargetRecord.model_validate(make_target_record_payload(**{field: value}))


@pytest.mark.parametrize(
    "field,value",
    [
        ("latitude", -90.1),
        ("latitude", 90.1),
        ("longitude", -180.1),
        ("longitude", 180.1),
        ("confidence", -0.01),
        ("confidence", 1.01),
    ],
)
def test_target_record_out_of_range_values(field, value):
    with pytest.raises(ValidationError):
        TargetRecord.model_validate(make_target_record_payload(**{field: value}))


# --------------------------------------------------------------------------
# IngestedEvent — valid / invalid creation
# --------------------------------------------------------------------------


def test_ingested_event_valid_creation(session):
    ev = IngestedEvent(**make_ingested_event_kwargs())
    session.add(ev)
    session.commit()
    assert ev.id is not None
    assert ev.provider == "birdnetpi"
    assert ev.fields == {}


@pytest.mark.parametrize("field", ["provider", "endpoint_url"])
def test_ingested_event_missing_required_field(session, field):
    session.add(IngestedEvent(**make_ingested_event_kwargs(**{field: None})))
    with pytest.raises(IntegrityError):
        session.commit()
    session.rollback()


# --------------------------------------------------------------------------
# BirdData — valid creation
# --------------------------------------------------------------------------


def test_bird_data_valid_creation(session, event_id):
    session.add(make_bird_data_row(event_id))
    session.commit()
    row = session.query(BirdData).one()
    assert row.ingested_event_id == event_id
    assert row.species == "Turdus merula"
    assert row.confidence == 0.8


def test_bird_data_valid_optional_fields_none(session, event_id):
    session.add(
        make_bird_data_row(event_id, common_name=None, confidence=None, source_url=None)
    )
    session.commit()
    row = session.query(BirdData).one()
    assert row.common_name is None
    assert row.confidence is None
    assert row.source_url is None


# --------------------------------------------------------------------------
# BirdData — invalid creation
# --------------------------------------------------------------------------


@pytest.mark.parametrize(
    "field",
    [
        "ingested_event_id",
        "species",
        "latitude",
        "longitude",
        "observed_at",
        "source",
    ],
)
def test_bird_data_missing_required_field(session, event_id, field):
    session.add(make_bird_data_row(event_id, **{field: None}))
    with pytest.raises(IntegrityError):
        session.commit()
    session.rollback()


@pytest.mark.parametrize(
    "field,value",
    [
        ("latitude", "north"),  # non-numeric string into Float
        ("longitude", "east"),
        ("confidence", "high"),
        ("observed_at", "not-a-date"),  # string into the UTC datetime column
    ],
)
def test_bird_data_wrong_types(session, event_id, field, value):
    session.add(make_bird_data_row(event_id, **{field: value}))
    with pytest.raises(StatementError):
        session.commit()
    session.rollback()


def test_bird_data_fk_must_reference_existing_event(session):
    session.add(make_bird_data_row(999999))
    with pytest.raises(IntegrityError):
        session.commit()
    session.rollback()
