"""Unit tests for PR creation (item 7, github_pr.py)."""
import httpx
import pytest

import github_pr

# --------------------------------------------------------------------------
# Fakes / fixtures
# --------------------------------------------------------------------------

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


@pytest.fixture(autouse=True)
def github_env(monkeypatch):
    """GitHub config present by default."""
    monkeypatch.setenv("GITHUB_TOKEN", "test-token")
    monkeypatch.setenv("GITHUB_REPO", "owner/repo")


def happy_path_responses(include_docs: bool = True):
    """Programmed responses for a full successful PR creation."""
    responses = [
        ({"object": {"sha": "main_sha"}}, None),                # GET refs/heads/main
        ({"tree": {"sha": "base_tree_sha"}}, None),             # GET commits/main_sha
        ({"sha": "blob_transform"}, None),                      # POST blobs (transform)
    ]
    if include_docs:
        responses.append(({"sha": "blob_docs"}, None))          # POST blobs (docs)
    responses += [
        ({"sha": "new_tree_sha"}, None),                        # POST trees
        ({"sha": "commit_sha"}, None),                          # POST commits
        ({}, None),                                             # POST refs (branch)
        ({"number": 7, "html_url": "https://github.com/owner/repo/pull/7"}, None),  # POST pulls
        ({}, None),                                             # POST labels
    ]
    return responses


# --------------------------------------------------------------------------
# Pure helpers
# --------------------------------------------------------------------------

def test_build_branch_name_format():
    from datetime import UTC, datetime

    now = datetime(2026, 12, 27, 12, 0, 0, tzinfo=UTC)
    assert (
        github_pr.build_branch_name("birdnetpi", "detection", now=now)
        == "fix-drift-birdnetpi-detection-20261227T120000Z"
    )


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

def test_create_fix_pr_skips_without_github_config(monkeypatch):
    monkeypatch.delenv("GITHUB_TOKEN")
    transport = FakeTransport(happy_path_responses())
    monkeypatch.setattr(github_pr.httpx, "get", transport.get)
    monkeypatch.setattr(github_pr.httpx, "post", transport.post)

    assert github_pr.create_fix_pr("birdnetpi", "detection", "NEW", {"a": 1}, "err") is None
    assert transport.calls == []


def test_create_fix_pr_happy_path(monkeypatch):
    transport = FakeTransport(happy_path_responses())
    monkeypatch.setattr(github_pr.httpx, "get", transport.get)
    monkeypatch.setattr(github_pr.httpx, "post", transport.post)

    result = github_pr.create_fix_pr(
        "birdnetpi", "detection", "NEW CODE", {"a": 1}, "KeyError: 'Scientific_Name'",
        refreshed_docs="FRESH DOCS", old_code="OLD CODE",
    )

    assert result == "https://github.com/owner/repo/pull/7"

    methods = [(m, u) for m, u, _ in transport.calls]
    assert methods[0] == ("GET", "https://api.github.com/repos/owner/repo/git/refs/heads/main")
    assert methods[1] == ("GET", "https://api.github.com/repos/owner/repo/git/commits/main_sha")
    assert methods[2] == ("POST", "https://api.github.com/repos/owner/repo/git/blobs")
    assert methods[3] == ("POST", "https://api.github.com/repos/owner/repo/git/blobs")
    assert methods[4] == ("POST", "https://api.github.com/repos/owner/repo/git/trees")
    assert methods[5] == ("POST", "https://api.github.com/repos/owner/repo/git/commits")
    assert methods[6] == ("POST", "https://api.github.com/repos/owner/repo/git/refs")
    assert methods[7] == ("POST", "https://api.github.com/repos/owner/repo/pulls")
    assert methods[8] == ("POST", "https://api.github.com/repos/owner/repo/issues/7/labels")

    blob_calls = [transport.calls[2][2], transport.calls[3][2]]
    assert blob_calls[0]["json"]["content"] == "NEW CODE"
    assert blob_calls[1]["json"]["content"] == "FRESH DOCS"
    assert all(c["json"]["encoding"] == "utf-8" for c in blob_calls)

    tree_call = transport.calls[4][2]
    assert tree_call["json"]["base_tree"] == "base_tree_sha"
    paths = {item["path"] for item in tree_call["json"]["tree"]}
    assert paths == {
        "transformations/birdnetpi_detection.py",
        "endpoint_docs/birdnetpi_detection_doc.md",
    }
    assert all(item["mode"] == "100644" and item["type"] == "blob"
               for item in tree_call["json"]["tree"])

    commit_call = transport.calls[5][2]
    assert commit_call["json"]["message"] == "fix(birdnetpi): repair drifted transformation"
    assert commit_call["json"]["tree"] == "new_tree_sha"
    assert commit_call["json"]["parents"] == ["main_sha"]

    ref_call = transport.calls[6][2]
    assert ref_call["json"]["ref"].startswith("refs/heads/fix-drift-birdnetpi-detection-")
    assert ref_call["json"]["sha"] == "commit_sha"

    pulls_call = transport.calls[7][2]
    assert pulls_call["json"]["head"].startswith("fix-drift-birdnetpi-detection-")
    assert pulls_call["json"]["base"] == "main"
    assert "OLD CODE" in pulls_call["json"]["body"]

    assert transport.calls[8][2]["json"] == {"labels": ["drift"]}


def test_create_fix_pr_returns_none_on_pr_api_error(monkeypatch):
    responses = happy_path_responses(include_docs=False)
    responses[6] = (
        None,
        httpx.HTTPStatusError("bad", request=None, response=None),   # POST pulls fails
    )
    transport = FakeTransport(responses)
    monkeypatch.setattr(github_pr.httpx, "get", transport.get)
    monkeypatch.setattr(github_pr.httpx, "post", transport.post)

    assert github_pr.create_fix_pr("birdnetpi", "detection", "NEW", {"a": 1}, "err") is None


def test_create_fix_pr_tolerates_missing_drift_label(monkeypatch):
    responses = happy_path_responses(include_docs=False)
    responses[7] = (
        None,
        httpx.HTTPStatusError("422", request=None, response=None),   # label fails
    )
    transport = FakeTransport(responses)
    monkeypatch.setattr(github_pr.httpx, "get", transport.get)
    monkeypatch.setattr(github_pr.httpx, "post", transport.post)

    result = github_pr.create_fix_pr("birdnetpi", "detection", "NEW", {"a": 1}, "err")
    assert result == "https://github.com/owner/repo/pull/7"


@pytest.mark.parametrize("fail_index", [0, 1, 2, 3, 4, 5, 6])
def test_create_fix_pr_returns_none_on_mid_chain_api_error(monkeypatch, fail_index):
    """A failure at any commit-building step (ref/commit/blob/tree/commit/ref)
    must return None instead of raising."""
    responses = happy_path_responses()
    responses[fail_index] = (
        None,
        httpx.HTTPStatusError(
            f"step {fail_index} failed", request=None, response=None
        ),
    )
    transport = FakeTransport(responses)
    monkeypatch.setattr(github_pr.httpx, "get", transport.get)
    monkeypatch.setattr(github_pr.httpx, "post", transport.post)

    assert (
        github_pr.create_fix_pr("birdnetpi", "detection", "NEW", {"a": 1}, "err")
        is None
    )


def test_create_fix_pr_returns_none_on_branch_ref_conflict(monkeypatch):
    """If the branch ref already exists (422 conflict), return None."""
    responses = happy_path_responses()
    responses[6] = (
        None,
        httpx.HTTPStatusError("Reference already exists", request=None, response=None),
    )
    transport = FakeTransport(responses)
    monkeypatch.setattr(github_pr.httpx, "get", transport.get)
    monkeypatch.setattr(github_pr.httpx, "post", transport.post)

    assert (
        github_pr.create_fix_pr("birdnetpi", "detection", "NEW", {"a": 1}, "err")
        is None
    )
