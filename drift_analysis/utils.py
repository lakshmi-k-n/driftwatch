"""Helpers for drift analysis: paths, LLM client, JSON/HTML helpers, DB lookup."""

import json
import logging
import os
import re
from html import unescape
from pathlib import Path

import httpx
from dotenv import load_dotenv

logger = logging.getLogger("drift_agent")

# Load LLM_* / GITHUB_* settings from .env when present.
load_dotenv()

# Project root (parent of this package): transformations/, endpoint_docs/.
PROJECT_ROOT = Path(__file__).resolve().parent.parent

# How many proposal attempts we allow before giving up.
MAX_ATTEMPTS = 3

# Timeouts for one LLM call and for the sandboxed verification subprocess.
LLM_TIMEOUT_SECONDS = 60
VERIFY_TIMEOUT_SECONDS = 15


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
        raise RuntimeError(
            "LLM is not configured (LLM_API_KEY / LLM_BASE_URL / LLM_MODEL)"
        )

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
                session.query(BirdData).order_by(BirdData.id.desc()).limit(limit).all()
            )
            return [
                {
                    "species": row.species,
                    "latitude": row.latitude,
                    "longitude": row.longitude,
                    "observed_at": row.observed_at.isoformat()
                    if row.observed_at
                    else None,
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
