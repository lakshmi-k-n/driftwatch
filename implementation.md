# Driftwatch

Receives bird-sighting webhooks from several providers. Each provider has its own
payload format and one small Python file that converts it into our shared model.
When a provider changes its payload, the AI writes a fixed conversion as a GitHub
PR. A human merges it, and the queued payloads are replayed.

## Main flow

```mermaid
flowchart TD
    A["POST /webhook/{provider}/{endpoint}"] --> B{"Endpoint known?"}
    B -- no --> Z["404"]
    B -- yes --> C{"transform(payload) works?"}
    C -- yes --> D["Save event → 200"]
    C -- "no (drift)" --> E["Append to failed_queue.jsonl → 202 (immediately)"]
    E --> F["Background: drift agent"]
    F --> G{"Can a transform change fix this?"}
    G -- no --> G1["Log · stop"]
    G -- yes --> H["LLM writes fix → verify (≤3 tries)"]
    H --> I{"Verified?"}
    I -- no --> I1["Give up · stays queued"]
    I -- yes --> J["Open GitHub PR"]
    J --> K{"Human review"}
    K -- merge --> L["Restart server → run replay script"]
    K -- close --> I1
    L --> M{"Each payload transforms?"}
    M -- yes --> D
    M -- no --> I1
```

## Pieces

| Piece | File | What it does |
|---|---|---|
| Webhook | `main.py` | Receives payloads, saves good ones, queues bad ones |
| Transformations | `transformations/<provider>_<endpoint>.py` | One file per endpoint: `transform(payload) -> dict` |
| Runner | `transform_runner.py` | Picks the right transformation for `(provider, endpoint)` |
| Shared model | `target_record.py` | `TargetRecord` — what every transform must produce |
| Event store | `models.py` | SQLite: `IngestedEvent` + `BirdData` rows |
| Guard | `guard.py` | One fix loop per endpoint (lock + open-PR check) |
| Drift agent | `drift_analysis/` | Classifies drift, asks the LLM for a fix, verifies it |
| PR creation | `github_pr.py` | Builds the fix commit through the GitHub API and opens a PR |
| Replay | `replay_failures.py` | Manual script: re-run queued payloads after a fix merges |
| Queue | `failed_queue.jsonl` | Failed payloads, one JSON line each |
| Docs | `endpoint_docs/<provider>_<endpoint>_doc.md` | Vendor docs snapshot + links, used to ground the LLM |

## API

`POST /webhook/{provider}/{endpoint}` — body is the provider's JSON. No response
body, just a status code:

| Code | Meaning |
|---|---|
| `200` | Saved |
| `202` | Drift — queued, fix agent starts in the background |
| `400` | Bad body (not valid JSON / not an object) |
| `404` | Unknown provider or endpoint |

## The queue

One JSON object per failed payload:

```json
{
  "queued_at": "2026-12-27T16:30:00+00:00",
  "provider": "birdnetpi",
  "endpoint": "detection",
  "payload": {"...": "the raw payload as received"},
  "error": "the error/traceback"
}
```

## Guard

```mermaid
flowchart TD
    A["Drift event"] --> B{"Open PR exists for this endpoint?"}
    B -- yes --> E["Skip · stay queued"]
    B -- no --> C{"Lock file exists?"}
    C -- no --> G["Take lock: open(path, 'x')"]
    C -- yes --> D{"Lock older than 10 min?"}
    D -- no --> E
    D -- yes --> H["Clear stale lock"]
    H --> G
    G --> I{"Got it?"}
    I -- no --> E
    I -- yes --> J["Run drift agent"]
    J --> K["Release lock"]
```

- Lock = one fix loop at a time · open-PR check = one pending fix at a time.

## Drift agent

```mermaid
flowchart TD
    A["Start (lock held)"] --> B{"Can a transform change plausibly fix this?"}
    B -- "no / suspicious" --> B1["Log · stop · release lock"]
    B -- "yes → drift" --> C["Ask LLM for a new transform"]
    C --> D["Verify (below)"]
    D --> E{"Passed?"}
    E -- yes --> I["Open PR"]
    E -- no --> F{"Fetched live docs yet?"}
    F -- no --> G["Fetch live docs from links"]
    G --> C
    F -- yes --> H{"Attempts left (&lt; 3)?"}
    H -- yes --> J["Send traceback back to LLM"]
    J --> C
    H -- no --> K["Give up · release lock"]
```

- **Classify first.** If the payload looks broken beyond a rename (empty `{}`,
  garbage, error responses, wild numbers), log it and stop — no PR.
- **Try the cached docs first.** Only fetch live docs from the links if the
  first attempt fails.
- **3 attempts max**, then give up. The payload stays queued.
- The LLM only sees the text we pass it.

## Verification (sandbox)

```mermaid
flowchart TD
    A["Proposed transform"] --> B["Write to temp file"]
    B --> C["Run in bwrap sandbox on the broken payload"]
    C --> D{"Runs without error?"}
    D -- no --> E["Traceback → retry"]
    D -- yes --> F{"Output matches TargetRecord?"}
    F -- no --> E
    F -- yes --> G["Passed → open PR"]
```

The proposed code runs inside **bubblewrap**: no network, no host files, only a
temp folder writable.

## PR creation

No git binary, no working tree — the fix commit is built through the GitHub API
with the token:

```mermaid
flowchart TD
    A["Verified fix"] --> B["POST blob (new file content)"]
    B --> C["POST tree (main's tree + new file)"]
    C --> D["POST commit (parent = main)"]
    D --> E["POST branch ref fix-drift-&lt;provider&gt;-&lt;endpoint&gt;-&lt;time&gt;"]
    E --> F["POST /pulls → PR"]
    F --> G["Add 'drift' label"]
```

The token needs repository permissions: **Contents Read and write** and
**Pull requests Read and write** on the repo. The app talks to GitHub through
the API instead of local git so it works without a git checkout or SSH key, and
the token stays scoped to one repo.

## Replay (manual)

After a PR merges:

```bash
git pull                 # get the merged fix into the local folder
# restart the server     # loads the new transformation
python replay_failures.py
```

```mermaid
flowchart TD
    A["Read failed_queue.jsonl"] --> B{"Payload transforms now?"}
    B -- yes --> C["Save event · drop line"]
    B -- no --> D["Keep line"]
    C --> E["Rewrite queue file"]
    D --> E
```

Lines appended during the replay are kept.

## Shared model

`transform(payload)` returns a dict that matches `TargetRecord`:

```
species (str) · latitude (-90..90) · longitude (-180..180) ·
observed_at (UTC) · source (str) · common_name? · confidence? (0..1) · source_url?
```

Saved twice: as JSON in `ingested_event.fields`, and as columns in `bird_data`
(linked by `ingested_event_id`).

## Project layout

```
main.py                       # webhook endpoint
transform_runner.py           # picks the transformation
guard.py                      # lock + open-PR check
drift_analysis/               # prompts.py, utils.py, core.py
github_pr.py                  # API-only PR creation
replay_failures.py            # manual replay script
target_record.py, models.py   # shared model + SQLite models
transformations/              # <provider>_<endpoint>.py
endpoint_docs/                # <provider>_<endpoint>_doc.md
failed_queue.jsonl            # queue (runtime)
drift_resolver.db             # SQLite (runtime, via Alembic)
scripts/
  setup.sh                    # venv + deps + migrations
  run.sh                      # run the app (port argument, default 8011)
tests/                        # unit/ + integration/
```

## Setup and run

```bash
./scripts/setup.sh          # once: venv + deps + migrations + asks for fork/token/key
./scripts/run.sh            # run the app (default port 8011)
./scripts/run.sh 9000       # run on a custom port
```

- **Run/test only:** press Enter at the prompts — webhooks and queue work, but
  drift payloads just stay queued (no PR is created without a fork + token).
- **Full loop:** fork the repo, add a token (Contents + Pull requests write),
  and enter fork + token + LLM key in the prompts.

## Decisions

- A merged fix takes effect after a **server restart**.
- `transform()` output is checked against `TargetRecord`; failure = drift.
- Replay is a **manual script**.

## Future ideas

- Allowlist drift exceptions (only known mapping errors; others log + 500)
- Pluggable `TargetRecord` via config
- Multi-host locks (Redis/DB) instead of lock files
- Drift confirmation — require a couple of consistently-shaped failures before running the fix loop; one odd payload is an anomaly, not drift
