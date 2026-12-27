"""Drift agent — AI proposal loop for a broken transformation (item 6).

Called by the lock/PR guard with a failed payload and its error log. Steps:

1. Classify: can a transformation change plausibly fix this? If not
   (suspicious / vendor-side issue) -> log and stop.
2. Propose: ask the LLM for a new transformation file (grounded on the broken
   payload, the current transform, the cached docs and recent accepted rows).
3. Verify in isolation: run the proposed transform in a separate Python
   process on the broken payload and validate its output with TargetRecord.
4. On failure: fetch live docs once (from the links in the docs file) and retry
   with the traceback, bounded by MAX_ATTEMPTS.
5. On success: hand the verified code to ``create_fix_pr`` (item 7) and return
   the PR URL (or None).
"""
import json
import logging
import os
import re
import subprocess
import sys
import tempfile
from html import unescape
from pathlib import Path

import httpx
from dotenv import load_dotenv

logger = logging.getLogger("drift_agent")

# Load LLM_* / GITHUB_* settings from .env when present.
load_dotenv()

# Project root: transformations/, endpoint_docs/ and target_record live here.
PROJECT_ROOT = Path(__file__).resolve().parent

# How many proposal attempts we allow before giving up.
MAX_ATTEMPTS = 3

# Timeout for one LLM call and for the sandboxed verification subprocess.
LLM_TIMEOUT_SECONDS = 60
VERIFY_TIMEOUT_SECONDS = 15


# --------------------------------------------------------------------------
# Paths and config
# --------------------------------------------------------------------------

def transformation_path(provider: str, endpoint: str) -> Path:
    """Path of the transformation file for an endpoint."""
    return PROJECT_ROOT / "transformations" / f"{provider}_{endpoint}.py"


def docs_path(provider: str, endpoint: str) -> Path:
    """Path of the cached vendor docs file for an endpoint."""
    return PROJECT_ROOT / "endpoint_docs" / f"{provider}_{endpoint}_doc.md"


def llm_configured() -> bool:
    """Whether the LLM environment variables are set."""
    return bool(
        os.getenv("LLM_API_KEY")
        and os.getenv("LLM_BASE_URL")
        and os.getenv("LLM_MODEL")
    )


def call_llm(messages: list[dict]) -> str:
    """Send chat messages to the OpenAI-compatible LLM and return the text reply."""
    if not llm_configured():
        raise RuntimeError("LLM is not configured (LLM_API_KEY / LLM_BASE_URL / LLM_MODEL)")

    response = httpx.post(
        f"{os.environ['LLM_BASE_URL'].rstrip('/')}/chat/completions",
        headers={"Authorization": f"Bearer {os.environ['LLM_API_KEY']}"},
        json={
            "model": os.environ["LLM_MODEL"],
            "temperature": 0,
            "messages": messages,
        },
        timeout=LLM_TIMEOUT_SECONDS,
    )
    response.raise_for_status()
    return response.json()["choices"][0]["message"]["content"]


# --------------------------------------------------------------------------
# Small helpers: parse replies, strip HTML, read links
# --------------------------------------------------------------------------

def parse_json_reply(text: str) -> dict:
    """Extract the JSON object from an LLM reply (fences tolerated)."""
    match = re.search(r"\{.*\}", text, re.DOTALL)
    if not match:
        raise ValueError("no JSON object in LLM reply")
    return json.loads(match.group(0))


def extract_python_code(text: str) -> str:
    """Strip markdown code fences from the LLM reply, if any."""
    match = re.search(r"```(?:python)?\s*(.*?)```", text, re.DOTALL)
    if match:
        return match.group(1).strip()
    return text.strip()


def strip_html(html: str) -> str:
    """Turn HTML into rough plain text (drop scripts, styles, tags)."""
    text = re.sub(r"(?is)<(script|style).*?>.*?</\1>", " ", html)
    text = re.sub(r"(?s)<[^>]+>", " ", text)
    text = unescape(text)
    return re.sub(r"\s+", " ", text).strip()


def extract_doc_links(doc_text: str) -> list[str]:
    """Return the source URLs listed in a docs file (the 'Sources' block)."""
    links: list[str] = []
    in_sources = False
    for line in doc_text.splitlines():
        stripped = line.strip()
        if stripped.lower().startswith("sources"):
            in_sources = True
            continue
        if not in_sources:
            continue
        if stripped.startswith("- "):
            links.append(stripped[2:].strip())
        elif stripped == "":
            continue
        else:
            break
    return links


def fetch_live_docs(provider: str, endpoint: str) -> str | None:
    """Fetch the provider docs from the links in the cached docs file.

    Returns combined plain-text content, or None when no link could be fetched.
    """
    path = docs_path(provider, endpoint)
    if not path.exists():
        return None

    chunks: list[str] = []
    for url in extract_doc_links(path.read_text(encoding="utf-8")):
        try:
            response = httpx.get(url, timeout=10, follow_redirects=True)
            response.raise_for_status()
            chunks.append(strip_html(response.text))
        except httpx.HTTPError as exc:
            logger.warning("Docs fetch failed for %s: %s", url, exc)

    if not chunks:
        return None
    return "\n\n".join(chunks)


def recent_accepted_records(limit: int = 3) -> list[dict]:
    """A few recently accepted BirdData rows, as dicts (empty if unavailable)."""
    try:
        from models import BirdData, SessionLocal

        with SessionLocal() as session:
            rows = (
                session.query(BirdData)
                .order_by(BirdData.id.desc())
                .limit(limit)
                .all()
            )
            return [
                {
                    "species": row.species,
                    "latitude": row.latitude,
                    "longitude": row.longitude,
                    "observed_at": row.observed_at.isoformat() if row.observed_at else None,
                    "source": row.source,
                    "common_name": row.common_name,
                    "confidence": row.confidence,
                    "source_url": row.source_url,
                }
                for row in rows
            ]
    except Exception:
        logger.debug("Could not load recent accepted records", exc_info=True)
        return []


# --------------------------------------------------------------------------
# Step 1: classification
# --------------------------------------------------------------------------

CLASSIFY_SYSTEM_PROMPT = """You are a data-pipeline engineer.
A webhook payload failed while being transformed.

Decide whether a change to the transformation code can plausibly fix the failure
(payload schema drift), or whether the payload looks broken / unrelated (vendor
config error, an error response instead of data, empty payload, garbage, wrong
event/provider) where changing code will not help.

Answer with ONLY a JSON object:
{"transform_fixable": true or false, "reason": "one short sentence"}
"""


def is_transform_fixable(payload: dict, error_log: str, current_code: str) -> tuple[bool, str]:
    """Ask the LLM whether a transformation change can plausibly fix this failure."""
    user = (
        "PAYLOAD:\n" + json.dumps(payload, indent=2, default=str)
        + "\n\nERROR LOG:\n" + error_log
        + "\n\nCURRENT TRANSFORMATION:\n" + current_code
    )
    reply = call_llm([
        {"role": "system", "content": CLASSIFY_SYSTEM_PROMPT},
        {"role": "user", "content": user},
    ])
    data = parse_json_reply(reply)
    return bool(data.get("transform_fixable")), str(data.get("reason", ""))


# --------------------------------------------------------------------------
# Step 2: proposal
# --------------------------------------------------------------------------

PROPOSE_SYSTEM_PROMPT = """You fix a webhook transformation that broke because the
provider's payload shape changed.

Return ONLY the full Python content of the new transformation file. It must define:

    def transform(payload: dict) -> dict

The returned dict must match the target model fields:
- species (str) - scientific name
- latitude (float, -90..90)
- longitude (float, -180..180)
- observed_at (datetime or ISO string, UTC)
- source (str) - the provider name
- common_name (str or None)
- confidence (float 0..1 or None)
- source_url (str or None)

No markdown fences, no explanations.
"""


def propose_transformation(
    payload: dict,
    error_log: str,
    current_code: str,
    docs_text: str,
    prior_failures: list[str],
) -> str:
    """Ask the LLM for a new transformation file; return the python code."""
    parts = [
        "BROKEN PAYLOAD:\n" + json.dumps(payload, indent=2, default=str),
        "ERROR LOG:\n" + error_log,
        "CURRENT TRANSFORMATION:\n" + current_code,
        "VENDOR DOCS:\n" + (docs_text or "(none)"),
    ]
    if prior_failures:
        parts.append(
            "PREVIOUS ATTEMPTS FAILED WITH:\n" + "\n---\n".join(prior_failures)
        )
    parts.append("Return the full new transformation file.")
    reply = call_llm([
        {"role": "system", "content": PROPOSE_SYSTEM_PROMPT},
        {"role": "user", "content": "\n\n".join(parts)},
    ])
    return extract_python_code(reply)


# --------------------------------------------------------------------------
# Step 3: verification in an isolated subprocess
# --------------------------------------------------------------------------

VERIFY_SCRIPT = """
import importlib.util
import json
import sys

code_path, payload_path = sys.argv[1], sys.argv[2]

spec = importlib.util.spec_from_file_location("proposed_transform", code_path)
module = importlib.util.module_from_spec(spec)
spec.loader.exec_module(module)

with open(payload_path, encoding="utf-8") as f:
    payload = json.load(f)

result = module.transform(payload)

from target_record import TargetRecord

record = TargetRecord.model_validate(result)
print(record.model_dump_json())
"""


def verify_proposal(code: str, payload: dict) -> tuple[bool, str]:
    """Run the proposed transform on the payload in an isolated subprocess.

    The subprocess runs in a temp folder with a minimal environment (no app
    env vars / DB access). Returns (passed, error_traceback_or_record_json).
    """
    with tempfile.TemporaryDirectory() as tmp:
        tmp_path = Path(tmp)
        code_file = tmp_path / "proposed_transform.py"
        payload_file = tmp_path / "payload.json"
        verifier_file = tmp_path / "verify.py"
        code_file.write_text(code, encoding="utf-8")
        payload_file.write_text(json.dumps(payload, default=str), encoding="utf-8")
        verifier_file.write_text(VERIFY_SCRIPT, encoding="utf-8")

        env = {
            "PATH": os.environ.get("PATH", ""),
            "PYTHONPATH": str(PROJECT_ROOT),
        }
        try:
            proc = subprocess.run(
                [sys.executable, str(verifier_file), str(code_file), str(payload_file)],
                capture_output=True,
                text=True,
                timeout=VERIFY_TIMEOUT_SECONDS,
                cwd=tmp,
                env=env,
            )
        except subprocess.TimeoutExpired:
            return False, "verification timed out"

    if proc.returncode != 0:
        return False, (proc.stderr or proc.stdout or "verification failed").strip()
    return True, proc.stdout.strip()


# --------------------------------------------------------------------------
# Main loop
# --------------------------------------------------------------------------

def run_drift_agent(provider: str, endpoint: str, payload: dict, error_log: str) -> str | None:
    """Analyse a drift and try to produce a verified fix PR.

    Returns the PR URL if one was opened, else None.
    """
    if not llm_configured():
        logger.warning("LLM not configured — skipping drift agent for %s/%s", provider, endpoint)
        return None

    try:
        current_code = transformation_path(provider, endpoint).read_text(encoding="utf-8")
    except OSError:
        logger.warning("No transformation file for %s/%s", provider, endpoint)
        return None

    docs_file = docs_path(provider, endpoint)
    docs_text = docs_file.read_text(encoding="utf-8") if docs_file.exists() else ""

    # 1) Classification: can a transform change plausibly fix this?
    try:
        fixable, reason = is_transform_fixable(payload, error_log, current_code)
    except Exception:
        logger.exception("Drift classification failed for %s/%s", provider, endpoint)
        return None

    if not fixable:
        logger.warning(
            "Not transform-fixable (suspicious/vendor-side) for %s/%s: %s",
            provider, endpoint, reason,
        )
        return None

    # 2) Proposal + verification loop.
    from github_pr import create_fix_pr

    prior_failures: list[str] = []
    live_docs_fetched = False

    for attempt in range(1, MAX_ATTEMPTS + 1):
        try:
            proposed_code = propose_transformation(
                payload, error_log, current_code, docs_text, prior_failures
            )
        except Exception:
            logger.exception("LLM proposal failed for %s/%s (attempt %d)",
                             provider, endpoint, attempt)
            return None

        passed, detail = verify_proposal(proposed_code, payload)
        if passed:
            logger.info("Proposal for %s/%s verified (attempt %d)", provider, endpoint, attempt)
            refreshed_docs = docs_text if live_docs_fetched else None
            return create_fix_pr(
                provider, endpoint, proposed_code, payload, error_log,
                refreshed_docs=refreshed_docs,
            )

        prior_failures.append(detail)

        # After the first failure, fetch the live docs once for the next try.
        if not live_docs_fetched:
            live_docs_fetched = True
            live_docs = fetch_live_docs(provider, endpoint)
            if live_docs:
                docs_text = live_docs
                logger.info("Fetched live docs for %s/%s", provider, endpoint)
            else:
                logger.warning("Live docs fetch failed for %s/%s — using cached docs",
                               provider, endpoint)

    logger.warning("Drift agent gave up for %s/%s after %d attempts",
                   provider, endpoint, MAX_ATTEMPTS)
    return None
