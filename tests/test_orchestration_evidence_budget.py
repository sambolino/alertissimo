"""Evidence budgets count bound invocations globally, without changing intent."""

from itertools import count
from pathlib import Path

import pytest
import yaml

from alertissimo.api import execute_dsl, validate_dsl
from alertissimo.data_layer.execution import ExecutionResult, EndpointSpec
from alertissimo.data_layer.execution.policy import ExecutionPolicy, ExecutionPolicyError, load_execution_policy
from alertissimo.data_layer.representations import InternalExecutionId, InternalExecutionProvenance
from alertissimo.data_layer.runtime.capability_graph import build_capability_graph
from alertissimo.orchestration.binding.models import BoundEndpointCall, StepBindingResult
from alertissimo.orchestration.ir import RetrieveLightcurveStep, Source, TargetSelector, WorkflowIR
from alertissimo.orchestration.runtime import (
    EndpointPlan, StepRun, StepRunState, WorkflowExecutionError, WorkflowRun, execute_workflow_run,
)


def policy(*, soft=2, maximum=3):
    return ExecutionPolicy(2, 3, Path("injected-budget.yaml"), soft, maximum, 4)


@pytest.fixture(scope="module")
def graph():
    return build_capability_graph()


LOOKUP = "objects ZTF20aaaaaaa, ZTF20bbbbbbb from ztf via alerce\n"
FINK = "fetch lightcurve via fink\n"
LASAIR = "fetch lightcurve via lasair\n"


class Executor:
    def __init__(self, limits):
        self.policy = limits
        self.calls = []
        self.sequence = count()

    def execute(self, broker, origin, endpoint, params=None, headers=None):
        params = dict(params or {})
        self.calls.append((broker, origin, endpoint, params))
        if broker == "alerce":
            assert endpoint == "query_object"
            payload = {"oid": params["oid"], "meanra": 10.0, "meandec": 20.0}
        elif broker == "fink":
            assert endpoint == "objects"
            payload = [{"i:objectId": oid, "i:candid": index + 1, "i:fid": 1,
                        "i:jd": 2460000.5, "i:magpsf": 18.0, "i:sigmapsf": 0.1,
                        "i:ra": 10.0, "i:dec": 20.0, "d:tag": "valid"}
                       for index, oid in enumerate(params["objectId"].split(","))]
        else:
            assert (broker, endpoint) == ("lasair", "lightcurves")
            payload = [{"objectId": oid, "candidates": [], "forcedphot": []}
                       for oid in params["objectIds"].split(",")]
        return ExecutionResult(payload=payload, execution_provenance=InternalExecutionProvenance(
            InternalExecutionId(f"budget:{next(self.sequence)}"), broker, origin, endpoint, params=params,
        ))


@pytest.mark.parametrize("key", [
    "evidence_soft_calls", "evidence_max_calls", "evidence_latest_walk_max_calls",
])
@pytest.mark.parametrize("value", [None, True, 0, -1, 1.5, "2"])
def test_budget_loader_rejects_invalid_values(tmp_path, key, value):
    document = {"version": 1, "pagination": {"default_auto_page_size": 2, "max_auto_pages": 3},
                "evidence_soft_calls": 2, "evidence_max_calls": 3, "evidence_latest_walk_max_calls": 4}
    document[key] = value
    path = tmp_path / "policy.yaml"
    path.write_text(yaml.safe_dump(document))
    with pytest.raises(ExecutionPolicyError, match=key):
        load_execution_policy(path)


def test_batching_is_one_evidence_call_and_costs_are_transient(graph):
    result = validate_dsl(LOOKUP + FINK, graph=graph, policy=policy(soft=1), continue_from=None)
    assert result.is_runnable, result.lowering_error
    estimate = result.plan.expected_calls["ztf/fink"]
    assert estimate["evidence_calls_worst_case"] == estimate["evidence_calls_batched"] == 1
    assert estimate["newest_first_walk"] is False
    assert result.plan.expected_calls["ztf/alerce"]["discovery_calls"] == 2
    assert result.plan.expected_calls["ztf/alerce"]["discovery_page_cap"] == 3
    assert result.plan.plan_warnings == ()
    assert "expected_calls" not in result.plan.model_dump()
    assert "plan_warnings" not in result.plan.model_dump()
    assert WorkflowRun.model_validate_json(result.plan.model_dump_json()) == result.plan
    assert result.compilation.workflow.dsl_version == 47


def test_soft_limit_is_global_and_changes_only_the_plan_warning(graph):
    source = LOOKUP + FINK + LASAIR
    low = validate_dsl(source, graph=graph, policy=policy(soft=1), continue_from=None)
    high = validate_dsl(source, graph=graph, policy=policy(soft=3), continue_from=None)
    assert low.is_runnable and high.is_runnable
    assert low.compilation.workflow == high.compilation.workflow
    assert low.plan.expected_calls == high.plan.expected_calls
    assert len(low.plan.plan_warnings) == 1
    assert low.plan.plan_warnings[0].startswith("evidence_budget_soft:")
    assert high.plan.plan_warnings == ()
    assert all(not step.warnings for step in low.plan.steps)


def test_unknown_population_is_not_invented_and_discovery_alone_has_no_warning(graph):
    cone = "objects from ztf via alerce\ninside (10, 20, 30arcsec)\n"
    result = validate_dsl(cone + "fetch lightcurve via antares", graph=graph,
                          policy=policy(), continue_from=None)
    assert result.is_runnable, result.lowering_error
    assert result.plan.expected_calls["ztf/antares"]["evidence_calls_worst_case"] is None
    assert "unknown" in result.plan.plan_warnings[0]
    plain = validate_dsl(cone, graph=graph, policy=policy(), continue_from=None)
    assert plain.is_runnable and plain.plan.plan_warnings == ()


def test_runtime_limit_counts_batches_across_brokers_and_never_returns_a_partial_success(graph):
    executor = Executor(policy(maximum=1))
    with pytest.raises(WorkflowExecutionError, match="narrow your search"):
        execute_dsl(LOOKUP + FINK + LASAIR, graph=graph, executor=executor, continue_from=None)
    assert [broker for broker, _, _, _ in executor.calls] == ["alerce", "alerce", "fink"]

    larger = Executor(policy(maximum=2))
    result = execute_dsl(LOOKUP + FINK + LASAIR, graph=graph, executor=larger, continue_from=None)
    assert len(result.portfolios) == 2
    assert [broker for broker, _, _, _ in larger.calls] == ["alerce", "alerce", "fink", "lasair"]


def test_replayed_prefix_consumes_no_new_evidence_budget(graph):
    executor = Executor(policy(soft=1, maximum=1))
    parent = execute_dsl(LOOKUP + FINK, graph=graph, executor=executor, continue_from=None)
    saved = parent.to_dict()
    child = execute_dsl(LASAIR, graph=graph, executor=executor, continue_from=parent)
    assert len(child.portfolios) == 2
    assert parent.to_dict() == saved
    assert [broker for broker, _, _, _ in executor.calls] == ["alerce", "alerce", "fink", "lasair"]


def test_low_level_runner_limit_is_global_across_origins_and_not_optional():
    plans = (EndpointPlan(broker="fink", origin="ztf", endpoint="objects"),
             EndpointPlan(broker="fink", origin="lsst", endpoint="sources", required=False))
    workflow = WorkflowIR(steps=(RetrieveLightcurveStep(target=TargetSelector(ids=["one"], kind="object"),
        sources=[Source(broker=plan.broker, origin=plan.origin) for plan in plans]),))
    run = WorkflowRun(workflow=workflow, steps=(StepRun(step_index=0, state=StepRunState.PLANNED,
                                                     endpoint_plans=plans),))
    calls = tuple(BoundEndpointCall(plan, EndpointSpec(broker=plan.broker, origin=plan.origin,
                  endpoint=plan.endpoint, transport_kind="rest")) for plan in plans)

    class MinimalExecutor:
        policy = policy(maximum=1)
        calls = 0

        def execute(self, broker, origin, endpoint, params=None):
            self.calls += 1
            return ExecutionResult(payload=[], execution_provenance=InternalExecutionProvenance(
                InternalExecutionId(f"low:{self.calls}"), broker, origin, endpoint,
            ))

    executor = MinimalExecutor()
    with pytest.raises(WorkflowExecutionError, match="narrow your search"):
        execute_workflow_run(run, (StepBindingResult(0, calls),), executor)
    assert executor.calls == 1


def test_optional_transport_pagination_limit_is_fatal():
    from alertissimo.data_layer.execution.executor import ExecutionPolicyLimitError

    plan = EndpointPlan(broker="fink", origin="ztf", endpoint="objects", required=False)
    workflow = WorkflowIR(steps=[RetrieveLightcurveStep(target=TargetSelector(ids=["one"], kind="object"),
                                                 sources=[Source(broker="fink", origin="ztf")])])
    run = WorkflowRun(workflow=workflow, steps=(StepRun(step_index=0, state=StepRunState.PLANNED,
                                                     endpoint_plans=(plan,)),))
    call = BoundEndpointCall(plan, EndpointSpec(broker="fink", origin="ztf", endpoint="objects",
                                              transport_kind="rest"))

    class CappedExecutor:
        policy = policy()

        def execute(self, **kwargs):
            raise ExecutionPolicyLimitError("synthetic page cap; narrow your search")

    with pytest.raises(WorkflowExecutionError, match="narrow your search"):
        execute_workflow_run(run, (StepBindingResult(0, (call,)),), CappedExecutor())
