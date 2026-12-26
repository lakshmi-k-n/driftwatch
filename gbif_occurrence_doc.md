# GBIF occurrence — vendor docs (cached snapshot)

Sources (fetch live versions on drift):
- https://api.gbif.org/v1/occurrence/search
- https://techdocs.gbif.org/en/openapi/v1/occurrence

Observed payload: one occurrence record from the Occurrence API.

## Payload fields

| Field | Type | Notes |
|---|---|---|
| `key` | int | GBIF occurrence key |
| `scientificName` | string | may include author, e.g. `Turdus merula Linnaeus, 1758` |
| `vernacularName` | string | optional common name |
| `decimalLatitude` | float | WGS84 decimal degrees |
| `decimalLongitude` | float | WGS84 decimal degrees |
| `eventDate` | string | ISO 8601, e.g. `2026-04-12` or `2026-04-12T08:30:00Z` |
| `occurrenceStatus` | string | `PRESENT` \| `ABSENT` |
| `datasetKey` | string | UUID of source dataset |
| `basisOfRecord` | string | e.g. `HUMAN_OBSERVATION` |
| `species` | string | optional binomial |
| `genus` | string | optional |

## Example payload

```json
{
  "key": 4400123456,
  "scientificName": "Turdus merula Linnaeus, 1758",
  "vernacularName": "Eurasian Blackbird",
  "decimalLatitude": 51.5074,
  "decimalLongitude": -0.1278,
  "eventDate": "2026-04-12",
  "occurrenceStatus": "PRESENT",
  "datasetKey": "4fa7b334-ce0d-4e88-aaae-2e0c138d049e",
  "basisOfRecord": "HUMAN_OBSERVATION"
}
```

## Mapping to TargetRecord

- `species` ← `scientificName` with the author suffix stripped (keep binomial)
- `common_name` ← `vernacularName` (optional)
- `latitude` / `longitude` ← `decimalLatitude` / `decimalLongitude`
- `observed_at` ← `eventDate` (UTC)
- `source` ← `"gbif"`
- `confidence` ← not provided (`None`)
- `source_url` ← `https://www.gbif.org/occurrence/<key>`

## Drift hints

- `eventDate` may be a range object `{"gte": ..., "lte": ...}` in some responses.
- `scientificName` includes authorship; don't store the author in `species`.
