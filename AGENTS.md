# Project instructions

## Naming
- Use explicit helper/factory names that include the model name — e.g. `make_target_record_payload()`, `make_bird_data_row()`, `make_ingested_event_kwargs()`. Never generic names like `make_record()` — models will grow more fields, so the name must say which model it builds.
- Never give generic names to anything (venvs, files, functions, variables) — the name must say what it is and what it is for in this project's context (e.g. `self-healing-webhook-pipeline-v2-venv`, not `.venv`).

## Contain blast radius
- Write code so the blast radius of a possible bug is contained: catch errors narrowly and only around the specific operation at risk (e.g. the `transform()` call), not around unrelated code. Everything else should fail loudly.
- Validate inputs at the boundary; keep side effects (DB writes, file appends) outside error handlers that would otherwise swallow them.

## Commit messages
- Conventional Commits with a required scope: `type(scope): summary` — e.g. `feat(ingest): add webhook endpoint`, `test(models): add creation tests`.
- Allowed types: feat, fix, docs, test, refactor, chore, build.
- Scopes: models, transformations, runner, ingest, guard, agent, pr, replay, tests, docs, scaffold, collections, deps.
- One concern per commit; imperative mood; subject ≤ 72 chars.
