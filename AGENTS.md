# Project instructions

## Naming
- Use explicit helper/factory names that include the model name — e.g. `make_target_record_payload()`, `make_bird_data_row()`, `make_ingested_event_kwargs()`. Never generic names like `make_record()` — models will grow more fields, so the name must say which model it builds.
