"""Missing initial classification uses existing Gets and composite receipts."""

from copy import deepcopy
from datetime import datetime, timedelta, timezone
from itertools import count
from pathlib import Path

import pytest

from alertissimo.api import execute_dsl, validate_dsl
from alertissimo.data_layer.execution import EndpointRegistry, ExecutionResult
from alertissimo.data_layer.execution.policy import ExecutionPolicy
from alertissimo.data_layer.representations import InternalExecutionId, InternalExecutionProvenance
from alertissimo.data_layer.runtime.capability_graph import build_capability_graph
from alertissimo.dsl import SurfaceLoweringError
from alertissimo.orchestration.ir import GetClassificationStep, WorkflowIR
from alertissimo.orchestration.local_semantics import finalize_local_semantics
from alertissimo.orchestration.normalization import normalize_workflow_execution, summary_object_identity
from alertissimo.orchestration.runtime import WorkflowExecutionError


IDS = ("ZTF20aaaaaaa", "ZTF20bbbbbbb", "ZTF20ccccccc")
CONE = "objects from ztf via alerce\ninside (10, 20, 5arcsec)\n"
LOOKUP = "objects " + ", ".join(IDS) + " from ztf via alerce\n"
ASSESSMENT = "classification@lc_classifier:alerce.assessment.snia"
RAW = f'{ASSESSMENT}.class = "SNIa" and {ASSESSMENT}.probability >= 0.8'
TAXON = 'classification.best.taxon = "supernova"'


@pytest.fixture(scope="module")
def graph():
    return build_capability_graph()


class Executor:
    def __init__(self, *, fail=(), empty=()):
        self.fail, self.empty = set(fail), set(empty)
        self.calls, self.sequence = [], count()
        self.policy = ExecutionPolicy(2, 3, Path("classification-evidence-policy"), 30, 50, 50)

    def execute(self, broker, origin, endpoint, params=None, headers=None):
        assert (broker, origin) == ("alerce", "ztf")
        params = deepcopy(dict(params or {}))
        self.calls.append((endpoint, params))
        oid, method = params.get("oid"), params.get("classifier")
        if (endpoint, oid, method) in self.fail:
            raise RuntimeError("controlled classification evidence outage")

        def label(oid):
            return "SNIa" if oid in IDS[:2] else "AGN"

        def summary(oid):
            return {"oid": oid, "meanra": 10.0, "meandec": 20.0, "ndet": 3,
                    "firstmjd": 59000.0, "lastmjd": 60003.0 - IDS.index(oid)}

        if endpoint == "query_object":
            payload = summary(oid)
        elif endpoint == "query_objects":
            chosen = tuple(str(oid).split(",")) if oid is not None else IDS
            if "class_name" in params:
                chosen = tuple(item for item in chosen if label(item) == params["class_name"])
            items = []
            for item in chosen:
                if method is not None and item in self.empty:
                    continue
                row = summary(item)
                if method is not None:
                    row.update(classifier=method, probability=0.9, **{"class": label(item)})
                items.append(row)
            payload = {"items": items, "total": len(items)}
        else:
            assert endpoint == "query_probabilities"
            payload = [] if oid in self.empty else [{
                "classifier_name": "lc_classifier", "classifier_version": "v1",
                "ranking": 1, "class_name": label(oid), "probability": 0.9,
            }]
        return ExecutionResult(payload=payload, execution_provenance=InternalExecutionProvenance(
            internal_execution_id=InternalExecutionId(f"initial-classification:{next(self.sequence)}"),
            broker=broker, origin=origin, endpoint=endpoint, params=params,
        ))


def identities(portfolios):
    return {summary_object_identity(portfolio)[1] for portfolio in portfolios}


def warnings(result):
    return tuple(warning for step in result.run.steps for warning in step.warnings
                 if warning.startswith("evidence_unavailable:"))


@pytest.mark.parametrize("population", [CONE, LOOKUP])
@pytest.mark.parametrize("condition", [RAW, TAXON])
def test_missing_classification_is_automatic_and_replay_keeps_whole_selection(graph, population, condition):
    source = population + "where " + condition
    validation = validate_dsl(source, graph=graph, continue_from=None)
    assert validation.is_runnable, validation.lowering_error
    workflow = validation.compilation.workflow
    assert [step.op for step in workflow.steps] == [
        "cone_search" if population == CONE else "lookup", "get_classification", "filter",
    ]
    assert workflow.steps[1].evidence_for == 2
    assert workflow.steps[1].classifier is None  # Retain the recipe's alternatives.
    assert WorkflowIR.model_validate_json(workflow.model_dump_json()) == workflow
    executor = Executor()
    result = execute_dsl(source, graph=graph, executor=executor, continue_from=None)
    assert identities(result.portfolios) == set(IDS[:2])
    assert {params["oid"] for endpoint, params in executor.calls if endpoint == "query_probabilities"} == set(IDS)
    selected = [(params["oid"], params["classifier"]) for endpoint, params in executor.calls
                if endpoint == "query_objects" and "classifier" in params]
    assert sorted(selected) == sorted((oid, method) for oid in IDS for method in ("lc_classifier", "stamp_classifier"))
    replayed = normalize_workflow_execution(result.staged.execution, graph=graph)
    assert identities(replayed.steps[-1].portfolios) == set(IDS[:2])
    assert warnings(result) == ()


@pytest.mark.parametrize("population", [CONE, LOOKUP])
@pytest.mark.parametrize("failed_call", [
    ("query_probabilities", IDS[0], None),
    ("query_objects", IDS[0], "lc_classifier"),
    ("query_objects", IDS[0], "stamp_classifier"),
])
def test_every_required_classification_call_has_candidate_local_failure_semantics(graph, failed_call, population):
    executor = Executor(fail=[failed_call])
    source = population + "where " + TAXON + ("\nlatest 1\n" if population == CONE else "\n")
    result = execute_dsl(source, graph=graph, executor=executor, continue_from=None)
    # Newest A is unavailable even if another call returned a supporting label.
    # B passes. C has an AGN label. Failed LC evidence never triggers stamp fallback.
    assert identities(result.portfolios) == {IDS[1]}
    assert result.workflow.steps[1].evidence_for == 2
    if population == CONE:
        assert result.workflow.steps[0].selection.after_step == 2
    warning, = warnings(result)
    assert "ztf/alerce/get_classification" in warning and "count=1" in warning and IDS[0] in warning
    replayed = normalize_workflow_execution(result.staged.execution, graph=graph)
    assert identities(replayed.steps[-1].portfolios) == {IDS[1]}
    saved, calls = result.to_dict(), deepcopy(executor.calls)
    child = execute_dsl("filter exists summary.identity.object_id\n", graph=graph,
                        executor=executor, continue_from=result)
    assert identities(child.portfolios) == {IDS[1]} and executor.calls == calls
    assert child.workflow.steps[:len(result.workflow.steps)] == result.workflow.steps
    assert result.to_dict() == saved


def test_successful_empty_classification_is_unknown_under_not_without_an_outage_warning(graph):
    executor = Executor(empty=[IDS[0]])
    condition = f"not ({ASSESSMENT}.probability < 0.8)"
    result = execute_dsl(CONE + "where " + condition, graph=graph, executor=executor, continue_from=None)
    assert identities(result.portfolios) == {IDS[1]}  # Empty A and absent SNIa field at C stay unknown.
    assert warnings(result) == ()


def test_scalar_headline_replay_agrees_for_optional_graph_and_registry_inputs(graph):
    executor = Executor(fail=[("query_objects", IDS[0], "lc_classifier")])
    result = execute_dsl(CONE + "where " + TAXON, graph=graph, executor=executor, continue_from=None)
    calls = deepcopy(executor.calls)
    for context in ({"graph": graph}, {}, {"graph": graph, "registry": EndpointRegistry()}):
        replayed = normalize_workflow_execution(result.staged.execution, **context)
        assert identities(replayed.steps[-1].portfolios) == {IDS[1]}
    assert executor.calls == calls


def test_systemic_classification_failure_is_fatal(graph):
    executor = Executor(fail=[("query_probabilities", oid, None) for oid in IDS])
    with pytest.raises(WorkflowExecutionError, match="all requested candidates"):
        execute_dsl(CONE + "where " + RAW, graph=graph, executor=executor, continue_from=None)


@pytest.mark.parametrize("requirement", ["with classification", "with classification from lc_classifier"])
def test_explicit_classification_wins_once_and_stays_strict(graph, requirement):
    source = CONE + requirement + "\nwhere " + RAW
    validation = validate_dsl(source, graph=graph, continue_from=None)
    assert validation.is_runnable, validation.lowering_error
    gets = [step for step in validation.compilation.workflow.steps if isinstance(step, GetClassificationStep)]
    assert len(gets) == 1 and gets[0].evidence_for is None
    executor = Executor()
    result = execute_dsl(source, graph=graph, executor=executor, continue_from=None)
    assert identities(result.portfolios) == set(IDS[:2])
    assert len([1 for endpoint, _ in executor.calls if endpoint == "query_probabilities"]) == len(IDS)
    failed = Executor(fail=[("query_probabilities", IDS[0], None)])
    with pytest.raises(WorkflowExecutionError, match="controlled classification evidence outage"):
        execute_dsl(source, graph=graph, executor=failed, continue_from=None)


def test_native_temporal_population_precedes_missing_assessment(graph):
    source = "objects from ztf via alerce\nfirst within 10d\nwhere " + RAW
    reference = datetime(1858, 11, 17, tzinfo=timezone.utc) + timedelta(days=59005)
    executor = Executor()
    result = execute_dsl(source, graph=graph, executor=executor, continue_from=None, reference_time=reference)
    assert identities(result.portfolios) == set(IDS[:2])
    discovery = executor.calls[0][1]
    assert discovery["firstmjd"] == [58995.0, 59005.0]
    assert "classifier" not in discovery and "class_name" not in discovery
    assert {params["oid"] for endpoint, params in executor.calls if endpoint == "query_probabilities"} == set(IDS)
    assert result.workflow.steps[1].evidence_for == 2


def test_existing_native_class_material_needs_no_new_classification_calls(graph):
    source = ('objects from ztf via alerce\n'
              'where classification@lc_classifier:alerce.best.class = "SNIa"')
    executor = Executor()
    result = execute_dsl(source, graph=graph, executor=executor, continue_from=None)
    assert identities(result.portfolios) == set(IDS[:2])
    assert len(executor.calls) == 1 and executor.calls[0][0] == "query_objects"
    assert all(step.evidence_for is None for step in result.workflow.steps if isinstance(step, GetClassificationStep))


def test_explicit_measurements_that_supply_the_headline_need_no_second_get(graph):
    class WithFink(Executor):
        def execute(self, broker, origin, endpoint, params=None, headers=None):
            if broker != "fink":
                return super().execute(broker, origin, endpoint, params, headers)
            assert (origin, endpoint) == ("ztf", "objects")
            params = deepcopy(dict(params or {}))
            self.calls.append((endpoint, params))
            payload = [{"i:objectId": oid, "i:candid": 100 + IDS.index(oid),
                        "i:jd": 2460000.5, "i:ra": 10.0, "i:dec": 20.0, "i:fid": 1,
                        "i:magpsf": 19.0, "i:sigmapsf": 0.1,
                        "v:classification": "SN candidate" if oid in IDS[:2] else "AGN"}
                       for oid in params["objectId"].split(",")]
            return ExecutionResult(payload=payload, execution_provenance=InternalExecutionProvenance(
                internal_execution_id=InternalExecutionId(f"explicit-fink:{next(self.sequence)}"),
                broker=broker, origin=origin, endpoint=endpoint, params=params,
            ))

    source = (CONE + "with measurement via fink\n"
              'where classification@headline:fink.best.taxon = "supernova"\n')
    executor = WithFink()
    result = execute_dsl(source, graph=graph, executor=executor, continue_from=None)
    assert [step.op for step in result.workflow.steps] == ["cone_search", "get_measurement", "filter"]
    assert result.workflow.steps[1].evidence_for is None
    assert identities(result.portfolios) == set(IDS[:2])
    assert [endpoint for endpoint, _ in executor.calls] == ["query_objects", "objects"]


def test_composite_classification_calls_share_the_existing_hard_budget(graph):
    executor = Executor()
    executor.policy = ExecutionPolicy(2, 3, Path("small-classification-budget"), 1, 2, 2)
    with pytest.raises(WorkflowExecutionError, match="[Nn]arrow"):
        execute_dsl(CONE + "where " + RAW, graph=graph, executor=executor, continue_from=None)
    # One discovery plus two evidence invocations; the next attempt is refused.
    assert len(executor.calls) == 3


def test_reviewed_headline_taxon_discovery_uses_native_narrowing_before_shared_evidence(graph):
    result = validate_dsl("objects from ztf via alerce\nwhere " + TAXON, graph=graph, continue_from=None)
    assert result.is_valid and result.is_runnable
    assert [step.op for step in result.compilation.workflow.steps] == ["semantic_search", "get_classification", "filter"]


def test_attached_confirmation_stays_on_its_existing_strict_path(graph):
    source = (LOOKUP + 'where classification.best.taxon = "supernova"\n'
              'confirm by 1 via alerce\n')
    validation = validate_dsl(source, graph=graph, continue_from=None)
    assert validation.is_runnable, validation.lowering_error
    assert [step.op for step in validation.compilation.workflow.steps] == ["lookup", "confirm"]
    assert all(not isinstance(step, GetClassificationStep) for step in validation.compilation.workflow.steps)


class ConfirmingExecutor(Executor):
    def __init__(self, *, confirm_fail=False, **kwargs):
        super().__init__(**kwargs)
        self.confirm_fail = confirm_fail

    def execute(self, broker, origin, endpoint, params=None, headers=None):
        if broker != "fink":
            return super().execute(broker, origin, endpoint, params, headers)
        assert (origin, endpoint) == ("ztf", "objects")
        params = deepcopy(dict(params or {}))
        self.calls.append((endpoint, params))
        if self.confirm_fail:
            raise RuntimeError("controlled strict confirmation outage")
        # Fink supports B and C. A passes ALeRCE's initial condition but fails
        # confirmation; C must fail the initial ALeRCE condition before voting.
        payload = [{"i:objectId": oid, "i:candid": 100 + IDS.index(oid),
                    "i:jd": 2460000.5, "i:ra": 10.0, "i:dec": 20.0, "i:fid": 1,
                    "i:magpsf": 19.0, "i:sigmapsf": 0.1,
                    "v:classification": "AGN" if oid == IDS[0] else "SN candidate"}
                   for oid in params["objectId"].split(",")]
        return ExecutionResult(payload=payload, execution_provenance=InternalExecutionProvenance(
            internal_execution_id=InternalExecutionId(f"attached-confirm:{next(self.sequence)}"),
            broker=broker, origin=origin, endpoint=endpoint, params=params,
        ))


@pytest.mark.parametrize("tail", [
    "latest 1\nwhere " + TAXON + "\nconfirm by 1 via fink\n",
    "where " + TAXON + "\nconfirm by 1 via fink\nlatest 1\n",
])
def test_missing_initial_material_precedes_attached_confirmation_and_latest(graph, tail):
    source = CONE + tail
    validation = validate_dsl(source, graph=graph, continue_from=None)
    assert validation.is_runnable, validation.lowering_error
    workflow = validation.compilation.workflow
    assert [step.op for step in workflow.steps] == ["cone_search", "get_classification", "filter", "confirm"]
    assert workflow.dsl_version == 7 and workflow.steps[1].evidence_for == 2
    assert workflow.steps[0].selection.after_step == 3
    assert workflow.steps[2].predicate == workflow.steps[3].predicate
    checks = [check for check in validation.capabilities.checks if check.subject == "confirm"]
    assert len(checks) == 1 and checks[0].broker == "fink" and checks[0].clause_index is not None
    assert WorkflowIR.model_validate_json(workflow.model_dump_json()) == workflow
    executor = ConfirmingExecutor()
    result = execute_dsl(source, graph=graph, executor=executor, continue_from=None)
    assert identities(result.result.steps[2].portfolios) == set(IDS[:2])
    assert identities(result.portfolios) == {IDS[1]}
    assert [params["objectId"] for endpoint, params in executor.calls if endpoint == "objects"] == [",".join(IDS[:2])]
    replayed = finalize_local_semantics(normalize_workflow_execution(result.staged.execution, graph=graph))
    assert identities(replayed.steps[-1].portfolios) == {IDS[1]}
    saved, calls = result.to_dict(), deepcopy(executor.calls)
    child = execute_dsl("filter exists summary.identity.object_id", graph=graph, executor=executor, continue_from=result)
    assert identities(child.portfolios) == {IDS[1]} and executor.calls == calls
    assert result.to_dict() == saved and child.workflow.steps[:len(workflow.steps)] == workflow.steps


def test_partial_initial_outage_is_not_asked_to_confirm_but_confirm_itself_stays_strict(graph):
    source = CONE + "where " + TAXON + "\nconfirm by 1 via fink\nlatest 1\n"
    executor = ConfirmingExecutor(fail=[("query_objects", IDS[0], "lc_classifier")])
    result = execute_dsl(source, graph=graph, executor=executor, continue_from=None)
    assert identities(result.portfolios) == {IDS[1]}
    assert len(warnings(result)) == 1 and IDS[0] in warnings(result)[0]
    assert [params["objectId"] for endpoint, params in executor.calls if endpoint == "objects"] == [IDS[1]]
    with pytest.raises(WorkflowExecutionError, match="controlled strict confirmation outage"):
        execute_dsl(source, graph=graph, executor=ConfirmingExecutor(confirm_fail=True), continue_from=None)


def test_attached_evidence_serves_one_initial_filter_before_multiple_confirmations(graph):
    source = CONE + "where " + TAXON + "\nconfirm by 1 via fink\nconfirm by 1 via fink\nlatest 1\n"
    validation = validate_dsl(source, graph=graph, continue_from=None)
    assert validation.is_runnable, validation.lowering_error
    workflow = validation.compilation.workflow
    assert [step.op for step in workflow.steps] == ["cone_search", "get_classification", "filter", "confirm", "confirm"]
    assert workflow.steps[1].evidence_for == 2 and workflow.steps[0].selection.after_step == 4
    checks = [check for check in validation.capabilities.checks if check.subject == "confirm"]
    assert len(checks) == 2 and len({check.clause_index for check in checks}) == 2
    executor = ConfirmingExecutor()
    result = execute_dsl(source, graph=graph, executor=executor, continue_from=None)
    assert identities(result.portfolios) == {IDS[1]}
    assert [params["objectId"] for endpoint, params in executor.calls if endpoint == "objects"] == [",".join(IDS[:2]), IDS[1]]


def test_explicit_initial_classification_is_strict_without_a_duplicate_before_confirmation(graph):
    source = CONE + "with classification\nwhere " + TAXON + "\nconfirm by 1 via fink\n"
    validation = validate_dsl(source, graph=graph, continue_from=None)
    assert validation.is_runnable, validation.lowering_error
    gets = [step for step in validation.compilation.workflow.steps if isinstance(step, GetClassificationStep)]
    assert len(gets) == 1 and gets[0].evidence_for is None
    executor = ConfirmingExecutor(fail=[("query_probabilities", IDS[0], None)])
    with pytest.raises(WorkflowExecutionError, match="controlled classification evidence outage"):
        execute_dsl(source, graph=graph, executor=executor, continue_from=None)
    assert not any(endpoint == "objects" for endpoint, _ in executor.calls)


def test_systemic_initial_outage_fails_before_any_confirmation(graph):
    source = CONE + "where " + TAXON + "\nconfirm by 1 via fink\n"
    executor = ConfirmingExecutor(fail=[("query_probabilities", oid, None) for oid in IDS])
    with pytest.raises(WorkflowExecutionError, match="all requested candidates"):
        execute_dsl(source, graph=graph, executor=executor, continue_from=None)
    assert not any(endpoint == "objects" for endpoint, _ in executor.calls)


@pytest.mark.parametrize("source", [
    CONE + "where " + TAXON + "\nconfirm by 1 via unknown_broker\n",
    CONE + "where count(measurement@ztf:alerce) >= 1\nconfirm by 1 via fink\n",
    "objects from lsst via alerce\nwhere " + TAXON + "\nconfirm by 1 via fink\n",
])
def test_unavailable_confirmation_collection_votes_and_unaudited_taxon_make_no_calls(graph, source):
    validation = validate_dsl(source, graph=graph, continue_from=None)
    assert validation.is_valid and not validation.is_runnable
    executor = ConfirmingExecutor()
    with pytest.raises(SurfaceLoweringError):
        execute_dsl(source, graph=graph, executor=executor, continue_from=None)
    assert executor.calls == []


def test_existing_lookup_confirmation_retains_its_voter_only_proposition(graph):
    source = LOOKUP + "where " + TAXON + "\nconfirm by 1 via fink\n"
    executor = ConfirmingExecutor()
    result = execute_dsl(source, graph=graph, executor=executor, continue_from=None)
    assert [step.op for step in result.workflow.steps] == ["lookup", "confirm"]
    assert identities(result.portfolios) == set(IDS[1:])
    assert [params["objectId"] for endpoint, params in executor.calls if endpoint == "objects"] == [",".join(IDS)]
    assert not any(endpoint == "query_probabilities" for endpoint, _ in executor.calls)
