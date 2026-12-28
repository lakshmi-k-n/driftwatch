"""Unit tests for the lock / PR guard (item 5, guard.py)."""

import os
import time

import httpx
import pytest

import guard

# --------------------------------------------------------------------------
# Fixtures
# --------------------------------------------------------------------------


@pytest.fixture(autouse=True)
def tmp_project_root(tmp_path, monkeypatch):
    """Point lock files at a temp directory instead of the project root."""
    monkeypatch.setattr(guard, "PROJECT_ROOT", tmp_path)
    return tmp_path


@pytest.fixture(autouse=True)
def no_github_env(monkeypatch):
    """No GitHub config by default -> PR check is skipped."""
    monkeypatch.delenv("GITHUB_TOKEN", raising=False)
    monkeypatch.delenv("GITHUB_REPO", raising=False)
    monkeypatch.delenv("GITHUB_API_URL", raising=False)


class FakeResponse:
    """Minimal stand-in for an httpx.Response."""

    def __init__(self, data):
        self._data = data

    def raise_for_status(self):
        return None

    def json(self):
        return self._data


def make_open_pr(branch, labels=("drift",)):
    """A minimal open-PR JSON dict for the guard check."""
    return {"head": {"ref": branch}, "labels": [{"name": name} for name in labels]}


def set_github_env(monkeypatch):
    """Set GITHUB_TOKEN/GITHUB_REPO so the PR check is active."""
    monkeypatch.setenv("GITHUB_TOKEN", "test-token")
    monkeypatch.setenv("GITHUB_REPO", "owner/repo")


# --------------------------------------------------------------------------
# acquire_lock / release_lock
# --------------------------------------------------------------------------


def test_acquire_lock_creates_named_lock_file(tmp_project_root):
    assert guard.acquire_lock("birdnetpi", "detection") is True
    lock = tmp_project_root / "birdnetpi_detection.lock"
    assert lock.exists()


def test_acquire_lock_fails_when_fresh_lock_exists(tmp_project_root):
    assert guard.acquire_lock("birdnetpi", "detection") is True
    assert guard.acquire_lock("birdnetpi", "detection") is False
    assert (tmp_project_root / "birdnetpi_detection.lock").exists()


def test_acquire_lock_clears_stale_lock(tmp_project_root):
    lock = tmp_project_root / "birdnetpi_detection.lock"
    lock.write_text("")
    old = time.time() - guard.LOCK_STALE_SECONDS - 5
    os.utime(lock, (old, old))

    assert guard.acquire_lock("birdnetpi", "detection") is True
    assert lock.exists()


def test_acquire_lock_keeps_lock_just_under_stale_limit(tmp_project_root):
    lock = tmp_project_root / "birdnetpi_detection.lock"
    lock.write_text("")
    recent = time.time() - guard.LOCK_STALE_SECONDS + 5
    os.utime(lock, (recent, recent))

    assert guard.acquire_lock("birdnetpi", "detection") is False


def test_release_lock_removes_file_and_is_idempotent(tmp_project_root):
    guard.acquire_lock("birdnetpi", "detection")
    guard.release_lock("birdnetpi", "detection")
    assert not (tmp_project_root / "birdnetpi_detection.lock").exists()

    guard.release_lock("birdnetpi", "detection")  # already gone -> no error


# --------------------------------------------------------------------------
# has_open_fix_pr
# --------------------------------------------------------------------------


def test_has_open_fix_pr_false_without_github_config(monkeypatch):
    def fail_if_called(*args, **kwargs):
        raise AssertionError("HTTP must not be called without GitHub config")

    monkeypatch.setattr(guard.httpx, "get", fail_if_called)
    assert guard.has_open_fix_pr("birdnetpi", "detection") is False


def test_has_open_fix_pr_true_for_matching_pr(monkeypatch):
    set_github_env(monkeypatch)
    captured = {}

    def fake_get(url, params=None, headers=None, timeout=None):
        captured.update(url=url, params=params, headers=headers)
        return FakeResponse(
            [make_open_pr("fix-drift-birdnetpi-detection-20261227T120000Z")]
        )

    monkeypatch.setattr(guard.httpx, "get", fake_get)
    assert guard.has_open_fix_pr("birdnetpi", "detection") is True
    assert captured["url"].endswith("/repos/owner/repo/pulls")
    assert captured["params"]["state"] == "open"
    assert captured["headers"]["Authorization"] == "Bearer test-token"


def test_has_open_fix_pr_false_for_other_endpoint(monkeypatch):
    set_github_env(monkeypatch)
    monkeypatch.setattr(
        guard.httpx,
        "get",
        lambda *a, **k: FakeResponse(
            [make_open_pr("fix-drift-birdnetpi-observation-20261227T120000Z")]
        ),
    )
    assert guard.has_open_fix_pr("birdnetpi", "detection") is False


def test_has_open_fix_pr_false_without_drift_label(monkeypatch):
    set_github_env(monkeypatch)
    monkeypatch.setattr(
        guard.httpx,
        "get",
        lambda *a, **k: FakeResponse(
            [
                make_open_pr(
                    "fix-drift-birdnetpi-detection-20261227T120000Z", labels=("other",)
                )
            ]
        ),
    )
    assert guard.has_open_fix_pr("birdnetpi", "detection") is False


def test_has_open_fix_pr_false_on_http_error(monkeypatch):
    set_github_env(monkeypatch)

    def broken_get(*args, **kwargs):
        raise httpx.ConnectError("github unreachable")

    monkeypatch.setattr(guard.httpx, "get", broken_get)
    assert guard.has_open_fix_pr("birdnetpi", "detection") is False


# --------------------------------------------------------------------------
# run_guard
# --------------------------------------------------------------------------


def test_run_guard_skips_when_open_pr_exists(tmp_project_root, monkeypatch):
    monkeypatch.setattr(guard, "has_open_fix_pr", lambda provider, endpoint: True)
    agent_calls = []
    monkeypatch.setattr(
        guard, "run_drift_agent", lambda *a, **k: agent_calls.append(a) or "pr"
    )

    assert guard.run_guard("birdnetpi", "detection", {}, "err") is None
    assert agent_calls == []
    assert not (tmp_project_root / "birdnetpi_detection.lock").exists()


def test_run_guard_skips_when_lock_already_held(tmp_project_root, monkeypatch):
    monkeypatch.setattr(guard, "has_open_fix_pr", lambda provider, endpoint: False)
    agent_calls = []
    monkeypatch.setattr(
        guard, "run_drift_agent", lambda *a, **k: agent_calls.append(a) or "pr"
    )
    guard.acquire_lock("birdnetpi", "detection")  # another loop holds it

    assert guard.run_guard("birdnetpi", "detection", {}, "err") is None
    assert agent_calls == []
    assert (tmp_project_root / "birdnetpi_detection.lock").exists()


def test_run_guard_runs_agent_and_releases_lock(tmp_project_root, monkeypatch):
    monkeypatch.setattr(guard, "has_open_fix_pr", lambda provider, endpoint: False)
    seen = {}

    def fake_agent(provider, endpoint, payload, error_log):
        seen.update(
            provider=provider, endpoint=endpoint, payload=payload, error_log=error_log
        )
        assert (
            tmp_project_root / "birdnetpi_detection.lock"
        ).exists()  # lock held during run
        return "https://github.com/owner/repo/pull/1"

    monkeypatch.setattr(guard, "run_drift_agent", fake_agent)

    result = guard.run_guard("birdnetpi", "detection", {"k": 1}, "traceback text")
    assert result == "https://github.com/owner/repo/pull/1"
    assert seen == {
        "provider": "birdnetpi",
        "endpoint": "detection",
        "payload": {"k": 1},
        "error_log": "traceback text",
    }
    assert not (tmp_project_root / "birdnetpi_detection.lock").exists()


def test_run_guard_releases_lock_when_agent_raises(tmp_project_root, monkeypatch):
    monkeypatch.setattr(guard, "has_open_fix_pr", lambda provider, endpoint: False)

    def broken_agent(*args, **kwargs):
        raise RuntimeError("agent exploded")

    monkeypatch.setattr(guard, "run_drift_agent", broken_agent)

    assert guard.run_guard("birdnetpi", "detection", {}, "err") is None
    assert not (tmp_project_root / "birdnetpi_detection.lock").exists()


def test_run_guard_clears_stale_lock_and_runs_agent(tmp_project_root, monkeypatch):
    monkeypatch.setattr(guard, "has_open_fix_pr", lambda provider, endpoint: False)
    lock = tmp_project_root / "birdnetpi_detection.lock"
    lock.write_text("")
    old = time.time() - guard.LOCK_STALE_SECONDS - 5
    os.utime(lock, (old, old))

    monkeypatch.setattr(guard, "run_drift_agent", lambda *a, **k: "pr-url")

    assert guard.run_guard("birdnetpi", "detection", {}, "err") == "pr-url"
    assert not lock.exists()
