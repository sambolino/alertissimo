"""Frozen ANTARES locus statistics retain native measurements and ownership."""

import json
import math
from pathlib import Path
import re

import pytest
import yaml

from alertissimo.api import execute_dsl, validate_dsl
from alertissimo.data_layer.execution import ExecutionResult
from alertissimo.data_layer.representations import InternalExecutionId, InternalExecutionProvenance
from alertissimo.data_layer.runtime.record_builder import build_portfolios_from_execution
from alertissimo.data_layer.semantic_model.semantic_paths import SemanticPathModel
from alertissimo.orchestration.ir import WorkflowIR
from alertissimo.orchestration.results.models import ResultViewSpec

FIXTURES = Path(__file__).parent / "fixtures" / "antares"
PROVIDERS = Path(__file__).parents[1] / "alertissimo/data_layer/providers/antares"


def _fixture(survey, filename):
    return json.loads((FIXTURES / survey / filename).read_text())


def _build(survey, endpoint, payload):
    provenance = InternalExecutionProvenance(
        internal_execution_id=InternalExecutionId(f"execution:{endpoint}"),
        broker="antares", origin=survey, endpoint=endpoint,
    )
    return build_portfolios_from_execution(
        ExecutionResult(payload=payload, execution_provenance=provenance),
        validate_semantic_model=True,
    )


def _summary(portfolio, survey):
    return next(record for record in portfolio.records if record.semantic_type == f"summary@{survey}:antares")


def _routes(survey):
    object_lookup = f"get_by_{survey}_{'object_id' if survey == 'ztf' else 'dia_object_id'}"
    return {
        object_lookup: "locus",
        "get_by_id": "locus_by_id",
        "search": "search_loci",
        "cone_search": "cone_loci",
    }


@pytest.mark.parametrize(("survey", "expected_count"), [("ztf", 156), ("lsst", 129)])
def test_every_reviewed_feature_preserves_native_values_on_all_locus_routes(survey, expected_count):
    path = PROVIDERS / survey / "mappings.yaml"
    source = path.read_text()
    mappings = yaml.safe_load(source)["mappings"]
    features = {path: refs for path, refs in mappings.items() if ".feature." in path}
    assert len(features) == expected_count
    for path, refs in features.items():
        native, = {ref.split("#")[1] for ref in refs}
        stem, band = native.removeprefix("properties.feature_").rsplit("_", 1)
        name = re.sub(r"[^A-Za-z0-9_]", "_", stem)
        assert path == f"summary@{survey}:antares.photometry.{band}.feature.{name}"
        assert f"# description: {native}." in source
        assert {ref.split("#")[0] for ref in refs} == set(_routes(survey).values())

    for endpoint, selector in _routes(survey).items():
        payload = _fixture(survey, f"{endpoint}.json")
        rows = payload if isinstance(payload, list) else [payload]
        records = {
            summary.get("identity.antares_locus_id"): summary
            for portfolio in _build(survey, endpoint, payload)
            for summary in (_summary(portfolio, survey),)
        }
        for row in rows:
            props = row["properties"]
            summary = records[row["locus_id"]]
            typed_fields = {}
            for path, refs in features.items():
                raw = next(ref.partition("#properties.")[2] for ref in refs if ref.startswith(f"{selector}#"))
                if (value := props.get(raw)) is not None:
                    typed_fields[path.split(".", 1)[1]] = value
            assert {name: value for name, value in summary.fields.items() if ".feature." in name} == typed_fields
            for leaf, raw in (
                ("alert_count", "num_alerts"),
                ("detection_count", "num_mag_values"),
                ("time.first_mjd", "oldest_alert_observation_time"),
                ("time.last_mjd", "newest_alert_observation_time"),
            ):
                assert summary.get(leaf) == props.get(raw)
            assert summary.get("provenance.feature_extractor") == ("lc_feature_extractor" if typed_fields else None)
            assert summary.internal_source.internal_execution_id.value == f"execution:{endpoint}"
            assert "brightest_alert_magnitude" not in summary.fields


@pytest.mark.parametrize(("survey", "bands"), [("ztf", "gr"), ("lsst", "irz")])
def test_feature_units_counts_and_ranges_against_frozen_photometry(survey, bands):
    endpoint = next(iter(_routes(survey)))
    payload = _fixture(survey, f"{endpoint}.json")
    summary = _summary(_build(survey, endpoint, payload)[0], survey)
    lightcurve = _fixture(survey, "lightcurve.json")
    detections = [row for row in lightcurve if row["ant_mag"] is not None]
    assert summary.get("alert_count") == len(lightcurve)
    assert summary.get("detection_count") == len(detections)
    for band in bands:
        in_band = [row for row in detections if row["ant_passband"].lower() == band]
        magnitudes = [row["ant_mag"] for row in in_band]
        times = [row["ant_mjd"] for row in in_band]
        prefix = f"photometry.{band}.feature."
        amplitude = summary.get(prefix + "amplitude_magn")
        duration = summary.get(prefix + "duration_magn")
        assert amplitude == pytest.approx((max(magnitudes) - min(magnitudes)) / 2)
        assert duration == pytest.approx(max(times) - min(times))
        for feature in ("beyond_1_std_magn", "beyond_2_std_magn", "otsu_lower_to_all_ratio_magn"):
            value = summary.get(prefix + feature)
            if value is not None:
                assert 0 <= value <= 1

    if survey == "ztf":
        assert summary.get("photometry.r.feature.linear_fit_slope_magn") == -0.00010743985754316616
        assert summary.get("photometry.r.feature.bazin_fit_rise_time") == 56816.80060363691
        assert summary.get("photometry.g.feature.bins_window1_0_offset0_0_eta_e_magn") == payload["properties"][
            "feature_bins_window1.0_offset0.0_eta_e_magn_g"
        ]
    else:
        assert summary.get("photometry.z.feature.amplitude_magn") == 0
        assert summary.get("photometry.z.feature.duration_magn") == 0
        assert 0 < summary.get("photometry.i.feature.chi2_flux") < 1
        assert summary.get("photometry.i.feature.stetson_k_flux") is None
        assert summary.get("photometry.r.feature.stetson_k_flux") is None


def test_ztf_duplicate_object_id_does_not_merge_locus_or_execution_feature_values():
    endpoint = "get_by_ztf_object_id"
    by_object = _fixture("ztf", f"{endpoint}.json")
    by_id = _fixture("ztf", "get_by_id.json")
    field = "photometry.g.feature.amplitude_magn"
    object_summary = _summary(_build("ztf", endpoint, by_object)[0], "ztf")
    id_summary = _summary(_build("ztf", "get_by_id", by_id)[0], "ztf")
    assert object_summary.get(field) == 1.1802501678466797
    assert id_summary.get(field) == 1.0568008422851562
    assert object_summary.get("identity.antares_locus_id") == id_summary.get("identity.antares_locus_id")
    assert object_summary.internal_source.internal_execution_id != id_summary.internal_source.internal_execution_id

    cone = _fixture("ztf", "cone_search.json")
    same_object = [
        summary for portfolio in _build("ztf", "cone_search", cone)
        if (summary := _summary(portfolio, "ztf")).get("identity.object_id") == "ZTF20aafqubg"
    ]
    assert {summary.get("identity.antares_locus_id") for summary in same_object} == {
        "ANT2020nb5h6", "ANT2020vzg6s", "ANT2020zt2xm",
    }
    assert len({summary.get(field) for summary in same_object}) == 3


@pytest.mark.parametrize("survey", ["ztf", "lsst"])
def test_mixed_locus_keeps_ambiguous_statistics_in_raw_payload(survey):
    endpoint = next(iter(_routes(survey)))
    payload = _fixture(survey, f"{endpoint}.json")
    props = payload["properties"]
    surveys = props["survey"]
    if survey == "ztf":
        surveys["lsst"] = {"dia_object_id": ["170587117485817955"]}
    else:
        surveys["ztf"] = {"id": ["ZTF20aafqubg"]}
    summary = _summary(_build(survey, endpoint, payload)[0], survey)
    assert summary.get("identity.object_id") is not None
    assert all(summary.get(field) is None for field in (
        "alert_count", "detection_count", "time.first_mjd", "time.last_mjd", "provenance.feature_extractor",
    ))
    assert not any(".feature." in field for field in summary.fields)
    assert props["num_mag_values"] > 0


@pytest.mark.parametrize(("filename", "outlier", "passed", "score"), [
    ("classifier_audit_425.json", True, True, 0.5520178824057446),
    ("classifier_audit_superphot_plus.json", False, False, 0.4898831779974001),
])
def test_anomaly_is_a_native_score_with_independent_summary_flags(filename, outlier, passed, score):
    payload = _fixture("ztf", filename)["payload"]
    portfolio, = _build("ztf", "get_by_ztf_object_id", payload)
    summary = _summary(portfolio, "ztf")
    anomaly, = [record for record in portfolio.records if record.semantic_type == "classification@isolation_forest:antares"]
    assert summary.get("flags.is_anomalous") is outlier
    assert summary.get("flags.anomaly_mask_passed") is passed
    assert dict(anomaly.fields) == {"assessment.anomaly.score": score}
    assert math.isfinite(score) and 0 <= score <= 1
    assert not portfolio.edges


def test_unrecognized_anomaly_flags_and_nonfinite_score_are_unknown():
    endpoint = "get_by_ztf_object_id"
    payload = _fixture("ztf", f"{endpoint}.json")
    props = payload["properties"]
    props.update(anomaly_type="TBD", anomaly_mask="Other", anomaly_score=float("inf"))
    portfolio, = _build("ztf", endpoint, payload)
    summary = _summary(portfolio, "ztf")
    assert "flags.is_anomalous" not in summary.fields
    assert "flags.anomaly_mask_passed" not in summary.fields
    assert not any(record.semantic_type.startswith("classification@isolation_forest") for record in portfolio.records)


OLD = "summary@antares.photometry.i.mag.half_amplitude"
NEW = "summary@lsst:antares.photometry.i.feature.amplitude_magn"
QUERY = "objects from lsst via antares\ninside (62.45, -48.48, 30arcsec)"


@pytest.mark.parametrize("clause", [
    f"where {OLD} > 0.1",
    "where summary.photometry.i.mag.half_amplitude > 0.1",
    f"order by {OLD}",
    "with summary.photometry.i.mag.half_amplitude",
])
def test_fresh_dsl_names_the_retired_feature_replacement(clause):
    result = validate_dsl(f"{QUERY}\n{clause}", continue_from=None)
    assert not result.is_valid
    message = str(result.parse_error) if result.parse_error else str(result.semantic)
    assert f"renamed to '{NEW}'" in message


def test_retired_leaf_is_removed_from_shared_ontology():
    model = SemanticPathModel.from_ontology()
    assert model.is_valid(NEW)
    assert not model.is_valid(OLD)
    assert not model.is_valid("measurement@lsst:antares.photometry.i.mag.half_amplitude")
    assert model.is_valid("measurement@lsst:antares.photometry.i.psf.flux")


@pytest.mark.parametrize("reference", [
    {"producer": "antares", "field_path": "photometry.i.mag.half_amplitude"},
    {"field_path": "photometry.i.mag.half_amplitude"},
    {"producer": "antares", "field_path": ""},
])
def test_v32_workflow_rejects_retired_paths_and_old_record_membership(reference):
    raw = {"dsl_version": 32, "steps": [{"op": "filter", "predicate": {
        "kind": "exists",
        "reference": {"kind": "reference", "semantic_type": "summary", **reference},
    }}]}
    with pytest.raises(ValueError, match=r"version 33; recompile"):
        WorkflowIR.model_validate_json(json.dumps(raw))

    with pytest.raises(ValueError, match=r"version 33; recompile"):
        ResultViewSpec.model_validate({"order_by": {"expression": OLD}})


def test_discovery_predicate_and_continuation_use_the_relocated_feature():
    payload = _fixture("lsst", "cone_search.json")
    calls = []

    class Executor:
        def execute(self, *, broker, origin, endpoint, params):
            calls.append((broker, origin, endpoint))
            provenance = InternalExecutionProvenance(
                internal_execution_id=InternalExecutionId(f"execution:{endpoint}"),
                broker=broker, origin=origin, endpoint=endpoint,
            )
            return ExecutionResult(payload=payload, execution_provenance=provenance)

    executor = Executor()
    first = execute_dsl(QUERY, executor=executor, continue_from=None)
    snapshot = first.to_dict()
    child = execute_dsl(f"filter {NEW} > 0.1", executor=executor, continue_from=first)
    assert len(child.portfolios) == 1
    assert child.workflow.dsl_version == 38
    assert calls == [("antares", "lsst", "cone_search")]
    assert first.to_dict() == snapshot
    assert not validate_dsl(f"filter {OLD} > 0.1", continue_from=first).is_valid
    assert validate_dsl(f"{QUERY}\nwhere {NEW} > 0.1", continue_from=None).is_runnable


def test_v32_continuation_checks_old_prefix_before_upgrading_to_v33():
    from alertissimo.dsl import SurfaceLoweringError, compile_surface_fragment, parse_surface_fragment
    from alertissimo.orchestration.ir import ExistsPredicate, FilterStep, SemanticReference

    base = validate_dsl(QUERY, continue_from=None).compilation.workflow
    previous = WorkflowIR.model_validate({**base.model_dump(), "dsl_version": 32})
    fragment = parse_surface_fragment(f"filter {NEW} > 0.1")
    continued = compile_surface_fragment(fragment, previous).workflow
    assert continued.dsl_version == 33 and continued.steps[:-1] == previous.steps
    assert previous.dsl_version == 32

    # Build the exact in-memory shape that an earlier runtime could retain.
    reference = SemanticReference(
        semantic_type="summary", producer="antares", field_path="photometry.i.mag.half_amplitude",
    )
    stale = previous.model_copy(update={"steps": [
        *previous.steps, FilterStep.model_construct(predicate=ExistsPredicate.model_construct(reference=reference)),
    ]})
    with pytest.raises(SurfaceLoweringError, match=r"version 33; recompile"):
        compile_surface_fragment(fragment, stale)
