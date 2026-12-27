"""Unit tests for PR creation (item 7, github_pr.py)."""

import subprocess
from datetime import UTC

import httpx
import pytest

import github_pr

# --------------------------------------------------------------------------
# Fakes / fixtures
# --------------------------------------------------------------------------


class FakeHTTPResponse:
    """Minimal stand-in for an httpx.Response."""

    def __init__(self, data=None, error=None):
        self._data = data if data is not None else {}
        self._error = error

    def raise_for_status(self):
        if self._error:
            raise self._error

    def json(self):
        return self._data


@pytest.fixture(autouse=True)
def github_env(monkeypatch):
    """GitHub config present by default; tests that need it absent clear it."""
    monkeypatch.setenv("GITHUB_TOKEN", "test-token")
    monkeypatch.setenv("GITHUB_REPO", "owner/repo")


@pytest.fixture()
def project_root(tmp_path, monkeypatch):
    """Write transformations/docs to a temp dir instead of the real project."""
    monkeypatch.setattr(github_pr, "PROJECT_ROOT", tmp_path)
    (tmp_path / "transformations").mkdir()
    (tmp_path / "endpoint_docs").mkdir()
    return tmp_path


@pytest.fixture()
def git_calls():
    return []


def make_fake_run_git(git_calls):
    """Record git calls; rev-parse answers 'main', everything else succeeds."""

    def runner(*args):
        git_calls.append(args)
        if args[:2] == ("rev-parse", "--abbrev-ref"):
            return "main"
        return ""

    return runner


# --------------------------------------------------------------------------
# Pure helpers
# --------------------------------------------------------------------------


def test_build_branch_name_format():
    from datetime import datetime

    now = datetime(2026, 12, 27, 12, 0, 0, tzinfo=UTC)
    assert (
        github_pr.build_branch_name("birdnetpi", "detection", now=now)
        == "fix-drift-birdnetpi-detection-20261227T120000Z"
    )


def test_git_push_url_contains_token_and_repo():
    url = github_pr.git_push_url("owner/repo", "tok")
    assert url == "https://x-access-token:tok@github.com/owner/repo.git"


def test_build_pr_body_has_payload_error_and_old_code():
    body = github_pr.build_pr_body({"a": 1}, "KeyError: 'x'", "OLD CODE")
    assert "Broken payload" in body
    assert '"a": 1' in body
    assert "KeyError: 'x'" in body
    assert "OLD CODE" in body


def test_build_pr_body_without_old_code():
    body = github_pr.build_pr_body({"a": 1}, "err", None)
    assert "Old transformation" not in body


# --------------------------------------------------------------------------
# create_fix_pr
# --------------------------------------------------------------------------


def test_create_fix_pr_skips_without_github_config(
    project_root, git_calls, monkeypatch
):
    monkeypatch.delenv("GITHUB_TOKEN")
    monkeypatch.setattr(github_pr, "run_git", make_fake_run_git(git_calls))

    assert (
        github_pr.create_fix_pr("birdnetpi", "detection", "NEW", {"a": 1}, "err")
        is None
    )
    assert git_calls == []


def test_create_fix_pr_happy_path(project_root, git_calls, monkeypatch):
    monkeypatch.setattr(github_pr, "run_git", make_fake_run_git(git_calls))

    http_calls = []

    def fake_post(url, **kwargs):
        http_calls.append((url, kwargs))
        if url.endswith("/pulls"):
            return FakeHTTPResponse(
                {"number": 7, "html_url": "https://github.com/owner/repo/pull/7"}
            )
        return FakeHTTPResponse([])

    monkeypatch.setattr(github_pr.httpx, "post", fake_post)

    result = github_pr.create_fix_pr(
        "birdnetpi",
        "detection",
        "NEW CODE",
        {"a": 1},
        "KeyError: 'Scientific_Name'",
        refreshed_docs="FRESH DOCS",
        old_code="OLD CODE",
    )

    assert result == "https://github.com/owner/repo/pull/7"

    # Files written on the branch.
    transform_file = project_root / "transformations" / "birdnetpi_detection.py"
    docs_file = project_root / "endpoint_docs" / "birdnetpi_detection_doc.md"
    assert transform_file.read_text() == "NEW CODE"
    assert docs_file.read_text() == "FRESH DOCS"

    # Git sequence: fetch -> checkout branch from origin/main -> add -> commit -> push -> checkout back.
    branch = None
    for args in git_calls:
        if args[:2] == ("checkout", "-B"):
            branch = args[2]
    assert branch and branch.startswith("fix-drift-birdnetpi-detection-")
    assert ("fetch", "origin") in git_calls
    assert any(
        "commit" in args and "fix(birdnetpi): repair drifted transformation" in args
        for args in git_calls
    )
    assert any(
        args[0] == "push" and any("HEAD:refs/heads/" in a for a in args)
        for args in git_calls
    )
    assert git_calls[-1][:2] == ("checkout", "main")

    # GitHub API calls: create PR + add label.
    pulls_call = http_calls[0]
    assert pulls_call[0].endswith("/repos/owner/repo/pulls")
    assert (
        pulls_call[1]["json"]["title"]
        == "fix(birdnetpi): repair drifted transformation"
    )
    assert pulls_call[1]["json"]["head"] == branch
    assert pulls_call[1]["json"]["base"] == "main"
    assert "OLD CODE" in pulls_call[1]["json"]["body"]

    labels_call = http_calls[1]
    assert labels_call[0].endswith("/issues/7/labels")
    assert labels_call[1]["json"] == {"labels": ["drift"]}


def test_create_fix_pr_returns_none_on_pr_api_error(
    project_root, git_calls, monkeypatch
):
    monkeypatch.setattr(github_pr, "run_git", make_fake_run_git(git_calls))

    def fake_post(url, **kwargs):
        return FakeHTTPResponse(
            error=httpx.HTTPStatusError("bad", request=None, response=None)
        )

    monkeypatch.setattr(github_pr.httpx, "post", fake_post)

    assert (
        github_pr.create_fix_pr("birdnetpi", "detection", "NEW", {"a": 1}, "err")
        is None
    )
    # Repo left clean: it still tried to return to the original branch.
    assert git_calls[-1][:2] == ("checkout", "main")


def test_create_fix_pr_returns_none_on_git_failure(
    project_root, git_calls, monkeypatch
):
    def failing_runner(*args):
        git_calls.append(args)
        if args[:2] == ("rev-parse", "--abbrev-ref"):
            return "main"
        raise subprocess.CalledProcessError(1, ["git", *args])

    monkeypatch.setattr(github_pr, "run_git", failing_runner)
    monkeypatch.setattr(
        github_pr.httpx,
        "post",
        lambda url, **kw: FakeHTTPResponse({"number": 1, "html_url": "u"}),
    )

    assert (
        github_pr.create_fix_pr("birdnetpi", "detection", "NEW", {"a": 1}, "err")
        is None
    )


def test_create_fix_pr_handles_missing_drift_label(
    project_root, git_calls, monkeypatch
):
    """Adding the drift label fails (label not created) but the PR is still fine."""
    monkeypatch.setattr(github_pr, "run_git", make_fake_run_git(git_calls))

    def fake_post(url, **kwargs):
        if url.endswith("/pulls"):
            return FakeHTTPResponse(
                {"number": 7, "html_url": "https://github.com/owner/repo/pull/7"}
            )
        return FakeHTTPResponse(
            error=httpx.HTTPStatusError("422", request=None, response=None)
        )

    monkeypatch.setattr(github_pr.httpx, "post", fake_post)

    result = github_pr.create_fix_pr("birdnetpi", "detection", "NEW", {"a": 1}, "err")
    assert result == "https://github.com/owner/repo/pull/7"
