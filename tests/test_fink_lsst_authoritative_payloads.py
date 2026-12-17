"""Authoritative tests for the frozen 2026-08-12 Fink/Rubin capture."""
from __future__ import annotations

import copy
import hashlib
import json
import math
import statistics
from collections import Counter
from itertools import count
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
from alertissimo.data_layer.runtime.record_builder import build_portfolio_from_execution, build_portfolios_from_execution
from alertissimo.data_layer.runtime.mapping_schema import validate_mapping_file

ROOT = Path(__file__).parents[1]
FIXTURES = ROOT / "tests/fixtures/fink/lsst"
MAPPINGS = ROOT / "alertissimo/data_layer/providers/fink/lsst/mappings.yaml"
UNMAPPED = MAPPINGS.with_name("unmapped_fields.yaml")
EXPECTED_SHA256 = {
    "objects": "66106181ca8f8d3d16cd83f5bcdcb3afb296509fdcae7cf9f829c6cdfac8f785",
    "sources": "bddb4675604090312b7283254ea32980986f3098222653b75bb9809c160d939a",
    "fp": "9eef7a54465ea4f07ee40b033a8cb1eb1c4c37d82a124c72bf699c49f327bb55",
    "conesearch": "eb06630fea13ef5fb4ed8088ad2f3c0f3fadff0532e468826063ec4dd41d8725",
}


def fixture(name):
    return json.loads((FIXTURES / f"{name}.json").read_text(encoding="utf-8"))


def registry():
    return yaml.safe_load(MAPPINGS.read_text(encoding="utf-8"))


def test_fixture_bytes_and_primary_evidence():
    for name, digest in EXPECTED_SHA256.items():
        assert hashlib.sha256((FIXTURES / f"{name}.json").read_bytes()).hexdigest() == digest
    objects, sources, forced, cone = map(fixture, ("objects", "sources", "fp", "conesearch"))
    assert [len(x) for x in (objects, sources, forced, cone)] == [1, 16, 20, 1]
    assert [len({key for row in x for key in row}) for x in (objects, sources, forced, cone)] == [91, 135, 15, 10]
    obj = objects[0]
    assert obj["r:diaObjectId"] == 170587117485817955 and isinstance(obj["r:diaObjectId"], int)
    assert (obj["r:nDiaSources"], obj["r:firstDiaSourceMjdTai"], obj["r:lastDiaSourceMjdTai"]) == (16, None, None)
    assert obj["f:firstDiaSourceMjdTaiFink"] == 61217.421180064
    assert obj["r:validityStartMjdTai"] == 61235.4210556968
    assert (obj["r:observation_reason"], obj["r:target_name"]) == ("ddf_edfs_b", "ddf_edfs_b, lowdust")
    assert all(set(row) == set(sources[0]) for row in sources)
    assert all(set(row) == set(forced[0]) for row in forced)


def test_source_schema_versions_types_sentinels_and_mixed_history():
    rows = fixture("sources")
    assert all(row["r:diaObjectId"] == 170587117485817955 for row in rows)
    ids = [row["r:diaSourceId"] for row in rows]
    assert len(set(ids)) == 16 and all(isinstance(value, int) for value in ids)
    assert {band: sum(row["r:band"] == band for row in rows) for band in "griz"} == {"g": 5, "r": 5, "i": 5, "z": 1}
    earliest, latest = min(rows, key=lambda x: x["r:midpointMjdTai"]), max(rows, key=lambda x: x["r:midpointMjdTai"])
    assert (earliest["r:diaSourceId"], earliest["r:midpointMjdTai"]) == (170587117485817955, 61217.421180064)
    assert (latest["r:diaSourceId"], latest["r:midpointMjdTai"]) == (170666304474710039, 61235.4191836794)
    assert latest["r:diaSourceId"] != latest["r:diaObjectId"]
    for key, value in (("r:parentDiaSourceId", 0), ("r:ssObjectId", 0), ("r:timeWithdrawnMjdTai", None), ("r:psfLnL", None), ("r:exposureTime", None)):
        assert all(row[key] == value for row in rows)
    boolean_fields = {"r:isNegative", "r:psfFlux_flag", "r:psfFlux_flag_edge", "r:psfFlux_flag_noGoodPixels", "r:apFlux_flag", "r:apFlux_flag_apertureTruncated", "r:centroid_flag", "r:glint_trail", "r:isDipole", "r:dipoleFitAttempted", "r:shape_flag", "r:pixelFlags", "r:forced_PsfFlux_flag", "r:forced_PsfFlux_flag_edge", "r:forced_PsfFlux_flag_noGoodPixels", "r:trail_flag_edge"}
    assert all(type(row[field]) is bool for row in rows for field in boolean_fields)
    assert sum(row["r:trail_flag"] == "nan" for row in rows) == 13
    assert sum(row["r:trail_flag"] is False for row in rows) == 3
    assert {value: [row["r:trailAlgorithm"] for row in rows].count(value) for value in (None, 1)} == {None: 13, 1: 3}
    assert {value: [row["r:reliabilityVersion"] for row in rows].count(value) for value in ("nan", "0.3")} == {"nan": 13, "0.3": 3}
    assert {row["f:lsst_schema_version"] for row in rows} == {"lsst.v10_0", "lsst.v11_0", "lsst.v11_1"}


def test_forced_rows_are_distinct_atomic_measurements():
    sources, forced = fixture("sources"), fixture("fp")
    key = lambda row: (row["r:midpointMjdTai"], row["r:visit"], row["r:detector"])
    source_by_key, forced_by_key = ({key(row): row for row in rows} for rows in (sources, forced))
    common = source_by_key.keys() & forced_by_key.keys()
    assert (len(common), len(source_by_key.keys() - common), len(forced_by_key.keys() - common)) == (12, 4, 8)
    assert len({row["r:diaSourceId"] for row in sources}) == 16
    assert len({row["r:diaForcedSourceId"] for row in forced}) == 20
    assert all(isinstance(row["r:diaForcedSourceId"], int) for row in forced)
    assert any(source_by_key[k]["r:diaSourceId"] != forced_by_key[k]["r:diaForcedSourceId"] and source_by_key[k]["r:psfFlux"] != forced_by_key[k]["r:psfFlux"] for k in common)
    assert all(row["r:timeWithdrawnMjdTai"] is None for row in forced)


def test_object_psf_aggregates_are_scientifically_reproduced():
    obj, rows = fixture("objects")[0], fixture("sources")
    for band in "griz":
        selected = [row for row in rows if row["r:band"] == band]
        flux = [row["r:psfFlux"] for row in selected]
        errors = [row["r:psfFluxErr"] for row in selected]
        weights = [1 / error**2 for error in errors]
        prefix = f"r:{band}_psfFlux"
        assert obj[prefix + "Ndata"] == len(selected)
        assert obj[prefix + "Min"] == min(flux)
        assert obj[prefix + "Max"] == max(flux)
        assert obj[prefix + "ErrMean"] == pytest.approx(statistics.fmean(errors), rel=2e-7)
        assert obj[prefix + "Mean"] == pytest.approx(sum(f * w for f, w in zip(flux, weights)) / sum(weights), rel=2e-7)
        assert obj[prefix + "MeanErr"] == pytest.approx(math.sqrt(1 / sum(weights)), rel=2e-7)
        if len(flux) == 1:
            assert obj[prefix + "Sigma"] is None
        else:
            assert obj[prefix + "Sigma"] == pytest.approx(statistics.stdev(flux), rel=2e-7)
    assert all(fixture("objects")[0][f"r:{band}_fpFluxMean"] is None for band in "ugrizy")


def test_core_mapping_contract_and_debt_are_disjoint():
    document = registry(); mappings = document["mappings"]
    assert mappings["summary@lsst:fink.time.snapshot_mjd"] == ["objects#r:validityStartMjdTai", "conesearch#r:validityStartMjdTai"]
    forbidden = {"summary@lsst:fink.time.first_mjd_fink", "measurement@lsst:fink.image_metrics.is_negative"}
    forbidden |= {path for path in mappings if any(token in path for token in ("position.pixel.", ".psf.log_likelihood", ".centroid.flag", ".shape.flags.", ".pixel_flags.failed", ".dipole.fit_ndata", ".trail.fit_ndata", ".trail.flags.edge"))}
    assert not forbidden & mappings.keys()
    expected = {"measurement@lsst:fink.position.image_x", "measurement@lsst:fink.position.image_x.error", "measurement@lsst:fink.position.image_y", "measurement@lsst:fink.position.image_y.error", "measurement@lsst:fink.time.exposure", "measurement@lsst:fink.photometry.{filter}.psf.fit_log_likelihood", "measurement@lsst:fink.image_metrics.centroid_flag", "measurement@lsst:fink.image_metrics.trail.is_glint", "measurement@lsst:fink.image_metrics.shape.flag", "measurement@lsst:fink.image_metrics.pixel_flags.any", "measurement@lsst:fink.image_metrics.dipole.ndata", "measurement@lsst:fink.image_metrics.trail.ndata", "measurement@lsst:fink.image_metrics.trail.flag_edge"}
    assert expected <= mappings.keys()
    assert document["transforms"]["measurement@lsst:fink.image_metrics.is_positive"]["sources#r:isNegative"] == {"type": "boolean_not"}
    assert "lightcurve@lsst:fink.points.photometry.{filter}.psf.flux" in mappings
    assert "lightcurve@lsst:fink.forced_photometry_points.forced_photometry.{filter}.psf.flux" in mappings
    assert "fp#r:diaForcedSourceId" in mappings["measurement@lsst:fink.identity.source_id"]
    mapped = {ref for refs in mappings.values() for ref in refs}
    debt = {next(iter(entry)) for entry in yaml.safe_load(UNMAPPED.read_text())["unmapped"]}
    assert mapped.isdisjoint(debt)


def test_all_authoritative_scalar_refs_are_accounted():
    document = registry(); mapped = {ref for refs in document["mappings"].values() for ref in refs}
    debt = {next(iter(entry)) for entry in yaml.safe_load(UNMAPPED.read_text())["unmapped"]}
    for endpoint in ("objects", "sources", "fp", "conesearch"):
        observed = {f"{endpoint}#{key}" for row in fixture(endpoint) for key in row}
        assert observed <= mapped | debt, sorted(observed - mapped - debt)


def test_first_mjd_native_precedence_and_documented_fallback(tmp_path):
    path = "summary@lsst:fink.time.first_mjd"
    row = fixture("objects")[0]
    fields = dict(_build_filtered(tmp_path, "objects", [row], [path]).records[0].fields)
    assert fields["time.first_mjd"] == 61217.421180064

    native = copy.deepcopy(row)
    native["r:firstDiaSourceMjdTai"] = 61200.25
    native["f:firstDiaSourceMjdTaiFink"] = 61199.5
    fields = dict(_build_filtered(tmp_path, "objects", [native], [path]).records[0].fields)
    assert fields["time.first_mjd"] == 61200.25


def test_cone_query_offset_is_raw_ledger_detail_not_association_separation(tmp_path):
    row = fixture("conesearch")[0]
    snapshot = copy.deepcopy(row)
    portfolio = _build_filtered(
        tmp_path, "conesearch", [row], ["measurement@lsst:fink.identity.source_id"],
    )
    assert row["v:separation_degree"] * 3600 == pytest.approx(0.13504932)
    assert not any(path.startswith("separation.") for record in portfolio.records for path in record.fields)
    assert row == snapshot
    debt = {key: value for entry in yaml.safe_load(UNMAPPED.read_text())["unmapped"] for key, value in entry.items()}
    assert debt["conesearch#v:separation_degree"]["reason"] == "specialist detail: kept raw, mapped on request"
    assert all("conesearch#v:separation_degree" not in refs for refs in registry()["mappings"].values())


@pytest.mark.parametrize("endpoint", ("sources", "conesearch"))
def test_optional_ss_object_id_suppresses_zero_and_preserves_integer(tmp_path, endpoint):
    row = copy.deepcopy(fixture(endpoint)[0])
    path = "measurement@lsst:fink.solar_system.identity.object_id"
    paths = [path, "measurement@lsst:fink.identity.source_id"]
    fields = dict(_build_filtered(tmp_path, endpoint, [row], paths).records[0].fields)
    assert "solar_system.identity.object_id" not in fields
    row["r:ssObjectId"] = 123456789
    fields = dict(_build_filtered(tmp_path, endpoint, [row], paths).records[0].fields)
    assert fields["solar_system.identity.object_id"] == 123456789
    assert type(fields["solar_system.identity.object_id"]) is int


def _build_filtered(tmp_path, endpoint, payload, semantic_paths):
    source = registry()
    mappings = {path: [ref for ref in source["mappings"][path] if ref.startswith(endpoint + "#")] for path in semantic_paths}
    mappings = {path: refs for path, refs in mappings.items() if refs}
    document = {"broker": "fink", "origin": "lsst", "payloads": {endpoint: source["payloads"][endpoint]}, "mappings": mappings}
    transforms = {path: {ref: spec for ref, spec in source.get("transforms", {}).get(path, {}).items() if ref.startswith(endpoint + "#")} for path in mappings}
    transforms = {path: refs for path, refs in transforms.items() if refs}
    if transforms: document["transforms"] = transforms
    path = tmp_path / f"{endpoint}.yaml"; path.write_text(yaml.safe_dump(document, sort_keys=False))
    validate_mapping_file(path)
    ids = count()
    result = ExecutionResult(payload=payload, execution_provenance=InternalExecutionProvenance(internal_execution_id=InternalExecutionId("execution:fixture"), broker="fink", origin="lsst", endpoint=endpoint))
    return build_portfolio_from_execution(result, mappings_path=path, internal_portfolio_id=InternalPortfolioId("portfolio:fixture"), record_id_factory=lambda: InternalRecordId(f"record:{next(ids)}"), validate_semantic_model=True)


@pytest.mark.parametrize("endpoint", ["sources", "conesearch"])
@pytest.mark.parametrize("catalog", ["3hsp", "4lac"])
def test_real_catalog_qualifiers_keep_native_type_label_fields(tmp_path, endpoint, catalog):
    # Populate an absent/null optional catalogue type with a controlled label.
    row = copy.deepcopy(fixture(endpoint)[0])
    row[f"f:xm_x{catalog}_type"] = "synthetic-type-label"
    path = f"crossmatch@{catalog}:fink.classification.assessment.catalogue.class"
    mappings = registry()["mappings"]
    assert mappings[path] == [f"sources#f:xm_x{catalog}_type", f"conesearch#f:xm_x{catalog}_type"]
    assert not any(key.startswith(f"crossmatch@x{catalog}:fink.") for key in mappings)
    portfolio = _build_filtered(tmp_path, endpoint, [row], [path])
    record, = portfolio.records
    assert record.semantic_type == f"crossmatch@{catalog}:fink"
    assert dict(record.fields) == {"classification.assessment.catalogue.class": "synthetic-type-label"}

    # Align catalogue identity, not field meaning: ZTF still carries a matched ID.
    ztf = yaml.safe_load((MAPPINGS.parents[1] / "ztf/mappings.yaml").read_text())
    assert ztf["mappings"][f"crossmatch@{catalog}:fink.identity.object_id"] == [
        f"objects#d:x{catalog}", f"sso#d:x{catalog}", f"latests#d:x{catalog}", f"anomaly#d:x{catalog}",
    ]


def test_real_source_and_boolean_not_end_to_end(tmp_path):
    paths = [path for path in registry()["mappings"] if path.startswith("measurement@lsst:fink.") and any(ref.startswith("sources#") for ref in registry()["mappings"][path]) and not any(token in path for token in ("solar_system", "classification", "crossmatch"))]
    row = next(row for row in fixture("sources") if row["r:diaSourceId"] != row["r:diaObjectId"])
    portfolio = _build_filtered(tmp_path, "sources", [row, {**copy.deepcopy(row), "r:isNegative": True}], paths)
    records = [record for record in portfolio.records if record.semantic_type == "measurement@lsst:fink"]
    assert len(records) == 2
    first, second = map(lambda record: dict(record.fields), records)
    band = row["r:band"]
    exact = {"identity.object_id": "r:diaObjectId", "identity.source_id": "r:diaSourceId", "identity.visit_id": "r:visit", "identity.detector_id": "r:detector", "time.mjd": "r:midpointMjdTai", "position.ra": "r:ra", "position.dec": "r:dec", "position.ra.error": "r:raErr", "position.dec.error": "r:decErr", "position.ra_dec_covariance": "r:ra_dec_Cov", "position.image_x": "r:x", "position.image_x.error": "r:xErr", "position.image_y": "r:y", "position.image_y.error": "r:yErr", f"photometry.{band}.psf.flux": "r:psfFlux", f"photometry.{band}.psf.flux.error": "r:psfFluxErr", f"science_image.forced_photometry.{band}.psf.flux": "r:scienceFlux", f"science_image.forced_photometry.{band}.psf.flux.error": "r:scienceFluxErr", f"science_image.forced_photometry.{band}.psf.flags.failed": "r:forced_PsfFlux_flag", f"science_image.forced_photometry.{band}.psf.flags.edge": "r:forced_PsfFlux_flag_edge", f"science_image.forced_photometry.{band}.psf.flags.no_good_pixels": "r:forced_PsfFlux_flag_noGoodPixels", f"reference_image.forced_photometry.{band}.psf.flux": "r:templateFlux", f"reference_image.forced_photometry.{band}.psf.flux.error": "r:templateFluxErr", f"photometry.{band}.psf.fit_chi2": "r:psfChi2", f"photometry.{band}.psf.fit_ndata": "r:psfNdata", f"photometry.{band}.aperture.flux": "r:apFlux", f"photometry.{band}.aperture.flux.error": "r:apFluxErr", "quality.signal_to_noise": "r:snr", "quality.reliability": "r:reliability", "image_metrics.centroid_flag": "r:centroid_flag", "image_metrics.dipole.ndata": "r:dipoleNdata", "image_metrics.trail.ndata": "r:trailNdata", "image_metrics.trail.flag_edge": "r:trail_flag_edge"}
    assert all(first[semantic] == row[raw] for semantic, raw in exact.items())
    assert first["image_metrics.is_positive"] is True and second["image_metrics.is_positive"] is False


def test_lifecycle_reliability_and_trail_debt_converges_end_to_end(tmp_path):
    paths = [
        "measurement@lsst:fink.time.processed_mjd",
        "measurement@lsst:fink.time.invalidated_mjd",
        "measurement@lsst:fink.quality.reliability.version",
        "measurement@lsst:fink.image_metrics.trail.algorithm",
        "measurement@lsst:fink.image_metrics.trail.fit_failed",
    ]
    rows = fixture("sources")
    recent = next(row for row in rows if row["r:reliabilityVersion"] == "0.3")
    historical = next(row for row in rows if row["r:reliabilityVersion"] == "nan")
    portfolio = _build_filtered(tmp_path, "sources", [recent, historical], paths)
    recent_fields, historical_fields = (dict(record.fields) for record in portfolio.records)
    assert recent_fields["time.processed_mjd"] == recent["r:timeProcessedMjdTai"]
    assert recent_fields["quality.reliability.version"] == "0.3"
    assert recent_fields["image_metrics.trail.algorithm"] == "sdss_shape"
    assert recent_fields["image_metrics.trail.fit_failed"] is False
    assert recent_fields["time.invalidated_mjd"] is None
    assert "quality.reliability.version" not in historical_fields
    assert "image_metrics.trail.algorithm" not in historical_fields
    assert "image_metrics.trail.fit_failed" not in historical_fields
    assert historical_fields["time.invalidated_mjd"] is None


def test_fp_endpoint_preserves_twenty_detection_records_while_exposing_lightcurve_semantics(tmp_path):
    paths = [path for path, refs in registry()["mappings"].items() if any(ref.startswith("fp#") for ref in refs)]
    portfolio = _build_filtered(tmp_path, "fp", fixture("fp"), paths)
    detections = [record for record in portfolio.records if record.semantic_type == "measurement@lsst:fink"]
    assert len(detections) == 20
    assert any(record.semantic_type == "lightcurve@lsst:fink" for record in portfolio.records)
    row, fields = fixture("fp")[0], dict(detections[0].fields); band = row["r:band"]
    expected = {"identity.object_id": row["r:diaObjectId"], "identity.source_id": row["r:diaForcedSourceId"], "identity.visit_id": row["r:visit"], "identity.detector_id": row["r:detector"], "time.mjd": row["r:midpointMjdTai"], "position.ra": row["r:ra"], "position.dec": row["r:dec"], f"forced_photometry.{band}.psf.flux": row["r:psfFlux"], f"forced_photometry.{band}.psf.flux.error": row["r:psfFluxErr"]}
    assert {key: fields[key] for key in expected} == expected


@pytest.mark.parametrize(("endpoint", "count_expected"), (("sources", 16), ("fp", 20)))
def test_authoritative_detection_payload_cardinality(endpoint, count_expected):
    rows = fixture(endpoint)
    assert len(rows) == count_expected
    assert {row["r:diaObjectId"] for row in rows} == {170587117485817955}
    execution = ExecutionResult(rows, InternalExecutionProvenance(InternalExecutionId(f"execution:{endpoint}"), "fink", "lsst", endpoint))
    (portfolio,) = build_portfolios_from_execution(
        execution, mappings_path=MAPPINGS, validate_semantic_model=True
    )
    detections = [record for record in portfolio.records if record.semantic_type == "measurement@lsst:fink"]
    assert len(detections) == count_expected
    assert {record.fields["identity.object_id"] for record in detections} == {170587117485817955}
    assert portfolio.executions[0].internal_execution_id == InternalExecutionId(f"execution:{endpoint}")


def test_synthetic_sso_partitions_by_physical_solar_system_identity():
    def build(rows):
        execution = ExecutionResult(rows, InternalExecutionProvenance(InternalExecutionId("execution:sso"), "fink", "lsst", "sso"))
        return build_portfolios_from_execution(
            execution, mappings_path=MAPPINGS, validate_semantic_model=True
        )

    one = build([
        {"r:ssObjectId": 42, "r:diaObjectId": 1001, "r:diaSourceId": 1},
        {"r:ssObjectId": 42, "r:diaObjectId": 1002, "r:diaSourceId": 2},
    ])
    assert len(one) == 1
    detections = [r for r in one[0].records if r.semantic_type == "measurement@lsst:fink"]
    assert len(detections) == 2
    assert {r.fields["identity.object_id"] for r in detections} == {1001, 1002}
    assert {r.fields["solar_system.identity.object_id"] for r in detections} == {42}
    assert one[0].executions[0].internal_execution_id == InternalExecutionId("execution:sso")
    assert len(build([{"r:ssObjectId": 42, "r:diaObjectId": 1}, {"r:ssObjectId": 43, "r:diaObjectId": 1}])) == 2


def test_crossmatch_identity_service_sentinels_are_suppressed():
    execution = ExecutionResult(fixture("sources"), InternalExecutionProvenance(InternalExecutionId("execution:sources"), "fink", "lsst", "sources"))
    (portfolio,) = build_portfolios_from_execution(execution, mappings_path=MAPPINGS)
    external_ids = {
        record.fields["identity.object_id"]
        for record in portfolio.records
        if record.semantic_type in {"crossmatch@gaia_dr3:fink", "crossmatch@tns:fink"}
        and "identity.object_id" in record.fields
    }
    assert not {"Fail", "nan"} & external_ids
    assert "AT 2026qhm" in external_ids
    assert Counter(record.semantic_type for record in portfolio.records if record.semantic_type.startswith("crossmatch@")) == {
        "crossmatch@gaia_dr3:fink": 16,
        "crossmatch@legacy_survey_dr8:fink": 12,
        "crossmatch@tns:fink": 9,
    }



@pytest.mark.parametrize("endpoint", ["sources", "conesearch"])
def test_rubin_crossmatch_placeholders_and_legacy_dr8_photoz(endpoint):
    row = {
        "r:diaObjectId": 170587117485817955,
        "r:diaSourceId": 170587117485817955,
        "f:xm_tns_fullname": "AT 2026qhm",
        "f:xm_tns_type": "nan",
        "f:xm_mangrove_2MASS_name": "nan",
        "f:xm_mangrove_HyperLEDA_name": "nan",
        "f:xm_legacydr8_zphot": 0.508,
        "f:xm_legacydr8_e_zphot": 0.093,
    }
    labelled = {
        **row, "r:diaSourceId": row["r:diaSourceId"] + 1,
        "f:xm_tns_type": "SN Ia",
        "f:xm_mangrove_2MASS_name": "00041900-0723373",
        "f:xm_mangrove_HyperLEDA_name": "1186323",
        "f:xm_legacydr8_zphot": None,
        "f:xm_legacydr8_e_zphot": None,
    }
    execution = ExecutionResult([row, labelled], InternalExecutionProvenance(
        InternalExecutionId("execution:rubin-crossmatch"), "fink", "lsst", endpoint,
    ))
    portfolio, = build_portfolios_from_execution(execution, validate_semantic_model=True)

    tns = {record.internal_source.payload_index: record for record in portfolio.records_of_type("crossmatch@tns:fink")}
    assert tns[0].get("identity.object_id") == "AT 2026qhm"
    assert tns[0].get("classification.assessment.catalogue.class") is None
    assert tns[1].get("classification.assessment.catalogue.class") == "SN Ia"
    candidate, = portfolio.records_of_type("classification@tns:fink")
    assert candidate.get("best.class") == "SN Ia"

    mangrove, = portfolio.records_of_type("crossmatch@mangrove:fink")
    assert mangrove.get("identity.twomass_id") == "00041900-0723373"
    assert mangrove.get("identity.hyperleda_id") == "1186323"
    legacy, = portfolio.records_of_type("crossmatch@legacy_survey_dr8:fink")
    assert dict(legacy.fields) == {"redshift.photometric": 0.508, "redshift.photometric.error": 0.093}
    assert execution.payload == [row, labelled]


@pytest.mark.parametrize("endpoint", ["sources", "conesearch"])
def test_empty_crossmatch_modules_create_no_records(endpoint):
    null_fields = {
        field: None
        for path, refs in registry()["mappings"].items()
        if path.startswith("crossmatch@")
        for route, field in (ref.split("#", 1) for ref in refs)
        if route == endpoint
    }
    assert null_fields
    row = {"r:diaObjectId": 1, "r:diaSourceId": 2, **null_fields}
    matched_row = {**row, "r:diaSourceId": 3, "f:xm_gaiadr3_Plx": 0.0}
    execution = ExecutionResult([row, matched_row], InternalExecutionProvenance(
        InternalExecutionId("execution:crossmatch"), "fink", "lsst", endpoint,
    ))
    portfolio, = build_portfolios_from_execution(execution, validate_semantic_model=True)
    record, = [record for record in portfolio.records if record.semantic_type.startswith("crossmatch@")]
    assert record.semantic_type == "crossmatch@gaia_dr3:fink"
    assert dict(record.fields) == {"astrometric_solution.parallax": 0.0}


@pytest.mark.parametrize(("endpoint", "raw_field", "semantic_type", "leaf"), [
    ("sources", "f:xm_simbad_otype", "crossmatch@simbad:fink", "classification.assessment.catalogue.class"),
    ("conesearch", "f:xm_simbad_otype", "crossmatch@simbad:fink", "classification.assessment.catalogue.class"),
    ("objects", "f:main_label_crossmatch", "classification@fink", "assessment.crossmatch.class"),
    ("conesearch", "f:main_label_crossmatch", "classification@fink", "assessment.crossmatch.class"),
])
def test_crossmatch_failure_is_unknown_but_native_labels_survive(endpoint, raw_field, semantic_type, leaf):
    values = ["Fail", "Fail 429", "Fail 503", "nan", "QSO", "QSO?"]
    rows = [
        {"r:diaObjectId": object_id, "r:diaSourceId": object_id, raw_field: value}
        for object_id, value in enumerate(values, 1)
    ]
    execution = ExecutionResult(rows, InternalExecutionProvenance(
        InternalExecutionId("execution:crossmatch"), "fink", "lsst", endpoint,
    ))
    portfolios = build_portfolios_from_execution(execution, validate_semantic_model=True)
    records = [record for portfolio in portfolios for record in portfolio.records_of_type(semantic_type)]
    assert [record.fields[leaf] for record in records if leaf in record.fields] == ["QSO", "QSO?"]
    if semantic_type == "crossmatch@simbad:fink":
        assert len(records) == 2
    assert [row[raw_field] for row in execution.payload] == values


def test_rubin_native_destinations_converge_with_alerce_and_antares():
    providers = {name: yaml.safe_load((ROOT / f"alertissimo/data_layer/providers/{name}/lsst/mappings.yaml").read_text())["mappings"] for name in ("fink", "alerce", "antares")}
    suffixes = ("identity.object_id", "identity.source_id", "identity.visit_id", "identity.detector_id", "time.mjd", "position.ra", "position.dec", "position.ra.error", "position.dec.error", "position.ra_dec_covariance", "position.image_x", "position.image_x.error", "position.image_y", "position.image_y.error", "photometry.{filter}.psf.flux", "photometry.{filter}.psf.flux.error", "photometry.{filter}.psf.fit_chi2", "photometry.{filter}.psf.fit_ndata", "photometry.{filter}.aperture.flux", "photometry.{filter}.aperture.flux.error", "quality.signal_to_noise", "quality.reliability", "image_metrics.bbox_size", "image_metrics.centroid_flag", "image_metrics.dipole.ndata", "image_metrics.trail.ndata", "image_metrics.trail.is_glint", "image_metrics.is_positive")
    for suffix in suffixes:
        assert all(any(path.endswith(suffix) for path in mappings) for mappings in providers.values()), suffix


@pytest.mark.parametrize("endpoint", ["sources", "conesearch"])
def test_milliquas_native_type_is_matched_source_context(tmp_path, endpoint):
    row = copy.deepcopy(fixture(endpoint)[0])
    row["f:xm_milliquas_type"] = "Q"
    path = "crossmatch@milliquas:fink.classification.assessment.catalogue.class"
    portfolio = _build_filtered(tmp_path, endpoint, [row], [path])
    record, = portfolio.records
    assert record.semantic_type == "crossmatch@milliquas:fink"
    assert dict(record.fields) == {"classification.assessment.catalogue.class": "Q"}


def test_mangrove_distances_preserve_mpc_and_the_captured_distance_relation():
    payload = fixture("mangrove_distance")["payload"]
    execution = ExecutionResult(payload, InternalExecutionProvenance(
        InternalExecutionId("execution:mangrove"), "fink", "lsst", "sources",
    ))
    portfolio, = build_portfolios_from_execution(execution, validate_semantic_model=True)
    record, = portfolio.records_of_type("crossmatch@mangrove:fink")
    base = "distance.estimate.cosmological."
    luminosity = record.fields[base + "luminosity"]
    angular = record.fields[base + "angular_diameter"]
    assert record.fields[base + "unit"] == "Mpc"
    assert record.fields["identity.hyperleda_id"] == "1186323"
    assert luminosity == 204.03029
    assert angular == 186.54881
    assert luminosity >= angular
    assert 0 < math.sqrt(luminosity / angular) - 1 < 1
    # The distance ratio is consistent with the independently delivered TNS
    # redshift at the 0.1% level, allowing for the distinct galaxy estimate.
    redshift = payload[0]["f:xm_tns_redshift"]
    assert luminosity == pytest.approx((1 + redshift) ** 2 * angular, rel=0.001)
    assert "separation.total" not in record.fields


def test_science_image_forced_means_preserve_the_native_object_values():
    def summary_at(endpoint, rows):
        execution = ExecutionResult(rows, InternalExecutionProvenance(
            InternalExecutionId("execution:science-depth"), "fink", "lsst", endpoint,
        ))
        portfolio, = build_portfolios_from_execution(execution, validate_semantic_model=True)
        summary, = portfolio.records_of_type("summary@lsst:fink")
        return summary

    rows = fixture("objects")
    summary = summary_at("objects", rows)
    for band in "ugrizy":
        leaf = f"science_image.forced_photometry.{band}.psf.flux.mean"
        assert summary.get(leaf) == rows[0][f"r:{band}_scienceFluxMean"]
        assert summary.get(leaf + ".error") == rows[0][f"r:{band}_scienceFluxMeanErr"]

    g_mean = "science_image.forced_photometry.g.psf.flux.mean"
    cone = summary_at("conesearch", fixture("coverage_depth")["science_flux_cone"]["payload"])
    assert cone.get(g_mean) == summary.get(g_mean) == 4003.887
    assert cone.get(g_mean + ".error") == summary.get(g_mean + ".error") == 68.35306
    assert "photometry.g.psf.flux.mean" not in cone.fields

    # Legacy aggregates have no established image or unit in the capture.
    legacy = summary_at("objects", [{**rows[0], "r:g_fpFluxMean": -10.0, "r:g_fpFluxMeanErr": 2.0}])
    assert legacy.get(g_mean) == summary.get(g_mean)
    assert legacy.get(g_mean + ".error") == summary.get(g_mean + ".error")
    assert legacy.get("forced_photometry.g.psf.flux.mean") is None


def test_at_2026qhm_keeps_visit_and_difference_forced_fluxes_at_the_same_epoch():
    epoch = 61230.417929722
    records = {}
    for endpoint in ("sources", "fp"):
        row, = [row for row in fixture(endpoint) if row["r:midpointMjdTai"] == epoch and row["r:band"] == "r"]
        execution = ExecutionResult([row], InternalExecutionProvenance(
            InternalExecutionId(f"execution:at2026qhm:{endpoint}"), "fink", "lsst", endpoint,
        ))
        portfolio, = build_portfolios_from_execution(execution, validate_semantic_model=True)
        records[endpoint], = portfolio.records_of_type("measurement@lsst:fink")
        assert records[endpoint].get("time.mjd") == epoch
        assert records[endpoint].get("identity.object_id") == 170587117485817955
        assert records[endpoint].get("science_image.forced_photometry.r.psf.flux.error") == row["r:scienceFluxErr"]
        if endpoint == "fp":
            lightcurve, = portfolio.records_of_type("lightcurve@lsst:fink")
            point, = lightcurve.get("forced_photometry_points")
            assert point["forced_photometry.r.psf.flux"] == 2695.3289
            assert point["forced_photometry.r.psf.flux.error"] == row["r:psfFluxErr"]

    assert records["sources"].get("photometry.r.psf.flux") == 2630.4128
    assert records["sources"].get("forced_photometry.r.psf.flux") is None
    assert records["sources"].get("science_image.forced_photometry.r.psf.flux") == 5706.092
    assert records["fp"].get("forced_photometry.r.psf.flux") == 2695.3289
    assert records["fp"].get("science_image.forced_photometry.r.psf.flux") == 5581.43

    from alertissimo.api import execute_dsl

    class CaptureExecutor:
        def execute(self, broker, origin, endpoint, params=None, headers=None):
            return ExecutionResult(fixture(endpoint), InternalExecutionProvenance(
                InternalExecutionId(f"execution:documented:{endpoint}"), broker, origin, endpoint,
                params=dict(params or {}),
            ))

    # On the same r-band measurement, the forced difference flux is positive
    # and below 3000 nJy, while the associated visit flux exceeds 5500 nJy.
    program = (
        "object 170587117485817955 from lsst via fink\n"
        "with lightcurve.forced_photometry_points via fink\n"
        "filter count(measurement@lsst:fink where forced_photometry.r.psf.flux > 0 and "
        "forced_photometry.r.psf.flux < 3000 and science_image.forced_photometry.r.psf.flux > 5500) >= 1"
    )
    result = execute_dsl(program, executor=CaptureExecutor(), continue_from=None)
    assert result.workflow.dsl_version == 42
    assert len(result.portfolios) == 1


@pytest.mark.parametrize(("route", "capture", "expected"), [
    ("sources", "template_sources", (60816.0494829095, 60819.0234335955)),
    ("conesearch", "template_cone", (60819.0280630225, 60819.0427391915)),
])
def test_reference_image_time_bounds_keep_same_source_tai_epochs(route, capture, expected):
    rows = fixture("coverage_depth")[capture]["payload"]
    execution = ExecutionResult(rows, InternalExecutionProvenance(
        InternalExecutionId("execution:reference-bounds"), "fink", "lsst", route,
    ))
    portfolio, = build_portfolios_from_execution(execution, validate_semantic_model=True)
    record, = portfolio.records_of_type("measurement@lsst:fink")
    first = record.get("reference_image.time.first_mjd")
    last = record.get("reference_image.time.last_mjd")
    assert (first, last) == expected
    assert first <= last < record.get("time.mjd")
    assert record.get("identity.source_id") == rows[0]["r:diaSourceId"]
