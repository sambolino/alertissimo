"""Public regressions for predicate loss and premature discovery pruning.

Synthetic two-object responses keep selection and call attribution explicit.
The executor never contacts a provider; no captured payloads are modified.
"""

from copy import deepcopy
from datetime import datetime, timedelta, timezone
from itertools import count

import pytest

from alertissimo.api import execute_dsl, validate_dsl
from alertissimo.data_layer.execution import ExecutionResult
from alertissimo.data_layer.representations import InternalExecutionId, InternalExecutionProvenance
from alertissimo.data_layer.runtime.capability_graph import build_capability_graph
from alertissimo.dsl import (
    DSLParseError, FilterClause, SurfaceLoweringError, SurfaceScript,
    lower_surface, parse_surface_script,
)
from alertissimo.orchestration.normalization import summary_object_identity
from alertissimo.orchestration.planner import PlanningDeferredError


A, B = "ZTF21abfmbix", "ZTF20acpwljl"
LOOKUP = f"objects {A}, {B} from ztf via alerce\n"
CONE = "objects from ztf via alerce\ninside (124.87996115142856, -6.0205001, 5arcsec)\n"
CONDITION = 'classification@fink:fink.best.class = "SN candidate"'


@pytest.fixture(scope="module")
def graph():
    return build_capability_graph()


def identities(portfolios):
    return {summary_object_identity(portfolio) for portfolio in portfolios}


def summary(oid):
    return {"oid": oid, "meanra": 124.87996115142856, "meandec": -6.0205001,
            "firstmjd": 58000.0, "lastmjd": 61001.0 if oid == A else 59000.0, "ndet": 2}


class ReplayExecutor:
    def __init__(self):
        self.calls = []
        self.ids = count()

    def execute(self, broker, origin, endpoint, params=None, headers=None):
        params = dict(params or {})
        assert origin == "ztf"
        self.calls.append((broker, endpoint, deepcopy(params)))
        if (broker, endpoint) == ("alerce", "query_object"):
            assert params["oid"] in {A, B}
            payload = summary(params["oid"])
        elif (broker, endpoint) == ("alerce", "query_objects"):
            payload = {"items": [summary(A), summary(B)]}
        elif (broker, endpoint) == ("alerce", "query_lightcurve"):
            payload = {"detections": [{"oid": params["oid"], "candid": 8000, "mjd": 60000.0,
                                       "fid": 1, "magpsf": 19.0, "sigmapsf": 0.1}],
                       "non_detections": []}
        else:
            assert (broker, endpoint) == ("fink", "objects")
            payload = [
                {"i:objectId": oid, "i:candid": 1000 + index * 10 + point,
                 "i:jd": 2460000.5 + point, "i:fid": 1,
                 "i:magpsf": 19.0 + point / 10, "i:sigmapsf": 0.1,
                 "i:ra": 124.87996115142856, "i:dec": -6.0205001,
                 "i:ndethist": 2, "v:classification": "SN candidate" if oid == A else "AGN"}
                for index, oid in enumerate(params["objectId"].split(","))
                for point in range(2)
            ]
        return ExecutionResult(
            payload=payload,
            execution_provenance=InternalExecutionProvenance(
                internal_execution_id=InternalExecutionId(f"preservation:{next(self.ids)}"),
                broker=broker, origin=origin, endpoint=endpoint, params=params,
            ),
        )


@pytest.mark.parametrize("tail", [
    'fetch classification via fink where best.class = "SN candidate"\n',
    'fetch classification via fink where (best.class = "SN candidate" or best.class = "Kilonova") and exists best.class\n',
    f"fetch classification via fink\nfilter {CONDITION}\n",
    f"fetch classification from fink via fink where {CONDITION}\n",
    f"fetch classification from fink via fink\nwhere {CONDITION}\n",
])
def test_lookup_conditions_retrieve_then_select_instead_of_disappearing(graph, tail):
    executor = ReplayExecutor()
    source = LOOKUP + tail
    validation = validate_dsl(source, graph=graph, continue_from=None)
    assert validation.is_runnable, validation.lowering_error
    assert executor.calls == []
    result = execute_dsl(source, graph=graph, executor=executor, continue_from=None)

    assert [step.op for step in result.workflow.steps] == ["population", "get_classification"]
    assert identities(result.portfolios) == {("ztf", A)}
    assert identities(result.result.steps[1].portfolios) == identities(result.portfolios)
    assert [endpoint for _, endpoint, _ in executor.calls] == ["query_object", "query_object", "objects"]
    assert executor.calls[-1][2] == {"objectId": f"{A},{B}"}
    # Candidate selection retains all observations of the survivor.
    assert sum(record.semantic_type == "measurement@ztf:fink"
               for portfolio in result.portfolios for record in portfolio.records) == 2


def test_fresh_scoped_lookup_matches_continuation_without_changing_prior_result(graph):
    clause = 'fetch classification via fink where best.class = "SN candidate"\n'
    fresh = execute_dsl(LOOKUP + clause, graph=graph, executor=ReplayExecutor(), continue_from=None)
    executor = ReplayExecutor()
    first = execute_dsl(LOOKUP, graph=graph, executor=executor, continue_from=None)
    snapshot = first.to_dict()
    assert validate_dsl(clause, graph=graph, continue_from=first).is_runnable
    second = execute_dsl(clause, graph=graph, executor=executor, continue_from=first)

    assert identities(fresh.portfolios) == identities(second.portfolios) == {("ztf", A)}
    assert first.to_dict() == snapshot
    assert second.workflow.steps[:len(first.workflow.steps)] == first.workflow.steps
    assert [endpoint for _, endpoint, _ in executor.calls] == ["query_object", "query_object", "objects"]


def test_lookup_conditions_run_before_an_explicit_later_filter(graph):
    source = (LOOKUP + 'fetch classification via fink where best.class = "SN candidate"\n'
              + "filter summary.detection_count >= 1\n")
    result = execute_dsl(source, graph=graph, executor=ReplayExecutor(), continue_from=None)
    assert [step.op for step in result.workflow.steps] == ["population", "get_classification"]
    assert identities(result.result.steps[1].portfolios) == identities(result.portfolios)
    assert identities(result.portfolios) == {("ztf", A)}


def test_summary_only_lookup_condition_is_not_silently_ignored(graph):
    executor = ReplayExecutor()
    result = execute_dsl(LOOKUP + "where summary.detection_count > 2\n",
                         graph=graph, executor=executor, continue_from=None)
    assert [step.op for step in result.workflow.steps] == ["population"]
    assert result.portfolios == ()
    assert len(executor.calls) == 2


def test_lookup_adjacent_confirmation_keeps_its_proposition_in_confirm():
    workflow = lower_surface(parse_surface_script(
        LOOKUP + 'fetch classification via fink\nconfirm by 1 via fink where classification.best.class = "SN candidate"\n'
    )).workflow
    assert [step.op for step in workflow.steps] == ["population", "get_classification", "confirm"]
    assert workflow.steps[2].condition is not None


@pytest.mark.parametrize("clause", [
    "inside (1, 2, 5arcsec)", "within 7d", "first within 7d",
])
def test_unrepresented_lookup_constraints_fail_before_execution(graph, clause):
    source = LOOKUP + clause + "\n"
    with pytest.raises(DSLParseError, match="lookup candidates cannot carry search constraints"):
        parse_surface_script(source)
    assert not validate_dsl(source, graph=graph, continue_from=None).is_runnable
    executor = ReplayExecutor()
    with pytest.raises(DSLParseError, match="lookup candidates cannot carry search constraints"):
        execute_dsl(source, graph=graph, executor=executor, continue_from=None)
    assert executor.calls == []


@pytest.mark.parametrize("clause", [
    "where summary.detection_count > 2", "inside (1, 2, 5arcsec)",
    "within 7d",
])
def test_late_candidate_constraints_are_rejected_instead_of_dropped(graph, clause):
    source = CONE + "filter exists summary.identity.object_id\n" + clause + "\n"
    if clause.startswith("where"):
        with pytest.raises(DSLParseError, match="where belongs"):
            parse_surface_script(source)
    assert not validate_dsl(source, graph=graph, continue_from=None).is_runnable
    executor = ReplayExecutor()
    error = DSLParseError if clause.startswith("where") else SurfaceLoweringError
    with pytest.raises(error, match="belongs to"):
        execute_dsl(source, graph=graph, executor=executor, continue_from=None)
    assert executor.calls == []


@pytest.mark.parametrize("clause", [
    "where summary.detection_count > 2", "inside (1, 2, 5arcsec)",
    "within 7d",
])
def test_direct_surface_input_cannot_bypass_late_constraint_guard(clause):
    base = parse_surface_script(CONE)
    late = parse_surface_script("objects from ztf via alerce\n" + clause + "\n").clauses[0]
    surface = SurfaceScript(
        candidates=base.candidates,
        clauses=(*base.clauses, FilterClause(condition="exists summary.identity.object_id"), late),
    )
    with pytest.raises(SurfaceLoweringError) as caught:
        lower_surface(surface)
    assert caught.value.code == "late_candidate_constraint"


def test_missing_discovery_summary_field_has_a_batched_completion_route(graph):
    source = ("objects from ztf via lasair\ninside (124.87996115142856, -6.0205001, 5arcsec)\n"
              "where summary.detection_count >= 5\n")
    validation = validate_dsl(source, graph=graph, continue_from=None)
    assert validation.is_runnable, validation.lowering_error
    assert [step.op for step in validation.compilation.workflow.steps] == ["population", "get_summary"]
    assert [plan.endpoint for plan in validation.plan.steps[1].endpoint_plans] == ["objects"]


@pytest.mark.parametrize("tail", [
    'fetch classification via fink where best.class = "SN candidate"\n',
    f"fetch classification via fink\nfilter {CONDITION}\n",
    f"fetch classification via fink where {CONDITION}\n",
    f"fetch classification via fink\nwhere {CONDITION}\n",
    'fetch classification via fink where (best.class = "SN candidate" or best.class = "Kilonova") and exists best.class\n',
])
def test_cross_broker_cone_condition_runs_after_its_classification_retrieval(graph, tail):
    executor = ReplayExecutor()
    source = CONE + tail
    validation = validate_dsl(source, graph=graph, continue_from=None)
    assert validation.is_runnable, validation.lowering_error
    assert executor.calls == []
    result = execute_dsl(source, graph=graph, executor=executor, continue_from=None)
    assert [step.op for step in result.workflow.steps] == ["population", "get_classification"]
    assert result.workflow.steps[0].condition is None
    assert result.workflow.steps[-1].condition is not None
    assert identities(result.result.steps[0].portfolios) == {("ztf", A), ("ztf", B)}
    assert identities(result.result.steps[1].portfolios) == identities(result.portfolios)
    assert identities(result.portfolios) == {("ztf", A)}
    assert [name for _, name, _ in executor.calls] == ["query_objects", "objects"]
    assert executor.calls[-1][2] == {"objectId": f"{A},{B}"}
    assert sum(r.semantic_type == "measurement@ztf:fink" for p in result.portfolios for r in p.records) == 2


def test_cross_broker_initial_selection_precedes_later_filter_and_retrieval(graph):
    executor = ReplayExecutor()
    source = CONE + 'fetch classification via fink where best.class = "SN candidate"\n'
    first = execute_dsl(source, graph=graph, executor=executor, continue_from=None)
    snapshot = first.to_dict()
    second = execute_dsl("filter summary.detection_count >= 1\nfetch lightcurve via fink\n",
                         graph=graph, executor=executor, continue_from=first)
    assert first.to_dict() == snapshot
    assert second.workflow.steps[:len(first.workflow.steps)] == first.workflow.steps
    assert identities(second.portfolios) == {("ztf", A)}
    assert [name for _, name, _ in executor.calls] == ["query_objects", "objects", "objects"]
    assert executor.calls[-1][2] == {"objectId": A}


def test_later_explicit_request_does_not_suppress_initial_evidence_retrieval(graph):
    source = (CONE + f"fetch classification via fink where {CONDITION}\n"
              + "filter summary.detection_count >= 1\nfetch classification from fink via fink\n")
    executor = ReplayExecutor()
    result = execute_dsl(source, graph=graph, executor=executor, continue_from=None)
    assert [step.op for step in result.workflow.steps] == ["population", "get_classification", "get_classification"]
    assert identities(result.result.steps[0].portfolios) == {("ztf", A), ("ztf", B)}
    assert identities(result.result.steps[1].portfolios) == {("ztf", A)}
    assert identities(result.portfolios) == {("ztf", A)}
    assert executor.calls[1][2] == {"objectId": f"{A},{B}"}


def test_initial_cross_broker_predicate_requires_mapped_get_fields(graph):
    source = CONE + "fetch classification via fink where best.probability >= 0.8\n"
    validation = validate_dsl(source, graph=graph, continue_from=None)
    assert not validation.is_runnable
    assert [issue.code for issue in validation.semantic.errors] == ["undeliverable_condition_path"]
    executor = ReplayExecutor()
    with pytest.raises(SurfaceLoweringError, match="ontology_undeliverable_condition_path"):
        execute_dsl(source, graph=graph, executor=executor, continue_from=None)
    assert executor.calls == []


@pytest.mark.parametrize("source, scales", [
    (CONE.replace("from ztf", "from lsst") + 'within 7d\nfetch classification via fink where best.class = "SN candidate"\n',
     {"lsst": "tai"}),
    ('objects from ztf, lsst via alerce\nwithin 7d\nfetch classification via fink where best.class = "SN candidate"\n',
     {"ztf": "utc", "lsst": "tai"}),
])
def test_admitted_alerce_lsst_time_preserves_the_whole_cross_broker_condition(graph, source, scales):
    validation = validate_dsl(source, graph=graph, continue_from=None)
    assert validation.is_runnable, validation
    assert {plan.origin: plan.time_selection.time_scale for plan in validation.plan.steps[0].endpoint_plans
            if plan.time_selection is not None} == scales
    workflow = validation.compilation.workflow
    assert workflow.steps[-1].op == "get_classification"
    condition = workflow.steps[-1].condition
    assert condition.operator == "=" and condition.left.field_path == "best.class"
    assert condition.right.value == "SN candidate"


def test_unbounded_cross_broker_condition_still_requires_a_discovery_bound(graph):
    source = 'objects from ztf via alerce\nfetch classification via fink where best.class = "SN candidate"\n'
    assert not validate_dsl(source, graph=graph, continue_from=None).is_runnable
    executor = ReplayExecutor()
    with pytest.raises((PlanningDeferredError, SurfaceLoweringError)):
        execute_dsl(source, graph=graph, executor=executor, continue_from=None)
    assert executor.calls == []


@pytest.mark.parametrize("population", ["objects from ztf via alerce\nwithin 7d\n", CONE])
def test_bounded_cross_broker_condition_acquires_missing_evidence_before_confirmation(graph, population):
    source = population + f"where {CONDITION}\nconfirm by 1 via fink\n"
    clock = datetime(1858, 11, 17, tzinfo=timezone.utc) + timedelta(days=60002)
    result = execute_dsl(source, graph=graph, executor=ReplayExecutor(), reference_time=clock, continue_from=None)
    assert identities(result.portfolios) == {("ztf", A)}
    root, evidence, confirm = result.workflow.steps
    assert root.condition is None
    assert evidence.op == "get_classification" and evidence.sources[0].broker == "fink"
    assert evidence.evidence_for == 1 and evidence.where is not None
    assert confirm.op == "confirm" and confirm.where is None
    evidence_call, = result.staged.execution.steps[1].executions
    assert evidence_call.execution_provenance.params["objectId"] == f"{A},{B}"
    confirmation_call, = result.staged.execution.steps[2].executions
    assert confirmation_call.execution_provenance.params["objectId"] == A
    assert any(record.semantic_type == "classification@fink" and record.get("best.class") == "SN candidate"
               for portfolio in result.portfolios for record in portfolio.records)


def test_available_discovery_residual_still_selects_from_real_material(graph):
    executor = ReplayExecutor()
    result = execute_dsl(CONE + "where summary.time.last_mjd < 60000\n",
                         graph=graph, executor=executor, continue_from=None)
    assert identities(result.portfolios) == {("ztf", B)}
    assert [endpoint for _, endpoint, _ in executor.calls] == ["query_objects"]


def test_dynamic_mapped_measurement_fields_remain_admitted(graph):
    source = ('objects from ztf via fink\nwithin 7d\n'
              'fetch classification where best.class = "SN candidate"\n'
              'fetch measurement\nfilter measurement@ztf:fink.photometry.g.psf.mag < 20\n')
    validation = validate_dsl(source, graph=graph, continue_from=None)
    assert validation.is_runnable, validation.lowering_error
