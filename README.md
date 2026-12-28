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

## Setup

```bash
cd "Self-Healing Webhook Pipeline v2"
python3 -m venv self-healing-webhook-pipeline-v2-venv
source self-healing-webhook-pipeline-v2-venv/bin/activate
pip install -r requirements.txt
alembic upgrade head
```

Run the app:

```bash
uvicorn main:app --port 8011
```

Run the tests:

```bash
python -m pytest tests/ -q
cd collections && bru run -r
```

Env vars (see `.env.example`): `GITHUB_TOKEN`, `GITHUB_REPO`, `GITHUB_API_URL`,
`LLM_API_KEY`, `LLM_BASE_URL`, `LLM_MODEL`.

## Build status

- [x] 1. Scaffold
- [x] 2. Schema models
- [x] 3. Transformations + runner
- [x] 4. Webhook ingest + migrations
- [x] 5. Lock / PR guard
- [x] 6. Drift agent
- [x] 6.5 Sandboxed verification
- [x] 7. PR creation
- [x] 8. Replay (manual script)
- [x] 9. Remaining tests (incl. end-to-end loop)
