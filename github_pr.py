"""GitHub PR creation via the Git Data API (item 7).

No git binary and no working tree are used: the fix commit is built entirely
with the token through the GitHub API (blob -> tree -> commit -> branch ref),
then the PR is opened and labelled.
"""
import json
import logging
import os
from datetime import UTC, datetime

import httpx
from dotenv import load_dotenv

logger = logging.getLogger("github_pr")

# Load GITHUB_* settings from .env when present.
load_dotenv()

PR_LABEL = "drift"
API_URL = "https://api.github.com"
BOT_NAME = "github-actions[bot]"
BOT_EMAIL = "github-actions[bot]@users.noreply.github.com"


def build_branch_name(provider: str, endpoint: str, now: datetime | None = None) -> str:
    """Branch name for a fix: ``fix-drift-<provider>-<endpoint>-<timestamp>``."""
    timestamp = (now or datetime.now(UTC)).strftime("%Y%m%dT%H%M%SZ")
    return f"fix-drift-{provider}-{endpoint}-{timestamp}"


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


def create_commit_via_api(
    repo: str, token: str, branch: str, files: dict[str, str], message: str
) -> None:
    """Build a commit with the given files on a new branch, via the API only.

    Sequence: main ref -> its tree -> blob per file -> new tree -> commit ->
    branch ref pointing at the commit.
    """
    headers = {
        "Authorization": f"Bearer {token}",
        "Accept": "application/vnd.github+json",
    }
    api = f"{API_URL}/repos/{repo}"

    ref = httpx.get(f"{api}/git/refs/heads/main", headers=headers, timeout=30)
    ref.raise_for_status()
    main_sha = ref.json()["object"]["sha"]

    main_commit = httpx.get(
        f"{api}/git/commits/{main_sha}", headers=headers, timeout=30
    )
    main_commit.raise_for_status()
    base_tree = main_commit.json()["tree"]["sha"]

    tree_items = []
    for path, content in files.items():
        blob = httpx.post(
            f"{api}/git/blobs",
            headers=headers,
            json={"content": content, "encoding": "utf-8"},
            timeout=30,
        )
        blob.raise_for_status()
        tree_items.append(
            {"path": path, "mode": "100644", "type": "blob", "sha": blob.json()["sha"]}
        )

    tree = httpx.post(
        f"{api}/git/trees",
        headers=headers,
        json={"base_tree": base_tree, "tree": tree_items},
        timeout=30,
    )
    tree.raise_for_status()
    tree_sha = tree.json()["sha"]

    commit = httpx.post(
        f"{api}/git/commits",
        headers=headers,
        json={
            "message": message,
            "tree": tree_sha,
            "parents": [main_sha],
            "author": {"name": BOT_NAME, "email": BOT_EMAIL},
        },
        timeout=30,
    )
    commit.raise_for_status()
    commit_sha = commit.json()["sha"]

    branch_ref = httpx.post(
        f"{api}/git/refs",
        headers=headers,
        json={"ref": f"refs/heads/{branch}", "sha": commit_sha},
        timeout=30,
    )
    branch_ref.raise_for_status()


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
    files = {f"transformations/{provider}_{endpoint}.py": new_code}
    if refreshed_docs is not None:
        files[f"endpoint_docs/{provider}_{endpoint}_doc.md"] = refreshed_docs
    body = build_pr_body(payload, error_log, old_code)

    headers = {
        "Authorization": f"Bearer {token}",
        "Accept": "application/vnd.github+json",
    }
    api = f"{API_URL}/repos/{repo}"

    try:
        create_commit_via_api(
            repo, token, branch, files, f"fix({provider}): repair drifted transformation"
        )

        pr_response = httpx.post(
            f"{api}/pulls",
            headers=headers,
            json={
                "title": f"fix({provider}): repair drifted transformation",
                "head": branch,
                "base": "main",
                "body": body,
            },
            timeout=30,
        )
        pr_response.raise_for_status()
        pr = pr_response.json()

        try:
            label_response = httpx.post(
                f"{api}/issues/{pr.get('number')}/labels",
                headers=headers,
                json={"labels": [PR_LABEL]},
                timeout=15,
            )
            label_response.raise_for_status()
        except httpx.HTTPError as exc:
            logger.warning("Could not add '%s' label to PR %s: %s",
                           PR_LABEL, pr.get("number"), exc)

        return pr.get("html_url")
    except Exception:
        logger.exception("PR creation failed for %s/%s", provider, endpoint)
        return None
