# Self-Healing Webhook Pipeline v2

A small FastAPI service that receives bird-sighting webhooks from several
providers. Each provider sends its own payload format. A plain Python file per
provider turns that payload into one shared internal model (`TargetRecord`).

When a provider changes its payload shape, the transformation fails. The broken
payload is put in a queue, not lost. AI (the drift agent) writes a fixed
transformation as a GitHub PR. A human reviews and merges it. The queued
payloads are then replayed with the new transformation.

## Flow

```mermaid
flowchart TD
    A["POST /webhook/{provider}/{endpoint}"] --> B["Load transform(payload)"]
    B --> C{"Runs without error?"}
    C -- yes --> D["Insert IngestedEvent + BirdData -> 200"]
    C -- no --> E["Append drift entry to failed_queue.jsonl"]
    E --> F{"Lock or open PR exists?"}
    F -- yes --> G["Stop here -> 202"]
    F -- no --> H["Drift agent: propose new transform"]
    H --> I{"Verifies in sandbox?"}
    I -- no --> J["Give up: stays queued"]
    I -- yes --> K["Open GitHub PR"]
    K --> L{"Human review"}
    L -- merge --> M["Restart server, replay queue"]
    L -- close --> N["Payloads stay queued"]
```

## What is in the project

| File | What it does |
|---|---|
| `main.py` | FastAPI app. Webhook route, scoped try/except, drift queue, guard call |
| `transform_runner.py` | Maps `(provider, endpoint)` to a transformation module |
| `transformations/` | One file per provider endpoint: `transform(payload) -> dict` |
| `endpoint_docs/` | Vendor docs snapshot per endpoint (links + field tables) |
| `target_record.py` | `TargetRecord` — the shared internal model |
| `models.py` | `IngestedEvent`, `BirdData`, DB engine/session, UTC datetime helper |
| `guard.py` | Lock and open-PR check — one drift loop per endpoint |
| `drift_agent.py` | AI proposal loop (stub for now — item 6) |
| `github_pr.py` | GitHub branch/PR creation (stub for now — item 7) |
| `replay_failures.py` | Replay the failed queue after a merge (stub for now — item 8) |
| `alembic.ini`, `migrations/` | Database migrations |
| `collections/` | Bruno API request collection |
| `tests/` | Pytest unit tests |
| `failed_queue.jsonl` | Queue of failed payloads (runtime) |
| `drift_resolver.db` | SQLite database (runtime) |

## The shared model

Every transformation returns a dict that matches `TargetRecord`:

```python
class TargetRecord(BaseModel):
    species: str                                   # scientific name, e.g. "Turdus merula"
    latitude: float = Field(ge=-90, le=90)
    longitude: float = Field(ge=-180, le=180)
    observed_at: datetime                          # always UTC
    source: str                                    # provider name
    common_name: str | None = None
    confidence: float | None = Field(default=None, ge=0, le=1)
    source_url: str | None = None
```

The result is stored twice:
- `ingested_event.fields` — the full record as JSON
- `bird_data` — the same fields as normal columns, linked by `ingested_event_id`

## Providers

| Provider | Endpoint | Transformation | Docs |
|---|---|---|---|
| iNaturalist | `observation` | `transformations/inaturalist_observation.py` | `endpoint_docs/inaturalist_observation_doc.md` |
| GBIF | `occurrence` | `transformations/gbif_occurrence.py` | `endpoint_docs/gbif_occurrence_doc.md` |
| Xeno-canto | `recording` | `transformations/xenocanto_recording.py` | `endpoint_docs/xenocanto_recording_doc.md` |
| BirdNET-Pi | `detection` | `transformations/birdnetpi_detection.py` | `endpoint_docs/birdnetpi_detection_doc.md` |

## API

`POST /webhook/{provider}/{endpoint}` — body is the provider's JSON payload.

Responses have no body — status code only:

| Status | Meaning |
|---|---|
| `200` | Accepted: transformation worked, rows inserted |
| `202` | Drift: payload queued in `failed_queue.jsonl` |
| `400` | Malformed body (bad JSON, empty body, non-object) |
| `404` | Unknown provider/endpoint pair |
| `405` | Wrong HTTP method |

## The failed queue

Each line in `failed_queue.jsonl` is one JSON object:

```json
{
  "queued_at": "2026-12-27T16:30:00+00:00",
  "provider": "birdnetpi",
  "endpoint": "detection",
  "payload": {"...": "the raw payload as received"},
  "error": "the transform error/traceback"
}
```

Rules:
- Only payloads that fail the transform are queued (drift).
- A payload is never appended twice.
- The queue is the recovery mechanism — not provider retries.

## Lock / PR guard

Before a drift agent runs for an endpoint:
- If an open GitHub PR labeled `drift` exists for that endpoint -> skip.
- Else acquire `<provider>_<endpoint>.lock` atomically.
  - A fresh lock means a loop is already running -> skip.
  - A lock older than 10 minutes is stale (crashed loop) -> clear and retry.
- The lock is always released when the agent finishes (or fails).

GitHub check is skipped when `GITHUB_TOKEN` / `GITHUB_REPO` are not set.

## Setup

```bash
cd "Self-Healing Webhook Pipeline v2"
python3 -m venv self-healing-webhook-pipeline-v2-venv
source self-healing-webhook-pipeline-v2-venv/bin/activate
pip install -r requirements.txt
alembic upgrade head
```

## Run the app

```bash
uvicorn main:app --port 8011
```

Send a valid payload:

```bash
curl -X POST localhost:8011/webhook/birdnetpi/detection \
  -H 'content-type: application/json' \
  -d '{
    "Common_Name": "Common Blackbird",
    "Scientific_Name": "Turdus merula",
    "Confidence_Score": "0.8049",
    "Date": "2026-05-01",
    "Time": "08:30:00",
    "Latitude": "43.62",
    "Longitude": "5.28"
  }'
```

Send a drifted payload (field names changed to snake_case):

```bash
curl -X POST localhost:8011/webhook/birdnetpi/detection \
  -H 'content-type: application/json' \
  -d '{"scientific_name": "Turdus merula", "bad": 1}'
```

## Tests

```bash
python -m pytest tests/ -q
```

- 129 unit tests: models, transformations, ingest, guard
- Bruno collection (32 requests, all pass):

```bash
cd collections && bru run -r
```

The collection has one folder per endpoint (valid + invalid cases) and
`invalid_webhook_requests/` (404 and 400 cases).

## Environment variables

| Variable | Used for |
|---|---|
| `GITHUB_TOKEN` | Open-PR check in the guard (optional) |
| `GITHUB_REPO` | `owner/repo` for the open-PR check (optional) |
| `GITHUB_API_URL` | Defaults to `https://api.github.com` |
| `LLM_API_KEY`, `LLM_BASE_URL`, `LLM_MODEL` | Drift agent (item 6) |

## Build status

- [x] 1. Scaffold
- [x] 2. Schema models
- [x] 3. Transformations + runner
- [x] 4. Webhook ingest + migrations
- [x] 5. Lock / PR guard
- [ ] 6. Drift agent
- [ ] 7. PR creation
- [ ] 8. Replay
- [ ] 9. Remaining tests

See `implementation.md` for the full design and future ideas.
