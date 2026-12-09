"""Authoritative checks for observed and documented Lasair/ZTF payload semantics."""

from __future__ import annotations

from itertools import count
import json
from pathlib import Path

import pytest
import yaml

from alertissimo.data_layer.execution import ExecutionResult
from alertissimo.data_layer.representations import (
    InternalExecutionId,
    InternalExecutionProvenance,
    InternalPortfolioId,
    InternalRecordId,
)
from alertissimo.data_layer.runtime.record_builder import build_portfolio_from_execution
from tools.audit_payload_mapping_coverage import audit_payload


FIXTURES = Path(__file__).parent / "fixtures" / "lasair" / "ztf"
MAPPINGS = (
    Path(__file__).parents[1]
    / "alertissimo/data_layer/providers/lasair/ztf/mappings.yaml"
)
UNMAPPED = (
    Path(__file__).parents[1]
    / "alertissimo/data_layer/providers/lasair/ztf/unmapped_fields.yaml"
)


def _fixture(name: str):
    return json.loads((FIXTURES / f"{name}.json").read_text(encoding="utf-8"))


def _build(endpoint: str, payload):
    execution_id = InternalExecutionId(f"execution:fixture:{endpoint}")
    ids = count()
    return build_portfolio_from_execution(
        ExecutionResult(
            payload=payload,
            execution_provenance=InternalExecutionProvenance(
                internal_execution_id=execution_id,
                broker="lasair",
                origin="ztf",
                endpoint=endpoint,
            ),
        ),
        mappings_path=MAPPINGS,
        internal_portfolio_id=InternalPortfolioId("portfolio:fixture"),
        record_id_factory=lambda: InternalRecordId(f"record:{next(ids)}"),
        validate_semantic_model=True,
    )


def test_authoritative_cone_is_fully_accounted_without_fabricating_separation():
    payload = _fixture("cone")
    assert payload == [{"object": "ZTF23aabplmy", "separation": 0.763}]
    report = audit_payload(
        payload,
        broker="lasair",
        origin="ztf",
        endpoint="cone",
        payload_file=str(FIXTURES / "cone.json"),
    )
    assert "Unaccounted leaves: 0" in report

    portfolio = _build("cone", payload)
    summaries = [r for r in portfolio.records if r.semantic_type == "summary@ztf:lasair"]
    assert len(summaries) == 1
    assert dict(summaries[0].fields) == {"identity.object_id": "ZTF23aabplmy"}
    assert not any("separation" in field for field in summaries[0].fields)


def test_authoritative_sherlock_position_is_fully_accounted_and_normalized():
    payload = _fixture("sherlock_position")
    assert len(payload["crossmatches"]) == 4
    report = audit_payload(
        payload,
        broker="lasair",
        origin="ztf",
        endpoint="sherlock_position",
        payload_file=str(FIXTURES / "sherlock_position.json"),
    )
    assert "Unaccounted leaves: 0" in report

    portfolio = _build("sherlock_position", payload)
    classifications = [
        r for r in portfolio.records if r.semantic_type == "classification@sherlock:lasair"
    ]
    assert len(classifications) == 1
    assert classifications[0].fields["best.class"] == "SN"

    by_type = {
        r.semantic_type: r
        for r in portfolio.records
        if r.semantic_type.startswith("crossmatch@")
    }
    assert {
        "crossmatch@sdss_2mass_ps1:lasair",
        "crossmatch@twomass_psc:lasair",
        "crossmatch@panstarrs_dr1:lasair",
        "crossmatch@sdss_dr12:lasair",
    } <= set(by_type)

    combined = by_type["crossmatch@sdss_2mass_ps1:lasair"].fields
    assert combined["identity.object_id"] == "1237673709862061782"
    assert combined["separation.total"] == 1.5719427375338366
    assert combined["separation.north"] == -1.15164
    assert combined["separation.east"] == 1.06992
    assert combined["photometry.J.mag"] == 17.007

    twomass = by_type["crossmatch@twomass_psc:lasair"].fields
    assert twomass["identity.object_id"] == "08193126-0601149"


def test_sherlock_z_and_photoz_are_not_collapsed_into_one_redshift_measurement():
    payload = {
        "classifications": {},
        "crossmatches": [
            {
                "catalogue_table_name": "SDSS DR12 PhotoObjAll Table",
                "catalogue_object_id": "example",
                "z": 0.03,
                "photoZ": 0.12,
                "photoZErr": 0.01,
            }
        ],
    }
    portfolio = _build("sherlock_position", payload)
    record = next(
        r for r in portfolio.records if r.semantic_type == "crossmatch@sdss_dr12:lasair"
    )
    fields = dict(record.fields)
    assert fields["redshift"] == 0.03
    assert fields["redshift.photometric"] == 0.12
    assert fields["redshift.photometric.error"] == 0.01
    assert "redshift.error" not in fields


def test_photoz_has_dedicated_paths_and_merged_rank_stays_raw():
    mappings = yaml.safe_load(MAPPINGS.read_text(encoding="utf-8"))["mappings"]
    unmapped = yaml.safe_load(UNMAPPED.read_text(encoding="utf-8"))
    debt_refs = {next(iter(entry)) for entry in unmapped["unmapped"]}
    for key in (
        "object#sherlock.", "objects#sherlock.", "sherlock_position_crossmatches#",
        "sherlock_object_crossmatches#", "sherlock_objects_crossmatches#",
    ):
        for suffix, raw in (("", "photoZ"), (".error", "photoZErr")):
            assert key + raw in mappings["crossmatch@{producer}:lasair.redshift.photometric" + suffix]
            assert key + raw not in debt_refs
    for owner in ("position", "object", "objects"):
        ref = f"sherlock_{owner}_crossmatches#merged_rank"
        assert ref in debt_refs
        assert not any(ref in refs for refs in mappings.values())


def test_unknown_catalogue_names_use_explicit_unknown_producer_fallback():
    document = yaml.safe_load(MAPPINGS.read_text(encoding="utf-8"))
    spec = document["transforms"]["crossmatch@{producer}:lasair.provenance.producer.id"][
        "object#sherlock.catalogue_table_name"
    ]
    assert spec["map"]["SDSS"] == "sdss"
    assert spec["default"] == "unknown"


def test_documented_object_upper_limit_does_not_fabricate_measured_psf_mag():
    # Current Lasair API documentation shows object candidates containing
    # non-detections with no candid, diffmaglim set, and magpsf equal to the
    # limiting magnitude. The overloaded magpsf must not become a measurement.
    payload = {
        "objectId": "ZTF23aabplmy",
        "objectData": {},
        "candidates": [
            {
                "jd": 2459994.851794,
                "fid": 2,
                "diffmaglim": 20.46820068359375,
                "magpsf": 20.46820068359375,
            }
        ],
    }
    portfolio = _build("object", payload)
    detection = next(
        r for r in portfolio.records if r.semantic_type == "measurement@ztf:lasair"
    )
    fields = dict(detection.fields)
    assert fields["time.mjd"] == 59994.351793999784
    assert fields["photometry.r.limit.mag"] == 20.46820068359375
    assert fields["photometry.r.upper_limit"] is True
    assert "photometry.r.psf.mag" not in fields
    assert "photometry.r.psf.mag.error" not in fields


def test_lightcurve_surface_keeps_measured_difference_photometry():
    payload = _fixture("lightcurves")
    portfolio = _build("lightcurves", payload)
    detection = next(
        r for r in portfolio.records if r.semantic_type == "measurement@ztf:lasair"
    )
    fields = dict(detection.fields)
    assert fields["identity.source_id"] == 1
    assert fields["photometry.g.psf.mag"] == 18.2
    assert fields["photometry.g.psf.mag.error"] == 0.1
    assert fields["photometry.g.upper_limit"] is False


@pytest.mark.parametrize("endpoint", ["object", "objects"])
def test_object_routes_keep_detection_photometry_and_never_promote_limit_mag(endpoint):
    native = json.loads((FIXTURES / "capture_20260813T110413Z/object_default.json").read_text())
    portfolio = _build(endpoint, native if endpoint == "object" else [native])
    records = [r for r in portfolio.records if r.semantic_type == "measurement@ztf:lasair"]
    assert len(records) == len(native["candidates"])
    for raw, record in zip(native["candidates"], records, strict=True):
        band = {1: "g", 2: "r", 3: "i"}[raw["fid"]]
        path = f"photometry.{band}.psf.mag"
        if raw.get("candid") is not None:
            assert record.get("identity.source_id") == raw["candid"]
            assert record.get(path) == raw["magpsf"]
            assert record.get(path + ".error") == raw["sigmapsf"]
        else:
            assert path not in record.fields and path + ".error" not in record.fields
            assert record.get(f"photometry.{band}.limit.mag") == raw["diffmaglim"]
    summary = next(r for r in portfolio.records if r.semantic_type == "summary@ztf:lasair")
    assert summary.get("position.galactic.longitude") == pytest.approx(228.87490058)
    assert summary.get("position.galactic.latitude") == pytest.approx(16.50053694)
    assert summary.get("position.ecliptic.longitude") == pytest.approx(128.82136807)
    assert summary.get("position.ecliptic.latitude") == pytest.approx(-24.88175076)


@pytest.mark.parametrize("endpoint", ["object", "objects"])
def test_tns_discovery_date_is_utc_and_distinct_from_broker_detection(endpoint):
    import re
    from datetime import datetime, timedelta, timezone

    payload = json.loads((FIXTURES / "capture_20260813T110413Z/object_default.json").read_text())
    upstream = payload["TNS"]
    text = upstream["disc_date"]
    timestamp = datetime.strptime(
        re.sub(r"^(\d+)(?:st|nd|rd|th) ", r"\1 ", text), "%d %B %Y at %H:%M:%S"
    ).replace(tzinfo=timezone.utc)
    mjd = datetime(1858, 11, 17, tzinfo=timezone.utc) + timedelta(days=upstream["disc_date_mjd"])
    assert abs((timestamp - mjd).total_seconds()) < 0.5
    assert text == "12th November 2020 at 10:27:04"
    # Change the broker epoch independently to verify ownership of each leaf.
    payload["objectData"]["jdmin"] += 1.0
    portfolio = _build(endpoint, payload if endpoint == "object" else [payload])
    (tns,) = [r for r in portfolio.records if r.semantic_type == "crossmatch@tns:lasair"]
    summary = next(r for r in portfolio.records if r.semantic_type == "summary@ztf:lasair")
    assert tns.get("time.discovery_date") == "2020-11-12T10:27:04+00:00"
    assert upstream["disc_date"] == text
    assert summary.get("time.first_mjd") == payload["objectData"]["jdmin"] - 2400000.5
    assert "time.discovery_date" not in summary.fields and "time.first_mjd" not in tns.fields

@pytest.mark.parametrize(("display", "mjd", "expected"), [
    ("19th May 2023 at 17:27:15", 60083.72725694445, "2023-05-19T17:27:15+00:00"),
    ("21st May 2023 at 17:27:15", 60085.72725694445, "2023-05-21T17:27:15+00:00"),
    ("2nd May 2023 at 17:27:15", 60066.72725694445, "2023-05-02T17:27:15+00:00"),
    ("3rd May 2023 at 17:27:15", 60067.72725694445, "2023-05-03T17:27:15+00:00"),
    ("19th May 2023 at 17:27:15", 60083.72725694445 + 0.75 / 86400, "2023-05-19T17:27:15+00:00"),
    ("19th May 2023 at 17:27:15", 60083.72725694445 + 1.25 / 86400, None),
    ("19st May 2023 at 17:27:15", 60083.72725694445, None),
    ("19 May 2023 17:27:15", 60083.72725694445, None),
    ("31st April 2023 at 17:27:15", 60083.72725694445, None),
    ("19th May 2023 at 17:27:15", None, None),
])
def test_tns_discovery_date_requires_valid_format_and_same_row_mjd(display, mjd, expected):
    tns = {"name": "2023ixf", "disc_date": display}
    if mjd is not None:
        tns["disc_date_mjd"] = mjd
    payload = {"objectId": "ZTF23aaklqou", "TNS": tns}
    record, = (r for r in _build("object", payload).records if r.semantic_type == "crossmatch@tns:lasair")
    assert record.get("time.discovery_date") == expected
    if expected is None:
        assert "time.discovery_date" not in record.fields
    assert tns["disc_date"] == display
