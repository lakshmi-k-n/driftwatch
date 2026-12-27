"""Loads and calls the transformation file for a (provider, endpoint) pair.

Transformation modules are imported statically and mapped explicitly below.
Modules are imported once at startup; by design, a merged fix takes effect
only after the server is restarted.
"""

from transformations import (
    birdnetpi_detection,
    gbif_occurrence,
    inaturalist_observation,
    xenocanto_recording,
)


class UnknownEndpointError(LookupError):
    """No transformation file exists for this (provider, endpoint)."""


# (provider, endpoint) -> transformation module.
# Add a new entry here when adding a provider endpoint.
TRANSFORMATION_MODULES = {
    ("inaturalist", "observation"): inaturalist_observation,
    ("gbif", "occurrence"): gbif_occurrence,
    ("xenocanto", "recording"): xenocanto_recording,
    ("birdnetpi", "detection"): birdnetpi_detection,
}


def load_transformation_module(provider: str, endpoint: str):
    """Return the transformation module registered for (provider, endpoint).

    Raises ``UnknownEndpointError`` when the pair has no transformation.
    """
    try:
        return TRANSFORMATION_MODULES[(provider, endpoint)]
    except KeyError:
        raise UnknownEndpointError(f"{provider}_{endpoint}") from None


def run_transformation(provider: str, endpoint: str, payload: dict) -> dict:
    """Call ``transform(payload)`` from the matching transformation module.

    Exceptions raised by ``transform()`` propagate to the caller — the webhook
    handler treats them as drift.
    """
    module = load_transformation_module(provider, endpoint)
    return module.transform(payload)
