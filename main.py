"""FastAPI app — webhook ingest endpoint.

``POST /webhook/{provider}/{endpoint}``
- unknown (provider, endpoint) -> 404, checked before any DB access
- transform + TargetRecord validation inside one scoped try:
  any exception -> log traceback, append raw payload to failed_queue.jsonl,
  call the guard/drift hook (stub for now), return 202
- success -> insert IngestedEvent + BirdData row, return 200
"""
import json
import logging
import traceback
from pathlib import Path

import uvicorn
from fastapi import Depends, FastAPI, Request
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse
from sqlalchemy.orm import Session

from models import BirdData, IngestedEvent, get_session
from target_record import TargetRecord
from transform_runner import UnknownEndpointError, load_transformation_module

logger = logging.getLogger("webhook")

# Failed payload queue at the project root (JSON Lines — one raw payload per line).
FAILED_QUEUE_PATH = Path(__file__).resolve().parent / "failed_queue.jsonl"

app = FastAPI(title="Self-Healing Webhook Pipeline")


@app.exception_handler(RequestValidationError)
async def validation_error_handler(request: Request, exc: RequestValidationError):
    """Malformed request body (bad JSON / wrong shape) -> 400."""
    return JSONResponse(status_code=400, content={"detail": "invalid request body"})


def append_failed_payload(payload: dict) -> None:
    """Append one raw payload as a single JSON line to failed_queue.jsonl."""
    with FAILED_QUEUE_PATH.open("a", encoding="utf-8") as f:
        f.write(json.dumps(payload, default=str) + "\n")


def maybe_start_drift_loop(provider: str, endpoint: str, payload: dict, error_log: str) -> str | None:
    """Lock/PR guard + drift agent hook (items 5-7; stub for now).

    Returns the fix PR URL if one was opened, else None.
    """
    return None


@app.post("/webhook/{provider}/{endpoint}")
def ingest_webhook(
    provider: str,
    endpoint: str,
    payload: dict,
    session: Session = Depends(get_session),
):
    """Receive a provider webhook: transform it, or queue it as drift."""
    # 1) Resolve the endpoint first — unknown pairs 404 before any DB access.
    try:
        module = load_transformation_module(provider, endpoint)
    except UnknownEndpointError:
        return JSONResponse(status_code=404, content={"detail": "unknown endpoint"})

    endpoint_url = f"/webhook/{provider}/{endpoint}"

    # 2) Only the transformation and its output validation are drift-checked.
    try:
        fields = module.transform(payload)
        record = TargetRecord.model_validate(fields)
    except Exception:
        error_log = traceback.format_exc()
        logger.error("Drift for %s:\n%s", endpoint_url, error_log)
        append_failed_payload(payload)
        pr_url = maybe_start_drift_loop(provider, endpoint, payload, error_log)
        return JSONResponse(status_code=202, content={"status": "drift", "pr": pr_url})

    # 3) Success: store the event plus its structured BirdData row.
    event = IngestedEvent(
        provider=provider,
        endpoint_url=endpoint_url,
        fields=record.model_dump(mode="json"),
    )
    event.bird_data.append(BirdData(**record.model_dump()))
    session.add(event)
    session.commit()
    return {"status": "accepted"}


if __name__ == "__main__":
    uvicorn.run("main:app", host="127.0.0.1", port=8000)
