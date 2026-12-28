"""Replay the failed webhook queue after a fix merges (item 8, manual step).

Run after merging a fix PR and restarting the server (so the new
transformation module is loaded):

    python replay_failures.py

Each entry's payload runs through the new transformation. Success -> stored as
IngestedEvent + BirdData and the line is removed; failure -> the line stays
queued. Lines appended to the queue while the replay is running are kept too.
"""
import json
import logging
from pathlib import Path

from models import BirdData, IngestedEvent, SessionLocal
from target_record import TargetRecord
from transform_runner import run_transformation

logger = logging.getLogger("replay")

QUEUE_PATH = Path(__file__).resolve().parent / "failed_queue.jsonl"


def replay_failed_queue() -> dict:
    """Replay every queued entry; returns counts (replayed, still_failing)."""
    if not QUEUE_PATH.exists():
        return {"replayed": 0, "still_failing": 0}

    original_lines = QUEUE_PATH.read_text(encoding="utf-8").splitlines()
    kept_lines: list[str] = []
    replayed = 0
    still_failing = 0

    for line in original_lines:
        try:
            entry = json.loads(line)
            fields = run_transformation(
                entry["provider"], entry["endpoint"], entry["payload"]
            )
            record = TargetRecord.model_validate(fields)
        except Exception as exc:  # noqa: BLE001 — same drift semantics as the webhook
            still_failing += 1
            kept_lines.append(line)
            logger.warning("Replay kept a failing entry: %s", exc)
            continue

        # A store failure is logged and the entry stays queued — the payload
        # must never be lost, so it is replayed again next time.
        try:
            with SessionLocal() as session:
                event = IngestedEvent(
                    provider=entry["provider"],
                    endpoint_url=f"/webhook/{entry['provider']}/{entry['endpoint']}",
                    fields=record.model_dump(mode="json"),
                )
                event.bird_data.append(BirdData(**record.model_dump()))
                session.add(event)
                session.commit()
        except Exception:
            logger.exception(
                "Replay store failed for %s/%s — entry kept in queue",
                entry["provider"],
                entry["endpoint"],
            )
            kept_lines.append(line)
            still_failing += 1
            continue
        replayed += 1

    # Keep the failing lines plus any lines appended while we were reading,
    # so a webhook arriving mid-replay is never lost.
    current_lines = QUEUE_PATH.read_text(encoding="utf-8").splitlines()
    new_lines = current_lines[len(original_lines):]
    kept = kept_lines + new_lines
    QUEUE_PATH.write_text(
        "\n".join(kept) + ("\n" if kept else ""), encoding="utf-8"
    )

    return {"replayed": replayed, "still_failing": still_failing}


if __name__ == "__main__":
    logging.basicConfig(
        level=logging.INFO, format="%(levelname)s %(name)s: %(message)s"
    )
    summary = replay_failed_queue()
    print(
        f"Replay done: {summary['replayed']} replayed, "
        f"{summary['still_failing']} still failing"
    )
