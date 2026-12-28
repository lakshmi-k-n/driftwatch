"""Unit tests for the webhook ingest endpoint (item 4, main.py)."""

import json
from datetime import UTC, datetime

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

import main
import models
from models import Base, BirdData, IngestedEvent

# --------------------------------------------------------------------------
# Payload helpers (one per provider, named after the provider payload)
# --------------------------------------------------------------------------


def make_inaturalist_observation_payload(**overrides) -> dict:
    """A valid iNaturalist observation payload, with optional overrides."""
    data = {
        "id": 12345678,
        "species_guess": "Eurasian Blackbird",
        "observed_on": "2026-05-01",
        "latitude": 43.62,
        "longitude": 5.28,
        "taxon": {
            "name": "Turdus merula",
            "rank": "species",
            "preferred_common_name": "Eurasian Blackbird",
        },
        "uri": "https://www.inaturalist.org/observations/12345678",
    }
    data.update(overrides)
    return data


def make_gbif_occurrence_payload(**overrides) -> dict:
    """A valid GBIF occurrence payload, with optional overrides."""
    data = {
        "key": 4400123456,
        "scientificName": "Turdus merula Linnaeus, 1758",
        "vernacularName": "Eurasian Blackbird",
        "decimalLatitude": 51.5074,
        "decimalLongitude": -0.1278,
        "eventDate": "2026-04-12",
        "occurrenceStatus": "PRESENT",
    }
    data.update(overrides)
    return data


def make_xenocanto_recording_payload(**overrides) -> dict:
    """A valid Xeno-canto recording payload, with optional overrides."""
    data = {
        "id": "123456",
        "gen": "Turdus",
        "sp": "merula",
        "en": "Common Blackbird",
        "lat": "52.0907",
        "lng": "5.1214",
        "date": "2026-03-15",
        "time": "06:45",
        "q": "A",
        "url": "https://xeno-canto.org/123456",
    }
    data.update(overrides)
    return data


def make_birdnetpi_detection_payload(**overrides) -> dict:
    """A valid BirdNET-Pi detection payload, with optional overrides."""
    data = {
        "Common_Name": "Common Blackbird",
        "Scientific_Name": "Turdus merula",
        "Confidence_Score": "0.8049",
        "Date": "2026-05-01",
        "Time": "08:30:00",
        "Latitude": "43.62",
        "Longitude": "5.28",
        "link": "http://birdnetpi.local/123",
    }
    data.update(overrides)
    return data


# --------------------------------------------------------------------------
# Fixtures
# --------------------------------------------------------------------------


@pytest.fixture()
def db_session_factory():
    """In-memory SQLite database with all tables created."""
    engine = create_engine(
        "sqlite://", connect_args={"check_same_thread": False}, poolclass=StaticPool
    )
    Base.metadata.create_all(engine)
    return sessionmaker(bind=engine, expire_on_commit=False)


@pytest.fixture()
def client(db_session_factory, tmp_path, monkeypatch):
    """TestClient wired to the in-memory DB and a temp failed queue."""

    def override_get_session():
        session = db_session_factory()
        try:
            yield session
        finally:
            session.close()

    main.app.dependency_overrides[models.get_session] = override_get_session
    monkeypatch.setattr(main, "FAILED_QUEUE_PATH", tmp_path / "failed_queue.jsonl")

    with TestClient(main.app) as test_client:
        yield test_client

    main.app.dependency_overrides.clear()


@pytest.fixture()
def queue_lines():
    """Read the failed queue lines (helper to keep tests short)."""

    def read():
        if not main.FAILED_QUEUE_PATH.exists():
            return []
        return main.FAILED_QUEUE_PATH.read_text().splitlines()

    return read


# --------------------------------------------------------------------------
# Valid payloads -> 200 + stored rows
# --------------------------------------------------------------------------


@pytest.mark.parametrize(
    "provider,endpoint,make_payload",
    [
        ("inaturalist", "observation", make_inaturalist_observation_payload),
        ("gbif", "occurrence", make_gbif_occurrence_payload),
        ("xenocanto", "recording", make_xenocanto_recording_payload),
        ("birdnetpi", "detection", make_birdnetpi_detection_payload),
    ],
)
def test_ingest_valid_payload_stores_event_and_bird_data(
    client, db_session_factory, provider, endpoint, make_payload
):
    resp = client.post(f"/webhook/{provider}/{endpoint}", json=make_payload())

    assert resp.status_code == 200
    assert resp.content == b""

    with db_session_factory() as session:
        event = session.query(IngestedEvent).one()
        assert event.provider == provider
        assert event.endpoint_url == f"/webhook/{provider}/{endpoint}"
        assert event.fields["species"] == "Turdus merula"

        bird = session.query(BirdData).one()
        assert bird.ingested_event_id == event.id
        assert bird.species == "Turdus merula"
        assert bird.source == provider
        assert bird.observed_at.tzinfo == UTC


def test_ingest_valid_payload_stores_all_target_fields(client, db_session_factory):
    resp = client.post(
        "/webhook/birdnetpi/detection", json=make_birdnetpi_detection_payload()
    )
    assert resp.status_code == 200

    with db_session_factory() as session:
        bird = session.query(BirdData).one()
        assert bird.common_name == "Common Blackbird"
        assert bird.latitude == 43.62
        assert bird.longitude == 5.28
        assert bird.confidence == 0.8049
        assert bird.source_url == "http://birdnetpi.local/123"


# --------------------------------------------------------------------------
# Unknown endpoint -> 404
# --------------------------------------------------------------------------


@pytest.mark.parametrize(
    "provider,endpoint",
    [
        ("unknown", "endpoint"),
        ("birdnetpi", "nope"),
        ("inaturalist", "detection"),
    ],
)
def test_ingest_unknown_endpoint_returns_404(
    client, db_session_factory, queue_lines, provider, endpoint
):
    resp = client.post(
        f"/webhook/{provider}/{endpoint}", json=make_birdnetpi_detection_payload()
    )

    assert resp.status_code == 404
    assert queue_lines() == []
    with db_session_factory() as session:
        assert session.query(IngestedEvent).count() == 0


# --------------------------------------------------------------------------
# Drift -> 202 + queued payload
# --------------------------------------------------------------------------


def make_inaturalist_observation_drift_payload() -> dict:
    """A drifted iNaturalist payload (taxon.name renamed)."""
    return make_inaturalist_observation_payload(
        taxon={"scientific_name": "Turdus merula"}
    )


def make_gbif_occurrence_drift_payload() -> dict:
    """A drifted GBIF payload (eventDate as a range object)."""
    return make_gbif_occurrence_payload(
        eventDate={"gte": "2026-04-01", "lte": "2026-04-30"}
    )


def make_xenocanto_recording_drift_payload() -> dict:
    """A drifted Xeno-canto payload (numeric quality grade)."""
    return make_xenocanto_recording_payload(q=3)


def make_birdnetpi_detection_drift_payload() -> dict:
    """A drifted BirdNET-Pi payload (Scientific_Name missing)."""
    return {
        k: v
        for k, v in make_birdnetpi_detection_payload().items()
        if k != "Scientific_Name"
    }


@pytest.mark.parametrize(
    "provider,endpoint,make_drift_payload",
    [
        ("inaturalist", "observation", make_inaturalist_observation_drift_payload),
        ("gbif", "occurrence", make_gbif_occurrence_drift_payload),
        ("xenocanto", "recording", make_xenocanto_recording_drift_payload),
        ("birdnetpi", "detection", make_birdnetpi_detection_drift_payload),
    ],
)
def test_ingest_drift_returns_202_and_queues_payload(
    client, db_session_factory, queue_lines, provider, endpoint, make_drift_payload
):
    payload = make_drift_payload()
    resp = client.post(f"/webhook/{provider}/{endpoint}", json=payload)

    assert resp.status_code == 202
    assert resp.content == b""

    entries = [json.loads(line) for line in queue_lines()]
    assert len(entries) == 1
    entry = entries[0]
    assert entry["provider"] == provider
    assert entry["endpoint"] == endpoint
    assert entry["payload"] == payload
    assert entry["error"]  # the error/traceback that caused the drift
    assert datetime.fromisoformat(entry["queued_at"]).tzinfo == UTC

    with db_session_factory() as session:
        assert session.query(IngestedEvent).count() == 0
        assert session.query(BirdData).count() == 0


def test_ingest_output_validation_failure_is_drift(client, queue_lines):
    # Transform runs fine but returns an out-of-range latitude.
    payload = make_inaturalist_observation_payload(latitude=999)
    resp = client.post("/webhook/inaturalist/observation", json=payload)

    assert resp.status_code == 202
    assert resp.content == b""
    assert len(queue_lines()) == 1


def test_ingest_multiple_drift_payloads_append_in_order(client, queue_lines):
    first = {"bad": 1}
    second = {"bad": 2}

    client.post("/webhook/birdnetpi/detection", json=first)
    client.post("/webhook/birdnetpi/detection", json=second)

    entries = [json.loads(line) for line in queue_lines()]
    assert [entry["payload"] for entry in entries] == [first, second]


# --------------------------------------------------------------------------
# Malformed body -> 400
# --------------------------------------------------------------------------


def test_ingest_malformed_json_returns_400(client, queue_lines):
    resp = client.post(
        "/webhook/birdnetpi/detection",
        content=b"{not json",
        headers={"Content-Type": "application/json"},
    )
    assert resp.status_code == 400
    assert queue_lines() == []


def test_ingest_non_object_json_returns_400(client, queue_lines):
    resp = client.post("/webhook/birdnetpi/detection", json=[1, 2, 3])
    assert resp.status_code == 400
    assert queue_lines() == []


def test_ingest_empty_body_returns_400(client, queue_lines):
    resp = client.post(
        "/webhook/birdnetpi/detection",
        content=b"",
        headers={"Content-Type": "application/json"},
    )
    assert resp.status_code == 400
    assert queue_lines() == []


def test_ingest_get_method_not_allowed(client):
    resp = client.get("/webhook/birdnetpi/detection")
    assert resp.status_code == 405


def test_ingest_case_sensitive_provider_and_endpoint_return_404(client):
    assert client.post("/webhook/BirdNetPi/detection", json={}).status_code == 404
    assert client.post("/webhook/birdnetpi/Detection", json={}).status_code == 404


# --------------------------------------------------------------------------
# Extra edge cases
# --------------------------------------------------------------------------


def test_ingest_valid_payload_does_not_create_queue_file(client):
    resp = client.post("/webhook/gbif/occurrence", json=make_gbif_occurrence_payload())
    assert resp.status_code == 200
    assert not main.FAILED_QUEUE_PATH.exists()


def test_ingest_extra_payload_fields_are_ignored(client, db_session_factory):
    payload = make_birdnetpi_detection_payload(extra_field="ignored")
    resp = client.post("/webhook/birdnetpi/detection", json=payload)
    assert resp.status_code == 200
    with db_session_factory() as session:
        assert session.query(IngestedEvent).count() == 1


def test_ingest_empty_object_is_drift(client, queue_lines):
    resp = client.post("/webhook/birdnetpi/detection", json={})
    assert resp.status_code == 202
    entries = [json.loads(line) for line in queue_lines()]
    assert [entry["payload"] for entry in entries] == [{}]


def test_ingest_identical_drift_payloads_are_queued_twice(client, queue_lines):
    payload = make_birdnetpi_detection_drift_payload()
    client.post("/webhook/birdnetpi/detection", json=payload)
    client.post("/webhook/birdnetpi/detection", json=payload)
    assert len(queue_lines()) == 2


def test_ingest_drift_then_valid_keeps_queue_and_stores_event(
    client, db_session_factory, queue_lines
):
    drift = make_birdnetpi_detection_drift_payload()
    assert client.post("/webhook/birdnetpi/detection", json=drift).status_code == 202
    assert (
        client.post(
            "/webhook/birdnetpi/detection", json=make_birdnetpi_detection_payload()
        ).status_code
        == 200
    )

    assert len(queue_lines()) == 1
    with db_session_factory() as session:
        assert session.query(IngestedEvent).count() == 1


def test_ingest_event_fields_match_target_record(client, db_session_factory):
    payload = make_xenocanto_recording_payload()
    resp = client.post("/webhook/xenocanto/recording", json=payload)
    assert resp.status_code == 200

    with db_session_factory() as session:
        event = session.query(IngestedEvent).one()
        assert event.fields == {
            "species": "Turdus merula",
            "latitude": 52.0907,
            "longitude": 5.1214,
            "observed_at": "2026-03-15T06:45:00Z",
            "source": "xenocanto",
            "common_name": "Common Blackbird",
            "confidence": 1.0,
            "source_url": "https://xeno-canto.org/123456",
        }


def test_ingest_observed_at_offset_is_normalized_to_utc(client, db_session_factory):
    payload = make_gbif_occurrence_payload(eventDate="2026-04-12T10:30:00+02:00")
    resp = client.post("/webhook/gbif/occurrence", json=payload)
    assert resp.status_code == 200

    with db_session_factory() as session:
        bird = session.query(BirdData).one()
        assert bird.observed_at.isoformat() == "2026-04-12T08:30:00+00:00"


def test_ingest_optional_fields_stored_as_none(client, db_session_factory):
    # iNaturalist has no confidence; BirdNET-Pi without link has no source_url.
    client.post(
        "/webhook/inaturalist/observation", json=make_inaturalist_observation_payload()
    )
    client.post(
        "/webhook/birdnetpi/detection", json=make_birdnetpi_detection_payload(link=None)
    )

    with db_session_factory() as session:
        birds = session.query(BirdData).order_by(BirdData.id).all()
        assert birds[0].confidence is None
        assert (
            birds[0].source_url == "https://www.inaturalist.org/observations/12345678"
        )
        assert birds[1].source_url is None


def test_ingest_missing_required_field_is_drift(client, queue_lines):
    payload = make_xenocanto_recording_payload()
    payload.pop("date")
    resp = client.post("/webhook/xenocanto/recording", json=payload)
    assert resp.status_code == 202
    assert len(queue_lines()) == 1
