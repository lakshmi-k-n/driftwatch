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

## Setup

```bash
./scripts/setup.sh   # makes the venv, installs deps, sets up the database, asks for your keys
./scripts/run.sh     # starts the app (default port 8011)
```

- **Just to try it out:** run the setup script and press Enter at every question. The app starts fine — it accepts webhooks and saves the good ones. A broken payload goes into a waiting line (`failed_queue.jsonl`). Nothing is lost, but nothing gets fixed either, because the app has no place to send a fix.
- **To let it fix itself:** clone your fork first (so `git pull` works later), then let the script ask for three things — your fork (`owner/name`), a GitHub token, and an LLM key. Give all three, and a broken payload triggers the full loop: AI writes a fix → a PR appears in your fork → you merge it → pull it locally → the waiting payloads are replayed.

Why a token instead of just using git: the app opens and checks PRs through the GitHub API — that needs a token, not git. A token also works on any machine (no SSH key needed) and is scoped to just this repo.

Activate the virtual environment for the commands below:

```bash
source driftwatch-venv/bin/activate
```

Run the tests:

```bash
python -m pytest tests/ -q
cd collections && bru run -r
```

Env vars live in `.env` (see `.env.example`).

## Replaying queued payloads

After you merge a fix PR:

```bash
git pull                                  # get the merged fix locally
./scripts/run.sh                          # restart the app (loads the fix)
python replay_failures.py                 # replay the queue (venv active)
```

It runs each queued payload through the new transformation — successes are saved, failures stay queued.
