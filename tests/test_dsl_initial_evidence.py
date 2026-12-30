"""Initial evidence uses existing Gets and the same acquisition path as Confirm."""

from copy import deepcopy
from itertools import count
from pathlib import Path

import pytest
from pydantic import ValidationError

from alertissimo.api import execute_dsl, validate_dsl
from alertissimo.data_layer.execution import ExecutionResult
from alertissimo.data_layer.execution.policy import ExecutionPolicy
from alertissimo.data_layer.representations import InternalExecutionId, InternalExecutionProvenance
from alertissimo.data_layer.runtime.capability_graph import build_capability_graph
from stored_ir_fixtures import v45_snapshot
from alertissimo.orchestration.ir import PruneStep, RetrieveMeasurementStep, RetrieveSummaryStep, RetrievePopulationStep, Source, TargetSelector, WorkflowIR
from alertissimo.orchestration.ir.predicates import ComparisonPredicate, PredicateLiteral, SemanticReference
from alertissimo.orchestration.normalization import normalize_workflow_execution, summary_object_identity
from alertissimo.orchestration.runtime import WorkflowExecutionError


IDS = ("ZTF20aaaaaaa", "ZTF20bbbbbbb", "ZTF20ccccccc")
MAG = "measurement@ztf:alerce.photometry.g.psf.mag < 19"
COUNT = "count(measurement@ztf:alerce where photometry.g.psf.mag < 19) >= 3"
MEAN = "summary.photometry.g.psf.mag.mean < 19mag"
CONE = "objects from ztf via alerce\ninside (10, 20, 30arcsec)\n"
LOOKUP = "objects " + ", ".join(IDS) + " from ztf via alerce\n"


@pytest.fixture(scope="module")
def graph():
    return build_capability_graph()


class Executor:
    def __init__(self, fail=(), ids=IDS, *, omit_params=False):
        self.fail = set(fail)
        self.ids = ids
        self.omit_params = omit_params
        self.calls = []
        self.sequence = count()
        self.policy = ExecutionPolicy(2, 3, Path("initial-evidence-policy"), 10, 30, 30)

    def execute(self, broker, origin, endpoint, params=None, headers=None):
        assert (broker, origin) == ("alerce", "ztf")
        params = deepcopy(dict(params or {}))
        self.calls.append((endpoint, params))
        def summary(oid):
            return {"oid": oid, "meanra": 10.0, "meandec": 20.0, "ndet": 3,
                    "firstmjd": 60000.0, "lastmjd": 60000.0 + (2 if self.ids.index(oid) == 0 else 3 if self.ids.index(oid) == 1 else 1),
                    "class": "SNII", "classifier": "lc_classifier", "probability": 0.9}
        if endpoint == "query_objects":
            chosen = str(params.get("oid", ",".join(self.ids))).split(",")
            payload = {"items": [summary(oid) for oid in reversed(chosen)], "total": len(chosen)}
        elif endpoint == "query_object":
            payload = summary(params["oid"])
        elif endpoint == "query_magstats":
            oid = params["oid"]
            if oid in self.fail:
                raise RuntimeError("controlled evidence outage")
            payload = [{"fid": 1, "magmean": 20. if self.ids.index(oid) == 1 else 18.}]
        elif endpoint == "query_probabilities":
            payload = [{"classifier_name": "lc_classifier", "class_name": "SNII",
                        "classifier_version": "fixture", "ranking": 1, "probability": 0.9}]
        elif endpoint == "query_lightcurve":
            oid = params["oid"]
            if oid in self.fail:
                raise RuntimeError("controlled evidence outage")
            magnitude = 20.0 if self.ids.index(oid) == 1 else 18.0
            payload = {"detections": [
                {"oid": oid, "candid": 100 * self.ids.index(oid) + index + 1, "fid": 1,
                 "mjd": 60000.0 + index / 10, "magpsf": magnitude, "sigmapsf": 0.1}
                for index in range(3)], "non_detections": []}
        elif endpoint == "query_forced_photometry":
            payload = []
        else:
            raise AssertionError(endpoint)
        return ExecutionResult(payload=payload, execution_provenance=InternalExecutionProvenance(
            InternalExecutionId(f"initial:{next(self.sequence)}"), broker, origin, endpoint,
            # Ordinary receipts include actual invocation parameters. Omission
            # is opt-in for the automatic-evidence recovery regression below.
            params={} if self.omit_params else params,
        ))


def ids(result):
    return [summary_object_identity(portfolio)[1] for portfolio in result.portfolios]


@pytest.mark.parametrize("population", [CONE, LOOKUP])
@pytest.mark.parametrize("condition", [MEAN, MEAN + " and summary.position.ra > 5"])
def test_initial_missing_material_is_retrieved_then_the_whole_condition_selects(graph, population, condition):
    source = population + "where " + condition
    validation = validate_dsl(source, graph=graph, continue_from=None)
    assert validation.is_runnable, validation.lowering_error
    workflow = validation.compilation.workflow
    retrieval, = (step for step in workflow.steps if isinstance(step, RetrieveSummaryStep))
    assert retrieval.evidence_for == len(workflow.steps) - 1
    executor = Executor()
    result = execute_dsl(source, graph=graph, executor=executor, continue_from=None)
    assert set(ids(result)) == {IDS[0], IDS[2]}
    assert sorted(params["oid"] for endpoint, params in executor.calls if endpoint == "query_magstats") == list(IDS)
    replayed = normalize_workflow_execution(result.staged.execution, graph=graph)
    assert {summary_object_identity(p)[1] for p in replayed.steps[-1].portfolios} == {IDS[0], IDS[2]}


def test_native_class_narrows_but_count_stays_local(graph):
    source = ('objects from ztf via alerce\nfetch classification from lc_classifier\nfetch measurement\n'
              'filter classification@lc_classifier:alerce.best.class = "SNII" and ' + COUNT)
    executor = Executor()
    result = execute_dsl(source, graph=graph, executor=executor, continue_from=None)
    assert set(ids(result)) == {IDS[0], IDS[2]}
    discovery = next(params for endpoint, params in executor.calls if endpoint == "query_objects")
    assert discovery["class_name"] == "SNII"
    assert not any("count" in str(value) or "measurement" in str(value) for value in discovery.values())


def test_automatic_evidence_retains_bound_params_when_executor_omits_them(graph):
    source = f"object {IDS[0]} from ztf via alerce\nwhere {MEAN}"
    result = execute_dsl(source, graph=graph, executor=Executor(omit_params=True), continue_from=None)
    assert ids(result) == [IDS[0]]
    retrieval = result.staged.execution.steps[1]
    execution, = retrieval.executions
    assert execution.execution_provenance.params["oid"] == IDS[0]


def test_latest_ranks_only_after_all_initial_evidence(graph):
    executor = Executor()
    result = execute_dsl(CONE + "latest 1 where " + MEAN, graph=graph,
                         executor=executor, continue_from=None)
    assert ids(result) == [IDS[0]]  # Newest B fails; A outranks the other supporter C.
    assert len([1 for endpoint, _ in executor.calls if endpoint == "query_magstats"]) == 3
    assert result.compilation.workflow.steps[-1].op == "latest"
    assert result.compilation.workflow.steps[-2].where is not None


def test_one_failed_candidate_is_excluded_with_bounded_route_warning_and_replay(graph):
    executor = Executor(fail=[IDS[0]])
    result = execute_dsl(CONE + "where " + MEAN, graph=graph, executor=executor, continue_from=None)
    assert ids(result) == [IDS[2]]
    warnings = [warning for step in result.run.steps for warning in step.warnings
                if warning.startswith("evidence_unavailable:")]
    assert len(warnings) == 1
    assert "count=1" in warnings[0] and IDS[0] in warnings[0] and "for Filter" in warnings[0]
    replayed = normalize_workflow_execution(result.staged.execution, graph=graph)
    assert [summary_object_identity(p)[1] for p in replayed.steps[-1].portfolios] == [IDS[2]]


def test_all_failed_summary_calls_leave_the_condition_unknown(graph):
    result = execute_dsl(CONE + "where " + MEAN, graph=graph, executor=Executor(fail=IDS), continue_from=None)
    assert not result.portfolios
    assert any("evidence_unavailable:" in warning for step in result.run.steps for warning in step.warnings)


def test_route_warning_has_a_full_count_and_at_most_ten_ids(graph):
    from ast import literal_eval
    population = tuple(f"ZTF20test{index:03d}" for index in range(20))
    executor = Executor(fail=population[:12], ids=population)
    source = "objects " + ", ".join(population) + " from ztf via alerce\nwhere " + MEAN
    result = execute_dsl(source, graph=graph, executor=executor, continue_from=None)
    warning, = (warning for step in result.run.steps for warning in step.warnings
                if warning.startswith("evidence_unavailable:"))
    assert "count=12" in warning
    assert len(literal_eval(warning.split("ids=", 1)[1])) == 10
    assert len(result.portfolios) == 8


def test_boolean_branches_are_verified_whole_and_outages_never_become_positive_not(graph):
    either = execute_dsl(CONE + "where " + MEAN + " or summary.detection_count >= 1", graph=graph,
                         executor=Executor(), continue_from=None)
    assert set(ids(either)) == set(IDS)
    negated = execute_dsl(CONE + "where not (" + MEAN + ")", graph=graph,
                         executor=Executor(fail=[IDS[0]]), continue_from=None)
    assert ids(negated) == [IDS[1]]


@pytest.mark.parametrize("requirement", ["fetch measurement", "fetch measurement.photometry"])
def test_explicit_retrieval_wins_without_duplicate_calls_and_stays_strict(graph, requirement):
    source = f"object {IDS[0]} from ztf via alerce\n{requirement}\nwhere {MAG}"
    validation = validate_dsl(source, graph=graph, continue_from=None)
    assert validation.is_runnable, validation.lowering_error
    retrievals = [step for step in validation.compilation.workflow.steps if isinstance(step, RetrieveMeasurementStep)]
    assert len(retrievals) == 1 and retrievals[0].evidence_for is None
    executor = Executor()
    assert ids(execute_dsl(source, graph=graph, executor=executor, continue_from=None)) == [IDS[0]]
    assert len([1 for endpoint, _ in executor.calls if endpoint == "query_lightcurve"]) == 1
    failed = Executor(fail=[IDS[0]])
    with pytest.raises(WorkflowExecutionError, match="controlled evidence outage"):
        execute_dsl(source, graph=graph, executor=failed, continue_from=None)
    assert len([1 for endpoint, _ in failed.calls if endpoint == "query_lightcurve"]) == 1


def test_roundtrip_and_continuation_preserve_the_evidence_index_without_new_calls(graph):
    executor = Executor(fail=[IDS[0]])
    parent = execute_dsl(LOOKUP + "where " + MEAN, graph=graph, executor=executor, continue_from=None)
    saved, calls = parent.to_dict(), deepcopy(executor.calls)
    workflow = WorkflowIR.model_validate_json(parent.compilation.workflow.model_dump_json())
    assert workflow == parent.compilation.workflow
    assert next(step.evidence_for for step in workflow.steps if isinstance(step, RetrieveSummaryStep)) == 1
    child = execute_dsl("filter " + MEAN, graph=graph, executor=executor, continue_from=parent)
    assert ids(child) == [IDS[2]] and executor.calls == calls
    assert parent.to_dict() == saved
    assert child.compilation.workflow.steps[:len(workflow.steps)] == workflow.steps


def evidence_workflow():
    predicate = ComparisonPredicate(left=SemanticReference(semantic_type="measurement", field_path="time.mjd"),
                                    operator=">", right=PredicateLiteral(value=60000))
    return WorkflowIR(steps=[RetrievePopulationStep(target=TargetSelector(ids=[IDS[0]], kind="object"),
                                        sources=[Source(broker="alerce", origin="ztf")]),
                             RetrieveMeasurementStep(sources=[Source(broker="alerce", origin="ztf")], evidence_for=2),
                             PruneStep(where=predicate)])


@pytest.mark.parametrize("target", [0, 1, 9, -1, True, 2.0])
def test_evidence_index_rejects_invalid_targets(target):
    raw = evidence_workflow().model_dump()
    raw["steps"][1]["evidence_for"] = target
    with pytest.raises(ValidationError):
        WorkflowIR.model_validate(raw)


def test_evidence_index_cannot_skip_a_condition_and_only_gets_accept_it():
    raw = evidence_workflow().model_dump()
    raw["steps"].append(deepcopy(raw["steps"][-1]))
    raw["steps"][1]["evidence_for"] = 3
    with pytest.raises(ValidationError, match="evidence_for must serve the next condition of its population"):
        WorkflowIR.model_validate(raw)
    raw = evidence_workflow().model_dump()
    raw["steps"][0]["evidence_for"] = 2
    with pytest.raises(ValidationError):
        WorkflowIR.model_validate(raw)


def test_evidence_version_and_unset_serialization(monkeypatch):
    from alertissimo.orchestration.ir import models
    workflow = evidence_workflow()
    assert workflow.dsl_version == 49
    assert "evidence_for" not in RetrieveMeasurementStep().model_dump()
    raw = v45_snapshot(workflow, 3)
    with pytest.raises(ValidationError, match="initial evidence requires dsl_version 4"):
        WorkflowIR.model_validate(raw)
    monkeypatch.setattr(models, "CURRENT_DSL_VERSION", 3)
    with pytest.raises(ValidationError, match="newer than supported"):
        WorkflowIR.model_validate_json(workflow.model_dump_json())
