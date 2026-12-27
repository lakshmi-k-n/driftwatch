"""GitHub PR creation — branch, commit, push, open PR (item 7).

Stub for now: the drift agent calls ``create_fix_pr`` after a proposal
verifies in the sandbox.
"""


def create_fix_pr(
    provider: str,
    endpoint: str,
    new_code: str,
    payload: dict,
    error_log: str,
    refreshed_docs: str | None = None,
) -> str | None:
    """Open a fix PR with the new transformation (and refreshed docs, if any).

    Returns the PR URL if one was opened, else None.
    """
    return None   # TODO: item 7
