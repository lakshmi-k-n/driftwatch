"""Xeno-canto recording → TargetRecord fields.

Vendor docs snapshot: ``endpoint_docs/xenocanto_recording_doc.md``.

Provider drift: ``q`` may now arrive as a numeric quality grade (1-5,
where 1 is best) instead of a letter grade (A-E).
"""

# Xeno-canto quality grade -> confidence fraction (0-1).
LETTER_QUALITY_TO_CONFIDENCE = {
    "A": 1.0,
    "B": 0.8,
    "C": 0.6,
    "D": 0.4,
    "E": 0.2,
}

# Numeric quality grades after provider schema drift.
# 1 is treated as the best grade (A-equivalent), 5 as the worst (E-equivalent).
NUMERIC_QUALITY_TO_CONFIDENCE = {
    1: 1.0,
    2: 0.8,
    3: 0.6,
    4: 0.4,
    5: 0.2,
}


def _quality_to_confidence(quality):
    """Map letter or numeric vendor quality to a confidence fraction."""
    if quality is None:
        return None

    if isinstance(quality, str):
        normalized = quality.strip().upper()
        if normalized in LETTER_QUALITY_TO_CONFIDENCE:
            return LETTER_QUALITY_TO_CONFIDENCE[normalized]
        try:
            quality = float(normalized)
        except (TypeError, ValueError):
            return None

    if isinstance(quality, bool):
        return None

    if isinstance(quality, (int, float)):
        numeric = int(quality) if float(quality).is_integer() else quality
        return NUMERIC_QUALITY_TO_CONFIDENCE.get(numeric)

    return None


def transform(payload: dict) -> dict:
    """Convert a Xeno-canto recording payload into TargetRecord fields."""
    confidence = _quality_to_confidence(payload.get("q"))

    date_str = str(payload["date"])
    time_str = str(payload.get("time") or "00:00")
    if len(time_str) == 5:
        time_str += ":00"
    observed_at = f"{date_str}T{time_str}+00:00"

    return {
        "species": f"{payload['gen']} {payload['sp']}",
        "common_name": payload.get("en"),
        "latitude": float(payload["lat"]),
        "longitude": float(payload["lng"]),
        "observed_at": observed_at,
        "source": "xenocanto",
        "confidence": confidence,
        "source_url": payload.get("url"),
    }