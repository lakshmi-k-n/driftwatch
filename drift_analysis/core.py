"""Core drift analysis: classify -> propose -> verify -> open PR.

Called by the lock/PR guard with a failed payload and its error log.
"""

import json
import logging
import os
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

from .prompts import CLASSIFY_SYSTEM_PROMPT, PROPOSE_SYSTEM_PROMPT
from .utils import (
    MAX_ATTEMPTS,
    PROJECT_ROOT,
    VERIFY_TIMEOUT_SECONDS,
    call_llm,
    docs_path,
    extract_python_code,
    fetch_live_docs,
    llm_configured,
    parse_json_reply,
    recent_accepted_records,
    transformation_path,
)

logger = logging.getLogger("drift_agent")


# --------------------------------------------------------------------------
# Step 1: classification
# --------------------------------------------------------------------------


def is_transform_fixable(
    payload: dict, error_log: str, current_code: str
) -> tuple[bool, str]:
    """Ask the LLM whether a transformation change can plausibly fix this failure."""
    user = (
        "PAYLOAD:\n"
        + json.dumps(payload, indent=2, default=str)
        + "\n\nERROR LOG:\n"
        + error_log
        + "\n\nCURRENT TRANSFORMATION:\n"
        + current_code
    )
    reply = call_llm(
        [
            {"role": "system", "content": CLASSIFY_SYSTEM_PROMPT},
            {"role": "user", "content": user},
        ]
    )
    data = parse_json_reply(reply)
    return bool(data.get("transform_fixable")), str(data.get("reason", ""))


# --------------------------------------------------------------------------
# Step 2: proposal
# --------------------------------------------------------------------------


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
    recent = recent_accepted_records()
    if recent:
        parts.append(
            "RECENTLY ACCEPTED RECORDS:\n" + json.dumps(recent, indent=2, default=str)
        )
    if prior_failures:
        parts.append(
            "PREVIOUS ATTEMPTS FAILED WITH:\n" + "\n---\n".join(prior_failures)
        )
    parts.append("Return the full new transformation file.")
    reply = call_llm(
        [
            {"role": "system", "content": PROPOSE_SYSTEM_PROMPT},
            {"role": "user", "content": "\n\n".join(parts)},
        ]
    )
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


def sandbox_command(
    verifier: Path, code_file: Path, payload_file: Path, tmp_path: Path
) -> tuple[list[str], dict | None]:
    """Build the (command, env) that runs the verifier.

    Uses bubblewrap when available: the process then has no network, no host
    files, read-only project at /app and only the temp dir writable at /work.
    Falls back to a plain subprocess otherwise (logged as a warning).
    """
    bwrap = shutil.which("bwrap")
    try:
        python_inside = (
            f"/app/{Path(sys.executable).relative_to(PROJECT_ROOT).as_posix()}"
        )
    except ValueError:
        python_inside = None

    if bwrap and python_inside:
        cmd = [
            bwrap,
            "--ro-bind",
            "/usr",
            "/usr",
            "--ro-bind",
            "/lib",
            "/lib",
            "--ro-bind",
            "/lib64",
            "/lib64",
            "--ro-bind",
            "/bin",
            "/bin",
            "--ro-bind",
            "/sbin",
            "/sbin",
            "--dev",
            "/dev",
            "--proc",
            "/proc",
            "--tmpfs",
            "/tmp",
            "--unshare-net",
            "--unshare-pid",
            "--die-with-parent",
            "--clearenv",
            "--setenv",
            "PATH",
            os.environ.get("PATH", "/usr/bin:/bin"),
            "--setenv",
            "PYTHONPATH",
            "/app",
            "--ro-bind",
            str(PROJECT_ROOT),
            "/app",
            "--bind",
            str(tmp_path),
            "/work",
            "--chdir",
            "/work",
            python_inside,
            "/work/verify.py",
            "/work/proposed_transform.py",
            "/work/payload.json",
        ]
        return cmd, None

    if not bwrap:
        logger.warning("bwrap not available — verification runs in a plain subprocess")
    else:
        logger.warning(
            "Python interpreter outside the project — plain subprocess verification"
        )
    env = {"PATH": os.environ.get("PATH", ""), "PYTHONPATH": str(PROJECT_ROOT)}
    return ([sys.executable, str(verifier), str(code_file), str(payload_file)], env)


def verify_proposal(code: str, payload: dict) -> tuple[bool, str]:
    """Run the proposed transform on the payload in an isolated subprocess.

    Sandboxed (bubblewrap: no network, no host files) when possible; otherwise
    a plain subprocess with a minimal environment. Returns
    (passed, error_traceback_or_record_json).
    """
    with tempfile.TemporaryDirectory() as tmp:
        tmp_path = Path(tmp)
        code_file = tmp_path / "proposed_transform.py"
        payload_file = tmp_path / "payload.json"
        verifier_file = tmp_path / "verify.py"
        code_file.write_text(code, encoding="utf-8")
        payload_file.write_text(json.dumps(payload, default=str), encoding="utf-8")
        verifier_file.write_text(VERIFY_SCRIPT, encoding="utf-8")

        cmd, env = sandbox_command(verifier_file, code_file, payload_file, tmp_path)
        try:
            proc = subprocess.run(
                cmd,
                capture_output=True,
                text=True,
                check=False,          # we inspect returncode ourselves
                timeout=VERIFY_TIMEOUT_SECONDS,
                cwd=tmp_path,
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


def run_drift_agent(
    provider: str, endpoint: str, payload: dict, error_log: str
) -> str | None:
    """Analyse a drift and try to produce a verified fix PR.

    Returns the PR URL if one was opened, else None.
    """
    if not llm_configured():
        logger.warning(
            "LLM not configured — skipping drift agent for %s/%s", provider, endpoint
        )
        return None

    try:
        current_code = transformation_path(provider, endpoint).read_text(
            encoding="utf-8"
        )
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
            provider,
            endpoint,
            reason,
        )
        return None

    # 2) Proposal + verification loop.
    from github_pr import create_fix_pr

    prior_failures: list[str] = []
    live_docs_fetched = False

    for attempt in range(1, MAX_ATTEMPTS + 1):
        logger.info(
            "Drift fix attempt %d/%d for %s/%s: asking the LLM...",
            attempt,
            MAX_ATTEMPTS,
            provider,
            endpoint,
        )
        try:
            proposed_code = propose_transformation(
                payload, error_log, current_code, docs_text, prior_failures
            )
        except Exception:
            logger.exception(
                "LLM proposal failed for %s/%s (attempt %d)",
                provider,
                endpoint,
                attempt,
            )
            return None

        passed, detail = verify_proposal(proposed_code, payload)
        if passed:
            logger.info(
                "Drift fix attempt %d/%d for %s/%s: VERIFIED",
                attempt,
                MAX_ATTEMPTS,
                provider,
                endpoint,
            )
            refreshed_docs = docs_text if live_docs_fetched else None
            return create_fix_pr(
                provider,
                endpoint,
                proposed_code,
                payload,
                error_log,
                refreshed_docs=refreshed_docs,
                old_code=current_code,
            )

        prior_failures.append(detail)
        logger.info(
            "Drift fix attempt %d/%d for %s/%s: FAILED — %s",
            attempt,
            MAX_ATTEMPTS,
            provider,
            endpoint,
            detail.splitlines()[0][:120] if detail else "no detail",
        )

        # After the first failure, fetch the live docs once for the next try.
        if not live_docs_fetched:
            live_docs_fetched = True
            live_docs = fetch_live_docs(provider, endpoint)
            if live_docs:
                docs_text = live_docs
                logger.info("Fetched live docs for %s/%s", provider, endpoint)
            else:
                logger.warning(
                    "Live docs fetch failed for %s/%s — using cached docs",
                    provider,
                    endpoint,
                )

    logger.warning(
        "Drift agent gave up for %s/%s after %d attempts",
        provider,
        endpoint,
        MAX_ATTEMPTS,
    )
    return None
