"""GBIF occurrence → TargetRecord fields.

Vendor docs snapshot: ``endpoint_docs/gbif_occurrence_doc.md``.
"""


def transform(payload: dict) -> dict:
    """Convert a GBIF occurrence payload into TargetRecord fields."""
    # scientificName may include authorship ("Turdus merula Linnaeus, 1758");
    # keep only the binomial (first two words).
    binomial = " ".join(payload["scientificName"].split()[:2])

    return {
        "species": binomial,                                              # scientific name
        "common_name": payload.get("vernacularName"),                    # optional
        "latitude": payload["decimalLatitude"],                          # WGS84 decimal degrees
        "longitude": payload["decimalLongitude"],                        # WGS84 decimal degrees
        "observed_at": payload["eventDate"],                             # ISO date/datetime
        "source": "gbif",
        "confidence": None,                                               # GBIF has no confidence score
        "source_url": f"https://www.gbif.org/occurrence/{payload['key']}",
    }
