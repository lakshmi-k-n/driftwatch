"""Xeno-canto recording → TargetRecord fields.

Vendor docs snapshot: ``endpoint_docs/xenocanto_recording_doc.md``.
"""

# Xeno-canto quality grade -> confidence fraction (0-1).
QUALITY_TO_CONFIDENCE = {
    "A": 1.0,
    "B": 0.8,
    "C": 0.6,
    "D": 0.4,
    "E": 0.2,
}


def transform(payload: dict) -> dict:
    """Convert a Xeno-canto recording payload into TargetRecord fields."""
    quality = payload.get("q")                                            # letter grade or None
    confidence = QUALITY_TO_CONFIDENCE.get(quality)
    if quality is not None and confidence is None:
        # Unknown grade (e.g. a numeric quality) — treat as drift.
        raise ValueError(f"unknown quality grade: {quality!r}")

    return {
        "species": f"{payload['gen']} {payload['sp']}",                   # genus + specific epithet
        "common_name": payload.get("en"),                                 # optional
        "latitude": float(payload["lat"]),                                # arrives as a string
        "longitude": float(payload["lng"]),                               # arrives as a string
        "observed_at": f"{payload['date']}T{payload['time']}:00",         # date + time
        "source": "xenocanto",
        "confidence": confidence,
        "source_url": payload.get("url"),
    }
