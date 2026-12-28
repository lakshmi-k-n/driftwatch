# Self-Healing Webhook Pipeline

Receives webhooks from third-party providers and converts each payload into the business's internal format, stored as an `IngestedEvent` record. Each provider's conversion is a plain Python file. When a provider changes their payload format, AI writes an updated conversion as a **GitHub PR**, and a human reviews and merges it.

## Flow

```mermaid
flowchart TD
    A["POST /webhook/{provider}/{endpoint}"] --> B["Load transform(payload)"]
    B --> C{"Runs without error?"}
    C -- yes --> D["Insert IngestedEvent → 200"]
    C -- "no (drift)" --> E["Append drift entry to failed_queue.jsonl"]
    E --> F{"Lock or open PR exists?"}
    F -- yes --> G["202 · stay queued"]
    F -- no --> H["Drift agent: write new transform (≤3 tries)"]
    H --> I{"Passes verification?"}
    I -- no --> J["Give up · payload stays queued"]
    I -- yes --> K["Branch → commit → open GitHub PR"]
    K --> L{"Human review"}
    L -- merge --> M["Replay failed_queue.jsonl through new transform"]
    L -- close --> N["Payloads stay queued"]
    M --> O{"Each payload transforms?"}
    O -- yes --> P["Insert IngestedEvent"]
    O -- no --> N
```

## Components

### 1. Webhook endpoint (FastAPI)
A single route that receives a payload and routes it to the transformation file for that `(provider, endpoint)` pair.

### 2. Transformation files
One Python file per endpoint. Each exposes a `transform(payload) -> dict` function and may do any endpoint-specific conversion.

```python
# transformations/birdnetpi_detection.py
def transform(payload: dict) -> dict:
    return {
        "species": payload["Scientific_Name"],
        "common_name": payload["Common_Name"],
        "latitude": float(payload["Latitude"]),
        "longitude": float(payload["Longitude"]),
        "observed_at": f"{payload['Date']}T{payload['Time']}Z",
        "source": "birdnetpi",
        "confidence": float(payload["Confidence_Score"]),
        "source_url": payload.get("link"),
    }
```

### 3. Transformation runner
Given `(provider, endpoint)`, imports the matching file and calls `transform(payload)`. Any exception is treated as drift.

### 4. Event store (SQLite)
On success, insert an `IngestedEvent` row — provider, endpoint, received time, and the transformed business fields.

### 5. Failure log (recovery queue)
On drift, append one JSON line to `failed_queue.jsonl`:

```json
{
  "queued_at": "2026-12-27T16:30:00+00:00",
  "provider": "birdnetpi",
  "endpoint": "detection",
  "payload": {"...": "the raw webhook payload as received"},
  "error": "the transform error/traceback that caused the drift"
}
```

After a fix merges, the queued payloads are replayed through the new transformation and inserted as `IngestedEvent` rows (a small script or manual step). The log — not the provider's retries — is the recovery mechanism.

Capacity: a JSONL file holds as much as disk — more than enough here, since failures only happen on drift (rare, tens of entries at a time). It needs a simple size cap/rotation to avoid unbounded growth; a real queue (Redis/SQS) is only warranted at much higher failure volumes.

### 6. Drift agent (AI)
Given the broken payload, the current transformation, and cached vendor docs, generates a new transformation file. Runs it against the broken payload in isolation; on failure, fetches the live docs from the stored links and retries (bounded attempts).

### 7. PR integration
On a working proposal: create a branch, write the file, and open a GitHub PR.

**Guard (one loop per endpoint):** before starting a loop, check —
1. lock file `<provider>_<endpoint>.lock` exists → a loop is already running → just queue and return 202;
2. an open PR exists (`gh pr list`) → a fix is pending → just queue and return 202.

The loop acquires the lock atomically — `open(path, "x")` fails if the file already exists — and removes it on finish (PR opened or gave up). A lock older than ~10 minutes means a crashed loop left it behind; clear it and proceed.

## Mechanisms in detail

### Webhook ingest

Every webhook either transforms cleanly (200) or is logged as drift and handed to the guard (202).

```mermaid
flowchart TD
    A["POST /webhook/{provider}/{endpoint}"] --> B{"Endpoint known?"}
    B -- no --> Z["404 unknown endpoint"]
    B -- yes --> C["Load + call transform(payload)"]
    C --> D{"Runs without error?"}
    D -- yes --> E["Insert IngestedEvent"]
    E --> F["200 accepted"]
    D -- "no (drift)" --> G["Append drift entry to failed_queue.jsonl"]
    G --> H["Lock / PR guard (sub-flow)"]
    H --> I["202 drift · queued"]
```

- `404` if no transformation file exists for `(provider, endpoint)`.
- On success: insert an `IngestedEvent` row and return `200`.
- On exception (drift): log the error/traceback (it is passed to the drift agent), append an entry (queued_at UTC, provider, endpoint, raw payload, error) as one JSON line to `failed_queue.jsonl`, start the lock/PR guard in the background, and return `202` immediately. The payload is never re-appended — it stays queued until replay after a merge.
- The file needs a simple size cap/rotation so it cannot grow without bound.

### Lock / PR guard

Before starting a loop, prove no other loop or open PR is already handling this endpoint.

> **Why both checks are needed:** The **lock** stops a second loop while the first loop is still running — at that point no PR exists yet, so the PR check cannot see it. The **open-PR check** stops a new loop while a fix PR is waiting for human review. They cover different moments, so both are needed: one loop at a time, one pending fix at a time.

```mermaid
flowchart TD
    A["Drift event for (provider, endpoint)"] --> B{"Open PR exists? (GET /pulls?state=open, label drift)"}
    B -- yes --> E["Return 202 · stay queued"]
    B -- no --> C{"&lt;provider&gt;_&lt;endpoint&gt;.lock exists?"}
    C -- no --> G["Acquire lock atomically: open(path, 'x')"]
    C -- yes --> D{"Lock older than ~10 min?"}
    D -- no --> E
    D -- yes --> H["Clear stale lock (crashed loop)"]
    H --> G
    G --> I{"Acquired?"}
    I -- no --> E
    I -- yes --> J["Run drift agent"]
    J --> K["Release lock on finish → return 202"]
```

- Lock file: `<provider>_<endpoint>.lock`; existence = a loop is running.
- Atomic acquire: `open(path, "x")` fails if the file already exists.
- A lock older than ~10 minutes is a crashed loop's leftover — clear it and re-acquire.
- Lock is released on finish (PR opened or gave up).

> **# to study / explore — file locks across machines:**
> - **Same machine:** `open(path, "x")` is atomic because the kernel's `O_CREAT | O_EXCL` does check-and-create in one step — two local processes racing for the lock, exactly one wins.
> - **Multiple servers:** file locks don't cross hosts — a lock on server A is invisible to server B (and NFS semantics can be unreliable). Alternatives to study: a Redis `SET NX` key, a DB row insert with a unique constraint (first insert wins), or a GitHub-based approach — e.g. only one loop because the open-PR check dedupes across hosts.
> - **Decision for this MVP:** single-process/single-host, so the file lock is sufficient; revisit if the app ever scales out.

> **# to study / explore — draft PR as the lock:**
> Instead of a lock file, create a **draft PR** labeled `evaluating` at loop start; the open-PR check then blocks all other loops.
> - On success: push the fix, mark ready for review, relabel `drift:review`. On give-up: close it.
> - **One mechanism instead of two** — the PR check alone suffices.
> - **Works across multiple hosts** — GitHub is the shared coordination point (solves the multi-server lock problem).
> - **Tradeoffs:** PR churn/history noise; a crashed loop leaves a stale draft PR, so the ~10-min staleness rule is still needed (just on PRs); extra GitHub API calls per loop.
> - **Verdict:** the lock file is fewer moving parts for a single-host MVP; the draft-PR-as-lock wins if the app ever runs on multiple machines.

### Analysis loop (drift agent)

When `transform(payload)` raises, the drift agent runs a bounded loop. **Docs are fetched, not maintained** — each endpoint's config (`endpoint_docs/<provider>_<endpoint>_doc.md`) holds the source links plus a cached snapshot of the provider's schema (the last known good docs). Try the cheap path first; only fetch live docs if that fails.

```mermaid
flowchart TD
    A["Start (lock held)"] --> B["Gather context: error log/traceback, broken payload, current transform, cached docs + links, recent accepted payloads"]
    B --> Q{"Can a transform change plausibly fix this?"}
    Q -- "no / suspicious" --> Q1["Log error · stop loop · release lock"]
    Q -- "yes → drift" --> C["Prompt LLM: write new transform(payload)"]
    C --> D["Verify in isolation (see sub-flow)"]
    D --> E{"Passed?"}
    E -- yes --> I["Open PR (also commits refreshed docs if fetched)"]
    E -- no --> F{"Live docs fetched yet?"}
    F -- no --> G["Fetch live docs from stored links (HTML→text)"]
    G --> C
    F -- yes --> H{"Attempts left (&lt; 3)?"}
    H -- yes --> J["Feed traceback + fresh docs back to LLM"]
    J --> C
    H -- no --> K["Give up · old transform stays · release lock"]
```

1. **Gather context (attempt 1, no fetch)** — the error log/traceback from the failed transform, the broken payload, the current transformation file, the cached docs, and a few recently-accepted payloads (if any).
2. **Validate: can a transform change plausibly fix this?** — the agent reviews the error log and the payload first:
   - **Yes → drift** — the payload schema changed → continue with the fix loop.
   - **No → suspicious / vendor-side issue** — the agent logs the error, stops the loop, keeps the old transformation, releases the lock — no retries, no PR. Examples:
     - empty JSON payload `{}` (vendor config is broken)
     - no recognizable fields at all (random keys, or `{"status": "error", "message": ...}` — their error response, not data)
     - all values `null` / wrong types everywhere (looks like a serialization bug, not a rename)
     - numbers wildly out of range (lat `999`, timestamps in 1970 or 2100)
     - payload clearly for a different event/provider (wrong webhook URL configured)
     - extremely large payload (an HTML page or full dump, not an event)
   - **Internal bug (our code)** — an error outside `transform()` (e.g. DB write, queue append, guard) never reaches the agent: the webhook's `try` covers only the transform + validation, so it raises → 500, not queued, no loop.
3. **Ask the LLM** — *"Here is the broken payload, the current transformation, and the vendor docs. Write a new `transform(payload)` function that converts this payload into the target model."*
4. **Verify in isolation** — write the proposed code to a temp file and execute it against the broken payload in a sandboxed subprocess (no network, no DB). Check: did it run without error, and does the output match `TargetRecord`?
5. **Fetch live docs on failure** — if verification fails and live docs haven't been fetched yet, fetch them from the links stored in the endpoint config (convert HTML → text) and re-prompt with the fresh schema. If the fetch fails (network/rate limit), fall back to the cached docs and continue.
6. **Retry on failure** — if it failed, capture the traceback and send it back: *"Your attempt failed with: `<traceback>`. Fix it and return the corrected function."* Repeat, bounded (e.g. 3 attempts).
7. **Give up gracefully** — after the attempts are exhausted, log it and leave the old transformation in place. The endpoint keeps drifting; the next failing webhook starts a fresh loop.
8. **Self-updating docs** — when the fix PR is created, it also commits the refreshed docs snapshot (if one was fetched) into `endpoint_docs/<provider>_<endpoint>_doc.md`, so local docs never go stale.

**Verification sub-flow:**

```mermaid
flowchart TD
    A["Proposed transform()"] --> B["Write to temp file"]
    B --> C["Execute in sandboxed subprocess on broken payload (no network, no DB)"]
    C --> D{"Runs without error?"}
    D -- no --> E["Capture traceback → back to retry loop"]
    D -- yes --> F["Validate output: TargetRecord.model_validate(result)"]
    F --> G{"Valid?"}
    G -- no --> E
    G -- yes --> H["Verification passed → PR creation"]
```

**Safety:** the LLM's code is only ever executed in an isolated subprocess against the broken payload — never inside the app process, never against anything but sample data. It only becomes real code after a human merges the PR.

#### Sandboxing (item 6.5)

Two separate things to close:

1. **Agent file access** — the LLM only ever sees the text we put in the prompt (broken payload, error log, current transform, cached/fetched docs, recent accepted records). It gets no tools and no filesystem access — it cannot read or touch other files.
2. **Script verification sandbox** — `verify_proposal` runs the proposed code inside **bubblewrap** (`bwrap`): read-only binds for the system dirs, the venv and the project, a tmpfs `/tmp` for the temporary verify files, `--unshare-net` (no network), `--unshare-pid`, `--die-with-parent`. If `bwrap` is not available, fall back to a plain subprocess and log a warning. Tests: isolation checks (e.g. reading `/etc/passwd` fails inside the sandbox, network connect fails).

### PR creation

Once a proposal verifies successfully:

```mermaid
flowchart TD
    A["Verification passed"] --> B["Mint installation token: POST /app/installations/{id}/access_tokens"]
    B --> C["git fetch origin · checkout -b fix-drift-&lt;provider&gt;-&lt;api&gt;-&lt;timestamp&gt;"]
    C --> D["Write new .py into transformations/ (replaces old)"]
    D --> E["git add + commit as bot identity (github-actions[bot])"]
    E --> F["git push https://x-access-token:$TOKEN@github.com/owner/repo HEAD:refs/heads/&lt;branch&gt;"]
    F --> G["POST /repos/{owner}/{repo}/pulls · head=&lt;branch&gt; base=main · label drift"]
    G --> H["PR open → release endpoint lock"]
```

1. **Branch** — `fix-drift-<provider>-<api>-<timestamp>`, e.g. `fix-drift-salesforce-opportunity-20261224T130000Z`.
2. **Write** — the new `.py` into `transformations/`, replacing the old one.
3. **Commit** — as bot identity (`github-actions[bot]`).
4. **Push** — `git push https://x-access-token:$TOKEN@github.com/owner/repo HEAD:refs/heads/<branch>` using the short-lived installation token.
5. **Open the PR** — `POST /repos/{owner}/{repo}/pulls` with `{title, head: <branch>, base: "main", body}`, plus a `drift` label:
   - *Title:* e.g. `fix(salesforce): repair drifted transformation`
   - *Body:* the LLM's summary of what changed, the broken payload, and the old→new diff.
6. **Human** reviews and either merges (the fix goes live) or closes it (old transformation stays).

The app only ever writes to a branch — never to the default branch directly — and nothing takes effect until merge.

### GitHub App (access & permissions)

The app authenticates to GitHub as a GitHub App — a short-lived token scoped to just this repo — so a leaked credential cannot push to `main`.

**Setup:**

1. **Create the GitHub App** — org Settings → Developer settings → GitHub Apps → New.
2. **Set least-privilege permissions** — Repository → Contents: Read & write, Pull requests: Read & write, Metadata: Read (mandatory). No Actions, Issues, or Admin.
3. **Install the App** — App page → Install App → pick the account/org → *Only select repositories* → this repo → Install. Note the **installation ID** (URL after install, or `GET /app/installations`).
4. **Store App ID, private key, installation ID** in env vars / secret manager — never in the repo.
5. **At runtime** — sign an app JWT → `POST https://api.github.com/app/installations/{installation_id}/access_tokens` (header `Authorization: Bearer <app JWT>`) → use the returned `ghs_...` token for git push and the PR API.

**Branch protection (enforces the boundary):**

6. Protect `main`: require a pull request before merging (1 approval), disallow direct pushes, keep the app outside the bypass list.
7. Enable *automatically delete head branches*.

The same token is used for the guard's open-PR check: `GET /repos/{owner}/{repo}/pulls?state=open`, filtered by branch prefix or the `drift` label.

### Replay after merge

When a fix PR is merged, the server is restarted (so the new transformation module is loaded), and the queued entries in `failed_queue.jsonl` are replayed: each entry's `payload` is run through the new transformation, and on success is inserted as an `IngestedEvent` and its line removed from the queue. This is a small script (or a manual step) — not a background worker. Payloads that still fail stay queued.

```mermaid
flowchart TD
    A["Human merges PR"] --> B["GitHub sends PR-merge webhook to app"]
    B --> C{"merged == true?"}
    C -- no --> Z["Ignore (closed without merge)"]
    C -- yes --> D["Run replay for (provider, endpoint)"]
    D --> E["Read failed_queue.jsonl line by line"]
    E --> F{"transform(payload) succeeds?"}
    F -- yes --> G["Insert IngestedEvent"]
    F -- no --> H["Keep line"]
    G --> I["Rewrite file: drop succeeded, keep failed + lines appended during replay"]
    H --> I
    I --> J["Report replay summary"]
```

### Human review

Approval and rejection happen on GitHub, never through the API.

```mermaid
flowchart TD
    A["PR opened with drift label"] --> B["Human reviews summary, payload, old→new diff"]
    B --> C{"Decision"}
    C -- "request changes" --> B
    C -- merge --> D["Default branch updated"]
    D --> E["PR-merge webhook fires → replay"]
    E --> F["Queued payloads replayed (sub-flow)"]
    C -- close --> G["Branch deleted · old transform stays"]
    G --> H["Payloads stay in failed_queue.jsonl"]
```

## APIs

| Method | Path | Purpose |
|---|---|---|
| `POST` | `/webhook/{provider}/{endpoint}` | Ingest a vendor payload |

Responses are status codes only (no body):
- `200` accepted
- `202` drift — payload queued in `failed_queue.jsonl`; replayed when the fix merges
- `400` malformed request body
- `404` unknown endpoint

Approval and rejection happen on GitHub (review/merge), not through the API.

**Status code semantics:** drift returns **202** (not a 5xx) because recovery is owned locally — the payload is saved to `failed_queue.jsonl` and replayed after the fix merges. This deliberately avoids depending on provider retry behavior: not all vendors retry, and retry windows vary, so the app controls recovery regardless of what the provider does. Returning 2xx also means no duplicate deliveries from resends.

## Schema models

**Transformation contract** — every transformation file exposes:

```python
transform(payload: dict) -> dict
```

**Target model** — the business vocabulary every transform must produce (`target_record.py`):

```python
from datetime import datetime, timezone

from pydantic import BaseModel, Field, field_validator


class TargetRecord(BaseModel):
    species: str  # scientific name, e.g. "Turdus merula"
    latitude: float = Field(ge=-90, le=90)
    longitude: float = Field(ge=-180, le=180)
    observed_at: datetime  # normalized to UTC
    source: str  # provider name

    common_name: str | None = None
    confidence: float | None = Field(default=None, ge=0, le=1)
    source_url: str | None = None

    @field_validator("observed_at")
    @classmethod
    def _to_utc(cls, value: datetime) -> datetime:
        if value.tzinfo is None:
            return value.replace(tzinfo=timezone.utc)
        return value.astimezone(timezone.utc)
```

**IngestedEvent** — one row per accepted webhook (`models.py`):

```python
from datetime import datetime, timezone

from sqlalchemy import JSON, Column, DateTime, Float, ForeignKey, Integer, String
from sqlalchemy.orm import declarative_base, relationship
from sqlalchemy.types import TypeDecorator

Base = declarative_base()


def utcnow() -> datetime:
    return datetime.now(timezone.utc)


class UTCDateTime(TypeDecorator):
    """A DateTime column that always stores and returns UTC.

    SQLite has no native timezone support, so a plain ``DateTime(timezone=True)``
    silently drops the tzinfo and comes back naive. This decorator converts
    values to UTC on the way in and re-attaches UTC on the way out.

    The two methods below are overridden hooks from ``TypeDecorator``;
    SQLAlchemy calls them automatically — never call them directly:

    * ``process_bind_param`` — runs when a Python datetime is sent to the DB
      (INSERT/UPDATE binds, query filters), normalizing it to UTC.
    * ``process_result_value`` — runs when a DB value is loaded back into
      Python (SELECT), re-attaching the UTC tzinfo.

    They only apply to reads/writes through a ``UTCDateTime`` column in the
    ORM — not to raw SQL or ``sqlite3`` calls.
    """

    impl = DateTime(timezone=True)
    cache_ok = True

    def process_bind_param(self, value, dialect):
        if value is None:
            return None
        if value.tzinfo is None:
            value = value.replace(tzinfo=timezone.utc)
        return value.astimezone(timezone.utc)

    def process_result_value(self, value, dialect):
        if value is not None and value.tzinfo is None:
            return value.replace(tzinfo=timezone.utc)
        return value


class IngestedEvent(Base):
    __tablename__ = "ingested_event"

    id = Column(Integer, primary_key=True)
    provider = Column(String, nullable=False)  # e.g. "birdnetpi"
    endpoint_url = Column(String, nullable=False)  # e.g. "/webhook/birdnetpi/detection"
    received_at = Column(UTCDateTime, default=utcnow)  # when the webhook arrived
    fields = Column(JSON, nullable=False)  # transformed business fields
    created_at = Column(UTCDateTime, default=utcnow, nullable=False)
    updated_at = Column(UTCDateTime, default=utcnow, onupdate=utcnow, nullable=False)

    bird_data = relationship("BirdData", back_populates="event")
```

**BirdData** — structured storage of the `TargetRecord` fields, linked to its parent event by FK (`models.py`):

```python
class BirdData(Base):
    __tablename__ = "bird_data"

    id = Column(Integer, primary_key=True)
    # FK to the parent event.
    ingested_event_id = Column(Integer, ForeignKey("ingested_event.id"), nullable=False)

    species = Column(String, nullable=False)  # scientific name, e.g. "Turdus merula"
    latitude = Column(Float, nullable=False)  # WGS84 latitude, degrees
    longitude = Column(Float, nullable=False)  # WGS84 longitude, degrees
    observed_at = Column(
        UTCDateTime, nullable=False
    )  # when the bird was observed (UTC)
    source = Column(String, nullable=False)  # provider name, e.g. "birdnetpi"

    common_name = Column(String, nullable=True)  # e.g. "Common Blackbird"
    confidence = Column(Float, nullable=True)  # detection confidence, 0–1
    source_url = Column(String, nullable=True)  # link to the original record

    created_at = Column(UTCDateTime, default=utcnow, nullable=False)
    updated_at = Column(UTCDateTime, default=utcnow, onupdate=utcnow, nullable=False)

    event = relationship("IngestedEvent", back_populates="bird_data")
```

## Project layout

Flat — no subfolders except `transformations/`, `migrations/`, `endpoint_docs/` and `tests/`. Naming standard: `<provider>_<endpoint>.py` inside `transformations/`, `<provider>_<endpoint>_doc.md` inside `endpoint_docs/`.

```
main.py                       # FastAPI app + webhook route + merge webhook route
transform_runner.py           # loads + calls the right transformation file
guard.py                      # lock / PR guard (one loop, one pending fix per endpoint)
drift_analysis/               # drift agent package
drift_analysis/__init__.py    # exports run_drift_agent
drift_analysis/core.py        # classify, propose, verify, main loop
drift_analysis/prompts.py     # all LLM prompts
drift_analysis/utils.py       # paths, LLM client, docs fetch, helpers
github_pr.py                  # GitHub branch/PR creation
replay_failures.py            # replay the failed queue after merge
target_record.py              # TargetRecord
models.py                     # IngestedEvent + BirdData (SQLite)
alembic.ini                   # Alembic config
migrations/                   # Alembic migrations (schema created/upgraded here)
failed_queue.jsonl            # failed payload queue
drift_resolver.db                   # SQLite — accepted events
<provider>_<endpoint>.lock    # per-endpoint loop lock (runtime)
requirements.txt
.env.example
.gitignore
transformations/
  __init__.py
  inaturalist_observation.py      # transformation
  gbif_occurrence.py              # transformation
  xenocanto_recording.py          # transformation
  birdnetpi_detection.py          # transformation
endpoint_docs/
  inaturalist_observation_doc.md  # vendor docs (links + cached snapshot)
  gbif_occurrence_doc.md          # vendor docs
  xenocanto_recording_doc.md      # vendor docs
  birdnetpi_detection_doc.md      # vendor docs
tests/
  conftest.py                    # shared: sys.path + test isolation
  unit/                          # unit tests (fakes for LLM/GitHub)
    test_models.py
    test_transformations.py
    test_guard.py
    test_agent.py
    test_pr.py
  integration/                   # in-process integration tests (TestClient)
    test_ingest.py
    test_replay.py
    test_end_to_end.py          # drift -> agent -> PR -> replay (faked LLM/GitHub)
  conftest.py                    # shared: sys.path + test isolation
  unit/                          # unit tests (fakes for LLM/GitHub)
    test_models.py
    test_transformations.py
    test_guard.py
    test_agent.py
    test_pr.py
  integration/                   # in-process integration tests (TestClient)
    test_ingest.py
    test_replay.py
    test_end_to_end.py          # drift -> agent -> PR -> replay (faked LLM/GitHub)
```

## Build order

1. **Scaffold** — flat files, `requirements.txt`, `.env.example`, `.gitignore`
2. **Schema models** — `target_record.py` (`TargetRecord`), `models.py` (`IngestedEvent`)
3. **Transformations** — 4 provider files + `transform_runner.py`
4. **Webhook ingest** — `main.py` (FastAPI), SQLite store, `failed_queue.jsonl`
5. **Lock / PR guard** — lock files, open-PR check
6. **Drift agent** — LLM loop, verification, docs fetch fallback
6.5 **Sandboxing** — (1) AI agent only sees prompt text, no file access; (2) `verify_proposal` runs in bubblewrap (read-only binds, tmpfs `/tmp`, `--unshare-net`, `--die-with-parent`), fallback + warning, isolation tests
7. **PR creation** — `github_pr.py` (branch/commit/push/PR)
8. **Replay** — `replay_failures.py` + merge webhook route
9. **Tests** — payload fixtures + the case set

## Future iterations

Deferred improvements and open possibilities — none of these block the MVP.

1. **Drift exception allowlist** — today any `Exception` during `transform()` is drift. Later: catch only the known mapping error types (`KeyError`, `TypeError`, `ValueError`, `AttributeError`, `IndexError`, `ValidationError`) and let unexpected exceptions log + 500 instead of queueing, so unrelated bugs aren't mistaken for drift.
2. **Pluggable TargetRecord** — select the target model via config; the bird model ships as the default.
3. **Multi-host locks** — the file lock works only on one machine. If the app runs on multiple servers: Redis `SET NX`, a DB unique insert, or the draft-PR-as-lock (see the "# to study / explore" notes under Lock / PR guard).
4. **Failed queue cap/rotation** — bound `failed_queue.jsonl` growth with a size cap/rotation.
5. **Payload dedupe** — identical payloads currently append twice; dedupe by provider event id later.
6. **Live provider senders** — today the tests simulate webhook payloads; swap in live providers later without changing the ingest contract.
7. ~~**Merge trigger**~~ — decided: manual script (`replay_failures.py`).

## Design decisions to make

1. ~~**When a merge takes effect**~~ — **decided:** transformation modules are loaded at startup; a merged PR takes effect after the server is restarted.
2. ~~**Output validation**~~ — **decided:** `transform()` output is validated with `TargetRecord.model_validate()`; a validation failure counts as drift.
3. ~~**Merge trigger for replay**~~ — **decided:** manual script (`python replay_failures.py`) after merge + restart.
