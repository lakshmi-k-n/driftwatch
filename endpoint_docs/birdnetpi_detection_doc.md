# BirdNET-Pi detection — vendor docs (cached snapshot)

Sources (fetch live versions on drift):
- https://github.com/mcguirepr89/BirdNET-Pi
- https://github.com/mcguirepr89/BirdNET-Pi/blob/main/scripts/server.py
- https://github.com/mcguirepr89/BirdNET-Pi/blob/main/birdnet.conf-defaults

Observed payload: one detection notification pushed by BirdNET-Pi via an Apprise JSON
notification body template.

## Payload fields

| Field | Type | Notes |
|---|---|---|
| `Common_Name` | string | e.g. `Common Blackbird` |
| `Scientific_Name` | string | e.g. `Turdus merula` |
| `Confidence_Score` | string | fraction 0–1 as text, e.g. `"0.8049"` |
| `Date` | string | `YYYY-MM-DD` |
| `Time` | string | `HH:MM:SS` |
| `Latitude` | string | decimal degrees as text |
| `Longitude` | string | decimal degrees as text |
| `link` | string | link to the detection audio page (optional) |
| `Minimum_Confidence` | string | detection threshold (optional) |
| `Week` | string | week number (optional) |
| `Sigmoid_Sensitivity` | string | model setting (optional) |
| `Overlap` | string | model setting (optional) |
| `Image` | string | species image URL (optional) |

## Example payload

```json
{
  "Common_Name": "Common Blackbird",
  "Scientific_Name": "Turdus merula",
  "Confidence_Score": "0.8049",
  "Date": "2026-05-01",
  "Time": "08:30:00",
  "Latitude": "43.62",
  "Longitude": "5.28",
  "link": "http://birdnetpi.local/123"
}
```

## Mapping to TargetRecord

- `species` ← `Scientific_Name`
- `common_name` ← `Common_Name`
- `latitude` / `longitude` ← `float(Latitude)` / `float(Longitude)`
- `observed_at` ← `Date` + `Time` (UTC)
- `source` ← `"birdnetpi"`
- `confidence` ← `float(Confidence_Score)` (0–1 fraction)
- `source_url` ← `link`

## Drift hints

- Numbers arrive as strings (confidence, lat, lon); convert explicitly.
- The template is user-configurable in BirdNET-Pi, so field names and casing can vary.
