# Xeno-canto recording — vendor docs (cached snapshot)

Sources (fetch live versions on drift):
- https://xeno-canto.org/api/2/recordings
- https://xeno-canto.org/explore/api

Observed payload: one recording object from `recordings`.

## Payload fields

| Field | Type | Notes |
|---|---|---|
| `id` | string | recording id |
| `gen` | string | genus, e.g. `Turdus` |
| `sp` | string | specific epithet, e.g. `merula` |
| `en` | string | English/common name (may be absent) |
| `rec` | string | recordist |
| `lat` | string | latitude as string, decimal degrees |
| `lng` | string | longitude as string, decimal degrees |
| `date` | string | `YYYY-MM-DD` |
| `time` | string | `HH:MM` |
| `type` | string | e.g. `song`, `call` |
| `q` | string | quality grade: `A`–`E` |
| `url` | string | `https://xeno-canto.org/<id>` |

## Example payload

```json
{
  "id": "123456",
  "gen": "Turdus",
  "sp": "merula",
  "en": "Common Blackbird",
  "rec": "John Doe",
  "lat": "52.0907",
  "lng": "5.1214",
  "date": "2026-03-15",
  "time": "06:45",
  "type": "song",
  "q": "A",
  "url": "https://xeno-canto.org/123456"
}
```

## Mapping to TargetRecord

- `species` ← `"<gen> <sp>"` (e.g. `Turdus merula`)
- `common_name` ← `en`
- `latitude` / `longitude` ← `float(lat)` / `float(lng)` (they arrive as strings)
- `observed_at` ← `date` + `time` (UTC)
- `source` ← `"xenocanto"`
- `confidence` ← quality grade mapped to a fraction: `A`→1.0, `B`→0.8, `C`→0.6, `D`→0.4, `E`→0.2, else `None`
- `source_url` ← `url`

## Drift hints

- Coordinates and quality are strings.
- `q` grades are letters; a numeric quality would be a schema change.
