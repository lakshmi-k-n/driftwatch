"""Unit tests for replay (item 8, replay_failures.py)."""
import json

import pytest
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

import replay_failures
from models import Base, BirdData, IngestedEvent

BIRDNET_PAYLOAD = {
    "Scientific_Name": "Turdus merula",
    "Confidence_Score": "0.8049",
    "Date": "2026-05-01",
    "Time": "08:30:00",
    "Latitude": "43.62",
    "Longitude": "5.28",
}

BROKEN_PAYLOAD = {"Scientific_Name": "Turdus merula"}   # missing required fields


def queue_entry(provider, endpoint, payload, error="KeyError: 'x'"):
    """One failed-queue line in the format the webhook writes."""
    return json.dumps(
        {
            "queued_at": "2026-12-27T16:30:00+00:00",
            "provider": provider,
            "endpoint": endpoint,
            "payload": payload,
            "error": error,
        }
    )


@pytest.fixture()
def db_factory():
    """In-memory SQLite session factory for the replay store."""
    engine = create_engine(
        "sqlite://", connect_args={"check_same_thread": False}, poolclass=StaticPool
    )
    Base.metadata.create_all(engine)
    return sessionmaker(bind=engine, expire_on_commit=False)


@pytest.fixture()
def queue_file(tmp_path, monkeypatch):
    """Point the replay at a temp queue file."""
    path = tmp_path / "failed_queue.jsonl"
    monkeypatch.setattr(replay_failures, "QUEUE_PATH", path)
    return path


@pytest.fixture(autouse=True)
def use_db(db_factory, monkeypatch):
    monkeypatch.setattr(replay_failures, "SessionLocal", db_factory)
    return db_factory


def test_replay_stores_valid_entries_and_empties_queue(queue_file, db_factory):
    queue_file.write_text(
        queue_entry("birdnetpi", "detection", BIRDNET_PAYLOAD) + "\n"
        + queue_entry("gbif", "occurrence", {
            "key": 1, "scientificName": "Turdus merula",
            "decimalLatitude": 51.5, "decimalLongitude": -0.12,
            "eventDate": "2026-04-12",
        }) + "\n"
    )

    summary = replay_failures.replay_failed_queue()

    assert summary == {"replayed": 2, "still_failing": 0}
    assert queue_file.read_text() == ""
    with db_factory() as session:
        assert session.query(IngestedEvent).count() == 2
        assert session.query(BirdData).count() == 2


def test_replay_keeps_still_failing_entries(queue_file, db_factory):
    line = queue_entry("birdnetpi", "detection", BROKEN_PAYLOAD)
    queue_file.write_text(line + "\n")

    summary = replay_failures.replay_failed_queue()

    assert summary == {"replayed": 0, "still_failing": 1}
    assert queue_file.read_text() == line + "\n"
    with db_factory() as session:
        assert session.query(IngestedEvent).count() == 0


def test_replay_mixed_entries_keeps_only_failures(queue_file, db_factory):
    good = queue_entry("birdnetpi", "detection", BIRDNET_PAYLOAD)
    bad = queue_entry("birdnetpi", "detection", BROKEN_PAYLOAD)
    queue_file.write_text(good + "\n" + bad + "\n")

    summary = replay_failures.replay_failed_queue()

    assert summary == {"replayed": 1, "still_failing": 1}
    assert queue_file.read_text() == bad + "\n"
    with db_factory() as session:
        assert session.query(IngestedEvent).count() == 1


def test_replay_keeps_unknown_provider_entries(queue_file):
    line = queue_entry("unknown_provider", "endpoint", {"a": 1})
    queue_file.write_text(line + "\n")

    summary = replay_failures.replay_failed_queue()

    assert summary == {"replayed": 0, "still_failing": 1}
    assert queue_file.read_text() == line + "\n"


def test_replay_keeps_malformed_lines(queue_file):
    queue_file.write_text("not valid json\n")

    summary = replay_failures.replay_failed_queue()

    assert summary == {"replayed": 0, "still_failing": 1}
    assert queue_file.read_text() == "not valid json\n"


def test_replay_missing_queue_file_returns_zeros(queue_file):
    summary = replay_failures.replay_failed_queue()
    assert summary == {"replayed": 0, "still_failing": 0}


def test_replay_preserves_lines_appended_during_run(queue_file, monkeypatch):
    queue_file.write_text(queue_entry("birdnetpi", "detection", BIRDNET_PAYLOAD) + "\n")

    def fake_transform(provider, endpoint, payload):
        # A new drift arrives while the replay is running.
        with queue_file.open("a", encoding="utf-8") as f:
            f.write(queue_entry("birdnetpi", "detection", BROKEN_PAYLOAD) + "\n")
        return {
            "species": "Turdus merula",
            "latitude": 43.62,
            "longitude": 5.28,
            "observed_at": "2026-05-01T08:30:00Z",
            "source": "birdnetpi",
            "confidence": 0.8049,
        }

    monkeypatch.setattr(replay_failures, "run_transformation", fake_transform)

    summary = replay_failures.replay_failed_queue()

    assert summary == {"replayed": 1, "still_failing": 0}
    # The line appended mid-replay survives the rewrite.
    assert queue_entry("birdnetpi", "detection", BROKEN_PAYLOAD) in queue_file.read_text()


def test_replay_store_failure_keeps_entry_and_logs(queue_file, monkeypatch):
    queue_file.write_text(queue_entry("birdnetpi", "detection", BIRDNET_PAYLOAD) + "\n")

    class BrokenSession:
        def __enter__(self):
            raise RuntimeError("db down")

        def __exit__(self, *args):
            return False

    monkeypatch.setattr(replay_failures, "SessionLocal", lambda: BrokenSession())

    summary = replay_failures.replay_failed_queue()

    assert summary == {"replayed": 0, "still_failing": 1}
    assert queue_entry("birdnetpi", "detection", BIRDNET_PAYLOAD) in queue_file.read_text()
