"""BirdNET-Pi detection → TargetRecord fields.

Vendor docs snapshot: ``endpoint_docs/birdnetpi_detection_doc.md``.
"""


def transform(payload: dict) -> dict:
    """Convert a BirdNET-Pi Apprise JSON detection payload into TargetRecord fields."""
    return {
        "species": payload["Scientific_Name"],
        "common_name": payload.get("Common_Name"),
        "latitude": float(payload["Latitude"]),                          # arrives as a string
        "longitude": float(payload["Longitude"]),                        # arrives as a string
        "observed_at": f"{payload['Date']}T{payload['Time']}Z",          # date + time, UTC
        "source": "birdnetpi",
        "confidence": float(payload["Confidence_Score"]),                # arrives as a string (0-1)
        "source_url": payload.get("link"),
    }
