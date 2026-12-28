"""Unit tests for the four provider transformation files.

Each provider gets:
- valid payload -> expected TargetRecord fields
- optional-field handling
- drift variants -> transform error or TargetRecord validation error
"""

from datetime import UTC, datetime

import pytest
from pydantic import ValidationError

from target_record import TargetRecord
from transformations import (
    birdnetpi_detection,
    gbif_occurrence,
    inaturalist_observation,
    xenocanto_recording,
)

# --------------------------------------------------------------------------
# Payload helpers (one per provider, named after the provider payload)
# --------------------------------------------------------------------------


def make_inaturalist_observation_payload(**overrides) -> dict:
    """A valid iNaturalist observation payload, with optional overrides."""
    data = {
        "id": 12345678,
        "species_guess": "Eurasian Blackbird",
        "observed_on": "2026-05-01",
        "latitude": 43.62,
        "longitude": 5.28,
        "taxon": {
            "name": "Turdus merula",
            "rank": "species",
            "preferred_common_name": "Eurasian Blackbird",
        },
        "uri": "https://www.inaturalist.org/observations/12345678",
        "quality_grade": "research",
    }
    data.update(overrides)
    return data


def make_gbif_occurrence_payload(**overrides) -> dict:
    """A valid GBIF occurrence payload, with optional overrides."""
    data = {
        "key": 4400123456,
        "scientificName": "Turdus merula Linnaeus, 1758",
        "vernacularName": "Eurasian Blackbird",
        "decimalLatitude": 51.5074,
        "decimalLongitude": -0.1278,
        "eventDate": "2026-04-12",
        "occurrenceStatus": "PRESENT",
        "datasetKey": "4fa7b334-ce0d-4e88-aaae-2e0c138d049e",
        "basisOfRecord": "HUMAN_OBSERVATION",
    }
    data.update(overrides)
    return data


def make_xenocanto_recording_payload(**overrides) -> dict:
    """A valid Xeno-canto recording payload, with optional overrides."""
    data = {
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
        "url": "https://xeno-canto.org/123456",
    }
    data.update(overrides)
    return data


def make_birdnetpi_detection_payload(**overrides) -> dict:
    """A valid BirdNET-Pi detection payload, with optional overrides."""
    data = {
        "Common_Name": "Common Blackbird",
        "Scientific_Name": "Turdus merula",
        "Confidence_Score": "0.8049",
        "Date": "2026-05-01",
        "Time": "08:30:00",
        "Latitude": "43.62",
        "Longitude": "5.28",
        "link": "http://birdnetpi.local/123",
    }
    data.update(overrides)
    return data


def to_target_record(module, payload) -> TargetRecord:
    """Run a provider transform and validate its output as a TargetRecord."""
    return TargetRecord.model_validate(module.transform(payload))


# --------------------------------------------------------------------------
# iNaturalist observation
# --------------------------------------------------------------------------


def test_inaturalist_valid_payload():
    r = to_target_record(
        inaturalist_observation, make_inaturalist_observation_payload()
    )
    assert r.species == "Turdus merula"
    assert r.common_name == "Eurasian Blackbird"
    assert r.latitude == 43.62
    assert r.longitude == 5.28
    assert r.observed_at == datetime(2026, 5, 1, 0, 0, tzinfo=UTC)
    assert r.source == "inaturalist"
    assert r.confidence is None
    assert r.source_url == "https://www.inaturalist.org/observations/12345678"


def test_inaturalist_optional_fields_handled():
    payload = make_inaturalist_observation_payload(
        taxon={"name": "Turdus merula", "rank": "species"},
        uri=None,
    )
    r = to_target_record(inaturalist_observation, payload)
    assert r.common_name == "Eurasian Blackbird"  # falls back to species_guess
    assert r.source_url is None


def test_inaturalist_prefers_time_observed_at_over_date():
    payload = make_inaturalist_observation_payload(
        time_observed_at="2026-05-01T08:30:00Z"
    )
    r = to_target_record(inaturalist_observation, payload)
    assert r.observed_at == datetime(2026, 5, 1, 8, 30, tzinfo=UTC)


@pytest.mark.parametrize(
    "payload",
    [
        # taxon.name renamed -> KeyError
        make_inaturalist_observation_payload(
            taxon={"scientific_name": "Turdus merula", "rank": "species"}
        ),
        # taxon missing entirely -> KeyError
        make_inaturalist_observation_payload(taxon=None),
        # observed_on renamed -> KeyError
        {
            k: v
            for k, v in make_inaturalist_observation_payload().items()
            if k != "observed_on"
        },
        # latitude out of range -> ValidationError
        make_inaturalist_observation_payload(latitude=999),
        # latitude wrong type -> ValidationError
        make_inaturalist_observation_payload(latitude="north"),
    ],
)
def test_inaturalist_drift_variants_fail(payload):
    with pytest.raises((KeyError, ValueError, ValidationError)):
        to_target_record(inaturalist_observation, payload)


# --------------------------------------------------------------------------
# GBIF occurrence
# --------------------------------------------------------------------------


def test_gbif_valid_payload():
    r = to_target_record(gbif_occurrence, make_gbif_occurrence_payload())
    assert r.species == "Turdus merula"  # author/year stripped
    assert r.common_name == "Eurasian Blackbird"
    assert r.latitude == 51.5074
    assert r.longitude == -0.1278
    assert r.observed_at == datetime(2026, 4, 12, 0, 0, tzinfo=UTC)
    assert r.source == "gbif"
    assert r.confidence is None
    assert r.source_url == "https://www.gbif.org/occurrence/4400123456"


def test_gbif_optional_vernacular_name_missing():
    r = to_target_record(
        gbif_occurrence, make_gbif_occurrence_payload(vernacularName=None)
    )
    assert r.common_name is None


@pytest.mark.parametrize(
    "payload",
    [
        # decimalLatitude/Longitude renamed -> KeyError
        make_gbif_occurrence_payload(decimalLatitude=None),
        make_gbif_occurrence_payload(decimalLongitude=None),
        # eventDate becomes a range object -> ValidationError
        make_gbif_occurrence_payload(
            eventDate={"gte": "2026-04-01", "lte": "2026-04-30"}
        ),
        # scientificName split into genus only -> KeyError
        {
            k: v
            for k, v in make_gbif_occurrence_payload().items()
            if k != "scientificName"
        }
        | {"genus": "Turdus"},
    ],
)
def test_gbif_drift_variants_fail(payload):
    with pytest.raises((KeyError, ValueError, ValidationError)):
        to_target_record(gbif_occurrence, payload)


# --------------------------------------------------------------------------
# Xeno-canto recording
# --------------------------------------------------------------------------


def test_xenocanto_valid_payload():
    r = to_target_record(xenocanto_recording, make_xenocanto_recording_payload())
    assert r.species == "Turdus merula"
    assert r.common_name == "Common Blackbird"
    assert r.latitude == 52.0907
    assert r.longitude == 5.1214
    assert r.observed_at == datetime(2026, 3, 15, 6, 45, tzinfo=UTC)
    assert r.source == "xenocanto"
    assert r.confidence == 1.0
    assert r.source_url == "https://xeno-canto.org/123456"


@pytest.mark.parametrize(
    "grade,expected", [("A", 1.0), ("B", 0.8), ("C", 0.6), ("D", 0.4), ("E", 0.2)]
)
def test_xenocanto_quality_grades_map_to_confidence(grade, expected):
    r = to_target_record(xenocanto_recording, make_xenocanto_recording_payload(q=grade))
    assert r.confidence == expected


def test_xenocanto_optional_fields_missing():
    payload = make_xenocanto_recording_payload()
    payload.pop("en")
    payload.pop("q")
    r = to_target_record(xenocanto_recording, payload)
    assert r.common_name is None
    assert r.confidence is None


@pytest.mark.parametrize(
    "payload",
    [
        # gen+sp merged into name -> KeyError
        {
            k: v
            for k, v in make_xenocanto_recording_payload().items()
            if k not in ("gen", "sp")
        }
        | {"name": "Turdus merula"},
        # numeric quality grade -> ValueError
        make_xenocanto_recording_payload(q=3),
        # date/time merged into recording_date -> KeyError
        {
            k: v
            for k, v in make_xenocanto_recording_payload().items()
            if k not in ("date", "time")
        }
        | {"recording_date": "2026-03-15T06:45:00Z"},
        # coordinates invalid -> ValidationError
        make_xenocanto_recording_payload(lat="north"),
        make_xenocanto_recording_payload(lng="east"),
    ],
)
def test_xenocanto_drift_variants_fail(payload):
    with pytest.raises((KeyError, ValueError, ValidationError)):
        to_target_record(xenocanto_recording, payload)


# --------------------------------------------------------------------------
# BirdNET-Pi detection
# --------------------------------------------------------------------------


def test_birdnetpi_valid_payload():
    r = to_target_record(birdnetpi_detection, make_birdnetpi_detection_payload())
    assert r.species == "Turdus merula"
    assert r.common_name == "Common Blackbird"
    assert r.latitude == 43.62
    assert r.longitude == 5.28
    assert r.observed_at == datetime(2026, 5, 1, 8, 30, tzinfo=UTC)
    assert r.source == "birdnetpi"
    assert r.confidence == 0.8049
    assert r.source_url == "http://birdnetpi.local/123"


def test_birdnetpi_optional_link_missing():
    r = to_target_record(
        birdnetpi_detection, make_birdnetpi_detection_payload(link=None)
    )
    assert r.source_url is None


@pytest.mark.parametrize(
    "payload",
    [
        # fields renamed to snake_case -> KeyError
        {
            "common_name": "Common Blackbird",
            "scientific_name": "Turdus merula",
            "confidence_score": "0.8049",
            "date": "2026-05-01",
            "time": "08:30:00",
            "latitude": "43.62",
            "longitude": "5.28",
        },
        # detection nested under "detection" -> KeyError
        {"detection": make_birdnetpi_detection_payload()},
        # Latitude missing -> KeyError
        {
            k: v
            for k, v in make_birdnetpi_detection_payload().items()
            if k != "Latitude"
        },
        # confidence out of range -> ValidationError
        make_birdnetpi_detection_payload(Confidence_Score="1.5"),
        # latitude invalid -> ValidationError
        make_birdnetpi_detection_payload(Latitude="north"),
    ],
)
def test_birdnetpi_drift_variants_fail(payload):
    with pytest.raises((KeyError, ValueError, ValidationError)):
        to_target_record(birdnetpi_detection, payload)
