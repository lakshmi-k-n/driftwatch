"""iNaturalist observation → TargetRecord fields.

Vendor docs snapshot: ``endpoint_docs/inaturalist_observation_doc.md``.
"""


def transform(payload: dict) -> dict:
    """Convert an iNaturalist observation payload into TargetRecord fields."""
    taxon = payload.get("taxon") or {}

    # Prefer the full timestamp; fall back to the date-only field.
    observed_at = payload.get("time_observed_at") or payload["observed_on"]

    return {
        "species": taxon["name"],                                         # scientific name
        "common_name": taxon.get("preferred_common_name") or payload.get("species_guess"),
        "latitude": payload["latitude"],                                  # WGS84 decimal degrees
        "longitude": payload["longitude"],                                # WGS84 decimal degrees
        "observed_at": observed_at,                                       # ISO date/datetime
        "source": "inaturalist",
        "confidence": None,                                               # iNaturalist has no confidence score
        "source_url": payload.get("uri"),
    }
