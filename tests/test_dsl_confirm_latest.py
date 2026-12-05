"""Version 5 confirms the initial population before global latest ranking."""

from copy import deepcopy
from dataclasses import replace
from itertools import count
import json
from pathlib import Path

import pytest
from pydantic import ValidationError

from alertissimo.api import DSLExecutionResult, execute_dsl, validate_dsl
from alertissimo.data_layer.execution import EndpointRegistry, ExecutionResult
from alertissimo.data_layer.execution.policy import ExecutionPolicy
from alertissimo.data_layer.representations import InternalExecutionId, InternalExecutionProvenance
from alertissimo.data_layer.runtime.capability_graph import build_capability_graph
from alertissimo.dsl import parse_surface_script
from alertissimo.orchestration.ir import WorkflowIR
from alertissimo.orchestration.local_semantics import finalize_local_semantics
from alertissimo.orchestration.normalization import normalize_workflow_execution, summary_object_identity
from alertissimo.orchestration.pipeline import execute_staged_workflow_run
from alertissimo.orchestration.planner import plan_workflow
from alertissimo.orchestration.runtime import WorkflowExecutionError, WorkflowRun


A, B = "ZTF20aaaaaaa", "ZTF20bbbbbbb"
CONE = "objects from ztf via alerce\ninside (10, 20, 5arcsec)\n"
WHERE = "where summary.identity.object_id exists\n"
CONFIRM = "confirm by 1 via fink\n"


@pytest.fixture(scope="module")
def graph():
    return build_capability_graph()


def limits(maximum=10):
    return ExecutionPolicy(2, 3, Path("confirm-latest-policy"), 1, maximum, maximum)


class Executor:
    def __init__(self, *, maximum=10, empty=False, fail=False):
        self.policy = limits(maximum)
        self.empty, self.fail = empty, fail
        self.calls, self.sequence = [], count()

    def execute(self, broker, origin, endpoint, params=None, headers=None):
        assert origin == "ztf"
        params = deepcopy(dict(params or {}))
        self.calls.append((broker, endpoint, params))
        if (broker, endpoint) == ("alerce", "query_objects"):
            payload = {"items": [] if self.empty else [
                {"oid": oid, "meanra": 10.0, "meandec": 20.0, "ndet": 2,
                 "firstmjd": 59000.0, "lastmjd": recency}
                for oid, recency in ((A, 61002.0), (B, 61001.0))], "total": 0 if self.empty else 2}
        elif (broker, endpoint) == ("fink", "objects"):
            if self.fail:
                raise RuntimeError("controlled confirmation outage")
            # Newest A is absent at Fink; only older B can confirm.
            payload = [{"i:objectId": oid, "i:candid": 10, "i:fid": 1,
                        "i:jd": 2461000.5, "i:ra": 10.0, "i:dec": 20.0,
                        "i:magpsf": 19.0, "i:sigmapsf": 0.1}
                       for oid in params["objectId"].split(",") if oid == B]
        else:
            assert (broker, endpoint) == ("antares", "get_by_ztf_object_id")
            oid = params["ztf_object_id"]
            payload = {"locus_id": "ANT" + oid, "ra": 10.0, "dec": 20.0,
                       "properties": {"ztf_object_id": oid}, "alerts": []}
        return ExecutionResult(payload=payload, execution_provenance=InternalExecutionProvenance(
            internal_execution_id=InternalExecutionId(f"confirm-latest:{next(self.sequence)}"),
            broker=broker, origin=origin, endpoint=endpoint, params=params,
        ))


def ids(portfolios):
    return [summary_object_identity(p)[1] for p in portfolios]


@pytest.mark.parametrize("clauses", [
    "latest 1\n" + WHERE + CONFIRM,
    WHERE + "latest 1\n" + CONFIRM,
    WHERE + CONFIRM + "latest 1\n",
])
def test_new_programs_rank_confirmed_survivors_independently_of_clause_order(graph, clauses):
    source = CONE + clauses
    validation = validate_dsl(source, graph=graph, continue_from=None)
    assert validation.is_runnable, validation.lowering_error
    workflow = validation.compilation.workflow
    assert workflow.dsl_version == 19
    assert [step.op for step in workflow.steps] == ["cone_search", "confirm"]
    assert workflow.steps[0].selection.after_step == 1
    assert validation.plan.expected_calls["ztf/fink"]["evidence_calls_worst_case"] is None
    assert validation.plan.expected_calls["ztf/fink"]["evidence_calls_batched"] is None
    expected = validate_dsl(CONE + WHERE + CONFIRM + "latest 1\n", graph=graph, continue_from=None)
    assert workflow == expected.compilation.workflow
    assert WorkflowIR.model_validate_json(workflow.model_dump_json()) == workflow
    executor = Executor()
    result = execute_dsl(source, graph=graph, executor=executor, continue_from=None)
    assert ids(result.result.steps[0].portfolios) == [A, B]
    assert ids(result.portfolios) == [B]
    assert [params["objectId"] for broker, _, params in executor.calls if broker == "fink"] == [A, B]
    replay = finalize_local_semantics(normalize_workflow_execution(result.staged.execution, graph=graph))
    assert ids(replay.steps[-1].portfolios) == [B]


def test_later_filter_and_continuation_never_refill_ranked_confirmation(graph):
    source = CONE + WHERE + CONFIRM + "latest 1\nfilter summary@ztf:alerce.detection_count >= 2\n"
    executor = Executor()
    parent = execute_dsl(source, graph=graph, executor=executor, continue_from=None)
    assert ids(parent.portfolios) == [B]
    replay = finalize_local_semantics(normalize_workflow_execution(parent.staged.execution, graph=graph))
    assert ids(replay.steps[-1].portfolios) == [B]
    saved, calls = parent.to_dict(), deepcopy(executor.calls)
    child = execute_dsl("filter summary@ztf:alerce.detection_count > 2\n", graph=graph,
                        executor=executor, continue_from=parent)
    assert child.portfolios == () and executor.calls == calls
    assert child.workflow.steps[:len(parent.workflow.steps)] == parent.workflow.steps
    assert parent.to_dict() == saved


def test_latest_waits_for_all_initial_confirmations(graph):
    executor = Executor()
    source = CONE + WHERE + "confirm by 1 via antares\n" + CONFIRM + "latest 1\n"
    result = execute_dsl(source, graph=graph, executor=executor, continue_from=None)
    assert result.workflow.steps[0].selection.after_step == 2
    assert ids(result.result.steps[1].portfolios) == [A, B]
    assert ids(result.portfolios) == [B]
    assert [params["objectId"] for broker, _, params in executor.calls if broker == "fink"] == [A, B]
    replayed = finalize_local_semantics(normalize_workflow_execution(result.staged.execution, graph=graph))
    assert ids(replayed.steps[-1].portfolios) == [B]


def test_confirmation_after_an_explicit_filter_does_not_refill_initial_latest(graph):
    executor = Executor()
    source = CONE + "latest 1\nfilter exists summary.identity.object_id\n" + CONFIRM
    result = execute_dsl(source, graph=graph, executor=executor, continue_from=None)
    assert result.workflow.steps[0].selection.after_step is None
    assert result.portfolios == () and executor.calls[-1][2]["objectId"] == A


@pytest.mark.parametrize("clauses,expected", [
    (WHERE + "latest 1\n", [A]),
    (WHERE + CONFIRM, [B]),
])
def test_version_4_workflows_without_combined_confirm_latest_keep_execution_and_continuation(graph, clauses, expected):
    source = CONE + clauses
    validation = validate_dsl(source, graph=graph, continue_from=None)
    raw = validation.compilation.workflow.model_dump(mode="json")
    raw["dsl_version"] = 4
    legacy = WorkflowIR.model_validate_json(json.dumps(raw))
    assert legacy.dsl_version == 4
    executor = Executor()
    staged = execute_staged_workflow_run(plan_workflow(legacy, graph), EndpointRegistry(), executor, graph=graph)
    finalized = finalize_local_semantics(staged.normalized)
    assert ids(finalized.steps[-1].portfolios) == expected
    replayed = finalize_local_semantics(normalize_workflow_execution(staged.execution, graph=graph))
    assert ids(replayed.steps[-1].portfolios) == expected
    parent = DSLExecutionResult(source=source, surface=parse_surface_script(source),
                                compilation=validation.compilation.model_copy(update={"workflow": legacy}),
                                staged=replace(staged, normalized=finalized), result=finalized)
    saved, calls = parent.to_dict(), deepcopy(executor.calls)
    child = execute_dsl("filter exists summary.identity.object_id\n", graph=graph,
                        executor=executor, continue_from=parent)
    assert child.workflow.dsl_version == 4 and ids(child.portfolios) == expected
    assert child.workflow.steps[:len(legacy.steps)] == legacy.steps
    assert executor.calls == calls and parent.to_dict() == saved


def test_version_5_runtime_refuses_version_6_workflow(graph, monkeypatch):
    from alertissimo.orchestration.ir import models
    workflow = validate_dsl(CONE + WHERE + CONFIRM + "latest 1\n", graph=graph,
                            continue_from=None).compilation.workflow
    assert workflow.dsl_version == 19
    monkeypatch.setattr(models, "CURRENT_DSL_VERSION", 5)
    with pytest.raises(ValidationError, match="newer than supported"):
        WorkflowIR.model_validate_json(workflow.model_dump_json())


def test_plan_exposes_walk_confirmation_cost_and_budget_enforces_it(graph):
    source = CONE + WHERE + "confirm by 1 via antares\nlatest 1\n"
    validation = validate_dsl(source, graph=graph, policy=limits(2), continue_from=None)
    assert validation.is_runnable, validation.lowering_error
    report = validation.plan.expected_calls["ztf/antares"]
    assert report["evidence_calls_worst_case"] is None  # Cone population is not known at planning time.
    assert report["evidence_calls_batched"] == 0 and report["newest_first_walk"] is True
    assert any("confirmation_before_latest:" in warning and "ordered walk" in warning
               for warning in validation.plan.plan_warnings)
    executor = Executor(maximum=2)
    result = execute_dsl(source, graph=graph, executor=executor, continue_from=None)
    assert ids(result.portfolios) == [A]
    assert [params["ztf_object_id"] for broker, _, params in executor.calls if broker == "antares"] == [A]
    limited = Executor(maximum=1)
    with pytest.raises(WorkflowExecutionError, match="[Nn]arrow"):
        execute_dsl(source, graph=graph, executor=limited, continue_from=None)
    assert len([call for call in limited.calls if call[0] == "antares"]) == 0
    assert WorkflowRun.model_validate_json(result.run.model_dump_json()) == result.run


@pytest.mark.parametrize("empty", [False, True])
def test_confirmation_remains_strict_and_empty_population_is_vacuous(graph, empty):
    executor = Executor(empty=empty, fail=True)
    source = CONE + WHERE + CONFIRM + "latest 1\n"
    if empty:
        result = execute_dsl(source, graph=graph, executor=executor, continue_from=None)
        assert result.portfolios == () and len(executor.calls) == 1
    else:
        with pytest.raises(WorkflowExecutionError, match="controlled confirmation outage"):
            execute_dsl(source, graph=graph, executor=executor, continue_from=None)
