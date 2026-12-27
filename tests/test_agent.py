"""Unit tests for the drift agent (item 6, drift_agent.py)."""
import json
from datetime import datetime, timezone

import httpx
import pytest

import drift_agent
import github_pr

BIRDNET_PAYLOAD = {
    "Scientific_Name": "Turdus merula",
    "Latitude": "43.62",
    "Longitude": "5.28",
    "Date": "2026-05-01",
    "Time": "08:30:00",
    "Confidence_Score": "0.8",
}

GOOD_CODE = """def transform(payload: dict) -> dict:
    return {
        "species": payload["Scientific_Name"],
        "latitude": float(payload["Latitude"]),
        "longitude": float(payload["Longitude"]),
        "observed_at": f"{payload['Date']}T{payload['Time']}Z",
        "source": "birdnetpi",
        "confidence": float(payload["Confidence_Score"]),
    }
"""

BAD_CODE_KEYERROR = """def transform(payload: dict) -> dict:
    return {"species": payload["Nope"]}
"""

BAD_CODE_VALIDATION = """def transform(payload: dict) -> dict:
    return {"species": "x", "latitude": 999, "longitude": 0,
            "observed_at": "2026-05-01", "source": "s"}
"""

BAD_CODE_SYNTAX = """def transform(payload: dict) -> dict
    return {}
"""


# --------------------------------------------------------------------------
# Helpers
# --------------------------------------------------------------------------

class FakeResponse:
    """Minimal stand-in for an httpx.Response."""

    def __init__(self, text="", status_code=200):
        self.text = text
        self.status_code = status_code

    def raise_for_status(self):
        if self.status_code >= 400:
            raise httpx.HTTPStatusError("bad status", request=None, response=None)


def test_parse_json_reply_plain_and_fenced():
    assert drift_agent.parse_json_reply('{"transform_fixable": true}') == {"transform_fixable": True}
    fenced = '```json\n{"transform_fixable": false, "reason": "empty"}\n```'
    assert drift_agent.parse_json_reply(fenced)["transform_fixable"] is False


def test_parse_json_reply_without_json_raises():
    with pytest.raises(ValueError):
        drift_agent.parse_json_reply("no json here")


def test_extract_python_code_strips_fences():
    assert drift_agent.extract_python_code("```python\ndef transform(p): ...\n```") == "def transform(p): ..."
    assert drift_agent.extract_python_code("def transform(p): ...") == "def transform(p): ..."


def test_strip_html_removes_tags_scripts_and_unescapes():
    html = "<html><style>x{}</style><script>alert(1)</script><body><h1>Docs &amp; schema</h1></body></html>"
    text = drift_agent.strip_html(html)
    assert "Docs & schema" in text
    assert "alert" not in text
    assert "<" not in text


def test_extract_doc_links_reads_sources_block():
    doc = (
        "# Docs\n\nSources (fetch live versions on drift):\n"
        "- https://api.example.org/docs\n"
        "- https://example.org/reference\n\n"
        "## Example payload\n"
        "{\"uri\": \"https://should-not-be-a-source.example\"}\n"
    )
    assert drift_agent.extract_doc_links(doc) == [
        "https://api.example.org/docs",
        "https://example.org/reference",
    ]


def test_fetch_live_docs_returns_text_from_links(tmp_path, monkeypatch):
    doc_file = tmp_path / "birdnetpi_detection_doc.md"
    doc_file.write_text("Sources:\n- https://docs.example.org/one\n")
    monkeypatch.setattr(drift_agent, "docs_path", lambda p, e: doc_file)
    monkeypatch.setattr(
        drift_agent.httpx, "get",
        lambda url, **kw: FakeResponse("<html><body><p>Fresh docs</p></body></html>"),
    )
    assert drift_agent.fetch_live_docs("birdnetpi", "detection") == "Fresh docs"


def test_fetch_live_docs_returns_none_on_http_error(tmp_path, monkeypatch):
    doc_file = tmp_path / "birdnetpi_detection_doc.md"
    doc_file.write_text("Sources:\n- https://docs.example.org/one\n")
    monkeypatch.setattr(drift_agent, "docs_path", lambda p, e: doc_file)

    def broken_get(url, **kw):
        raise httpx.ConnectError("down")

    monkeypatch.setattr(drift_agent.httpx, "get", broken_get)
    assert drift_agent.fetch_live_docs("birdnetpi", "detection") is None


def test_fetch_live_docs_missing_docs_file_returns_none(tmp_path, monkeypatch):
    monkeypatch.setattr(drift_agent, "docs_path", lambda p, e: tmp_path / "missing.md")
    assert drift_agent.fetch_live_docs("x", "y") is None


# --------------------------------------------------------------------------
# verify_proposal
# --------------------------------------------------------------------------

def test_verify_proposal_passes_for_valid_code():
    passed, detail = drift_agent.verify_proposal(GOOD_CODE, BIRDNET_PAYLOAD)
    assert passed is True
    record = json.loads(detail)
    assert record["species"] == "Turdus merula"
    assert record["observed_at"].startswith("2026-05-01T08:30:00")


@pytest.mark.parametrize("code,expected_text", [
    (BAD_CODE_KEYERROR, "KeyError"),
    (BAD_CODE_VALIDATION, "ValidationError"),
    (BAD_CODE_SYNTAX, "SyntaxError"),
])
def test_verify_proposal_fails_and_returns_error(code, expected_text):
    passed, detail = drift_agent.verify_proposal(code, BIRDNET_PAYLOAD)
    assert passed is False
    assert expected_text in detail


# --------------------------------------------------------------------------
# is_transform_fixable
# --------------------------------------------------------------------------

def test_is_transform_fixable_true(monkeypatch):
    monkeypatch.setattr(drift_agent, "call_llm",
                        lambda messages: '{"transform_fixable": true, "reason": "field renamed"}')
    fixable, reason = drift_agent.is_transform_fixable({}, "KeyError", "code")
    assert fixable is True
    assert reason == "field renamed"


def test_is_transform_fixable_false(monkeypatch):
    monkeypatch.setattr(drift_agent, "call_llm",
                        lambda messages: '{"transform_fixable": false, "reason": "empty payload"}')
    fixable, reason = drift_agent.is_transform_fixable({}, "KeyError", "code")
    assert fixable is False
    assert "empty" in reason


# --------------------------------------------------------------------------
# run_drift_agent
# --------------------------------------------------------------------------

@pytest.fixture()
def agent_files(tmp_path, monkeypatch):
    """Point the agent's transformation/docs files at temp files."""
    transform_file = tmp_path / "birdnetpi_detection.py"
    transform_file.write_text("# old transform code\n")
    docs_file = tmp_path / "birdnetpi_detection_doc.md"
    docs_file.write_text("Sources:\n- https://docs.example.org\nCACHED DOCS\n")

    monkeypatch.setattr(drift_agent, "transformation_path", lambda p, e: transform_file)
    monkeypatch.setattr(drift_agent, "docs_path", lambda p, e: docs_file)
    monkeypatch.setenv("LLM_API_KEY", "k")
    monkeypatch.setenv("LLM_BASE_URL", "https://llm.example.org/v1")
    monkeypatch.setenv("LLM_MODEL", "test-model")
    return transform_file, docs_file


def test_run_drift_agent_skips_when_llm_not_configured(monkeypatch):
    for var in ("LLM_API_KEY", "LLM_BASE_URL", "LLM_MODEL"):
        monkeypatch.delenv(var, raising=False)
    assert drift_agent.run_drift_agent("birdnetpi", "detection", {}, "err") is None


def test_run_drift_agent_returns_none_without_transform_file(tmp_path, monkeypatch, agent_files):
    monkeypatch.setattr(drift_agent, "transformation_path", lambda p, e: tmp_path / "missing.py")
    assert drift_agent.run_drift_agent("birdnetpi", "detection", {}, "err") is None


def test_run_drift_agent_stops_when_not_transform_fixable(agent_files, monkeypatch):
    calls = []

    def fake_llm(messages):
        calls.append(messages)
        return '{"transform_fixable": false, "reason": "vendor config error"}'

    monkeypatch.setattr(drift_agent, "call_llm", fake_llm)
    monkeypatch.setattr(drift_agent, "propose_transformation",
                        lambda *a, **k: (_ for _ in ()).throw(AssertionError("should not propose")))

    assert drift_agent.run_drift_agent("birdnetpi", "detection", BIRDNET_PAYLOAD, "err") is None
    assert len(calls) == 1


def test_run_drift_agent_success_first_attempt(agent_files, monkeypatch):
    def fake_llm(messages):
        system = messages[0]["content"]
        if "data-pipeline engineer" in system:
            return '{"transform_fixable": true, "reason": "field renamed"}'
        return GOOD_CODE

    monkeypatch.setattr(drift_agent, "call_llm", fake_llm)
    fetch_calls = []
    monkeypatch.setattr(drift_agent, "fetch_live_docs",
                        lambda p, e: fetch_calls.append((p, e)) or "LIVE DOCS")

    pr_calls = []

    def fake_create_fix_pr(provider, endpoint, new_code, payload, error_log, refreshed_docs=None):
        pr_calls.append(dict(provider=provider, endpoint=endpoint, new_code=new_code,
                             payload=payload, error_log=error_log, refreshed_docs=refreshed_docs))
        return "https://github.com/owner/repo/pull/7"

    monkeypatch.setattr(github_pr, "create_fix_pr", fake_create_fix_pr)

    result = drift_agent.run_drift_agent("birdnetpi", "detection", BIRDNET_PAYLOAD, "KeyError")
    assert result == "https://github.com/owner/repo/pull/7"
    assert len(pr_calls) == 1
    assert pr_calls[0]["provider"] == "birdnetpi"
    assert pr_calls[0]["endpoint"] == "detection"
    assert pr_calls[0]["new_code"] == GOOD_CODE.strip()
    assert pr_calls[0]["refreshed_docs"] is None      # no fetch was needed
    assert fetch_calls == []


def test_run_drift_agent_fetches_live_docs_after_failed_attempt(agent_files, monkeypatch):
    proposals = []

    def fake_llm(messages):
        system = messages[0]["content"]
        if "data-pipeline engineer" in system:
            return '{"transform_fixable": true, "reason": "field renamed"}'
        proposals.append(messages[1]["content"])
        # first proposal broken, second proposal good
        return BAD_CODE_KEYERROR if len(proposals) == 1 else GOOD_CODE

    monkeypatch.setattr(drift_agent, "call_llm", fake_llm)
    monkeypatch.setattr(drift_agent, "fetch_live_docs", lambda p, e: "LIVE DOCS TEXT")

    pr_calls = []
    monkeypatch.setattr(github_pr, "create_fix_pr", lambda *a, **k: pr_calls.append(k) or "pr-url")

    result = drift_agent.run_drift_agent("birdnetpi", "detection", BIRDNET_PAYLOAD, "KeyError")
    assert result == "pr-url"
    assert len(proposals) == 2
    assert "LIVE DOCS TEXT" in proposals[1]
    assert "KeyError" in proposals[1]                  # traceback fed back
    assert pr_calls[0]["refreshed_docs"] == "LIVE DOCS TEXT"


def test_run_drift_agent_gives_up_after_max_attempts(agent_files, monkeypatch):
    def fake_llm(messages):
        system = messages[0]["content"]
        if "data-pipeline engineer" in system:
            return '{"transform_fixable": true, "reason": "drift"}'
        return BAD_CODE_KEYERROR

    monkeypatch.setattr(drift_agent, "call_llm", fake_llm)
    fetch_calls = []
    monkeypatch.setattr(drift_agent, "fetch_live_docs",
                        lambda p, e: fetch_calls.append(1) or None)
    monkeypatch.setattr(github_pr, "create_fix_pr",
                        lambda *a, **k: (_ for _ in ()).throw(AssertionError("no PR")))

    assert drift_agent.run_drift_agent("birdnetpi", "detection", BIRDNET_PAYLOAD, "err") is None
    assert len(fetch_calls) == 1                       # live docs fetched only once


def test_run_drift_agent_falls_back_to_cached_docs_when_fetch_fails(agent_files, monkeypatch):
    proposals = []

    def fake_llm(messages):
        system = messages[0]["content"]
        if "data-pipeline engineer" in system:
            return '{"transform_fixable": true, "reason": "drift"}'
        proposals.append(messages[1]["content"])
        return BAD_CODE_KEYERROR if len(proposals) == 1 else GOOD_CODE

    monkeypatch.setattr(drift_agent, "call_llm", fake_llm)
    monkeypatch.setattr(drift_agent, "fetch_live_docs", lambda p, e: None)
    monkeypatch.setattr(github_pr, "create_fix_pr", lambda *a, **k: "pr-url")

    assert drift_agent.run_drift_agent("birdnetpi", "detection", BIRDNET_PAYLOAD, "err") == "pr-url"
    assert "CACHED DOCS" in proposals[1]
    assert len(proposals) == 2


def test_recent_accepted_records_returns_latest_rows(monkeypatch):
    from sqlalchemy import create_engine
    from sqlalchemy.orm import sessionmaker
    from sqlalchemy.pool import StaticPool

    import models

    engine = create_engine(
        "sqlite://", connect_args={"check_same_thread": False}, poolclass=StaticPool
    )
    models.Base.metadata.create_all(engine)
    factory = sessionmaker(bind=engine, expire_on_commit=False)
    with factory() as session:
        event = models.IngestedEvent(provider="gbif", endpoint_url="/webhook/gbif/occurrence", fields={})
        event.bird_data = [
            models.BirdData(
                species=species,
                latitude=1.0,
                longitude=2.0,
                observed_at=datetime(2026, 5, 1, 8, 30, tzinfo=timezone.utc),
                source="gbif",
            )
            for species in ("Turdus merula", "Corvus corone", "Passer domesticus")
        ]
        session.add(event)
        session.commit()

    monkeypatch.setattr(models, "SessionLocal", factory)

    rows = drift_agent.recent_accepted_records(limit=2)
    assert len(rows) == 2
    assert rows[0]["species"] == "Passer domesticus"        # newest first
    assert rows[0]["observed_at"].startswith("2026-05-01T08:30:00")
    assert rows[0]["source"] == "gbif"


def test_recent_accepted_records_returns_empty_on_db_error(monkeypatch):
    import models

    def broken_session():
        raise RuntimeError("db unavailable")

    monkeypatch.setattr(models, "SessionLocal", broken_session)
    assert drift_agent.recent_accepted_records() == []


def test_run_drift_agent_stops_on_malformed_classification_reply(agent_files, monkeypatch):
    monkeypatch.setattr(drift_agent, "call_llm", lambda messages: "not json at all")
    propose_calls = []
    monkeypatch.setattr(drift_agent, "propose_transformation",
                        lambda *a, **k: propose_calls.append(1) or GOOD_CODE)

    assert drift_agent.run_drift_agent("birdnetpi", "detection", BIRDNET_PAYLOAD, "err") is None
    assert propose_calls == []
