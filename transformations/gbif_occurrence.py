"""GBIF occurrence → TargetRecord fields.

Tolerates the provider's payload drift: decimalLatitude/decimalLongitude
may arrive as latitude/longitude, and eventDate may be a range object.
"""

from datetime import datetime, timezone


def _iso_utc(value):
    """Normalize a date/datetime/range value to an ISO-8601 UTC string."""
    if isinstance(value, dict):
        value = value.get("gte") or value.get("lte") or value.get("value")
    if value is None:
        return None

    # Epoch timestamps (seconds or milliseconds).
    if isinstance(value, (int, float)) and not isinstance(value, bool):
        seconds = value / 1000.0 if value > 1e12 else float(value)
        return datetime.fromtimestamp(seconds, tz=timezone.utc).isoformat()

    text = str(value).strip()
    if not text:
        return None

    normalized = text[:-1] + "+00:00" if text.endswith("Z") else text
    try:
        dt = datetime.fromisoformat(normalized)
    except ValueError:
        # Last-resort: return the original text rather than crashing.
        return text

    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=timezone.utc)
    else:
        dt = dt.astimezone(timezone.utc)
    return dt.isoformat()


def _coord(payload, decimal_key, plain_key):
    value = payload.get(decimal_key)
    if value is None:
        value = payload.get(plain_key)
    if value is None:
        raise KeyError(decimal_key)
    return float(value)


def transform(payload: dict) -> dict:
    """Convert a GBIF occurrence payload into TargetRecord fields."""
    raw_name = (
        payload.get("scientificName")
        or payload.get("species")
        or payload.get("genus")
    )
    if not raw_name:
        raise KeyError("scientificName")

    # scientificName may include authorship ("Turdus merula Linnaeus, 1758");
    # keep only the binomial (first two words).
    binomial = " ".join(str(raw_name).split()[:2])

    common_name = payload.get("vernacularName") or payload.get("commonName")
    if common_name is not None:
        common_name = str(common_name).strip() or None

    key = payload.get("key")
    source_url = (
        f"https://www.gbif.org/occurrence/{key}"
        if key not in (None, "")
        else None
    )

    confidence = payload.get("confidence")
    if confidence is not None:
        try:
            confidence = max(0.0, min(1.0, float(confidence)))
        except (TypeError, ValueError):
            confidence = None

    return {
        "species": binomial,
        "common_name": common_name,
        "latitude": _coord(payload, "decimalLatitude", "latitude"),
        "longitude": _coord(payload, "decimalLongitude", "longitude"),
        "observed_at": _iso_utc(payload.get("eventDate")),
        "source": "gbif",
        "confidence": confidence,
        "source_url": source_url,
    }