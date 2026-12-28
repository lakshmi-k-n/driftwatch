"""Lock / PR guard: one drift loop and one pending fix per endpoint.

Called from the webhook's drift path before starting a drift loop:
1. If an open GitHub PR already exists for this endpoint -> skip (a fix is pending).
2. Acquire the per-endpoint lock file atomically (``<provider>_<endpoint>.lock``).
   - fresh lock -> another loop is already running -> skip
   - stale lock (> 10 min) -> a crashed loop left it behind -> clear and re-acquire
3. Run the drift agent (item 6), then release the lock on finish.
"""

import logging
import os
import time
from pathlib import Path

import httpx
from dotenv import load_dotenv

from drift_analysis import run_drift_agent

logger = logging.getLogger("guard")

# Load GITHUB_* settings from .env when present.
load_dotenv()

# Project root; lock files live here next to the app files.
PROJECT_ROOT = Path(__file__).resolve().parent

# A lock older than this is treated as left behind by a crashed loop.
LOCK_STALE_SECONDS = 10 * 60

# Label put on fix PRs; also used to filter open PRs in the guard check.
PR_LABEL = "drift"


def lock_path(provider: str, endpoint: str) -> Path:
    """Lock file path for an endpoint: <project root>/<provider>_<endpoint>.lock."""
    return PROJECT_ROOT / f"{provider}_{endpoint}.lock"


def acquire_lock(provider: str, endpoint: str) -> bool:
    """Acquire the per-endpoint lock file atomically. True if we got it."""
    path = lock_path(provider, endpoint)
    try:
        # "x" = O_CREAT | O_EXCL: atomic create; fails if the file exists.
        with open(path, "x"):
            pass
        return True
    except FileExistsError:
        pass

    # Lock exists: is it stale (a crashed loop)? File mtime = time it was taken.
    age = time.time() - path.stat().st_mtime
    if age <= LOCK_STALE_SECONDS:
        return False

    logger.warning("Clearing stale lock %s (age %.0fs)", path.name, age)
    path.unlink(missing_ok=True)
    try:
        with open(path, "x"):
            pass
        return True
    except FileExistsError:
        return False  # someone else won the race


def release_lock(provider: str, endpoint: str) -> None:
    """Remove the per-endpoint lock file (ignored if already gone)."""
    lock_path(provider, endpoint).unlink(missing_ok=True)


def has_open_fix_pr(provider: str, endpoint: str) -> bool:
    """Whether an open GitHub PR labeled ``drift`` exists for this endpoint.

    Needs GITHUB_TOKEN + GITHUB_REPO (owner/repo). Without them the check is
    skipped (returns False) so the app works offline.
    """
    token = os.getenv("GITHUB_TOKEN")
    repo = os.getenv("GITHUB_REPO")
    if not token or not repo:
        return False

    # Note: `or` (not a default) — an empty env var must not break the URL.
    api = os.getenv("GITHUB_API_URL") or "https://api.github.com"
    branch_prefix = f"fix-drift-{provider}-{endpoint}-"
    try:
        resp = httpx.get(
            f"{api}/repos/{repo}/pulls",
            params={"state": "open", "per_page": 100},
            headers={
                "Authorization": f"Bearer {token}",
                "Accept": "application/vnd.github+json",
            },
            timeout=10,
        )
        resp.raise_for_status()
    except httpx.HTTPError as exc:
        # Network/GitHub trouble must not break the webhook: log and carry on.
        logger.warning("Open-PR check failed for %s/%s: %s", provider, endpoint, exc)
        return False

    for pr in resp.json():
        labels = {label["name"] for label in pr.get("labels", [])}
        if PR_LABEL in labels and pr["head"]["ref"].startswith(branch_prefix):
            return True
    return False


def run_guard(
    provider: str, endpoint: str, payload: dict, error_log: str
) -> str | None:
    """Guard a drift event: skip if a fix is pending/running, else run the agent.

    Returns the PR URL if the drift agent opened one, else None.
    """
    if has_open_fix_pr(provider, endpoint):
        return None

    if not acquire_lock(provider, endpoint):
        return None

    try:
        try:
            return run_drift_agent(provider, endpoint, payload, error_log)
        except Exception:
            # An agent failure must not turn the webhook's 202 into a 500.
            logger.exception("Drift agent failed for %s/%s", provider, endpoint)
            return None
    finally:
        release_lock(provider, endpoint)
