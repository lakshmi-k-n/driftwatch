"""Drift agent — AI proposal loop (item 6).

Stub for now: the guard calls ``run_drift_agent`` after acquiring the
per-endpoint lock.
"""


def run_drift_agent(provider: str, endpoint: str, payload: dict, error_log: str) -> str | None:
    """Analyse drift for (provider, endpoint) and open a fix PR if possible.

    Returns the PR URL if one was opened, else None.
    """
    return None   # TODO: item 6
