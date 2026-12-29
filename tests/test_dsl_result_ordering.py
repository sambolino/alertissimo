"""Result ordering is presentation, independent of scientific workflow execution."""

import json
from dataclasses import replace
from itertools import count

import pytest
from pydantic import ValidationError

from alertissimo.api import execute_dsl, validate_dsl
from alertissimo.data_layer.execution import ExecutionResult
from alertissimo.data_layer.representations import (
    InternalExecutionId, InternalExecutionProvenance, InternalPortfolioId,
    InternalRecordId, Portfolio, SemanticRecord,
)
from alertissimo.dsl import (
    DSLParseError, OrderByClause, SurfaceScript, compile_surface_fragment,
    parse_surface_fragment, parse_surface_script,
)
from alertissimo.orchestration.ir import WorkflowIR
from alertissimo.orchestration.normalization import summary_object_identity
from alertissimo.orchestration.results import ResultViewSpec, apply_result_view
from alertissimo.orchestration.runtime import WorkflowRun


COUNT = "summary.detection_count"
TIME = "summary.time.last_mjd"
SOURCE = "objects ZTF20bbbbbbb, ZTF20aaaaaaa from ztf via alerce\n"


def portfolio(oid, count_value, time_value, *, origin="ztf", duplicate=False):
    fields = {"identity.object_id": oid, "detection_count": count_value,
              "time.last_mjd": time_value}
    return Portfolio(
        internal_portfolio_id=InternalPortfolioId(f"{origin}:{oid}"),
        records=tuple(SemanticRecord(
            internal_record_id=InternalRecordId(f"{origin}:{oid}:{index}"),
            semantic_type=f"summary@{origin}:alerce", fields=fields,
        ) for index in range(2 if duplicate else 1)),
    )


def ids(items):
    return [summary_object_identity(item) for item in items]


def test_two_key_helper_preserves_inputs_unknowns_last_and_stable_identity_ties():
    items = [portfolio("B", 2, 20), portfolio("F", 2, None),
             portfolio("A", 2, 20), portfolio("C", 2, 10),
             portfolio("D", 1, 30), portfolio("E", None, 10),
             portfolio("G", 2, 0, duplicate=True), portfolio("H", 2, 20, origin="lsst")]
    original = tuple(items)
    view = ResultViewSpec(order_by=[{"expression": COUNT, "direction": "desc"},
                                    {"expression": TIME}])
    ordered = apply_result_view(items, view)
    assert ids(ordered) == [("ztf", "C"), ("lsst", "H"), ("ztf", "A"), ("ztf", "B"),
                            ("ztf", "F"), ("ztf", "D"), ("ztf", "E"), ("ztf", "G")]
    assert tuple(items) == original
    assert {id(item) for item in ordered} == {id(item) for item in items}
    assert apply_result_view(items, ResultViewSpec()) == original
    assert apply_result_view(reversed(items), view) == ordered


@pytest.mark.parametrize("direction,expected", [("asc", ["B", "A"]), ("desc", ["A", "B"])])
def test_unknowns_including_duplicate_records_are_last_in_both_directions(direction, expected):
    items = [portfolio("missing", None, 0), portfolio("A", 2, 0),
             portfolio("B", 1, 0), portfolio("duplicate", 99, 0, duplicate=True),
             portfolio("nonfinite", float("nan"), 0), portfolio("nonscalar", [1], 0)]
    ordered = apply_result_view(items, ResultViewSpec(order_by=[{
        "expression": COUNT, "direction": direction,
    }]))
    assert [oid for _, oid in ids(ordered)] == expected + ["duplicate", "missing", "nonfinite", "nonscalar"]


def test_qualified_helper_never_chooses_between_independent_assertions():
    item = portfolio("A", 100, 0)
    other = SemanticRecord(internal_record_id=InternalRecordId("fink"),
                           semantic_type="summary@ztf:fink",
                           fields={"identity.object_id": "A", "detection_count": 1})
    item = replace(item, records=(*item.records, other))
    low = portfolio("B", 2, 0)
    assert ids(apply_result_view([item, low], ResultViewSpec(order_by={"expression": COUNT}))) == [("ztf", "B"), ("ztf", "A")]
    assert ids(apply_result_view([item, low], ResultViewSpec(order_by={
        "expression": "summary@ztf:fink.detection_count",
    }))) == [("ztf", "A"), ("ztf", "B")]


def test_legacy_view_round_trip_normalizes_explicit_direction_and_does_not_mutate_input():
    raw = {"order_by": {"expression": " SUMMARY.time.last_mjd ", "direction": None}}
    before = json.dumps(raw)
    view = ResultViewSpec.model_validate(raw)
    assert view.model_dump(mode="json") == {"order_by": [{"expression": TIME, "direction": "asc"}]}
    assert ResultViewSpec.model_validate_json(view.model_dump_json()) == view
    assert json.dumps(raw) == before
    assert ResultViewSpec().model_dump(mode="json") == {"order_by": None}
    assert OrderByClause.model_validate({"kind": "order_by", **raw["order_by"]}).keys == view.order_by


@pytest.mark.parametrize("raw", [[], [{"expression": COUNT}, {"expression": "SUMMARY.detection_count"}]])
def test_empty_or_duplicate_keys_are_rejected(raw):
    with pytest.raises(ValidationError):
        ResultViewSpec(order_by=raw)


@pytest.mark.parametrize("expression", ["", "summary", "summary.time", "summary.no_such_container.no_such_field",
                                         "lightcurve.points", "lightcurve.points.time.mjd", "count(lightcurve.points)",
                                         'summary.detection_count = 1 or summary.detection_count'])
def test_view_accepts_only_valid_single_scalar_references(expression):
    with pytest.raises(ValueError):
        ResultViewSpec(order_by={"expression": expression})


def test_multi_key_parser_and_saved_surface_use_canonical_explicit_keys():
    surface = parse_surface_script(SOURCE + "order by SUMMARY.time.last_mjd desc, summary.detection_count\n")
    raw = surface.model_dump(mode="json")
    assert raw["clauses"][0]["keys"] == [
        {"expression": TIME, "direction": "desc"}, {"expression": COUNT, "direction": "asc"},
    ]
    assert SurfaceScript.model_validate_json(surface.model_dump_json()) == surface
    with pytest.raises(DSLParseError, match="duplicate order by expression"):
        parse_surface_script(SOURCE + f"order by {COUNT}, SUMMARY.detection_count desc")


class Executor:
    def __init__(self):
        self.calls = []
        self.sequence = count()

    def execute(self, broker, origin, endpoint, params=None, headers=None):
        assert (broker, origin, endpoint) == ("alerce", "ztf", "query_object")
        self.calls.append(dict(params))
        oid = params["oid"]
        return ExecutionResult(payload={
            "oid": oid, "ndet": 2 if "bbbb" in oid else 1,
            "meanra": 120., "meandec": -6., "firstmjd": 59000., "lastmjd": 59002.,
        }, execution_provenance=InternalExecutionProvenance(
            internal_execution_id=InternalExecutionId(f"order:{next(self.sequence)}"),
            broker=broker, origin=origin, endpoint=endpoint, params=params,
        ))


def test_runnable_order_intent_never_changes_execution_and_export_uses_pure_helper():
    source = SOURCE + f"order by {COUNT}, {TIME} desc\n"
    validation = validate_dsl(source, continue_from=None)
    assert validation.is_runnable, validation.lowering_error
    assert validation.compilation.view.model_dump(mode="json") == {"order_by": [
        {"expression": "summary@ztf:alerce.detection_count", "direction": "asc"},
        {"expression": "summary@ztf:alerce.time.last_mjd", "direction": "desc"},
    ]}
    plain_executor, ordered_executor = Executor(), Executor()
    plain = execute_dsl(SOURCE, executor=plain_executor, continue_from=None)
    ordered = execute_dsl(source, executor=ordered_executor, continue_from=None)
    assert plain.workflow == ordered.workflow
    assert plain_executor.calls == ordered_executor.calls
    assert ids(plain.portfolios) == ids(ordered.portfolios)
    before = ordered.portfolios
    output = ordered.to_dict()
    assert output["view"] == validation.compilation.view.model_dump(mode="json")
    # Serialization is a presentation/export boundary, not a mutation of the run.
    from alertissimo.data_layer.runtime.serialization import portfolio_to_dict
    assert output["portfolios"] == [portfolio_to_dict(item) for item in apply_result_view(before, ordered.view)]
    assert ordered.portfolios == before
    assert ids(apply_result_view(before, ordered.view)) == [("ztf", "ZTF20aaaaaaa"), ("ztf", "ZTF20bbbbbbb")]


def test_ambiguous_unqualified_multi_broker_reference_requires_qualifier():
    source = SOURCE.replace("via alerce", "via alerce, fink")
    invalid = validate_dsl(source + f"order by {COUNT}", continue_from=None)
    assert not invalid.is_valid
    assert "qualify" in str(invalid.lowering_error or invalid.semantic.errors)
    qualified = validate_dsl(source + "order by summary@ztf:alerce.detection_count", continue_from=None)
    assert qualified.is_runnable, qualified.lowering_error


def test_version_11_result_refused_by_version_10_runtime_and_legacy_workflow_unchanged(monkeypatch):
    from alertissimo.orchestration.ir import models
    result = execute_dsl(SOURCE + f"order by {COUNT}", executor=Executor(), continue_from=None)
    raw = result.to_dict()
    assert raw["workflow"]["dsl_version"] == models.CURRENT_DSL_VERSION
    from stored_ir_fixtures import v45_snapshot

    raw["workflow"] = v45_snapshot(result.workflow, 11)
    legacy = WorkflowIR.model_validate(v45_snapshot(result.workflow, 10))
    assert legacy.dsl_version == 47
    extended = compile_surface_fragment(parse_surface_fragment(f"order by {COUNT}"), legacy)
    assert extended.workflow.steps == legacy.steps and extended.workflow.dsl_version == 47
    monkeypatch.setattr(models, "CURRENT_DSL_VERSION", 10)
    with pytest.raises(ValidationError, match="newer than supported version 10"):
        WorkflowIR.model_validate(raw["workflow"])
    with pytest.raises(ValidationError, match="newer than supported version 10"):
        WorkflowRun.model_validate({**raw["run"], "workflow": raw["workflow"]})


def test_quantity_ordering_uses_new_scalar_leaf_and_refuses_retired_view_path():
    with pytest.raises(ValidationError, match="recompile from its DSL text"):
        ResultViewSpec.model_validate({"order_by": {"expression": "crossmatch@ned:alerce.redshift.value"}})
    view = ResultViewSpec(order_by={"expression": "crossmatch@ned:alerce.redshift"})
    items = [portfolio("B", 1, 0), portfolio("A", 1, 0)]
    items = [replace(item, records=(*item.records, SemanticRecord(
        InternalRecordId(f"ned:{i}"), "crossmatch@ned:alerce",
        {"redshift": z, "redshift.error": .001},
    ))) for i, (item, z) in enumerate(zip(items, [.1, 0.]))]
    assert ids(apply_result_view(items, view)) == [("ztf", "A"), ("ztf", "B")]
    assert ids(items) == [("ztf", "B"), ("ztf", "A")]


def test_result_ordering_canonicalizes_fixed_keys_but_preserves_literal_parameters():
    from alertissimo.orchestration.results import ResultOrderSpec
    key = ResultOrderSpec(expression='Crossmatch@gaia_dr3:antares.Photometry.G.Mag')
    assert key.expression == 'crossmatch@gaia_dr3:antares.photometry.G.mag'
    assert key.reference.field_path == 'photometry.G.mag'
    key = ResultOrderSpec(expression='classification@lc_classifier:alerce.Assessment.SNIa.Probability')
    assert key.expression == 'classification@lc_classifier:alerce.assessment.SNIa.probability'
    with pytest.raises(ValidationError, match='duplicate order by expression'):
        ResultViewSpec(order_by=[{'expression': 'summary.Position.RA'}, {'expression': 'summary.position.ra'}])
