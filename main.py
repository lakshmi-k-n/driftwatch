"""FastAPI app — webhook ingest endpoint.

``POST /webhook/{provider}/{endpoint}``
- unknown (provider, endpoint) -> 404, checked before any DB access
- transform + TargetRecord validation inside one scoped try:
  any exception -> log traceback, append a drift entry to failed_queue.jsonl,
  run the lock/PR guard, return 202
- success -> insert IngestedEvent + BirdData row, return 200
"""

import json
import logging
import traceback
from pathlib import Path

import uvicorn
from fastapi import BackgroundTasks, Depends, FastAPI, Request, Response
from fastapi.exceptions import RequestValidationError
from sqlalchemy.orm import Session

from guard import run_guard
from models import BirdData, IngestedEvent, get_session, utcnow
from target_record import TargetRecord
from transform_runner import UnknownEndpointError, load_transformation_module

logger = logging.getLogger("webhook")

# Failed payload queue at the project root (JSON Lines — one raw payload per line).
FAILED_QUEUE_PATH = Path(__file__).resolve().parent / "failed_queue.jsonl"

app = FastAPI(title="Self-Healing Webhook Pipeline")


@app.exception_handler(RequestValidationError)
async def validation_error_handler(request: Request, exc: RequestValidationError):
    """Malformed request body (bad JSON / wrong shape) -> 400."""
    return Response(status_code=400)


def append_failed_payload(
    provider: str, endpoint: str, payload: dict, error_log: str
) -> None:
    """Append one failed payload entry as a single JSON line to failed_queue.jsonl.

    Entry shape:
      queued_at  — when the failure was queued (UTC, ISO 8601)
      provider   — provider name from the URL, e.g. "birdnetpi"
      endpoint   — endpoint name from the URL, e.g. "detection"
      payload    — the raw webhook payload as received
      error      — the transform error/traceback that caused the drift
    """
    entry = {
        "queued_at": utcnow().isoformat(),
        "provider": provider,
        "endpoint": endpoint,
        "payload": payload,
        "error": error_log,
    }
    with FAILED_QUEUE_PATH.open("a", encoding="utf-8") as f:
        f.write(json.dumps(entry, default=str) + "\n")


@app.post("/webhook/{provider}/{endpoint}")
def ingest_webhook(
    provider: str,
    endpoint: str,
    payload: dict,
    background_tasks: BackgroundTasks,
    session: Session = Depends(get_session),  # noqa: B008 — FastAPI idiom
):
    """Receive a provider webhook: transform it, or queue it as drift."""
    # 1) Resolve the endpoint first — unknown pairs 404 before any DB access.
    try:
        module = load_transformation_module(provider, endpoint)
    except UnknownEndpointError:
        return Response(status_code=404)

    endpoint_url = f"/webhook/{provider}/{endpoint}"

    # 2) Only the transformation and its output validation are drift-checked.
    try:
        fields = module.transform(payload)
        record = TargetRecord.model_validate(fields)
    except Exception:  # noqa: BLE001 — any transform failure is drift by design
        error_log = traceback.format_exc()
        logger.error("Drift for %s:\n%s", endpoint_url, error_log)
        append_failed_payload(provider, endpoint, payload, error_log)
        # Fix analysis runs after the response is sent — the webhook returns
        # 202 immediately and the drift agent works in the background.
        background_tasks.add_task(run_guard, provider, endpoint, payload, error_log)
        return Response(status_code=202)

    # 3) Success: store the event plus its structured BirdData row.
    event = IngestedEvent(
        provider=provider,
        endpoint_url=endpoint_url,
        fields=record.model_dump(mode="json"),
    )
    event.bird_data.append(BirdData(**record.model_dump()))
    session.add(event)
    session.commit()
    return Response(status_code=200)


if __name__ == "__main__":
    uvicorn.run("main:app", host="127.0.0.1", port=8000)
