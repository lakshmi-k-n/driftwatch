"""GitHub PR creation — branch, commit, push, open PR (item 7).

The drift agent calls ``create_fix_pr`` after a proposal verifies in the
sandbox. Steps: fetch, create branch ``fix-drift-<provider>-<endpoint>-<ts>``
from origin/main, write the new transformation (and refreshed docs if any),
commit as a bot, push with the token, open the PR via the GitHub API and add
the ``drift`` label. The app never writes to the default branch.
"""

import json
import logging
import os
import subprocess
from datetime import UTC, datetime
from pathlib import Path

import httpx
from dotenv import load_dotenv

logger = logging.getLogger("github_pr")

# Load GITHUB_* settings from .env when present.
load_dotenv()

# Project root: transformations/ and endpoint_docs/ live here.
PROJECT_ROOT = Path(__file__).resolve().parent

PR_LABEL = "drift"
BRANCH_PREFIX = "fix-drift"
API_URL = "https://api.github.com"


def build_branch_name(provider: str, endpoint: str, now: datetime | None = None) -> str:
    """Branch name for a fix: ``fix-drift-<provider>-<endpoint>-<timestamp>``."""
    timestamp = (now or datetime.now(UTC)).strftime("%Y%m%dT%H%M%SZ")
    return f"{BRANCH_PREFIX}-{provider}-{endpoint}-{timestamp}"


def git_push_url(repo: str, token: str) -> str:
    """HTTPS URL that pushes using the token."""
    return f"https://x-access-token:{token}@github.com/{repo}.git"


def run_git(*args: str) -> str:
    """Run a git command; returns stdout. Raises CalledProcessError on failure."""
    proc = subprocess.run(["git", *args], check=True, capture_output=True, text=True)
    return proc.stdout.strip()


def open_fix_pull_request(
    repo: str, token: str, title: str, head: str, body: str
) -> dict:
    """Create the PR via the GitHub API; returns the PR JSON."""
    response = httpx.post(
        f"{API_URL}/repos/{repo}/pulls",
        headers={
            "Authorization": f"Bearer {token}",
            "Accept": "application/vnd.github+json",
        },
        json={"title": title, "head": head, "base": "main", "body": body},
        timeout=30,
    )
    response.raise_for_status()
    return response.json()


def add_drift_label(repo: str, token: str, pr_number: int) -> None:
    """Add the ``drift`` label to a PR; non-fatal if the label doesn't exist."""
    try:
        response = httpx.post(
            f"{API_URL}/repos/{repo}/issues/{pr_number}/labels",
            headers={
                "Authorization": f"Bearer {token}",
                "Accept": "application/vnd.github+json",
            },
            json={"labels": [PR_LABEL]},
            timeout=15,
        )
        response.raise_for_status()
    except httpx.HTTPError as exc:
        logger.warning(
            "Could not add '%s' label to PR %s: %s", PR_LABEL, pr_number, exc
        )


def build_pr_body(payload: dict, error_log: str, old_code: str | None) -> str:
    """PR body: summary + broken payload + error + old transformation."""
    parts = [
        "## Summary",
        "AI-generated fix for a drifted transformation.",
        "",
        "## Broken payload",
        "```json",
        json.dumps(payload, indent=2, default=str),
        "```",
        "",
        "## Error",
        "```",
        error_log,
        "```",
    ]
    if old_code is not None:
        parts += ["", "## Old transformation (replaced)", "```python", old_code, "```"]
    return "\n".join(parts)


def create_fix_pr(
    provider: str,
    endpoint: str,
    new_code: str,
    payload: dict,
    error_log: str,
    refreshed_docs: str | None = None,
    old_code: str | None = None,
) -> str | None:
    """Open a fix PR with the new transformation (and refreshed docs, if any).

    Returns the PR URL if one was opened, else None.
    """
    token = os.getenv("GITHUB_TOKEN")
    repo = os.getenv("GITHUB_REPO")
    if not token or not repo:
        logger.warning(
            "GitHub not configured (GITHUB_TOKEN / GITHUB_REPO) — skipping PR"
        )
        return None

    branch = build_branch_name(provider, endpoint)
    transform_file = PROJECT_ROOT / "transformations" / f"{provider}_{endpoint}.py"
    docs_file = PROJECT_ROOT / "endpoint_docs" / f"{provider}_{endpoint}_doc.md"
    body = build_pr_body(payload, error_log, old_code)

    original_branch: str | None = None
    try:
        original_branch = run_git("rev-parse", "--abbrev-ref", "HEAD")
        run_git("fetch", "origin")
        run_git("checkout", "-B", branch, "origin/main")

        # Write the fix on the branch only — nothing takes effect until merge.
        transform_file.write_text(new_code, encoding="utf-8")
        if refreshed_docs is not None:
            docs_file.write_text(refreshed_docs, encoding="utf-8")

        run_git("add", transform_file.relative_to(PROJECT_ROOT).as_posix())
        if refreshed_docs is not None:
            run_git("add", docs_file.relative_to(PROJECT_ROOT).as_posix())
        run_git(
            "-c",
            "user.name=github-actions[bot]",
            "-c",
            "user.email=github-actions[bot]@users.noreply.github.com",
            "commit",
            "-m",
            f"fix({provider}): repair drifted transformation",
        )
        run_git("push", git_push_url(repo, token), f"HEAD:refs/heads/{branch}")

        pr = open_fix_pull_request(
            repo,
            token,
            title=f"fix({provider}): repair drifted transformation",
            head=branch,
            body=body,
        )
        add_drift_label(repo, token, pr.get("number"))
        return pr.get("html_url")
    except Exception:
        logger.exception("PR creation failed for %s/%s", provider, endpoint)
        return None
    finally:
        # Always return to the original branch so the repo is left clean.
        if original_branch:
            try:
                run_git("checkout", original_branch)
            except Exception:
                logger.exception("Could not return to branch %s", original_branch)
