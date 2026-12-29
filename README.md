# Driftwatch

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

## Two ways to use it

**Run and test locally** (clone is enough):

```bash
./scripts/setup.sh          # asks for fork/token/key — press Enter to skip
./scripts/run.sh            # port 8011 by default
```

Without a fork + token the webhooks still work and drift payloads get queued —
but no fix PR is created, so queued payloads just wait.

**Full self-healing loop** (drift -> fix PR -> merge -> replay):

1. Fork this repo on GitHub.
2. Create a fine-grained token on the fork with repository permissions: **Contents Read and write**, **Pull requests Read and write**.
3. Run `./scripts/setup.sh` and enter your fork (`owner/name`), token, and an LLM key.

Run the app:

```bash
./scripts/run.sh            # port 8011 by default
./scripts/run.sh 9000       # custom port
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
