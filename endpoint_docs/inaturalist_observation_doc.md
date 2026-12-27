# iNaturalist observation — vendor docs (cached snapshot)

Sources (fetch live versions on drift):
- https://api.inaturalist.org/v1/observations
- https://www.inaturalist.org/pages/api+reference
- https://api.inaturalist.org/v1/docs/

Observed payload: one bird observation record from `GET /v1/observations`.

## Payload fields

| Field | Type | Notes |
|---|---|---|
| `id` | int | observation id |
| `species_guess` | string | free-text common name |
| `observed_on` | string | date, `YYYY-MM-DD` |
| `time_observed_at` | string | optional ISO 8601 datetime |
| `latitude` | float | WGS84 decimal degrees |
| `longitude` | float | WGS84 decimal degrees |
| `taxon.name` | string | scientific name, e.g. `Turdus merula` |
| `taxon.rank` | string | e.g. `species` |
| `taxon.preferred_common_name` | string | common name (may be absent) |
| `uri` | string | observation URL |
| `quality_grade` | string | `research` \| `needs_id` \| `casual` |

## Example payload

```json
{
  "id": 12345678,
  "species_guess": "Eurasian Blackbird",
  "observed_on": "2026-05-01",
  "latitude": 43.62,
  "longitude": 5.28,
  "taxon": {"name": "Turdus merula", "rank": "species", "preferred_common_name": "Eurasian Blackbird"},
  "uri": "https://www.inaturalist.org/observations/12345678",
  "quality_grade": "research"
}
```

## Mapping to TargetRecord

- `species` ← `taxon.name`
- `common_name` ← `taxon.preferred_common_name` or `species_guess`
- `latitude` / `longitude` ← numeric fields
- `observed_at` ← `time_observed_at` if present, else `observed_on` (date at 00:00 UTC)
- `source` ← `"inaturalist"`
- `confidence` ← not provided (`None`)
- `source_url` ← `uri`

## Drift hints

- `observed_on` is a date-only string; `observed_at` must stay UTC.
- `taxon` may be missing if the observation is unidentified.
