"""Positive semantic assertions over the immutable authoritative Fink/ZTF payloads."""

from collections import Counter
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
from alertissimo.data_layer.runtime.record_builder import build_portfolio_from_execution, build_portfolios_from_execution
from tools.audit_payload_mapping_coverage import audit_payload

ROOT = Path(__file__).parent
FIXTURES = ROOT / "fixtures/fink/ztf"
MAPPINGS = ROOT.parent / "alertissimo/data_layer/providers/fink/ztf/mappings.yaml"
DEBT = MAPPINGS.with_name("unmapped_fields.yaml")
FILES = {
    "objects": "objects_core.json",
    "objects_withupperlim": "objects_withupperlim.json",
    "conesearch": "conesearch.json",
    "latests": "latests.json",
    "anomaly": "anomaly.json",
    "sso": "sso_core.json",
    "statistics": "statistics_day.json",
}


def _payload(endpoint):
    return json.loads((FIXTURES / FILES[endpoint]).read_text(encoding="utf-8"))


def _physical_endpoint(fixture):
    return "objects" if fixture == "objects_withupperlim" else fixture


def _build(endpoint, payload=None):
    ids = count()
    execution = ExecutionResult(
        payload=_payload(endpoint) if payload is None else payload,
        execution_provenance=InternalExecutionProvenance(
            InternalExecutionId(f"execution:fixture:{endpoint}"), "fink", "ztf", _physical_endpoint(endpoint)
        ),
    )
    return build_portfolio_from_execution(
        execution,
        mappings_path=MAPPINGS,
        internal_portfolio_id=InternalPortfolioId("portfolio:fixture"),
        record_id_factory=lambda: InternalRecordId(f"record:{next(ids)}"),
        validate_semantic_model=True,
    )


def _build_all(endpoint):
    execution = ExecutionResult(
        payload=_payload(endpoint),
        execution_provenance=InternalExecutionProvenance(
            InternalExecutionId(f"execution:fixture:{endpoint}"), "fink", "ztf", endpoint
        ),
    )
    return build_portfolios_from_execution(execution, mappings_path=MAPPINGS, validate_semantic_model=True)


def _records(portfolio, semantic_type):
    return [record for record in portfolio.records if record.semantic_type == semantic_type]


def _scalar_values(value):
    if isinstance(value, dict):
        for nested in value.values():
            yield from _scalar_values(nested)
    elif isinstance(value, (list, tuple)):
        for nested in value:
            yield from _scalar_values(nested)
    else:
        yield value


def test_classtar_and_fink_final_classification_are_positive_products():
    portfolio = _build("objects")
    sextractor = _records(portfolio, "classification@sextractor:fink")
    fink = _records(portfolio, "classification@fink")
    assert sextractor[0].fields["contest.star.galaxy.score"] == 1.0
    assert fink[0].fields["best.class"] == "SN candidate"
    assert not _records(_build("objects", [{"i:objectId": "ZTF-synthetic", "i:classtar": None}]), "classification@sextractor:fink")


def test_current_blazar_cdf_quantile_contract_maps_value_and_omits_sentinel():
    # This optional column is supported by the current official Fink object-API
    # and Fink Science sources, but is not present in the frozen capture.
    present = _records(_build("objects", [{"i:objectId": "ZTF-synthetic", "d:blazar_stats_cdf_quantile": 0.73}]), "summary@ztf:fink")[0]
    assert present.fields["feature.blazar_stats_cdf_quantile"] == 0.73
    assert all(r.get("feature.blazar_stats_cdf_quantile") is None for r in _build("objects", [{"i:objectId": "ZTF-synthetic", "d:blazar_stats_cdf_quantile": -1.0}]).records)


def test_candid_history_reference_times_calibration_and_fixed_color():
    portfolio = _build("objects")
    detection = _records(portfolio, "measurement@ztf:fink")[0]
    summary = _records(portfolio, "summary@ztf:fink")[0]
    assert detection.fields["identity.source_id"] == 1642249732315015013
    assert "identity.alert_id" not in detection.fields
    assert summary.fields["detection_count"] == 17  # native ZTF historical selection
    assert summary.fields["coverage_count"] == 431
    assert summary.fields["time.first_mjd"] == pytest.approx(59376.19172450015)
    assert summary.fields["time.last_mjd"] == pytest.approx(59396.24973380007)
    assert detection.fields["reference_image.time.first_mjd"] == pytest.approx(58203.30605300004)
    assert detection.fields["reference_image.time.last_mjd"] == pytest.approx(58322.165612999815)
    assert detection.fields["calibration.nmatches"] == 390
    assert detection.fields["calibration.color_median"] == 0.594
    assert detection.fields["calibration.color_rms"] == 0.314855
    lightcurve = _records(portfolio, "lightcurve@fink")[0]
    assert any(
        point.get("color.g-r.diff") == pytest.approx(0.744712)
        for point in lightcurve.fields["color_points"]
    )


def test_distnr_pixels_are_not_emitted_as_angular_reference_separation():
    detection = _records(_build("objects"), "measurement@ztf:fink")[0]
    assert detection.fields["reference_image.nearest_source.pixel_distance"] == 2.359998
    assert "reference_image.nearest_source.separation.total" not in detection.fields


def test_gaia_and_panstarrs_rank_one_crossmatches_are_exact():
    portfolio = _build("objects")
    gaia = _records(portfolio, "crossmatch@gaia_dr1:fink")[0]
    ps1 = _records(portfolio, "crossmatch@panstarrs_dr1:fink")[0]
    assert gaia.fields["separation.total"] == 10.74585
    assert gaia.fields["photometry.G.mag"] == 15.864706
    assert ps1.fields["identity.object_id"] == 111471938187377161
    assert ps1.fields["separation.total"] == 10.793845
    assert ps1.fields["photometry.g.psf.mag"] == 17.85
    assert ps1.fields["classification.contest.star.galaxy.score"] == 0.734667
    assert ps1.fields["classification.contest.star.taxon"] == (1200,)
    debt = yaml.safe_load(DEBT.read_text(encoding="utf-8"))["unmapped"]
    debt_refs = {next(iter(entry)) for entry in debt}
    assert {"objects#i:objectidps2", "objects#i:objectidps3"} <= debt_refs


def test_solar_system_identity_feature_vectors_and_sentinels():
    portfolio = _build("sso")
    detection = _records(portfolio, "measurement@ztf:fink")[0]
    lightcurve = _records(portfolio, "lightcurve@fink")[0]
    assert detection.fields["solar_system.roid"] == 3
    assert detection.fields["solar_system.iau_name"] == "Benoitcarry"
    assert detection.fields["solar_system.iau_number"] == 8467
    assert detection.fields["solar_system.mpc_match.identity.object_id"] == "8467"
    feature_points = lightcurve.fields["feature_vector_points"]
    assert any("g" in point for point in feature_points)
    assert any("r" in point for point in feature_points)
    synthetic = _build("objects", [{"i:objectId": "ZTF-synthetic", "i:ssdistnr": -999.0, "i:ssmagnr": -999.0, "i:candid": -1}])
    assert not _records(synthetic, "measurement@ztf:fink")


def test_anomaly_splits_gaia_dr1_and_dr3_and_rejects_default_astrometry():
    portfolio = next(p for p in _build_all("anomaly") if _records(p, "classification@fink") and _records(p, "classification@fink")[0].fields.get("best.class") == "RRLyr")
    assert _records(portfolio, "classification@fink")[0].fields["best.class"] == "RRLyr"
    assert _records(portfolio, "crossmatch@simbad:fink")[0].fields[
        "classification.assessment.catalogue.class"
    ] == "RRLyr"
    dr1 = _records(portfolio, "crossmatch@gaia_dr1:fink")[0]
    dr3 = _records(portfolio, "crossmatch@gaia_dr3:fink")[0]
    assert dr1.fields["separation.total"] == pytest.approx(0.24318255)
    assert dr1.fields["photometry.G.mag"] == pytest.approx(15.835548)
    assert dr3.fields["identity.object_id"].startswith("Gaia DR3")
    assert "identity.object_id" not in dr1.fields
    assert "separation.total" not in dr3.fields
    native = next(row for row in _payload("anomaly") if row.get("d:DR3Name") == dr3.get("identity.object_id"))
    assert dr3.get("astrometric_solution.parallax") == native["d:Plx"]
    assert dr3.get("astrometric_solution.parallax.error") == native["d:e_Plx"]
    default = _build("anomaly", [{"i:objectId": "ZTF-synthetic", "d:DR3Name": "Unknown", "d:Plx": 0.0, "d:e_Plx": 0.0}])
    assert not _records(default, "crossmatch@gaia_dr3:fink")


def test_gaia_catalog_queries_and_variability_sentinels_stay_separate():
    positive = _build("anomaly", [{"i:objectId": "ZTF-synthetic",
        "d:DR3Name": "Gaia DR3 123",
        "d:gaiaVarFlag": 1,
        "d:gaiaClass": "RR",
    }])
    dr3 = _records(positive, "crossmatch@gaia_dr3:fink")[0]
    variability = _records(positive, "crossmatch@gaia_dr3_variability:fink")[0]
    assert dr3.fields == {
        "identity.object_id": "Gaia DR3 123",
        "classification.assessment.variability.flag": True,
    }
    assert variability.fields["classification.assessment.catalogue.class"] == "RR"

    unavailable = _build("anomaly", [{"i:objectId": "ZTF-synthetic", "d:DR3Name": "Unknown", "d:gaiaVarFlag": 0}])
    assert not _records(unavailable, "crossmatch@gaia_dr3:fink")
    frozen = _build("sso")
    assert not any(
        record.fields.get("classification.assessment.variability.flag") is False
        for record in frozen.records
    )


def test_nearest_bright_gaia_dr1_selection_is_structural_debt():
    document = yaml.safe_load(MAPPINGS.read_text(encoding="utf-8"))
    assert not any(path.startswith("crossmatch@gaia_dr1_bright") for path in document["mappings"])


def test_upper_limit_fixture_preserves_limit_semantics_without_measurements():
    payload = _payload("objects_withupperlim")
    tags = Counter(row["d:tag"] for row in payload)
    assert len(payload) == 33
    assert tags == {"valid": 14, "upperlim": 19}
    portfolio = _build("objects_withupperlim")
    detections = _records(portfolio, "measurement@ztf:fink")
    assert len(detections) == 33
    for raw, record in zip(payload, detections, strict=True):
        band = {1: "g", 2: "r", 3: "i", "1": "g", "2": "r", "3": "i"}[raw["i:fid"]]
        if raw["d:tag"] == "upperlim":
            assert record.fields[f"photometry.{band}.upper_limit"] is True
            assert record.fields[f"photometry.{band}.limit.mag"] == raw["i:diffmaglim"]
            for field in ("psf.mag", "psf.mag.error", "aperture.mag", "aperture.large.mag"):
                assert f"photometry.{band}.{field}" not in record.fields
        else:
            # Policy A: an upstream-valid measured detection explicitly is not an upper limit.
            assert record.fields[f"photometry.{band}.upper_limit"] is False
    bad = _records(_build("objects", [{"i:objectId": "ZTF-synthetic", "i:fid": "1", "d:tag": "badquality"}]), "measurement@ztf:fink")
    assert not bad  # badquality is neither a valid detection nor an upper limit


def test_tns_alert_field_is_catalog_type_not_identity():
    record = _records(_build("objects", [{"i:objectId": "ZTF-synthetic", "d:tns": "SN Ia"}]), "crossmatch@tns:fink")[0]
    assert record.fields["classification.assessment.catalogue.class"] == "SN Ia"
    assert "identity.object_id" not in record.fields


def test_object_and_cone_final_classification_converge():
    assert _records(_build("objects"), "classification@fink")[0].fields["best.class"] == "SN candidate"
    assert _records(_build("conesearch"), "classification@fink")[0].fields["best.class"] == "SN candidate"


@pytest.mark.parametrize("endpoint", ["objects", "latests", "sso", "anomaly"])
def test_unscored_science_modules_omit_exact_zero_on_every_route(endpoint):
    score_paths = {
        "d:rf_snia_vs_nonia": ("random_forest_snia", "contest.SNIa.nonIa.probability"),
        "d:snn_sn_vs_all": ("snn", "contest.supernova.all.probability"),
        "d:snn_snia_vs_nonia": ("snn", "contest.SNIa.nonIa.probability"),
        "d:rf_kn_vs_nonkn": ("kilonova", "contest.kilonova.nonKilonova.probability"),
        "d:mulens": ("microlensing", "assessment.microlensing.score"),
    }
    for score in (0.0, -1.0, 1e-8):
        row = {"i:objectId": "ZTF-synthetic", "i:candid": 123, **dict.fromkeys(score_paths, score)}
        if endpoint == "sso":
            row["sso_number"] = "123"
        portfolio = _build(endpoint, [row])
        for producer, leaf in score_paths.values():
            records = portfolio.records_of_type(f"classification@{producer}:fink")
            values = [record.fields[leaf] for record in records if leaf in record.fields]
            assert values == ([score] if score > 0 else [])


@pytest.mark.parametrize("payload", ["objects", "sso", "latests", "anomaly"])
def test_fast_transient_rate_has_its_own_product_without_replacing_query_time_rate(payload):
    row = {"i:objectId": "ZTF-synthetic", "i:fid": 1, "i:jd": 2460000.5,
           "i:candid": 123, "d:mag_rate": -2., "d:sigma_rate": .2,
           "d:lower_rate": -2.4, "d:upper_rate": -1.6, "d:delta_time": .5,
           "d:from_upper": True, "v:rate": .75, "v:sigma(rate)": .1}
    if payload == "sso":
        row["sso_number"] = "123"
    result = _build(payload, [row])
    native, = _records(result, "lightcurve@fast_transient_rate:fink")
    rate, = native.fields["magnitude_rate_points"]
    assert dict(rate) == {"photometry.g.mag.rate": -2., "photometry.g.mag.rate.error": .2,
        "photometry.g.mag.rate_lower_percentile": -2.4, "photometry.g.mag.rate_upper_percentile": -1.6,
        "time.mjd": 60000., "time.delta": -.5, "from_upper_limit": True, "identity.source_id": 123}
    if payload in {"objects", "latests"}:
        legacy, = _records(result, "lightcurve@fink")
        assert legacy.fields["magnitude_rate_points"][0]["photometry.g.mag.rate"] == .75
    # Context/flags alone cannot manufacture a native rate point.
    absent = _build(payload, [{**row, "d:mag_rate": None}])
    assert not _records(absent, "lightcurve@fast_transient_rate:fink")


def test_fast_transient_declared_fields_are_mapped_and_removed_from_the_debt_ledger():
    document = yaml.safe_load(MAPPINGS.read_text(encoding="utf-8"))
    mapped = {reference for refs in document["mappings"].values() for reference in refs}
    debt = {next(iter(entry)) for entry in yaml.safe_load(DEBT.read_text(encoding="utf-8"))["unmapped"]}
    expected = {f"{payload}#{field}" for payload in ("objects", "sso", "latests", "anomaly")
                for field in ("d:mag_rate", "d:sigma_rate", "d:lower_rate", "d:upper_rate", "d:delta_time", "d:from_upper")}
    assert expected <= mapped
    assert expected.isdisjoint(debt)


def test_frozen_sso_native_rates_keep_the_upstream_estimates():
    result = _build("sso")
    native, = _records(result, "lightcurve@fast_transient_rate:fink")
    expected = [row for row in _payload("sso") if row.get("d:mag_rate") is not None]
    assert len(native.fields["magnitude_rate_points"]) == len(expected)
    for point, row in zip(native.fields["magnitude_rate_points"], expected):
        band = {1: "g", 2: "r", 3: "i"}[row["i:fid"]]
        assert point[f"photometry.{band}.mag.rate"] == row["d:mag_rate"]
        assert point["from_upper_limit"] == row["d:from_upper"]


def test_blazar_extreme_state_assessments_are_explicit_and_suppress_minus_one():
    positive = _records(_build("anomaly", [{"i:objectId": "ZTF-synthetic",
        "d:blazar_stats_instantness_low": 0.1,
        "d:blazar_stats_robustness_low": 0.2,
        "d:blazar_stats_instantness_high": 0.3,
        "d:blazar_stats_robustness_high": 0.4,
    }]), "summary@ztf:fink")[0]
    assert {k:v for k,v in positive.fields.items() if k.startswith("feature.")} == {
        "feature.blazar_stats_instantness_low": 0.1,
        "feature.blazar_stats_robustness_low": 0.2,
        "feature.blazar_stats_instantness_high": 0.3,
        "feature.blazar_stats_robustness_high": 0.4,
    }
    unavailable = _build("anomaly", [{"i:objectId": "ZTF-synthetic",
        "d:blazar_stats_instantness_low": -1,
        "d:blazar_stats_robustness_low": -1.0,
    }])
    assert not any(any(k.startswith("feature.blazar_stats_") for k in r.fields) for r in unavailable.records)


def test_frozen_service_failures_are_never_scientific_values():
    payload = _payload("sso")
    observed = {
        value
        for row in payload
        for value in row.values()
        if isinstance(value, str) and value in {"Fail", "Fail 500", "Fail 503"}
    }
    assert observed == {"Fail", "Fail 500", "Fail 503"}
    portfolio = _build("sso")
    assert not any(
        value in observed
        for record in portfolio.records
        for field_value in record.fields.values()
        for value in _scalar_values(field_value)
        if isinstance(value, str)
    )


@pytest.mark.parametrize("endpoint", ["objects", "conesearch", "sso", "latests", "anomaly"])
def test_simbad_service_failures_from_december_crossmatch_capture(endpoint):
    evidence = ROOT.parent / "docs/diversity/evidence/2026-12-12-crossmatch.json"
    records = json.loads(evidence.read_text())["objects"]["set_ztf"]["programs"]["fink_crossmatch"]["records"]
    leaf = "classification.assessment.catalogue.class"
    semantic_type = "crossmatch@simbad:fink"
    captured = [(r["object"], r["fields"][leaf]) for r in records
                if r["semantic_type"] == semantic_type and r["fields"][leaf].startswith("Fail ")]
    assert {value for _, value in captured} == {"Fail 400", "Fail 502", "Fail 503"}

    # The evidence extract records the native scalar and object ID, not the entire row.
    values = captured + [("ZTF20aaaaaaa", value) for value in ("Fail", "Fail 429", "Unknown", "", "QSO?")]
    for oid, value in values:
        payload = [{"i:objectId": oid, "d:cdsxmatch": value}]
        if endpoint == "sso":
            payload[0]["sso_number"] = 1
        execution = ExecutionResult(payload, InternalExecutionProvenance(
            InternalExecutionId("execution:simbad"), "fink", "ztf", endpoint,
        ))
        portfolio, = build_portfolios_from_execution(execution, validate_semantic_model=True)
        assert [r.get(leaf) for r in _records(portfolio, semantic_type)] == ([value] if value == "QSO?" else [])
        assert execution.payload[0]["d:cdsxmatch"] == value


def test_statistics_are_mapped_but_not_object_portfolios():
    document = yaml.safe_load(MAPPINGS.read_text(encoding="utf-8"))
    assert document["payloads"]["statistics"]["object_partition"] == {"mode": "none"}
    assert _build_all("statistics") == ()
    report = audit_payload(
        _payload("statistics"), broker="fink", origin="ztf", endpoint="statistics"
    )
    assert "Portfolios: 0" in report
    assert "Portfolio records: 0" in report
    assert any(ref.startswith("statistics#") for refs in document["mappings"].values() for ref in refs)


def test_authoritative_multi_object_cardinalities_and_provenance():
    anomaly = _build_all("anomaly")
    assert len(anomaly) == 10
    anomaly_ids = [{r.fields["identity.object_id"] for r in p.records if r.semantic_type == "summary@ztf:fink"} for p in anomaly]
    assert all(len(ids) == 1 for ids in anomaly_ids) and len({next(iter(ids)) for ids in anomaly_ids}) == 10
    assert all(
        p.executions[0].internal_execution_id == InternalExecutionId("execution:fixture:anomaly")
        for p in anomaly
    )

    latest = _build_all("latests")
    raw_counts = Counter(row["i:objectId"] for row in _payload("latests"))
    assert len(latest) == 7
    actual = {next(r.fields["identity.object_id"] for r in p.records if r.semantic_type == "summary@ztf:fink"): len(_records(p, "measurement@ztf:fink")) for p in latest}
    assert actual == raw_counts
    assert all(
        p.executions[0].internal_execution_id == InternalExecutionId("execution:fixture:latests")
        for p in latest
    )
    for portfolios in (anomaly, latest):
        assert len({p.internal_portfolio_id for p in portfolios}) == len(portfolios)


def test_authoritative_sso_is_one_solar_system_object():
    rows = _payload("sso")
    assert len(rows) == 327 and {row["sso_number"] for row in rows} == {8467}
    (portfolio,) = _build_all("sso")
    assert len(_records(portfolio, "measurement@ztf:fink")) == 327
    assert portfolio.executions[0].internal_execution_id == InternalExecutionId("execution:fixture:sso")


def test_frozen_scalar_accounting_and_positive_record_counts():
    document = yaml.safe_load(MAPPINGS.read_text(encoding="utf-8"))
    mapped = {reference for refs in document["mappings"].values() for reference in refs}
    debt = {
        next(iter(entry))
        for entry in yaml.safe_load(DEBT.read_text(encoding="utf-8"))["unmapped"]
    }
    assert mapped.isdisjoint(debt)
    captured = set()
    for endpoint in FILES:
        for row in _payload(endpoint):
            captured.update(
                f"{_physical_endpoint(endpoint)}#{key}"
                for key, value in row.items()
                if not isinstance(value, (dict, list))
            )
    for filename in ("resolver_tns.json", "resolver_simbad.json", "resolver_ssodnet.json"):
        for row in json.loads((FIXTURES / filename).read_text(encoding="utf-8")):
            captured.update(
                f"resolver#{key}"
                for key, value in row.items()
                if not isinstance(value, (dict, list))
            )
    assert captured <= mapped | debt
    assert not (captured - mapped - debt)


def test_existing_fink_lowercase_assessments_keep_their_native_fields():
    records = _records(_build('objects'), 'classification@sextractor:fink')
    expected = [{'contest.star.galaxy.score': row['i:classtar'], 'contest.star.taxon': (1200,)}
                for row in _payload('objects')
                if row.get('i:classtar') is not None]
    assert [dict(record.fields) for record in records] == expected


@pytest.mark.parametrize("endpoint", ["objects", "anomaly", "latests", "sso"])
def test_mangrove_distance_numeric_strings_and_missing_values(endpoint):
    row = {"i:objectId": "ZTF-synthetic", "d:mangrove_lum_dist": "204.03029",
           "d:mangrove_ang_dist": "186.54881"}
    if endpoint == "sso":
        row["sso_number"] = 8467
    record, = _records(_build(endpoint, [row]), "crossmatch@mangrove:fink")
    assert dict(record.fields) == {
        "distance.estimate.cosmological.luminosity": 204.03029,
        "distance.estimate.cosmological.angular_diameter": 186.54881,
        "distance.estimate.cosmological.unit": "Mpc",
    }
    row.update({"d:mangrove_lum_dist": "None", "d:mangrove_ang_dist": "NaN"})
    assert not _records(_build(endpoint, [row]), "crossmatch@mangrove:fink")


@pytest.mark.parametrize("endpoint", ["anomaly", "latests", "sso"])
@pytest.mark.parametrize("score,expected", [(None, None), (0.0, None), (-1.0, -1.0), (-0.65, -0.65)])
def test_anomaly_scores_only_omit_documented_missing_values(endpoint, score, expected):
    row = {**_payload(endpoint)[0], "d:anomaly_score": score}
    records = _records(_build(endpoint, [row]), "classification@anomaly_detection:fink")
    if expected is None and endpoint != "anomaly":
        assert not records
        return
    (record,) = records
    assert record.get("assessment.anomaly.score") == expected
    assert record.get("assessment.anomaly.flag") is (True if endpoint == "anomaly" else None)


@pytest.mark.parametrize("endpoint", ["latests", "anomaly", "sso"])
def test_gaia_parallax_requires_valid_designation_on_the_same_row(endpoint):
    if endpoint == "latests":
        row, = json.loads((FIXTURES / "gaia_dr3_latests.json").read_text())["payload"]
        assert (row["d:Plx"], row["d:e_Plx"]) == (-0.1754, 0.1018)
    else:
        row = next(input_row for input_row in _payload(endpoint)
                   if str(input_row.get("d:DR3Name")).startswith("Gaia DR3 ")
                   and input_row.get("d:Plx") is not None and input_row.get("d:e_Plx"))
    parallax = "astrometric_solution.parallax"
    candidates = [
        row,
        {**row, "d:DR3Name": "Gaia DR3 123 trailing text", "d:Plx": 51.0},
        {**row, "d:DR3Name": "Fail 500", "d:Plx": 0.0, "d:e_Plx": 0.0},
        {**row, "d:DR3Name": None, "d:Plx": 21.0},
        {**row, "d:Plx": 0.0, "d:e_Plx": 0.0},
    ]
    records = _records(_build(endpoint, candidates), "crossmatch@gaia_dr3:fink")
    with_parallax = {record.internal_source.payload_index: record for record in records
                     if record.get(parallax) is not None or record.get(parallax + ".error") is not None}
    assert set(with_parallax) == {0, 4}
    assert with_parallax[0].get(parallax) == row["d:Plx"]
    assert with_parallax[0].get(parallax + ".error") == row["d:e_Plx"]
    assert with_parallax[4].get(parallax) == 0
    assert with_parallax[4].get(parallax + ".error") is None


def test_sso_nan_tns_labels_are_unknown_without_losing_native_labels():
    rows = _payload("sso")
    assert sum(row.get("d:tns") == "nan" for row in rows) == 187
    portfolio = _build("sso", rows)
    assert not _records(portfolio, "classification@tns:fink")
    assert not _records(portfolio, "crossmatch@tns:fink")
    labelled = _build("sso", [{**rows[0], "d:tns": "SN Ia"}])
    candidate, = _records(labelled, "classification@tns:fink")
    match, = _records(labelled, "crossmatch@tns:fink")
    assert candidate.get("best.class") == "SN Ia"
    assert match.get("classification.assessment.catalogue.class") == "SN Ia"


@pytest.mark.parametrize("endpoint", ["objects", "latests", "anomaly"])
def test_nan_tns_stays_raw_on_ztf_discovery_and_lookup(endpoint):
    row = {"i:objectId": "ZTF23aaklqou", "d:tns": "nan"}
    portfolio = _build(endpoint, [row])
    assert row["d:tns"] == "nan"
    assert not _records(portfolio, "classification@tns:fink")
    assert not _records(portfolio, "crossmatch@tns:fink")

    labelled = _build(endpoint, [{**row, "d:tns": "SN II"}])
    candidate, = _records(labelled, "classification@tns:fink")
    match, = _records(labelled, "crossmatch@tns:fink")
    assert candidate.get("best.class") == "SN II"
    assert match.get("classification.assessment.catalogue.class") == "SN II"
