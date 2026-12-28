"""End-to-end in-process tests (item 9): webhook -> agent -> PR -> replay.

Real FastAPI app, in-memory SQLite and temp queue; only the LLM and the
GitHub API are faked.
"""
import json
from types import SimpleNamespace

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

import github_pr
import guard
import main
import models
import replay_failures
import transform_runner
from drift_analysis import core
from models import Base, BirdData, IngestedEvent

# Drifted BirdNET-Pi payload: provider renamed fields to snake_case.
DRIFTED_PAYLOAD = {
    "common_name": "Common Blackbird",
    "scientific_name": "Turdus merula",
    "confidence_score": "0.8049",
    "date": "2026-05-01",
    "time": "08:30:00",
    "latitude": "43.62",
    "longitude": "5.28",
}

# The fix the LLM proposes for the snake_case payload.
SNAKE_CODE = '''def transform(payload: dict) -> dict:
    return {
        "species": payload["scientific_name"],
        "latitude": float(payload["latitude"]),
        "longitude": float(payload["longitude"]),
        "observed_at": f"{payload['date']}T{payload['time']}Z",
        "source": "birdnetpi",
        "confidence": float(payload["confidence_score"]),
    }
'''

# What the "merged" transformation looks like after a fix.
def snake_transform(payload: dict) -> dict:
    """Merged fix: handles the snake_case payload shape."""
    return {
        "species": payload["scientific_name"],
        "latitude": float(payload["latitude"]),
        "longitude": float(payload["longitude"]),
        "observed_at": f"{payload['date']}T{payload['time']}Z",
        "source": "birdnetpi",
        "confidence": float(payload["confidence_score"]),
    }


class FakeResponse:
    """Minimal stand-in for an httpx.Response."""

    def __init__(self, data=None, error=None):
        self._data = data if data is not None else {}
        self._error = error

    def raise_for_status(self):
        if self._error:
            raise self._error

    def json(self):
        return self._data


class FakeTransport:
    """Records HTTP calls and returns the next programmed response."""

    def __init__(self, responses):
        self.responses = list(responses)
        self.calls = []

    def get(self, url, **kwargs):
        return self._handle("GET", url, kwargs)

    def post(self, url, **kwargs):
        return self._handle("POST", url, kwargs)

    def _handle(self, method, url, kwargs):
        self.calls.append((method, url, kwargs))
        data, error = self.responses.pop(0)
        return FakeResponse(data=data, error=error)


def github_success_responses():
    """GitHub API responses for one PR creation (transform blob only)."""
    return [
        ({"object": {"sha": "main_sha"}}, None),
        ({"tree": {"sha": "base_tree"}}, None),
        ({"sha": "blob"}, None),
        ({"sha": "tree"}, None),
        ({"sha": "commit"}, None),
        ({}, None),
        ({"number": 9, "html_url": "https://github.com/owner/repo/pull/9"}, None),
        ({}, None),
    ]


@pytest.fixture()
def db_session_factory():
    engine = create_engine(
        "sqlite://", connect_args={"check_same_thread": False}, poolclass=StaticPool
    )
    Base.metadata.create_all(engine)
    return sessionmaker(bind=engine, expire_on_commit=False)


@pytest.fixture()
def client_and_queue(db_session_factory, tmp_path, monkeypatch):
    """TestClient + shared temp queue for ingest and replay."""
    queue_path = tmp_path / "failed_queue.jsonl"
    monkeypatch.setattr(main, "FAILED_QUEUE_PATH", queue_path)
    monkeypatch.setattr(replay_failures, "QUEUE_PATH", queue_path)
    monkeypatch.setattr(replay_failures, "SessionLocal", db_session_factory)

    def override_get_session():
        session = db_session_factory()
        try:
            yield session
        finally:
            session.close()

    main.app.dependency_overrides[models.get_session] = override_get_session
    with TestClient(main.app) as test_client:
        yield test_client, queue_path
    main.app.dependency_overrides.clear()


@pytest.fixture()
def llm_env(monkeypatch):
    monkeypatch.setenv("LLM_API_KEY", "k")
    monkeypatch.setenv("LLM_BASE_URL", "https://llm.example.org/v1")
    monkeypatch.setenv("LLM_MODEL", "test-model")


@pytest.fixture()
def fake_llm(monkeypatch, llm_env):
    """Fake LLM: classify -> fixable; propose -> SNAKE_CODE."""

    def fake_call_llm(messages):
        system = messages[0]["content"]
        if "data-pipeline engineer" in system:
            return '{"transform_fixable": true, "reason": "field renamed"}'
        return SNAKE_CODE

    monkeypatch.setattr(core, "call_llm", fake_call_llm)
    return fake_call_llm


@pytest.fixture()
def fake_github(monkeypatch):
    """Fake GitHub API that creates PR #9 successfully."""
    transport = FakeTransport(github_success_responses())
    monkeypatch.setattr(github_pr.httpx, "get", transport.get)
    monkeypatch.setattr(github_pr.httpx, "post", transport.post)
    return transport


@pytest.fixture()
def merged_fix(monkeypatch):
    """Simulate the fix PR being merged: the new transform is now loaded."""
    monkeypatch.setitem(
        transform_runner.TRANSFORMATION_MODULES,
        ("birdnetpi", "detection"),
        SimpleNamespace(transform=snake_transform),
    )


def test_full_loop_drift_pr_and_replay(
    client_and_queue, db_session_factory, fake_llm, fake_github, monkeypatch
):
    client, queue_path = client_and_queue
    monkeypatch.setenv("GITHUB_TOKEN", "test-token")
    monkeypatch.setenv("GITHUB_REPO", "owner/repo")
    # The guard shares the httpx module with github_pr, so its PR-list check
    # is stubbed here instead of sharing the API transport.
    monkeypatch.setattr(guard, "has_open_fix_pr", lambda provider, endpoint: False)

    resp = client.post("/webhook/birdnetpi/detection", json=DRIFTED_PAYLOAD)
    assert resp.status_code == 202
    assert len(queue_path.read_text().splitlines()) == 1

    # The background agent ran and opened a PR through the (faked) API.
    assert any(url.endswith("/pulls") for _, url, _ in fake_github.calls)

    # Fix merged + server restarted -> the new transform is loaded.
    monkeypatch.setitem(
        transform_runner.TRANSFORMATION_MODULES,
        ("birdnetpi", "detection"),
        SimpleNamespace(transform=snake_transform),
    )
    summary = replay_failures.replay_failed_queue()
    assert summary == {"replayed": 1, "still_failing": 0}
    assert queue_path.read_text() == ""

    with db_session_factory() as session:
        assert session.query(IngestedEvent).count() == 1
        bird = session.query(BirdData).one()
        assert bird.species == "Turdus merula"
        assert bird.source == "birdnetpi"


def test_agent_gives_up_then_replay_after_fix(
    client_and_queue, db_session_factory, monkeypatch, llm_env
):
    client, queue_path = client_and_queue

    def failing_llm(messages):
        system = messages[0]["content"]
        if "data-pipeline engineer" in system:
            return '{"transform_fixable": true, "reason": "field renamed"}'
        return 'def transform(payload: dict) -> dict:\n    return {"species": payload["Nope"]}\n'

    monkeypatch.setattr(core, "call_llm", failing_llm)

    resp = client.post("/webhook/birdnetpi/detection", json=DRIFTED_PAYLOAD)
    assert resp.status_code == 202
    assert len(queue_path.read_text().splitlines()) == 1

    # No PR was created (the agent gave up after failing verification).
    # Simulate the fix being merged, then replay.
    monkeypatch.setitem(
        transform_runner.TRANSFORMATION_MODULES,
        ("birdnetpi", "detection"),
        SimpleNamespace(transform=snake_transform),
    )

    summary = replay_failures.replay_failed_queue()
    assert summary == {"replayed": 1, "still_failing": 0}
    assert queue_path.read_text() == ""

    with db_session_factory() as session:
        assert session.query(IngestedEvent).count() == 1


def test_drift_payload_stays_queued_until_replay(
    client_and_queue, db_session_factory, monkeypatch, llm_env
):
    client, queue_path = client_and_queue

    def failing_llm(messages):
        system = messages[0]["content"]
        if "data-pipeline engineer" in system:
            return '{"transform_fixable": false, "reason": "empty payload"}'
        return SNAKE_CODE

    monkeypatch.setattr(core, "call_llm", failing_llm)

    resp = client.post("/webhook/birdnetpi/detection", json={})
    assert resp.status_code == 202

    lines = queue_path.read_text().splitlines()
    assert len(lines) == 1
    entry = json.loads(lines[0])
    assert entry["payload"] == {}
    assert entry["provider"] == "birdnetpi"

    with db_session_factory() as session:
        assert session.query(IngestedEvent).count() == 0
