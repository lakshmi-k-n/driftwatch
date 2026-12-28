"""BirdNET-Pi detection → TargetRecord fields.

Vendor docs snapshot: ``endpoint_docs/birdnetpi_detection_doc.md``.

The Apprise JSON notification template is user-configurable, and the provider
changed its payload keys from Pascal_Snake_Case to lowercase snake_case. This
transformation normalizes keys case-insensitively and accepts common aliases.
"""

from datetime import datetime, timezone


def _normalize(payload: dict) -> dict:
    return {
        str(key).strip().lower(): value
        for key, value in payload.items()
        if key is not None
    }


def _pick(data: dict, *keys):
    for key in keys:
        if key in data and data[key] is not None:
            value = data[key]
            if isinstance(value, str) and value.strip() == "":
                continue
            return value
    return None


def _as_float(value, field_name: str) -> float:
    if value is None:
        raise ValueError(f"Missing required field: {field_name}")
    if isinstance(value, str):
        value = value.strip()
        if value == "":
            raise ValueError(f"Empty required field: {field_name}")
    return float(value)


def _parse_confidence(value):
    if value is None:
        return None
    if isinstance(value, str):
        text = value.strip()
        if text == "":
            return None
        if text.endswith("%"):
            number = float(text[:-1].strip()) / 100.0
        else:
            number = float(text)
    else:
        number = float(value)

    # Some user templates emit percentages such as "80.49".
    if 1.0 < number <= 100.0:
        number /= 100.0

    if not (0.0 <= number <= 1.0):
        raise ValueError(f"Confidence outside 0..1 range: {number}")
    return number


def _parse_datetime(date_value, time_value) -> str:
    if date_value is None:
        raise ValueError("Missing required field: date")

    date_text = str(date_value).strip()
    time_text = str(time_value).strip() if time_value is not None else ""

    if not date_text:
        raise ValueError("Empty required field: date")

    combined = date_text
    if time_text:
        if "T" not in date_text and " " not in date_text:
            combined = f"{date_text}T{time_text}"
        else:
            combined = f"{date_text} {time_text}"

    if combined.endswith("Z") or combined.endswith("z"):
        combined = combined[:-1] + "+00:00"

    dt = datetime.fromisoformat(combined)

    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=timezone.utc)
    else:
        dt = dt.astimezone(timezone.utc)

    return dt.isoformat()


def transform(payload: dict) -> dict:
    """Convert a BirdNET-Pi Apprise JSON detection payload into TargetRecord fields."""
    data = _normalize(payload)

    species = _pick(
        data,
        "scientific_name",
        "species",
        "sci_name",
        "scientificname",
        "taxon",
    )
    if species is None:
        raise KeyError("scientific_name")
    species = str(species).strip()

    common_name = _pick(
        data,
        "common_name",
        "commonname",
        "common",
        "vernacular_name",
    )
    if common_name is not None:
        common_name = str(common_name).strip() or None

    latitude_value = _pick(data, "latitude", "lat")
    longitude_value = _pick(data, "longitude", "lon", "lng", "long")

    latitude = _as_float(latitude_value, "latitude")
    longitude = _as_float(longitude_value, "longitude")

    if not (-90.0 <= latitude <= 90.0):
        raise ValueError(f"Latitude outside -90..90 range: {latitude}")
    if not (-180.0 <= longitude <= 180.0):
        raise ValueError(f"Longitude outside -180..180 range: {longitude}")

    # Prefer an explicit full timestamp when present; otherwise date + time.
    observed_value = _pick(
        data,
        "observed_at",
        "observed",
        "timestamp",
        "datetime",
    )
    date_value = _pick(data, "date", "detection_date", "observed_date")
    time_value = _pick(data, "time", "detection_time", "observed_time")

    if observed_value is not None:
        observed_at = _parse_datetime(observed_value, None)
    else:
        observed_at = _parse_datetime(date_value, time_value)

    confidence_value = _pick(
        data,
        "confidence_score",
        "confidence",
        "score",
        "certainty",
    )
    confidence = _parse_confidence(confidence_value)

    source_url = _pick(data, "link", "source_url", "url", "uri")
    if source_url is not None:
        source_url = str(source_url).strip() or None

    return {
        "species": species,
        "latitude": latitude,
        "longitude": longitude,
        "observed_at": observed_at,
        "source": "birdnetpi",
        "common_name": common_name,
        "confidence": confidence,
        "source_url": source_url,
    }